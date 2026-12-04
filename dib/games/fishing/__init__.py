"""钓鱼 v0.3 —— 「藏起 Explorer 图标层，自己画一切」的桌面钓场。

对外只有一个入口 ``main()``（注册表 ``entry='dib.games.fishing:main'``），
由启动器以 ``--game fishing`` 子进程方式拉起。

**这一版最重要的一条先读**：图标坐标**一个都不写**。

* v2 用 ``SelectAndPositionItems`` 真搬图标，Explorer 重绘跟不上（实测写坐标间隔
  必须 ≥280ms），所以图标只能当「水带格子里的静态东西」，所有者要的「图标在水里
  自由游动」根本做不到；
* v3 改成台球那条已验证的路线：``begin(overlay_only=True)`` + 藏掉 ``SysListView32``
  + 覆盖层自己 60fps 合成全部画面。于是：

  - 运行期零坐标写入 → 不存在「写到一半被杀」把桌面留在水里的风险；
  - ``restore()`` 对 ``overlay_only`` 会话是**零风险**的：它只需要把藏起来的图标层
    放回去（``hidden_listview``），不会 move 任何图标；
  - 退出后图标坐标与进入前逐字一致，因为**从头到尾没有改过**。

生命周期的顺序仍是硬约束：**先停动画线程 → 再由 LayoutSession.restore() 收尾**；
``restore()`` 必须在 ``root.destroy()`` 之前成功。进程被 ``taskkill /F`` 杀掉时，
看门狗（``--watchdog``）读 journal 里的 ``hidden_listview`` 把图标层放回来。
"""
from __future__ import annotations

import ctypes
import json
import os
import queue
import subprocess
import sys
import time
import traceback

import tkinter as tk
from tkinter import messagebox

import win32api
import win32con
import win32gui

from ... import config, diag
from ...display import dpi_context
from ...hotkeys import Hotkeys
from ...instance import acquire_instance, claim_instance_mutex
from ...panel import BG, CARD, FONT, MUTED, TEXT
from ...paths import runtime_directory
from ...shell import LayoutSession, PendingRecovery, ShellDesktop
from .overlay import FishingOverlay
from .runner import FishingRunner

# 与注册表里 fishing 卡片的 accent 一致（``dib/games/__init__.py`` 的 '#7cc6ff'）。
ACCENT = '#7cc6ff'
POLL_MS = 50
TAB_HOTKEY_ID = 23091
ESC_HOTKEY_ID = 23092
MIN_WIDTH = 300
START_TIMEOUT = 30.0


def _write_log(name, text):
    """错误日志写到运行时目录；只保留最近一份，失败也不抛。"""
    try:
        text = text.encode('utf-8')[:diag.MAX_BYTES].decode('utf-8', errors='ignore')
        (runtime_directory() / name).write_text(text, encoding='utf-8')
    except OSError:
        pass


def describe_error(error):
    """把异常翻成玩家能看懂的中文，并补上「沙箱/远程会话」这类常见原因的说明。"""
    message = str(error).strip() or error.__class__.__name__
    if '暂时无法连接' in message or '拒绝访问' in message or '找不到 Windows 桌面' in message:
        message += ('\n\n这通常表示当前会话里没有可用的 Explorer 桌面：'
                    '远程桌面/服务会话/沙箱环境读不到桌面图标，请在正常的桌面会话里打开。')
    frames = traceback.extract_tb(error.__traceback__)
    frame = frames[-1] if frames else None
    if frame is not None:
        message += f'\n\n出错位置：{os.path.basename(frame.filename)}:{frame.lineno} in {frame.name}'
    return message


