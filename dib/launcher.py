"""启动器：桌面游乐场的卡片墙主界面。

设计要点（与 ``docs/COLLECTION_ARCHITECTURE.md`` 一一对应）：

* **普通窗口，不是覆盖层**。启动器不创建 ``LayoutSession``、不读也不写图标坐标，
  所以「点开启动器」这件事对桌面是零风险的；
* 点卡片 → 拉起 ``--game <id>`` 子进程 → 自己 ``withdraw()`` → 子进程退出后 ``deiconify()``；
* 卡片是否可点由 ``GameSpec.available()`` 决定：入口模块还没写的玩法自动置灰，
  因此**新增第 8 款玩法不需要改这个文件**，只改 :mod:`dib.games`。

本文件是骨架版（视觉与交互细节由编程专家寇豆码继续打磨），
但已经能完整跑通「列出玩法 → 进入 → 退出 → 回到卡片墙」的闭环。
"""
from __future__ import annotations

import ctypes
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox

from . import config
from .games import GAMES
from .instance import claim_instance_mutex
from .panel import ACCENT, BG, CARD, FONT, MUTED, TEXT

# 启动器自己的互斥体。刻意与 config.MUTEX 不同：
# 玩法子进程要独占 config.MUTEX 才能接管桌面图标层。
LAUNCHER_MUTEX = r'Local\DeskArcadeLauncher'
COLUMNS = 4
POLL_MS = 250
HOVER_BG = '#1d3531'
DISABLED = '#4e5f5a'


class Launcher:
    """卡片墙。只做三件事：渲染卡片、拉起子进程、等子进程退出。"""

    def __init__(self, root):
        self.root = root
        self.process = None
        self.running = None
        root.title(f'{config.PRODUCT_NAME} {config.VERSION}')
        root.configure(bg=BG)
        root.resizable(False, False)
        try:
            root.iconbitmap(str(config.ICON_PATH))
        except tk.TclError:
            pass
        self._build()
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.bind('<Escape>', lambda event: self.close())
        self._centre()

    # -- 布局 --------------------------------------------------------------
    def _build(self):
        header = tk.Frame(self.root, bg=BG, padx=24, pady=16)
        header.pack(fill='x')
        tk.Label(header, text=config.PRODUCT_NAME, font=(FONT, 18, 'bold'),
                 fg=TEXT, bg=BG).pack(anchor='w')
        tk.Label(header, text='选一个玩法，桌面上见。', font=(FONT, 10),
                 fg=MUTED, bg=BG).pack(anchor='w', pady=(3, 0))

        wall = tk.Frame(self.root, bg=BG, padx=18, pady=6)
        wall.pack(fill='both', expand=True)
        for index, game in enumerate(GAMES):
            row, column = divmod(index, COLUMNS)
            self._card(wall, game).grid(row=row, column=column, padx=6, pady=6, sticky='nsew')
        for column in range(COLUMNS):
            wall.columnconfigure(column, weight=1, uniform='cards')

        footer = tk.Frame(self.root, bg=BG, padx=24, pady=12)
        footer.pack(fill='x')
        # 页脚是两个人都写：产品作者（玩家该找的人）+ 上游（MIT 义务）。
        # 只写「上游 LXG（MIT）」合规但把作者藏了；只写作者则丢掉来源。
        tk.Label(footer,
                 text=f'v{config.VERSION}  ·  作者 {config.CREATOR}  ·  上游 {config.AUTHOR}（MIT）',
                 font=(FONT, 8), fg=DISABLED, bg=BG).pack(side='left')
        tk.Label(footer, text='纯本地运行，不联网', font=(FONT, 8),
                 fg=DISABLED, bg=BG).pack(side='left', padx=(12, 0))

    def _card(self, parent, game):
        enabled = game.available()
        frame = tk.Frame(parent, bg=CARD, padx=14, pady=12, highlightthickness=1,
                         highlightbackground='#29443c',
                         cursor='hand2' if enabled else 'arrow')
        strip = tk.Frame(frame, bg=game.accent if enabled else '#3a4a46', width=4)
        strip.pack(side='left', fill='y', padx=(0, 12))
        body = tk.Frame(frame, bg=CARD)
        body.pack(side='left', fill='both', expand=True)
        title = tk.Label(body, text=game.title, font=(FONT, 13, 'bold'),
                         fg=TEXT if enabled else '#5d726c', bg=CARD, anchor='w')
        title.pack(fill='x')
        subtitle = tk.Label(body, text=game.subtitle, font=(FONT, 9),
                            fg=MUTED if enabled else DISABLED, bg=CARD,
                            anchor='w', wraplength=200, justify='left')
        subtitle.pack(fill='x', pady=(3, 0))
        state = tk.Label(body, text='点击进入  ›' if enabled else '开发中', font=(FONT, 8),
                         fg=game.accent if enabled else DISABLED, bg=CARD, anchor='w')
        state.pack(fill='x', pady=(8, 0))
        if enabled:
            for widget in (frame, strip, body, title, subtitle, state):
                widget.bind('<ButtonRelease-1>', lambda event, g=game: self.launch(g))
            frame.bind('<Enter>', lambda event: frame.configure(bg=HOVER_BG))
            frame.bind('<Leave>', lambda event: frame.configure(bg=CARD))
        return frame

    def _centre(self):
        self.root.update_idletasks()
        width = self.root.winfo_reqwidth()
        height = self.root.winfo_reqheight()
        import win32api
        import win32con

        monitor = win32api.MonitorFromPoint((0, 0), win32con.MONITOR_DEFAULTTOPRIMARY)
        left, top, right, bottom = win32api.GetMonitorInfo(monitor)['Work']
        x = left + max(0, (right - left - width) // 2)
        y = top + max(0, (bottom - top - height) // 2)
        self.root.geometry(f'+{x}+{y}')

    # -- 玩法进程 ----------------------------------------------------------
    def _command(self, identifier):
        """拼出玩法子进程命令行。

        冻结后 ``sys.executable`` 就是本 exe 自身，``--game <id>`` 让它切成玩法角色；
        源码运行时则显式带上 ``app.pyw``，与 ``--watchdog`` 的既有做法保持一致。
        """
        command = [sys.executable]
        if not getattr(sys, 'frozen', False):
            command.append(str(config.BASE / 'app.pyw'))
        command.extend(['--game', identifier])
        return command

    def launch(self, game):
        if self.process is not None or not game.available():
            return
        try:
            self.process = subprocess.Popen(
                self._command(game.id),
                cwd=str(config.BASE),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except OSError as error:
            self.process = None
            messagebox.showerror(config.PRODUCT_NAME, f'无法启动「{game.title}」：{error}', parent=self.root)
            return
        self.running = game
        self.root.withdraw()
        self.root.after(POLL_MS, self.poll)

    def poll(self):
        if self.process is None:
            return
        code = self.process.poll()
        if code is None:
            self.root.after(POLL_MS, self.poll)
            return
        game, self.running = self.running, None
        self.process = None
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        if code != 0:
            messagebox.showwarning(
                config.PRODUCT_NAME,
                f'「{game.title}」异常退出（退出码 {code}）。\n'
                '如果桌面图标没有还原，重新打开任意玩法会自动恢复原位置。',
                parent=self.root)

    def close(self):
        self.root.destroy()


def main():
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    handle = claim_instance_mutex(LAUNCHER_MUTEX)
    if handle is None:
        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo(config.PRODUCT_NAME, '桌面游乐场已经在运行了。', parent=root)
        root.destroy()
        return
    root = tk.Tk()
    try:
        Launcher(root)
        root.mainloop()
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)
