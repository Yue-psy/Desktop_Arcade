"""钓鱼玩法 —— 合集里**唯一不写任何图标坐标**的一款。

对外只有一个入口 ``main()``（注册表 ``entry='dib.games.fishing:main'``），
由启动器以 ``--game fishing`` 子进程方式拉起。

为什么这款玩法值得单独存在（以及为什么下面这些事不能"优化"掉）：

* 鱼是桌面图标的**影子**。图标本身一直可见、一直不动，钓到的那一瞬间
  只在它身上套一个 1 秒的高亮框（``FishingOverlay.draw_spark``），位置绝不动；
* 因此整个包**不调用** ``ShellDesktop.move`` / ``ShellDesktop.set_flags`` /
  ``LayoutSession.apply``。``tests/test_fishing_rules.py`` 里有一条源码扫描测试守着它；
* 仍然 ``begin(overlay_only=True)``：① 与台球互斥（并发启动时第二个会拿到
  ``PendingRecovery`` 而不是两个进程同时接管桌面）；② 崩溃后 journal 里有
  ``owner_pid`` / ``session_id``，看门狗有东西可读；③ ``overlay_only`` 时
  ``restore()`` 只把 ``active`` 置 False，不调用 ``move()``，对桌面零副作用。

生命周期严格照抄架构文档 7.2 节，退出路径上 ``restore()`` 必须先成功再 ``destroy()``。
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

from ... import config, diag
from ...display import dpi_context
from ...hotkeys import Hotkeys
from ...instance import acquire_instance, claim_instance_mutex
from ...panel import BG, CARD, FONT, MUTED, TEXT
from ...paths import runtime_directory
from ...shell import LayoutSession, PendingRecovery, ShellDesktop
from .overlay import FishingOverlay
from .runner import FishingRunner

# 与注册表里 fishing 卡片的 accent 一致（``dib/games/__init__.py`` 的 '#7cc6ff'），
# 让「卡片颜色 → 工具条颜色 → 水带高光」是同一个蓝，玩家一眼认出是同一款玩法。
ACCENT = '#7cc6ff'
POLL_MS = 50
# 面板最小宽度：收起引导后内容变窄，窗口跟着缩，标题会被 Windows 截成
# 「桌面游乐场…」。给个下限，让标题栏始终完整显示产品名 + 玩法名。
MIN_WIDTH = 300
START_TIMEOUT = 30.0
# 「怎么玩」的 5 条是用户定稿文案，**照抄不要改写**（改动要让产品确认）。
GUIDE_TITLE = '怎么玩'
GUIDE_LINES = (
    '1. 按住左键往后拖蓄力，松手抛竿。',
    '2. 钩子碰到图标影子，就会咬钩。',
    '3. 咬钩后按节奏点三下收线，漏一段即脱钩。',
    '4. 影子越稀有越难拉，得分也越高。',
    '5. 限时内钓满鱼篓，本局结束。',
)
# 收起状态下只留一句指针，不复述规则（复述就成了第二份会过期的文案）。
HINT_TIP = '点右上角「？」看怎么玩'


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


class FishingApp:
    """Tk 宿主：工具条窗口、布局会话、看门狗与轮询。"""

    def __init__(self, root, instance_handle):
        self.root = root
        self.instance_handle = instance_handle
        self.runner = None
        self.session = None
        # 「本进程是否真的持有过一份快照」。只有它为 True，``restore()`` 失败才值得
        # 拒绝退出 —— 见 ``close()`` 里那段说明（架构文档 7.6 的 P1）。
        self.owned = False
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
        tk.Label(header, text='只读图标 · 零位移', font=(FONT, 9), fg=MUTED, bg=BG).pack(
            side='left', padx=(10, 0), pady=(4, 0))
        # 「？」是引导的唯一入口：点开就在面板里展开 5 条规则。
        # 不弹窗、不遮水面、不占用水带那块操作区，玩家玩到一半也能随时收起来。
        self.guide_open = False
        tk.Button(header, text='？', command=self.toggle_guide, font=(FONT, 10, 'bold'),
                  fg=ACCENT, bg=CARD, activebackground='#2b4a44', activeforeground=ACCENT,
                  relief='flat', bd=0, padx=6, pady=0, highlightthickness=0,
                  cursor='hand2').pack(side='right')

        stats = tk.Frame(body, bg=CARD, padx=12, pady=10)
        stats.pack(fill='x', pady=(10, 0))
        self.clock = tk.StringVar(master=self.root, value='03:00')
        self.basket = tk.StringVar(master=self.root, value='0/8')
        self.score = tk.StringVar(master=self.root, value='0')
        for column, (title, variable, color) in enumerate((
                ('本局剩余', self.clock, TEXT),
                ('鱼篓', self.basket, ACCENT),
                ('得分', self.score, TEXT))):
            cell = tk.Frame(stats, bg=CARD)
            cell.grid(row=0, column=column, sticky='nsew', padx=(0, 18))
            tk.Label(cell, text=title, font=(FONT, 8), fg=MUTED, bg=CARD, anchor='w').pack(fill='x')
            tk.Label(cell, textvariable=variable, font=(FONT, 15, 'bold'),
                     fg=color, bg=CARD, anchor='w').pack(fill='x')

        self.status = tk.StringVar(master=self.root, value='正在准备桌面钓场…')
        tk.Label(body, textvariable=self.status, font=(FONT, 10), fg=TEXT, bg=BG,
                 anchor='w', wraplength=330, justify='left').pack(fill='x', pady=(10, 0))

        self.hint = tk.StringVar(master=self.root, value=HINT_TIP)
        tk.Label(body, textvariable=self.hint, font=(FONT, 8), fg=MUTED, bg=BG,
                 anchor='w', justify='left', wraplength=290).pack(fill='x', pady=(8, 0))

        # 引导面板先建好不 pack：展开时插到按钮上方，收起时 pack_forget。
        # 这样它永远不会顶到窗口标题栏，也不会让「结束」按钮的位置跳动。
        self.guide = tk.Frame(body, bg=CARD, padx=12, pady=9)
        tk.Label(self.guide, text=GUIDE_TITLE, font=(FONT, 9, 'bold'), fg=ACCENT, bg=CARD,
                 anchor='w').pack(fill='x')
        for line in GUIDE_LINES:
            tk.Label(self.guide, text=line, font=(FONT, 8), fg=TEXT, bg=CARD, anchor='w',
                     justify='left', wraplength=290).pack(fill='x', pady=(3, 0))

        self.button = tk.Button(body, text='结束（Esc）', command=self.close, font=(FONT, 10),
                                fg=TEXT, bg=CARD, activebackground='#2b4a44',
                                activeforeground=TEXT, relief='flat', bd=0, padx=14, pady=6,
                                highlightthickness=0)
        self.button.pack(anchor='e', pady=(12, 0))

    def toggle_guide(self):
        """展开/收起「怎么玩」：只改面板自身高度，不开新窗口、不挡水带。"""
        self.guide_open = not self.guide_open
        if self.guide_open:
            self.guide.pack(fill='x', pady=(10, 0), before=self.button)
        else:
            self.guide.pack_forget()
        self.apply_size()

    def apply_size(self):
        """按当前内容重算窗口尺寸；位置不动（只重设 width×height）。"""
        self.root.update_idletasks()
        width = max(self.root.winfo_reqwidth(), MIN_WIDTH)
        self.root.geometry(f'{width}x{self.root.winfo_reqheight()}')

    def place_window(self):
        """放在主屏上方居中：不压住底边水带，也不挡住任务栏。"""
        self.apply_size()
        width = max(self.root.winfo_reqwidth(), MIN_WIDTH)
        import win32api
        import win32con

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
            # 先清掉上次遗留下来的 active journal。这一步处理的是**别人**的会话
            # （崩溃的台球局、上一次钓鱼），因此它的失败不能算「本局失败」：
            # 清不掉就直接报错退出，并且保持 self.session 为 None，
            # 否则 fail()/close() 会对同一次注定失败的 restore() 反复重试，
            # 玩家会连 Esc 都退不出去（详见架构文档 7.6 的 P1）。
            cleaner = LayoutSession(desktop, self.journal)
            try:
                cleaner.restore()
            except Exception as exc:  # noqa: BLE001 - PendingRecovery 之类
                # 这份残留不是本进程产生的，所以提示玩家「先去主程序恢复」，
                # 然后放行退出（self.owned 仍是 False，close() 不会拦）。
                raise RuntimeError(
                    '检测到上一次未完成恢复（可能是其他玩法异常退出），'
                    f'请先运行主程序完成恢复。\n\n原始原因：{exc}') from exc
            self.session = LayoutSession(desktop, self.journal)
            items = self.session.begin(overlay_only=True)
            # begin() 成功之后才算「本进程持有了快照」。
            self.owned = True
            for item in items:
                # 名字在这里一次性拍进快照。之后整局都不再读桌面：
                # 用户正在改名时实时读到的可能是空串，会让稀有度和窗口时长抖动。
                item['name'] = desktop.display_name(item['id'])
            with dpi_context(-4):
                overlay = FishingOverlay(desktop, items)
            self.runner = FishingRunner(overlay)
            self.runner.start()
            # 线程先起来再拉看门狗：spawn_watchdog() 抛异常时，runner 的 finally
            # 会把 overlay 的 4 个分层窗口关掉，不留窗口泄漏（架构文档 7.6 的 P5）。
            self.watchdog = self.spawn_watchdog()
            self.deadline = time.monotonic() + START_TIMEOUT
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
                        self.runner.request_show()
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
        self.basket.set(f'{view["basket"]}/{view["limit"]}')
        self.score.set(str(view['score']))
        status = view['label']
        if view['message']:
            status = f'{status} · {view["message"]}'
        self.status.set(status)
        if view['finished'] and not self.finished_shown:
            self.finished_shown = True
            self.hint.set(view.get('settlement') or '本局结束，按 Esc 退出。')
            self.button.configure(text='退出（Esc）')
            diag.log(f'fishing finished: basket={view["basket"]} score={view["score"]} '
                     f'casts={view["casts"]} misses={view["misses"]}')

    def fail(self, error):
        """出错了：先还原（overlay_only → 只置 active=False），再给中文提示。"""
        # 完整栈同时进 diag：冻结包里「ModuleNotFoundError」这类问题，
        # 只有栈能指出是谁在导入，光有一句异常消息查不出来。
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
            # 拒绝退出只有一个理由：**保护本进程真正做过的位移**，好让玩家重试。
            # 钓鱼是 overlay_only 会话，一个坐标都没写过，``restore()`` 只会把
            # journal 的 active 置 False，正常情况根本抛不出这个异常；真抛出来
            # 只可能是拿到了别人残留的快照 —— 为它卡住退出毫无保护价值，
            # 反而会让玩家连 Esc 都退不出去（架构文档 7.6 的 P1）。
            if self.owned:
                messagebox.showwarning(config.PRODUCT_NAME,
                                       f'桌面恢复未完成：{exc}\n\n请重试退出。', parent=self.root)
                return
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
    那会替换 ``tk._default_root``，之后任何 ``tk.StringVar()`` 都会抛
    （架构文档 7.6 的 P3）。
    """
    # 写另一个文件名：``fishing-error.log`` 里要留完整栈，不能被这句提示覆盖。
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