class GameKeys:
    """两个**全局**热键：Tab（把桌面还给你）与 Esc（退出）。

    为什么不用 Tk 的 ``bind``：玩的时候点击落在桌面（覆盖层是穿透的），Tk 窗口会
    立刻失去焦点，``bind('<Escape>')`` 就静默失效了 —— 玩家按 Esc 没反应，还以为
    游戏卡死。空闲的 ``RegisterHotKey`` 不受焦点影响，进程一退立刻恢复系统行为。

    代价是游戏运行期间 Esc 被本进程占用；这是「整屏接管」类玩法必须付的代价，
    而且退出路径（Ctrl+Alt+X / 关窗 / 看门狗）不止一条。
    """

    CLASS_NAME = f'{config.INTERNAL_NAME}FishingTabKey'
    KEYS = ((TAB_HOTKEY_ID, 0, win32con.VK_TAB), (ESC_HOTKEY_ID, 0, win32con.VK_ESCAPE))

    def __init__(self):
        self.pending = queue.SimpleQueue()
        self.registered = set()
        self.instance = win32api.GetModuleHandle(None)
        window_class = win32gui.WNDCLASS()
        window_class.hInstance = self.instance
        window_class.lpszClassName = self.CLASS_NAME
        window_class.lpfnWndProc = self._message
        try:
            win32gui.RegisterClass(window_class)
        except win32gui.error as error:
            if error.winerror != 1410:      # 1410 = 类已注册
                raise
        self.hwnd = win32gui.CreateWindow(self.CLASS_NAME, '', 0, 0, 0, 0, 0,
                                          -3, 0, self.instance, None)
        user32 = ctypes.windll.user32
        user32.RegisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
        user32.UnregisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int]
        for identifier, modifiers, key in self.KEYS:
            if user32.RegisterHotKey(self.hwnd, identifier, modifiers, key):
                self.registered.add(identifier)
        diag.log(f'fishing hotkeys registered={sorted(self.registered)}')

    @property
    def tab_registered(self):
        return TAB_HOTKEY_ID in self.registered

    def _message(self, hwnd, message, wparam, lparam):
        if message == win32con.WM_HOTKEY and wparam in self.registered:
            self.pending.put(wparam)
            return 0
        return win32gui.DefWindowProc(hwnd, message, wparam, lparam)

    def close(self):
        if not self.hwnd:
            return
        try:
            for identifier in self.registered:
                ctypes.windll.user32.UnregisterHotKey(self.hwnd, identifier)
            self.registered = set()
            win32gui.DestroyWindow(self.hwnd)
        except Exception:  # noqa: BLE001 - 退出路径尽力而为
            pass
        self.hwnd = None


