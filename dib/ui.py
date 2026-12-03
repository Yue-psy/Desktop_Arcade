"""台球玩法的 Tk 工具条、游戏生命周期与单实例处理。

合集化后这里是「台球」这一款玩法的宿主：由 :mod:`dib.games.billiards` 以子进程方式拉起，
不再由 ``app.pyw`` 直接调用。全球排名、排行榜、自动更新与成绩卡已全部摘除，
本模块不再发起任何网络请求。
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
import webbrowser

import tkinter as tk
import win32api
import win32con
from PIL import Image, ImageTk
from tkinter import messagebox, ttk

from . import config, diag
from .display import dpi_context
from .hotkeys import Hotkeys
from .instance import acquire_instance, claim_instance_mutex, publish_version
from .overlay import BilliardsOverlay
from .panel import BG, FONT, MUTED, MainPanel, ResultDialog, average_seconds, format_duration
from .paths import runtime_directory
from .runner import BilliardsRunner
from .settings import JSONSettings, data_directory
from .shell import LayoutSession, ShellDesktop
from .white_ball import WhiteBallDialog, read_texture


_last_log = {}
# 赞赏码单张的最大边长：两张并排 + 内边距 ≈ 630px，1366 宽的屏也放得下。
DONATION_SIZE = 280


def _write_log(name, text):
    text = text.encode('utf-8')[:diag.MAX_BYTES].decode('utf-8', errors='ignore')
    now = time.monotonic()
    previous = _last_log.get(name)
    if previous is not None and previous[0] == text and now - previous[1] < 60:
        return
    try:
        (runtime_directory() / name).write_text(text, encoding='utf-8')
        _last_log[name] = (text, now)
    except OSError:
        pass


def describe_error(error):
    """The error text plus where it was raised (``file.py:line in function``).

    A bare message such as "'NoneType' object is not iterable" says nothing on its own; the
    location lets a player's screenshot pin the bug down. The last frame inside this package wins.
    """
    frames = traceback.extract_tb(error.__traceback__)
    frame = next((f for f in reversed(frames) if 'dib' in f.filename.replace('\\', '/').split('/')), None)
    frame = frame or (frames[-1] if frames else None)
    where = f'{os.path.basename(frame.filename)}:{frame.lineno} in {frame.name}' if frame else ''
    text = f'{error}\n\n出错位置：{where}' if where else str(error)
    return f'{text}\n\n详细信息见 %TEMP%\\{config.INTERNAL_NAME}\\error.log'


class DesktopBilliardsApp:
    """Own the Tk window, the layout journal and the animation runner."""

    def __init__(self, root, instance_handle):
        self.root = root
        self.instance_handle = instance_handle
        self.runner = None
        self.session = None
        self.watchdog = None
        self.donation = None
        self.closing = False
        self.deadline = 0.0
        self.journal = runtime_directory() / 'layout.json'
        root.title(config.WINDOW_TITLE)
        root.resizable(False, False)
        try:
            root.iconbitmap(str(config.ICON_PATH))
        except tk.TclError:
            pass
        ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-2))
        self.guide_enabled = True
        self.result_dialog = None
        self.result_serial = None
        self.result_attempt_serial = None
        self.result_attempts = 0
        self.result_retry_at = 0.
        self.restart_after_serial = None
        self.round_snapshot = None
        self.result_observation = None
        self.settings = self.make_settings()
        self.white_ball_dialog = None
        self.white_texture = None
        self.white_texture_path = self.settings.path.parent / 'white-ball.png'
        if self.white_texture_path.exists():
            try:
                self.white_texture = read_texture(self.white_texture_path)
            except (OSError, ValueError, Image.DecompressionBombError):
                _write_log('white-ball.log', traceback.format_exc())
        self.felt_enabled = bool(self.settings.get('felt', True))
        self.stealth_announced = False
        self.toolbar_hidden = False
        self.toolbar_eye = None
        self.toolbar_region = None
        self.toolbar_hover_since = None
        self.toolbar_leave_since = None
        self.panel = panel = MainPanel(root, config.VERSION, {
            'restart': self.restart, 'toggle_guide': self.toggle_guide,
            'donate': self.show_donation, 'quit': self.close, 'toggle_felt': self.toggle_felt,
            'white_ball': self.show_white_ball,
            'open_credit': lambda: webbrowser.open(config.DOUYIN_URL),
        }, config.DOUYIN_CREDIT)
        publish_version(root, config.VERSION)
        self.time_title, self.time_value = panel.time_title, panel.time_value
        self.count_title, self.count_value = panel.count_title, panel.count_value
        self.remaining_value = panel.remaining_value
        self.refresh_buttons()
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.bind('<Escape>', lambda event: self.close())
        self.place_window()
        self.hotkeys = Hotkeys()
        root.after(20, self.start)

    @staticmethod
    def make_settings():
        """窗口位置与台面开关，跨启动保留（纯本地 JSON，无网络、无凭据）。"""
        try:
            return JSONSettings(data_directory() / 'ui.json')
        except OSError:
            return JSONSettings(runtime_directory() / 'ui.json')

    def refresh_buttons(self):
        self.panel.set_look('guide', '辅助线 开' if self.guide_enabled else '辅助线 关',
                            'on' if self.guide_enabled else 'off')
        self.panel.set_look('felt', '台面 开' if self.felt_enabled else '台面 关')

    # -- toolbar position --------------------------------------------------
    def place_window(self):
        root = self.root
        root.update_idletasks()
        width, height = root.winfo_reqwidth(), root.winfo_reqheight()
        monitor = win32api.MonitorFromPoint((0, 0), win32con.MONITOR_DEFAULTTOPRIMARY)
        left, top, right, bottom = win32api.GetMonitorInfo(monitor)['Work']
        x, y = self.settings.get('bar_x'), self.settings.get('bar_y')
        if not (isinstance(x, int) and isinstance(y, int)):
            x, y = left + max(0, (right - left - width) // 2), top + 2
        else:
            monitor = win32api.MonitorFromPoint((x, y), win32con.MONITOR_DEFAULTTONEAREST)
            left, top, right, bottom = win32api.GetMonitorInfo(monitor)['Work']
        x = max(left, min(x, right - width))
        y = max(top, min(y, bottom - height))
        root.geometry(f'+{x}+{y}')

    def remember_position(self):
        if self.root.state() == 'normal':
            self.settings.update(bar_x=self.root.winfo_x(), bar_y=self.root.winfo_y())

    def show_donation(self):
        """并排显示微信 / 支付宝两张赞赏码：哪张读不出来就跳过哪张。

        两张图是**产品所有者**自己的收款码，曾经随包发布的上游作者那张
        （``donation.jpg``）已经删除，不要再回退到它。单张缺图只是少一个入口，
        不该把整个窗口或整局游戏带崩；两张都没有才提示。
        """
        if self.donation is not None and self.donation.winfo_exists():
            self.donation.lift()
            return
        loaded = []
        for filename, caption in config.DONATION_IMAGES:
            try:
                with Image.open(config.ASSETS / filename) as source:
                    image = source.convert('RGB')
                image.thumbnail((DONATION_SIZE, DONATION_SIZE), Image.Resampling.LANCZOS)
            except (OSError, ValueError, Image.DecompressionBombError):
                _write_log('donation.log', f'{filename}\n{traceback.format_exc()}')
                continue
            loaded.append((caption, image))
        if not loaded:
            messagebox.showwarning('打赏', '暂时无法打开赞赏图片。', parent=self.root)
            return
        self.donation = dialog = tk.Toplevel(self.root)
        dialog.title('打赏')
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.configure(bg=BG)
        body = ttk.Frame(dialog, padding=14, style='Panel.TFrame')
        body.pack()
        # 文案不再写「微信扫码」：现在两种支付方式并排，只扫其中一张的人会觉得被排除。
        ttk.Label(body, text='扫码赞赏，感谢支持！', style='Table.TLabel').pack(pady=(0, 10))
        row = ttk.Frame(body, style='Panel.TFrame')
        row.pack()
        for column, (caption, image) in enumerate(loaded):
            cell = tk.Frame(row, bg=BG)
            cell.grid(row=0, column=column, padx=(0 if column == 0 else 16, 0))
            photo = ImageTk.PhotoImage(image, master=dialog)
            label = tk.Label(cell, image=photo, bg=BG, bd=0, highlightthickness=0)
            # 必须持有引用：PhotoImage 被回收，图片就变成一块空白。
            label.image = photo
            label.pack()
            tk.Label(cell, text=caption, font=(FONT, 9), fg=MUTED, bg=BG).pack(pady=(6, 0))
        if len(loaded) < len(config.DONATION_IMAGES):
            # 明确说出「少了一张」，而不是让玩家以为我们只支持一种支付方式。
            ttk.Label(body, text='另一种赞赏码暂时无法显示。', style='Table.TLabel',
                      wraplength=DONATION_SIZE * 2, justify='center').pack(pady=(10, 0))
        ttk.Label(body, text='赞赏是对这个项目的自愿支持，不包含额外功能或专属技术支持。',
                  style='Table.TLabel', wraplength=DONATION_SIZE * 2, justify='center').pack(pady=(10, 0))
        ttk.Button(body, text='关闭', command=dialog.destroy, style='Table.TButton').pack(pady=(10, 0))
        dialog.bind('<Escape>', lambda event: dialog.destroy())

    def show_white_ball(self):
        if self.white_ball_dialog is not None and self.white_ball_dialog.window.winfo_exists():
            self.white_ball_dialog.window.lift()
            return
        self.white_ball_dialog = WhiteBallDialog(self.root, self.white_texture_path,
                                                self.white_texture, self.set_white_texture)

    def set_white_texture(self, texture):
        self.white_texture = texture
        if self.runner is not None:
            self.runner.overlay.request_white_texture(texture)

    # -- game lifecycle ----------------------------------------------------
    def start(self):
        if self.closing:
            return
        diag.start_session(config.VERSION)
        try:
            desktop = ShellDesktop()
            # Recover a journal left behind by an earlier crash before starting.
            self.session = LayoutSession(desktop, self.journal)
            self.session.restore()
            self.session = LayoutSession(desktop, self.journal)
            items = self.session.begin(overlay_only=True)
            for item in items:
                item['name'] = desktop.display_name(item['id'])
            with dpi_context(-4):
                overlay = BilliardsOverlay(desktop, items)
                overlay.guide_enabled = self.guide_enabled
                overlay.want_felt = self.felt_enabled
                overlay.request_white_texture(self.white_texture)
            self.watchdog = self.spawn_watchdog()
            self.runner = BilliardsRunner(overlay)
            self.runner.start()
            self.deadline = time.monotonic() + 30
            self.poll()
        except Exception as exc:
            self.fail(exc)

    def spawn_watchdog(self):
        frozen = bool(getattr(sys, 'frozen', False))
        command = [sys.executable]
        if not frozen:
            command.append(str(config.BASE / 'app.pyw'))
        command.extend(['--watchdog', str(self.journal), self.session.snapshot['session_id'], str(os.getpid())])
        environment = {**os.environ, 'PYINSTALLER_RESET_ENVIRONMENT': '1'}
        return subprocess.Popen(command, env=environment,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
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
                if ready.exists():
                    data = json.loads(ready.read_text(encoding='utf-8'))
                    if data.get('session_id') == self.session.snapshot['session_id'] and self.runner.prepared.is_set():
                        if not data.get('ready'):
                            raise RuntimeError('无法启动桌面恢复守护。')
                        self.runner.request_show(self.session.snapshot, self.journal)
            else:
                if not self.runner.overlay.input_suspended:
                    self.update_toolbar()
                overlay = self.runner.overlay
                try:
                    while True:
                        url = overlay.link_requests.get_nowait()
                        webbrowser.open(url)
                except queue.Empty:
                    pass
                except Exception:
                    _write_log('links.log', traceback.format_exc())
                snapshots = self.runner.take_snapshots()
                if snapshots:
                    self.observe_snapshots(overlay, snapshots)
                    if self.handle_round_actions(overlay, snapshots[-1]):
                        return
            self.root.after(50, self.poll)
        except Exception as exc:
            self.fail(exc)

    def handle_round_actions(self, overlay, snapshot):
        while True:
            try:
                serial, action = overlay.round_actions.get_nowait()
            except queue.Empty:
                return False
            if snapshot.state != 'finished' or serial != snapshot.round_serial:
                continue
            if self.restart_after_serial is not None and serial <= self.restart_after_serial:
                continue
            if action == 'again':
                self.play_again()
                return False
            if action == 'quit':
                self.close()
                return self.closing

    def observe_snapshots(self, overlay, snapshots):
        """把最新一帧不可变快照刷到工具条与结算窗。

        排名摘除后不再需要按序重放整批快照，只有 ``snapshots[-1]`` 有意义；
        批次本身仍由 :meth:`BilliardsRunner.take_snapshots` 提供，用于保证读到的
        状态与序号来自同一帧。
        """
        table = snapshots[-1]
        self.round_snapshot = table
        minutes, seconds = divmod(table.round_seconds, 60)
        self.time_value.set(f'{minutes:02d}:{seconds:02d}')
        total, pocketed = table.icon_count, table.pocketed_icons
        finished = table.state == 'finished'
        observation = (table.round_serial, finished)
        if observation != self.result_observation:
            self.result_observation = observation
            diag.log(f'round observed: serial={table.round_serial} finished={finished} '
                     f'pocketed={pocketed}/{total} toolbar_hidden={self.toolbar_hidden}')
        self.time_title.set('总用时' if finished else '本局用时')
        self.count_title.set('图标总数' if finished else '图标入袋')
        self.count_value.set(str(total) if finished else f'{pocketed}/{total}')
        self.remaining_value.set(str(total - pocketed))
        try:
            self.update_result_dialog(overlay, table)
        except Exception:
            _write_log('result.log', traceback.format_exc())

    def restart(self):
        if self.runner and self.runner.shown.is_set():
            if self.round_snapshot is not None:
                self.restart_after_serial = self.round_snapshot.round_serial
            self.runner.overlay.request_restart()

    def toggle_guide(self):
        self.guide_enabled = not self.guide_enabled
        self.refresh_buttons()
        if self.runner:
            self.runner.overlay.guide_enabled = self.guide_enabled

    def toggle_felt(self):
        """Show or hide the table frame and wallpaper panel, keeping the wastebaskets."""
        self.felt_enabled = not self.felt_enabled
        self.stealth_announced = False
        self.settings.update(felt=self.felt_enabled)
        self.refresh_buttons()
        if self.runner:
            self.runner.overlay.want_felt = self.felt_enabled

    def reveal_toolbar(self, event=None):
        button = win32con.VK_RBUTTON if win32api.GetSystemMetrics(23) else win32con.VK_LBUTTON
        if not win32api.GetAsyncKeyState(button) & 0x8000:
            self.show_toolbar()

    def show_toolbar_eye(self):
        if self.toolbar_eye is None:
            eye = self.toolbar_eye = tk.Toplevel(self.root)
            eye.withdraw()
            eye.overrideredirect(True)
            eye.attributes('-topmost', True)
            eye.attributes('-transparentcolor', '#010203')
            eye.attributes('-alpha', .75)
            canvas = tk.Canvas(eye, width=36, height=28, bg='#010203',
                               highlightthickness=0, bd=0)
            canvas.pack()
            # Outlined eye with a pupil, readable on both light and dark wallpapers.
            shape = (5, 14, 11, 7, 18, 5, 25, 7, 31, 14, 25, 21, 18, 23, 11, 21)
            canvas.create_polygon(*shape, smooth=True, fill='#263d45', outline='#e1e9eb', width=2)
            canvas.create_oval(14, 10, 22, 18, fill='#e1e9eb', outline='')
            canvas.bind('<Enter>', self.reveal_toolbar)
        left, top, _, bottom = self.toolbar_region
        self.toolbar_eye.geometry(f'36x28+{left}+{top + max(0, (bottom - top - 28) // 2)}')
        self.toolbar_eye.deiconify()

    def show_toolbar(self):
        if self.toolbar_eye is not None:
            self.toolbar_eye.withdraw()
        if self.toolbar_hidden:
            self.root.deiconify()
            self.toolbar_hidden = False
        self.toolbar_hover_since = self.toolbar_leave_since = None

    def update_toolbar(self):
        """Keep the original toolbar area discoverable without hiding game windows."""
        if self.felt_enabled:
            self.show_toolbar()
            return
        if not self.stealth_announced:
            self.stealth_announced = True
            self.show_toolbar()
            messagebox.showinfo('隐藏台面模式',
                                '按住 Shift：显示球杆和辅助线\n'
                                '鼠标移到小眼睛上：恢复工具条\n'
                                'Ctrl+Alt+X：退出游戏',  parent=self.root)
            self.toolbar_leave_since = time.monotonic()
        # Keep dialogs and toolbar button interactions accessible.
        if self.root.grab_current() is not None or any(
                isinstance(child, tk.Toplevel) and child is not self.toolbar_eye and child.winfo_viewable()
                for child in self.root.winfo_children()):
            self.show_toolbar()
            return
        now = time.monotonic()
        if not self.toolbar_hidden:
            x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
            self.toolbar_region = (x, y, x + self.root.winfo_width(), y + self.root.winfo_height())
        if self.toolbar_region is None:
            return
        x, y = self.root.winfo_pointerxy()
        left, top, right, bottom = self.toolbar_region
        inside = left <= x < right and top <= y < bottom
        button = win32con.VK_RBUTTON if win32api.GetSystemMetrics(23) else win32con.VK_LBUTTON
        if win32api.GetAsyncKeyState(button) & 0x8000:
            self.toolbar_hover_since = self.toolbar_leave_since = None
            return
        if inside:
            self.toolbar_leave_since = None
            if self.toolbar_hidden:
                if self.toolbar_hover_since is None:
                    self.toolbar_hover_since = now
                elif now - self.toolbar_hover_since >= .3:
                    self.show_toolbar()
        else:
            self.toolbar_hover_since = None
            if not self.toolbar_hidden:
                if self.toolbar_leave_since is None:
                    self.toolbar_leave_since = now
                elif now - self.toolbar_leave_since >= 1:
                    self.remember_position()
                    self.root.withdraw()
                    self.toolbar_hidden = True
                    self.show_toolbar_eye()

    # -- round result ------------------------------------------------------
    def update_result_dialog(self, overlay, table):
        """Acknowledge a round only after its result window renders successfully."""
        serial = table.round_serial
        finished = table.state == 'finished'
        restarting = self.restart_after_serial is not None and serial <= self.restart_after_serial
        if self.restart_after_serial is not None and serial > self.restart_after_serial:
            self.restart_after_serial = None
        dialog = self.result_dialog
        if dialog is not None:
            if not dialog.alive():
                self.result_dialog = None  # User dismissal stays acknowledged for this round.
            elif restarting or not finished or serial != self.result_serial:
                diag.log(f'result closing for round change: serial={serial} result_serial={self.result_serial}')
                dialog.close()
                self.result_dialog = None
        if restarting or not finished:
            return
        if self.result_attempt_serial != serial:
            self.result_attempt_serial = serial
            self.result_attempts = 0
            self.result_retry_at = 0.
        creating = self.result_serial != serial
        if not creating and self.result_dialog is None:
            return  # An explicitly closed window must not reopen on the next poll.
        now = time.monotonic()
        if self.result_attempts >= 2 or now < self.result_retry_at:
            return
        view = {
            'time': format_duration(table.play_ms),
            'average': f'{average_seconds(table.play_ms, table.icon_count):.2f}',
            'balls': str(table.icon_count), 'shots': str(table.shots),
            'note': overlay.ball_info,
        }
        dialog = self.result_dialog
        try:
            if creating:
                diag.log(f'result opening: serial={serial} root_state={self.root.state()}')
                dialog = ResultDialog(self.root, {'again': self.play_again})
            dialog.update(view)
        except Exception:
            self.result_attempts += 1
            self.result_retry_at = now + 1.
            if creating and dialog is not None:
                dialog.close()
            raise
        else:
            if creating:
                self.result_dialog = dialog
                self.result_serial = serial
                diag.log(f'result created and rendered: serial={serial}')
            self.result_attempts = 0

    def play_again(self):
        if self.result_dialog is not None:
            self.result_dialog.close()
            self.result_dialog = None
        self.restart()

    def fail(self, error):
        self.show_toolbar()
        try:
            self.restore()
        except Exception as exc:
            messagebox.showerror(config.PRODUCT_NAME, f'{describe_error(error)}\n\n{exc}', parent=self.root)
            return
        _write_log('error.log', traceback.format_exc())
        messagebox.showerror(config.PRODUCT_NAME, describe_error(error), parent=self.root)
        self.close()

    def restore(self):
        if self.runner:
            self.runner.stop()
            self.runner = None
        if self.session:
            self.session.restore()
            self.session = None

    def close(self):
        if self.closing:
            return
        try:
            self.restore()
        except Exception as exc:
            messagebox.showwarning(config.PRODUCT_NAME, f'桌面恢复未完成：{exc}\n\n请重试退出。',
                                   parent=self.root)
            return
        self.closing = True
        self.remember_position()
        self.hotkeys.close()
        ctypes.windll.kernel32.CloseHandle(self.instance_handle)
        self.root.destroy()


def main():
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    app = None
    desktop_guard = None
    try:
        handle = acquire_instance(config.VERSION)
        desktop_guard = claim_instance_mutex(config.DESKTOP_GUARD)
        if desktop_guard is None:
            ctypes.windll.kernel32.CloseHandle(handle)
            root = tk.Tk()
            root.withdraw()
            messagebox.showinfo(config.PRODUCT_NAME,
                                '检测到「桌面蹦迪」正在运行。\n请先退出它，再打开桌面图标台球。',
                                parent=root)
            root.destroy()
            return
        root = tk.Tk()
        def callback_error(kind, error, trace):
            text = ''.join(traceback.format_exception(kind, error, trace))
            _write_log('callback.log', text)
            diag.log('Tk callback failed:', text)
        root.report_callback_exception = callback_error
        app = DesktopBilliardsApp(root, handle)
        root.mainloop()
    except SystemExit:
        raise
    except Exception as error:
        _write_log('error.log', traceback.format_exc())
        if app is not None:
            try:
                app.close()
            except Exception:
                pass
        else:
            try:
                messagebox.showerror(config.PRODUCT_NAME, f'启动失败：{describe_error(error)}')
            except Exception:
                pass
        raise
    finally:
        if desktop_guard:
            ctypes.windll.kernel32.CloseHandle(desktop_guard)
