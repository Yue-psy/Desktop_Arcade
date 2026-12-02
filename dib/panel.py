"""纯 Tk 控件组成的窗口：主工具条与清台结算面板。

这里只有控件。游戏逻辑仍在 :mod:`dib.ui`，由它填充字符串变量并提供回调，
所以每个窗口都能单独预览。

合集化改造：原版的「分享成绩卡」窗与「软件更新」窗已随 card / release_notes / update
一起摘除，:class:`ResultDialog` 改为纯本地成绩摘要面板，不再渲染 Pillow 图片。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import win32api
import win32con

from . import config, diag

BG = '#0e1a18'
CARD = '#152623'
TEXT = '#e8f5f0'
MUTED = '#8aa69e'
ACCENT = '#69ddb3'
WARN = '#f2b880'
GOLD = '#f2ca87'
FONT = 'Microsoft YaHei UI'
NUMBERS = 'Segoe UI Semibold'

# kind -> (background, hover, foreground)
KINDS = {
    'primary': (ACCENT, '#86eac8', BG),
    'soft': ('#1f3733', '#294843', TEXT),
    'on': ('#1f5444', '#28695a', '#b6fbe0'),
    'off': ('#25322f', '#2f3f3b', MUTED),
    'ghost': (BG, '#18302c', MUTED),
    'gold': (BG, '#18302c', GOLD),
}


def format_duration(milliseconds):
    """``MM:SS.cc`` (``H:MM:SS.cc`` from one hour) for a round time in whole milliseconds."""
    centiseconds = max(0, int(milliseconds)) // 10
    seconds, centiseconds = divmod(centiseconds, 100)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    clock = f'{hours}:{minutes:02d}:{seconds:02d}' if hours else f'{minutes:02d}:{seconds:02d}'
    return f'{clock}.{centiseconds:02d}'


def average_seconds(milliseconds, count):
    """平均每个图标耗时（秒）。原先挂在 rank 模块上，排名摘除后落到这里。

    ``count`` 为 0 时返回 0.0，避免空桌面导致的除零。
    """
    if not count:
        return 0.0
    return milliseconds / count / 1000


class Pill(tk.Label):
    """A flat button with hover feedback; ``set`` changes its text, look and availability."""

    def __init__(self, parent, text, command, kind='soft', *, bold=False, padx=12, pady=6):
        super().__init__(parent, text=text, font=(FONT, 9, 'bold' if bold else 'normal'), cursor='hand2',
                         padx=padx, pady=pady, bd=0)
        self.command = command
        self.kind = kind
        self.enabled = True
        self.hover = False
        self.bind('<Enter>', lambda event: self._hover(True))
        self.bind('<Leave>', lambda event: self._hover(False))
        self.bind('<ButtonRelease-1>', self._release)
        self._paint()

    def set(self, text=None, kind=None, enabled=None):
        if text is not None:
            self.configure(text=text)
        if kind is not None:
            self.kind = kind
        if enabled is not None:
            self.enabled = enabled
        self._paint()

    def _hover(self, value):
        self.hover = value
        self._paint()

    def _release(self, event):
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        if self.enabled and inside and self.command:
            self.command()

    def _paint(self):
        background, hover, foreground = KINDS[self.kind]
        if not self.enabled:
            self.configure(bg=KINDS['off'][0], fg='#5d726c', cursor='arrow')
            return
        self.configure(bg=hover if self.hover else background, fg=foreground, cursor='hand2')


def configure_styles(root):
    """ttk styles for the dialogs (the main window uses plain Tk widgets)."""
    style = ttk.Style(root)
    style.theme_use('clam')
    style.configure('Panel.TFrame', background=BG)
    style.configure('Table.TLabel', background=BG, foreground=TEXT, font=(FONT, 9))
    style.configure('Table.TButton', padding=(11, 6), font=(FONT, 9), background=CARD, foreground=TEXT,
                    borderwidth=0, focusthickness=1, focuscolor=ACCENT)
    style.map('Table.TButton', background=[('active', '#1d3531'), ('pressed', '#24423c')])
    style.configure('Dark.Vertical.TScrollbar', background='#2b4a44', troughcolor=CARD, bordercolor=CARD,
                    lightcolor='#2b4a44', darkcolor='#2b4a44', arrowcolor=MUTED, relief='flat', gripcount=0)
    style.map('Dark.Vertical.TScrollbar', background=[('active', '#3a645b'), ('pressed', '#3a645b')])


class MainPanel:
    """A draggable toolbar with functions above the current round and its actions."""

    DEFAULT_LOOK = {
        'guide': {'text': '辅助线 开', 'kind': 'on'},
        # 'hide': {'text': '隐藏', 'kind': 'soft'},
        'felt': {'text': '台面 开', 'kind': 'ghost'},
    }

    def __init__(self, root, version, callbacks, credit=''):
        configure_styles(root)
        root.configure(bg=BG)
        root.overrideredirect(True)
        self.root = root
        self.pills = {}
        self.look = {key: dict(value) for key, value in self.DEFAULT_LOOK.items()}
        self.time_title = tk.StringVar(root, value='本局用时')
        self.time_value = tk.StringVar(root, value='00:00')
        self.count_title = tk.StringVar(root, value='图标入袋')
        self.count_value = tk.StringVar(root, value='—')
        self.remaining_title = tk.StringVar(root, value='剩余')
        self.remaining_value = tk.StringVar(root, value='—')
        self.shell = tk.Frame(root, bg=BG, padx=10, pady=8)
        self.shell.pack(fill='both', expand=True)
        self.shell.columnconfigure(1, weight=1)
        grip = tk.Label(self.shell, text='⋮⋮', font=(FONT, 11), fg=MUTED, bg=BG, cursor='fleur')
        grip.grid(row=0, column=0, rowspan=3, padx=(0, 12), sticky='ns')
        self._draggable(grip)
        self._draggable(self.shell)
        functions = tk.Frame(self.shell, bg=BG)
        functions.grid(row=0, column=1, sticky='ew')
        groups = []
        for items in (
                (('guide', '辅助线', 'toggle_guide', 'on'),
                 ('felt', '台面', 'toggle_felt', 'ghost'),
                 ('white', '白球外观', 'white_ball', 'ghost')),
                (('donate', '打赏', 'donate', 'gold'),)):
            group = tk.Frame(functions, bg=BG)
            groups.append(group)
            self._draggable(group)
            for key, text, command, kind in items:
                look = self.look.get(key, {})
                pill = Pill(group, look.get('text', text), callbacks.get(command),
                            look.get('kind', kind), padx=8, pady=4)
                pill.set(enabled=look.get('enabled', True))
                pill.pack(side='left', padx=(0, 4))
                self.pills[key] = pill
        if credit:
            link = tk.Label(functions, text=credit, font=(FONT, 8), fg=MUTED, bg=BG, cursor='hand2')
            link.bind('<ButtonRelease-1>', lambda event: callbacks['open_credit']())
            groups.append(link)
        root.update_idletasks()
        monitor = win32api.MonitorFromPoint((root.winfo_rootx(), root.winfo_rooty()),
                                           win32con.MONITOR_DEFAULTTONEAREST)
        left, _, right, _ = win32api.GetMonitorInfo(monitor)['Work']
        available = max(1, right - left - 64)
        row = column = used = 0
        for group in groups:
            width = group.winfo_reqwidth() + 12
            if used and used + width > available:
                row, column, used = row + 1, 0, 0
            group.grid(row=row, column=column, sticky='w', padx=(0, 12), pady=(0, 2))
            column += 1
            used += width
        separator = tk.Frame(self.shell, bg='#263d36', height=1)
        separator.grid(row=1, column=1, sticky='ew', pady=7)
        stats = tk.Frame(self.shell, bg=BG)
        stats.grid(row=2, column=1, sticky='ew')
        self._draggable(stats)
        for title, value in ((self.time_title, self.time_value), (self.count_title, self.count_value),
                             (self.remaining_title, self.remaining_value)):
            box = tk.Frame(stats, bg=BG)
            box.pack(side='left', padx=(0, 14))
            self._draggable(box)
            for variable, color, font in ((title, MUTED, (FONT, 8)), (value, TEXT, (NUMBERS, 11))):
                label = tk.Label(box, textvariable=variable, font=font, fg=color, bg=BG)
                label.pack(side='left', padx=(0, 5))
                self._draggable(label)
        self.pills['quit'] = Pill(stats, '退出', callbacks['quit'], 'soft', padx=10, pady=4)
        self.pills['quit'].pack(side='right')
        self.pills['restart'] = Pill(stats, '重新开始', callbacks['restart'], 'primary', bold=True, padx=10, pady=4)
        self.pills['restart'].pack(side='right', padx=(0, 8))
        root.update_idletasks()

    def _draggable(self, widget):
        widget.bind('<ButtonPress-1>', self._drag_start)
        widget.bind('<B1-Motion>', self._drag_move)

    def _drag_start(self, event):
        self.drag_offset = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _drag_move(self, event):
        x, y = self.drag_offset
        self.root.geometry(f'+{event.x_root - x}+{event.y_root - y}')

    def set_look(self, key, text=None, kind=None, enabled=None):
        look = self.look.setdefault(key, {})
        for name, value in (('text', text), ('kind', kind), ('enabled', enabled)):
            if value is not None:
                look[name] = value
        pill = self.pills.get(key)
        if pill is not None and pill.winfo_exists():
            pill.set(text, kind, enabled)

    def is_enabled(self, key):
        return self.look.get(key, {}).get('enabled', True)


class ResultDialog:
    """清台完成面板：纯本地成绩摘要 + 再来一局。

    与原版《分享成绩卡》窗的区别：不再渲染 Pillow 成绩卡、不再有排行榜/排名降级按钮，
    也没有保存图片/复制图片（那两条路径都依赖已摘除的 ``dib.card``）。

    保留 ``alive()`` / ``close()`` / ``update(view)`` 三个方法，因为 :mod:`dib.ui` 的
    渲染重试与「用户主动关闭后不重开」逻辑依赖它们。

    ``view`` 的键：``time`` / ``average`` / ``balls`` / ``shots`` / ``note``。
    """

    FIELDS = (('time', '总用时'), ('average', '平均每球'), ('balls', '图标数'), ('shots', '击球次数'))

    def __init__(self, root, callbacks):
        self.callbacks = callbacks
        self.root = root
        self.last = None
        self.values = {}
        self.top = tk.Toplevel(root)
        try:
            self._build(root)
        except Exception:
            self.close()
            raise

    def _build(self, root):
        top = self.top
        top.title('清台完成')
        top.configure(bg=BG)
        top.transient(root)
        top.resizable(False, False)
        try:
            top.iconbitmap(str(config.ICON_PATH))
        except tk.TclError:
            pass
        shell = tk.Frame(top, bg=BG, padx=20, pady=16)
        shell.pack(fill='both', expand=True)
        tk.Label(shell, text='清台完成', font=(FONT, 15, 'bold'), fg=TEXT, bg=BG).pack(anchor='w')
        self.note_text = tk.StringVar(top, value='')
        tk.Label(shell, textvariable=self.note_text, font=(FONT, 9), fg=MUTED, bg=BG).pack(anchor='w', pady=(2, 0))
        grid = tk.Frame(shell, bg=BG)
        grid.pack(fill='x', pady=(14, 16))
        for column, (key, title) in enumerate(self.FIELDS):
            box = tk.Frame(grid, bg=BG)
            box.grid(row=0, column=column, sticky='w', padx=(0, 22))
            tk.Label(box, text=title, font=(FONT, 8), fg=MUTED, bg=BG).pack(anchor='w')
            variable = tk.StringVar(top, value='—')
            tk.Label(box, textvariable=variable, font=(NUMBERS, 14), fg=TEXT, bg=BG).pack(anchor='w')
            self.values[key] = variable
        actions = tk.Frame(shell, bg=BG)
        actions.pack(fill='x')
        Pill(actions, '再来一局', self.callbacks['again'], 'primary', bold=True,
             padx=14, pady=9).pack(side='right')
        Pill(actions, '关闭', self.close, 'soft', padx=14, pady=9).pack(side='right', padx=(0, 8))
        top.bind('<Escape>', lambda event: self.close())
        top.protocol('WM_DELETE_WINDOW', self.close)
        top.update_idletasks()
        self._centre()
        top.lift()

    def _centre(self):
        """在工具条所在显示器的可用区域内居中（排除任务栏）。"""
        top = self.top
        x, y = getattr(self.root, 'winfo_rootx')(), getattr(self.root, 'winfo_rooty')()
        monitor = win32api.MonitorFromPoint((x, y), win32con.MONITOR_DEFAULTTONEAREST)
        left, upper, right, bottom = win32api.GetMonitorInfo(monitor)['Work']
        top.update_idletasks()
        width, height = top.winfo_reqwidth(), top.winfo_reqheight()
        screen_x = left + max(0, (right - left - width) // 2)
        screen_y = upper + max(0, (bottom - upper - height) // 2)
        top.geometry(f'+{screen_x}+{screen_y}')

    def alive(self):
        return self.top is not None and self.top.winfo_exists()

    def close(self):
        if self.alive():
            diag.log('result close requested')
            self.top.destroy()
        self.top = None

    def update(self, view):
        """可每帧调用；只有 view 变化时才真正刷新控件。"""
        if not self.alive() or view == self.last:
            return
        for key, variable in self.values.items():
            variable.set(str(view.get(key, '—')))
        self.note_text.set(view.get('note') or '')
        self.last = view
        self.top.update_idletasks()
        self._centre()
        diag.log(f'result rendered: time={view.get("time")} '
                 f'window_state={self.top.state()} visible={self.top.winfo_viewable()}')