class FishingApp:
    """Tk 宿主：工具条窗口、布局会话、看门狗与轮询。"""

    def __init__(self, root, instance_handle):
        self.root = root
        self.instance_handle = instance_handle
        self.runner = None
        self.session = None
        self.owned = False
        self.keys = None
        self.watchdog = None
        self.hotkeys = None
        self.closing = False
        self.deadline = 0.0
        self.finished_shown = False
        self.journal = runtime_directory() / 'layout.json'
        root.title(f'{config.PRODUCT_NAME} · 钓鱼')
        root.configure(bg=BG)
        root.resizable(False, False)
        try:
            root.iconbitmap(str(config.ICON_PATH))
        except tk.TclError:
            pass
        ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-2))
        self.build_ui()
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.bind('<Escape>', lambda event: self.close())
        self.place_window()
        self.hotkeys = Hotkeys()
        root.after(20, self.start)

    # -- 界面 --------------------------------------------------------------
    def build_ui(self):
        body = tk.Frame(self.root, bg=BG, padx=18, pady=14)
        body.pack(fill='both', expand=True)
        header = tk.Frame(body, bg=BG)
        header.pack(fill='x')
        tk.Label(header, text='钓鱼', font=(FONT, 16, 'bold'), fg=TEXT, bg=BG).pack(side='left')
        tk.Label(header, text='图标在水里游 · 退出即还原', font=(FONT, 9), fg=MUTED, bg=BG).pack(
            side='left', padx=(10, 0), pady=(4, 0))

        stats = tk.Frame(body, bg=CARD, padx=12, pady=10)
        stats.pack(fill='x', pady=(10, 0))
        self.clock = tk.StringVar(master=self.root, value='00:00')
        self.basket = tk.StringVar(master=self.root, value='0/0')
        self.tension = tk.StringVar(master=self.root, value='0%')
        for column, (title, variable, color) in enumerate((
                ('用时', self.clock, TEXT),
                ('鱼篓', self.basket, ACCENT),
                ('张力', self.tension, TEXT))):
            cell = tk.Frame(stats, bg=CARD)
            cell.grid(row=0, column=column, sticky='nsew', padx=(0, 18))
            tk.Label(cell, text=title, font=(FONT, 8), fg=MUTED, bg=CARD, anchor='w').pack(fill='x')
            tk.Label(cell, textvariable=variable, font=(FONT, 15, 'bold'),
                     fg=color, bg=CARD, anchor='w').pack(fill='x')

        self.status = tk.StringVar(master=self.root, value='正在准备桌面钓场…')
        tk.Label(body, textvariable=self.status, font=(FONT, 10), fg=TEXT, bg=BG,
                 anchor='w', wraplength=330, justify='left').pack(fill='x', pady=(10, 0))

        self.hint = tk.StringVar(master=self.root, value='点一下跳过图解')
        tk.Label(body, textvariable=self.hint, font=(FONT, 8), fg=MUTED, bg=BG,
                 anchor='w', justify='left', wraplength=290).pack(fill='x', pady=(8, 0))

        self.button = tk.Button(body, text='结束（Esc）', command=self.close, font=(FONT, 10),
                                fg=TEXT, bg=CARD, activebackground='#2b4a44',
                                activeforeground=TEXT, relief='flat', bd=0, padx=14, pady=6,
                                highlightthickness=0)
        self.button.pack(anchor='e', pady=(12, 0))

    def apply_size(self):
        self.root.update_idletasks()
        width = max(self.root.winfo_reqwidth(), MIN_WIDTH)
        self.root.geometry(f'{width}x{self.root.winfo_reqheight()}')

    def place_window(self):
        """放在主屏上方居中：不压住水面，也不挡住任务栏。"""
        self.apply_size()
        width = max(self.root.winfo_reqwidth(), MIN_WIDTH)
        monitor = win32api.MonitorFromPoint((0, 0), win32con.MONITOR_DEFAULTTOPRIMARY)
        left, top, right, _bottom = win32api.GetMonitorInfo(monitor)['Work']
        x = left + max(0, (right - left - width) // 2)
        self.root.geometry(f'+{x}+{top + 8}')

    # -- 生命周期 ----------------------------------------------------------
    def start(self):
        if self.closing:
            return
        diag.start_session(config.VERSION)
        try:
            desktop = ShellDesktop()
            # 先清掉上次遗留下来的 active journal（崩溃的台球局、上一次钓鱼）。
            cleaner = LayoutSession(desktop, self.journal)
            try:
                cleaner.restore()
            except Exception as exc:  # noqa: BLE001 - PendingRecovery 之类
                raise RuntimeError(
                    '检测到上一次未完成恢复（可能是其他玩法异常退出），'
                    f'请先运行主程序完成恢复。\n\n原始原因：{exc}') from exc
            self.session = LayoutSession(desktop, self.journal)
            # overlay_only：不关排列、不写坐标，只留一份「我藏过图标层」的记录。
            items = self.session.begin(overlay_only=True)
            self.owned = True
            with dpi_context(-4):
                overlay = FishingOverlay(desktop, items)
            self.runner = FishingRunner(overlay)
            self.runner.start()
            self.keys = GameKeys()
            self.watchdog = self.spawn_watchdog()
            self.deadline = time.monotonic() + START_TIMEOUT
            hint = '按 Tab 随时把桌面还给你'
            if not self.keys.tab_registered:
                hint = f'{hint}（Tab 被其它程序占用，退出请按 Esc）'
                diag.log('fishing: Tab 热键注册失败，已在界面上告知玩家')
            self.hint.set(f'{hint} · 点一下跳过图解')
            self.poll()
        except Exception as exc:
            self.fail(exc)

    def spawn_watchdog(self):
        """与 ``dib/ui.py`` 完全同款的看门狗拉起方式（同一份 journal、同一个 exe）。"""
        frozen = bool(getattr(sys, 'frozen', False))
        command = [sys.executable]
        if not frozen:
            command.append(str(config.BASE / 'app.pyw'))
        command.extend(['--watchdog', str(self.journal),
                        self.session.snapshot['session_id'], str(os.getpid())])
        environment = {**os.environ, 'PYINSTALLER_RESET_ENVIRONMENT': '1'}
        return subprocess.Popen(command, env=environment,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW,
                                cwd=str(runtime_directory()))

    def poll(self):
        if self.closing:
            return
        try:
            while True:
                try:
                    identifier = self.hotkeys.pending.get_nowait()
                except queue.Empty:
                    break
                if identifier == config.HOTKEY_ID:
                    self.close()
                    return
            if self.keys is not None:
                while True:
                    try:
                        identifier = self.keys.pending.get_nowait()
                    except queue.Empty:
                        break
                    if identifier == ESC_HOTKEY_ID:
                        self.close()
                        return
                    if identifier == TAB_HOTKEY_ID:
                        self.toggle_restore()
            if self.runner.error:
                raise self.runner.error
            if not self.runner.shown.is_set():
                if time.monotonic() > self.deadline:
                    raise RuntimeError('等待桌面恢复守护就绪超时。')
                ready = self.journal.with_name(self.journal.stem + '.watchdog.json')
                if ready.exists() and self.runner.prepared.is_set():
                    data = json.loads(ready.read_text(encoding='utf-8'))
                    if data.get('session_id') == self.session.snapshot['session_id']:
                        if not data.get('ready'):
                            raise RuntimeError('无法启动桌面恢复守护。')
                        self.runner.request_show(self.session.snapshot, self.journal)
            else:
                self.show_view(self.runner.take_snapshots()[-1:] or [])
            self.root.after(POLL_MS, self.poll)
        except Exception as exc:
            self.fail(exc)

    def show_view(self, snapshots):
        if not snapshots:
            return
        view = snapshots[-1]
        self.clock.set(view['clock'])
        self.basket.set(f'{view["caught"]}/{view["total"]}')
        self.tension.set(f'{int(round(view["tension"] * 100))}%')
        status = {
            'ready': '点水面上方甩杆',
            'flying': '甩杆…',
            'waiting': '等鱼咬钩…',
            'fight': '拉鱼！按住往箭头的反方向拖'
            if view['species'] != 'lazy' else '这条懒鱼不挣扎，浮漂处连点三下',
            'landing': '上鱼！',
            'finished': '全部钓完了',
        }.get(view['state'], view['state'])
        if view['message']:
            status = f'{status} · {view["message"]}'
        if view.get('hidden'):
            status = '桌面已还给你（计时暂停）· 再按 Tab 回到水里'
        self.status.set(status)
        if view['finished'] and not self.finished_shown:
            self.finished_shown = True
            self.hint.set('本局结束，按 Esc 退出。')
            self.button.configure(text='退出（Esc）')
            diag.log(f'fishing finished: caught={view["caught"]}/{view["total"]} '
                     f'elapsed={view["clock"]} casts={view["casts"]} misses={view["misses"]}')

    def toggle_restore(self):
        """Tab：把桌面还给玩家（隐藏覆盖层 + 放回图标层），再按一次回到水里。

        实现上只是把 flag 交给动画线程（窗口属于它那个 DPI 上下文），这里不直接动窗口。
        """
        if self.runner is None:
            return
        overlay = self.runner.overlay
        overlay.want_hidden = not overlay.want_hidden
        self.status.set('桌面已还给你（计时暂停）· 再按 Tab 回到水里'
                        if overlay.want_hidden else '回到水里')

    def fail(self, error):
        """出错了：先把桌面还回去，再给中文提示；还回去失败就**不退出**。"""
        diag.log(f'fishing failed: {type(error).__name__}: {error}', traceback.format_exc())
        try:
            self.restore()
        except Exception as exc:  # noqa: BLE001
            _report(f'{describe_error(error)}\n\n而且桌面恢复也没有完成：{exc}', parent=self.root)
            return
        _write_log('fishing-error.log', traceback.format_exc())
        _report(describe_error(error), parent=self.root)
        self.close()

    def restore(self):
        # 顺序很重要：先停动画线程（它会关掉分层窗口、把图标层放回去），
        # 再让 session 收尾（把 journal 标成 active=false、再放一次图标层）。
        if self.keys is not None:
            self.keys.close()
            self.keys = None
        if self.runner is not None:
            self.runner.stop()
            self.runner = None
        if self.session is not None:
            self.session.restore()
            self.session = None
            self.owned = False

    def close(self):
        if self.closing:
            return
        try:
            self.restore()
        except PendingRecovery as exc:
            # overlay_only 会话不写坐标，理论上不会走到这里；真走到说明 journal
            # 是别人留下的，为它卡住退出没有保护价值（宁可退出，也别退不出去）。
            diag.log(f'fishing close: 放行退出，残留快照不由本进程持有：{exc}')
        except Exception as exc:  # noqa: BLE001 - 退出路径尽力而为
            diag.log(f'fishing close: 恢复时出现意外错误，继续退出：{exc}')
        self.closing = True
        if self.hotkeys is not None:
            try:
                self.hotkeys.close()
            except Exception:  # noqa: BLE001 - 退出路径尽力而为
                pass
        if self.instance_handle:
            ctypes.windll.kernel32.CloseHandle(self.instance_handle)
            self.instance_handle = None
        self.root.destroy()


def _report(message, parent=None):
    """弹窗提示；没有可用窗口（沙箱里 Tk 也可能起不来）就退化为 stderr + 日志。

    ``parent`` 有值时复用已有的 Tk 主窗口：**不要**再 ``tk.Tk()`` 建第二个根窗口，
    那会替换 ``tk._default_root``，之后任何 ``tk.StringVar()`` 都会抛。
    """
    _write_log('fishing-dialog.log', message)
    try:
        if parent is not None and parent.winfo_exists():
            messagebox.showerror(config.PRODUCT_NAME, message, parent=parent)
            return
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(config.PRODUCT_NAME, message, parent=root)
        root.destroy()
    except Exception:  # noqa: BLE001
        sys.stderr.write(message + '\n')


def main():
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    app = None
    desktop_guard = None
    handle = None
    try:
        handle = acquire_instance(config.VERSION)
        desktop_guard = claim_instance_mutex(config.DESKTOP_GUARD)
        if desktop_guard is None:
            ctypes.windll.kernel32.CloseHandle(handle)
            handle = None
            _report('检测到「桌面蹦迪」正在运行。\n请先退出它，再打开钓鱼。')
            return
        root = tk.Tk()

        def callback_error(kind, error, trace):
            text = ''.join(traceback.format_exception(kind, error, trace))
            _write_log('fishing-callback.log', text)
            diag.log('fishing Tk callback failed:', text)

        root.report_callback_exception = callback_error
        app = FishingApp(root, handle)
        root.mainloop()
    except SystemExit:
        raise
    except Exception as error:
        _write_log('fishing-error.log', traceback.format_exc())
        if app is not None:
            try:
                app.close()
            except Exception:  # noqa: BLE001
                pass
        else:
            _report(f'钓鱼启动失败：{describe_error(error)}')
    finally:
        if desktop_guard:
            ctypes.windll.kernel32.CloseHandle(desktop_guard)
