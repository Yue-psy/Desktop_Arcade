"""启动器：桌面游乐场的卡片墙主界面。

设计要点（与 ``docs/COLLECTION_ARCHITECTURE.md`` 一一对应）：

* **普通窗口，不是覆盖层**。启动器不创建 ``LayoutSession``、不读也不写图标坐标，
  所以「点开启动器」这件事对桌面是零风险的；
* 点卡片 → 拉起 ``--game <id>`` 子进程 → 自己 ``withdraw()`` → 子进程退出后 ``deiconify()``；
* 卡片是否可点由 ``GameSpec.available()`` 决定：入口模块还没写的玩法自动置灰，
  因此**新增第 8 款玩法不需要改这个文件**，只改 :mod:`dib.games`。

渲染方式
--------
整窗是**一块** ``tk.Canvas``，不再嵌套 ``tk.Frame`` 拉细边框：

* 窗口底（竖向渐变 + 柔和径向暗角）与每张卡片的卡底（圆角矩形 + 1px 描边）
  都用 Pillow **预渲染**，建窗时算一次，运行时只做 ``itemconfigure(image=...)``
  的位图替换 —— 所以悬停重绘没有重排、不会闪；
* 所有文字走 ``canvas.create_text``。Tk 自己按矢量字体渲染并按 DPI 缩放，
  比 ``Label`` 更清晰，也不会随着卡片宽度变化而错位；
* 卡片左侧的 40×40 图形标记用 Pillow 基本图元画成位图。**刻意不用 emoji、
  不用图标字体**：这两样在 Microsoft YaHei UI 上会被字体回退吃掉，
  换台机器就变成豆腐块。

坐标与尺寸全部是 96 DPI 下的设计像素，窗口本身不给用户缩放
（``resizable(False, False)``），所以版面可以写死。
"""
from __future__ import annotations

import ctypes
import math
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox

from PIL import Image, ImageDraw, ImageFont, ImageTk

from . import config
from .games import GAMES
from .instance import claim_instance_mutex
from .panel import FONT, MUTED, TEXT

# 启动器自己的互斥体。刻意与 config.MUTEX 不同：
# 玩法子进程要独占 config.MUTEX 才能接管桌面图标层。
LAUNCHER_MUTEX = r'Local\DeskArcadeLauncher'
POLL_MS = 250

# ---- 版面（96 DPI 设计像素）-------------------------------------------------
WIDTH, HEIGHT = 1040, 640
COLUMNS = 4
ROWS = 2
MARGIN_X = 40
CARD_TOP = 112
CARD_GAP = 16
CARD_WIDTH = (WIDTH - 2 * MARGIN_X - (COLUMNS - 1) * CARD_GAP) // COLUMNS  # 228
CARD_HEIGHT = 200
RADIUS = 14
GLYPH = 40
GLYPH_X, GLYPH_Y = 18, 26           # 标记在卡内左上角
TEXT_X = 18                         # 简介与动作行与标记左边缘对齐
TEXT_WIDTH = CARD_WIDTH - 2 * TEXT_X
TITLE_X, TITLE_Y = 72, 46           # 标题与标记同排、垂直居中
SUBTITLE_Y, ACTION_Y = 88, 156

# ---- 调色 -------------------------------------------------------------------
BG_TOP = '#0b1513'
BG_BOTTOM = '#12211e'
CARD_FILL = '#132320'
CARD_FILL_HOVER = '#1a2e2a'
CARD_EDGE = '#213c36'
RULE = '#1b2d29'                    # 页眉/页脚的分隔线
INK = '#08100e'                     # 卡内最深色：画眼睛、球号这类「挖掉」的细节
DISABLED_ALPHA = 0.42               # 未实现的玩法整张卡压到这个透明度
HOVER_EDGE_ALPHA = 0.55             # 悬停描边 = accent 以 55% 压在卡面上

# 卡底按 SS 倍超采样后再缩回，圆角与斜线才不会毛边。
SS = 2

# 版面自检：7 款玩法按 4 列排，两行必须放得下，否则卡片会压到页脚上。
if COLUMNS * ROWS < len(GAMES):
    raise RuntimeError(f'卡片墙放不下 {len(GAMES)} 款玩法：{COLUMNS}×{ROWS}')


# ---- 颜色小工具 --------------------------------------------------------------
def _rgb(color: str) -> tuple:
    color = color.lstrip('#')
    return tuple(int(color[index:index + 2], 16) for index in (0, 2, 4))


def _hex(rgb) -> str:
    red, green, blue = (max(0, min(255, int(round(value)))) for value in rgb)
    return f'#{red:02x}{green:02x}{blue:02x}'


def _mix(first: str, second: str, weight: float) -> str:
    """在 ``first`` 与 ``second`` 之间线性插值；``weight=1`` 取 ``second``。"""
    one, two = _rgb(first), _rgb(second)
    return _hex(one[index] + (two[index] - one[index]) * weight for index in range(3))


# 置灰卡上的文字：卡底（位图）按 42% 压掉，文字（矢量）单独按 60% 调暗。
# 两者不必同值 —— 42% 的文字在这么深的底上只有 2.2:1 对比度，等于读不出来；
# 60% 能到 3.1~6.2:1（灰得下去、也读得出来），仍明显低于可用卡片的 6.2~14.6:1。
# 卡片区的窗口底色近似取渐变中间值（``_PAPER``）。
_PAPER = _mix(BG_TOP, BG_BOTTOM, 0.5)
DISABLED_TEXT_ALPHA = 0.6
DISABLED_TITLE = _mix(_PAPER, TEXT, DISABLED_TEXT_ALPHA)
DISABLED_SUB = _mix(_PAPER, MUTED, DISABLED_TEXT_ALPHA)


# ---- 窗口底 ------------------------------------------------------------------
def _vignette() -> Image.Image:
    """柔和径向暗角。

    先在小图上逐像素算衰减，再 LANCZOS 放大 —— 整窗 1040×640 逐像素在
    Python 里要几百毫秒，而放大一张 130×80 的灰度图几乎不花时间，肉眼看不出差别。
    """
    small = (max(2, WIDTH // 8), max(2, HEIGHT // 8))
    mask = Image.new('L', small)
    pixels = mask.load()
    centre_x, centre_y = (small[0] - 1) / 2, (small[1] - 1) / 2
    for y in range(small[1]):
        for x in range(small[0]):
            dx = (x - centre_x) / centre_x
            dy = (y - centre_y) / centre_y
            distance = min(1.0, ((dx * dx + dy * dy) ** 0.5) / (2 ** 0.5))
            ramp = max(0.0, (distance - 0.35) / 0.65)
            pixels[x, y] = int(96 * ramp ** 1.7)
    return mask.resize((WIDTH, HEIGHT), Image.LANCZOS)


def _background() -> Image.Image:
    """窗口底：竖向渐变 + 径向暗角。只在建窗时渲染一次。"""
    image = Image.new('RGB', (WIDTH, HEIGHT))
    draw = ImageDraw.Draw(image)
    for y in range(HEIGHT):
        draw.line([(0, y), (WIDTH, y)], fill=_mix(BG_TOP, BG_BOTTOM, y / (HEIGHT - 1)))
    image.paste(INK, (0, 0), _vignette())
    return image


# ---- 图形标记（Pillow 基本图元，不用 emoji / 图标字体）------------------------
DESIGN = 160                         # 标记的设计网格边长（0..160）
_FONT_CACHE: dict = {}


def _digit_font(size: int):
    """球号用的小号粗体字；取不到就返回 ``None`` 由调用方退回画一个点。"""
    if size not in _FONT_CACHE:
        font = None
        for path in (r'C:\Windows\Fonts\arialbd.ttf', r'C:\Windows\Fonts\msyhbd.ttc',
                     r'C:\Windows\Fonts\seguibl.ttf'):
            try:
                font = ImageFont.truetype(path, size)
                break
            except OSError:
                continue
        _FONT_CACHE[size] = font
    return _FONT_CACHE[size]


def _billiards(draw, accent):
    """台球：一颗带号码点的球。"""
    draw.ellipse([10, 10, 150, 150], fill=accent)
    draw.ellipse([24, 18, 70, 42], fill=_mix(accent, '#ffffff', 0.55))   # 高光
    draw.ellipse([40, 40, 120, 120], fill='#f4fbf8')                   # 号码白点
    font = _digit_font(58)
    if font is not None:
        draw.text((80, 80), '8', font=font, anchor='mm', fill=_mix(accent, INK, 0.55))
    else:
        draw.ellipse([66, 66, 94, 94], fill=_mix(accent, INK, 0.55))


def _fishing(draw, accent):
    """钓鱼：一条朝右的鱼剪影（尾鳍在左，头在右）。"""
    draw.polygon([(58, 80), (14, 46), (14, 114)], fill=_mix(accent, INK, 0.3))
    draw.ellipse([46, 44, 146, 116], fill=accent)
    draw.polygon([(88, 56), (122, 56), (102, 22)], fill=_mix(accent, INK, 0.25))  # 背鳍
    draw.ellipse([118, 68, 132, 82], fill=INK)                                   # 眼


def _bowling(draw, accent):
    """保龄球：一只球瓶（头 + 颈 + 瓶身 + 底座 + 两道瓶颈条纹）。"""
    draw.ellipse([60, 12, 100, 58], fill=accent)
    draw.polygon([(64, 46), (96, 46), (114, 118), (46, 118)], fill=accent)
    draw.ellipse([46, 100, 114, 136], fill=accent)
    for top in (58, 72):
        draw.rounded_rectangle([62, top, 98, top + 8], radius=4, fill=_mix(accent, INK, 0.45))


def _seesaw(draw, accent):
    """跷跷板：一根斜板架在一个支点上。"""
    draw.rounded_rectangle([46, 126, 118, 138], radius=6, fill=_mix(accent, INK, 0.55))
    draw.polygon([(58, 126), (112, 126), (86, 80)], fill=_mix(accent, INK, 0.35))
    draw.line([(18, 114), (142, 50)], fill=accent, width=16, joint='curve')
    for x, y in ((18, 114), (142, 50)):     # line 没有圆头，两端补个圆
        draw.ellipse([x - 8, y - 8, x + 8, y + 8], fill=accent)


def _dominoes(draw, accent):
    """多米诺：两张骨牌，后面那张向右下错开。"""
    draw.rounded_rectangle([84, 46, 138, 140], radius=8, outline=INK, width=3,
                           fill=_mix(accent, INK, 0.35))
    for x, y in ((99, 68), (123, 118)):
        draw.ellipse([x - 7, y - 7, x + 7, y + 7], fill=INK)
    draw.rounded_rectangle([20, 28, 74, 122], radius=8, outline=INK, width=3, fill=accent)
    draw.line([(30, 75), (64, 75)], fill=INK, width=3)
    for x, y in ((36, 48), (58, 62), (36, 102), (58, 88)):
        draw.ellipse([x - 7, y - 7, x + 7, y + 7], fill=INK)


def _snake(draw, accent):
    """贪吃蛇：盘成两圈的蛇，头在最外圈。

    螺线半径按 ``ratio ** 0.85`` 增长 —— 径向增速与角速度的比值决定圈距：
    这里圈距约 29 设计单位，比 15 单位的线宽宽一倍，绕两圈不会糊成一团。
    """
    points = []
    for index in range(121):
        ratio = index / 120
        angle = ratio * 4.2 * math.pi
        radius = 6 + 52 * ratio ** 0.85
        points.append((80 + radius * 1.02 * math.cos(angle),
                       82 + radius * 0.86 * math.sin(angle)))
    draw.line(points, fill=accent, width=14, joint='curve')
    # 头要明显比身子粗，否则整条蛇缩到 40px 就只剩一个贝壳状的螺旋。
    tail_x, tail_y = points[-1]
    head_x = 80 + (tail_x - 80) * 1.18
    head_y = 82 + (tail_y - 82) * 1.18
    draw.line([(tail_x, tail_y), (head_x, head_y)], fill=accent, width=14)
    draw.ellipse([head_x - 17, head_y - 15, head_x + 17, head_y + 19], fill=accent)
    draw.ellipse([head_x + 2, head_y - 5, head_x + 11, head_y + 4], fill=INK)


def _hanoi(draw, accent):
    """河内塔：一根柱，串着三片由大到小的盘，底座最宽。"""
    draw.rounded_rectangle([76, 20, 84, 128], radius=4, fill=_mix(accent, INK, 0.5))
    for top, width, tint in ((98, 112, 0.0), (80, 88, 0.14), (62, 64, 0.28)):
        draw.rounded_rectangle([80 - width // 2, top, 80 + width // 2, top + 16],
                               radius=7, fill=_mix(accent, INK, tint))
    draw.rounded_rectangle([14, 128, 146, 142], radius=7, fill=accent)


GLYPHS = {
    'billiards': _billiards,
    'fishing': _fishing,
    'bowling': _bowling,
    'seesaw': _seesaw,
    'dominoes': _dominoes,
    'snake': _snake,
    'hanoi': _hanoi,
}


def _glyph(game) -> Image.Image:
    """渲染卡片用的 ``GLYPH``×``GLYPH`` 透明底标记。

    先按 ``DESIGN`` 设计网格画大图，再 LANCZOS 缩到卡底的超采样尺寸：
    所有 painter 只写 0..160 的整数坐标，跟显示尺寸解耦。
    """
    layer = Image.new('RGBA', (DESIGN, DESIGN), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    painter = GLYPHS.get(game.id)
    if painter is not None:
        painter(draw, game.accent)
    else:
        # 新玩法还没配标记时的兜底：一颗主题色圆点，绝不画成空白。
        draw.ellipse([26, 26, 134, 134], fill=game.accent)
    return layer.resize((GLYPH * SS, GLYPH * SS), Image.LANCZOS)


# ---- 卡底 --------------------------------------------------------------------
def _card_image(game, hover: bool, glyph: Image.Image, backdrop: Image.Image) -> Image.Image:
    """渲染一张卡底（圆角矩形 + 1px 描边 + 左侧标记）。

    ``backdrop`` 是这张卡位置上的窗口底。未实现的玩法要按 42% 透明度合成 ——
    必须知道「底下透出来的是什么颜色」，所以由调用方裁好传进来。
    """
    size = (CARD_WIDTH * SS, CARD_HEIGHT * SS)
    fill = CARD_FILL_HOVER if hover else CARD_FILL
    edge = _mix(fill, game.accent, HOVER_EDGE_ALPHA) if hover else CARD_EDGE
    layer = Image.new('RGBA', size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(
        [(0, 0), (size[0] - 1, size[1] - 1)], radius=RADIUS * SS,
        fill=fill, outline=edge, width=SS)
    layer.alpha_composite(glyph, (GLYPH_X * SS, GLYPH_Y * SS))
    card = layer.resize((CARD_WIDTH, CARD_HEIGHT), Image.LANCZOS)
    if game.available():
        return card
    faded = card.copy()
    faded.putalpha(card.getchannel('A').point(lambda value: int(value * DISABLED_ALPHA)))
    base = backdrop.copy()
    base.paste(faded, (0, 0), faded)
    return base


class Launcher:
    """卡片墙。只做三件事：渲染卡片、拉起子进程、等子进程退出。"""

    def __init__(self, root):
        self.root = root
        self.process = None
        self.running = None
        self.cards = []
        self.hovered = None
        root.title(config.WINDOW_TITLE)
        root.configure(bg=BG_TOP)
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
        self.canvas = tk.Canvas(self.root, width=WIDTH, height=HEIGHT, bg=BG_TOP,
                                highlightthickness=0, bd=0, cursor='arrow')
        self.canvas.pack(fill='both', expand=True)
        self.backdrop = _background()
        self._backdrop_photo = ImageTk.PhotoImage(self.backdrop)
        self.canvas.create_image(0, 0, image=self._backdrop_photo, anchor='nw')
        self._header()
        for index, game in enumerate(GAMES):
            self._card(index, game)
        self._footer()
        # 悬停与点击都走画布级的坐标命中：卡片内部有多个图元，
        # 逐图元绑 <Enter>/<Leave> 时鼠标滑过文字会连环触发 Enter/Leave 而闪烁。
        self.canvas.bind('<Motion>', self._motion)
        self.canvas.bind('<Leave>', lambda event: self._set_hover(None))
        self.canvas.bind('<ButtonRelease-1>', self._release)

    def _header(self):
        self.canvas.create_text(MARGIN_X, 46, text=config.PRODUCT_NAME, anchor='w',
                                font=(FONT, 20, 'bold'), fill=TEXT)
        self.canvas.create_text(WIDTH - MARGIN_X, 50, anchor='e', font=(FONT, 9), fill=MUTED,
                                text=f'{config.PRODUCT_SLUG} v{config.VERSION}')
        self.canvas.create_line(MARGIN_X, 88, WIDTH - MARGIN_X, 88, fill=RULE)

    def _footer(self):
        self.canvas.create_line(MARGIN_X, 578, WIDTH - MARGIN_X, 578, fill=RULE)
        self.canvas.create_text(MARGIN_X, 600, anchor='w', font=(FONT, 8), fill=MUTED,
                                text=f'v{config.VERSION}  ·  @{config.CREATOR}')
        # CREDIT 是 'GitHub@Yue-psy'：这里只是换个分隔方式，别在两处各写一遍昵称。
        self.canvas.create_text(WIDTH - MARGIN_X, 600, anchor='e', font=(FONT, 8), fill=MUTED,
                                text=config.CREDIT.replace('@', '  '))

    def _card(self, index, game):
        left = MARGIN_X + (index % COLUMNS) * (CARD_WIDTH + CARD_GAP)
        top = CARD_TOP + (index // COLUMNS) * (CARD_HEIGHT + CARD_GAP)
        enabled = game.available()
        glyph = _glyph(game)
        backdrop = self.backdrop.crop((left, top, left + CARD_WIDTH, top + CARD_HEIGHT))
        idle = ImageTk.PhotoImage(_card_image(game, False, glyph, backdrop))
        hover = ImageTk.PhotoImage(_card_image(game, True, glyph, backdrop)) if enabled else idle
        image = self.canvas.create_image(left, top, image=idle, anchor='nw')
        self.canvas.create_text(left + TITLE_X, top + TITLE_Y, anchor='w', width=TEXT_WIDTH,
                                font=(FONT, 14, 'bold'), fill=TEXT if enabled else DISABLED_TITLE,
                                text=game.title)
        self.canvas.create_text(left + TEXT_X, top + SUBTITLE_Y, anchor='nw', width=TEXT_WIDTH,
                                font=(FONT, 9), fill=MUTED if enabled else DISABLED_SUB,
                                justify='left', text=game.subtitle)
        self.canvas.create_text(left + TEXT_X, top + ACTION_Y, anchor='nw', width=TEXT_WIDTH,
                                font=(FONT, 8), justify='left',
                                fill=game.accent if enabled else DISABLED_SUB,
                                text='点击进入' if enabled else '即将上线')
        self.cards.append({'game': game, 'left': left, 'top': top, 'enabled': enabled,
                           'image': image, 'idle': idle, 'hover': hover})

    # -- 悬停与点击 --------------------------------------------------------
    def _card_at(self, x, y):
        for index, card in enumerate(self.cards):
            if (card['left'] <= x < card['left'] + CARD_WIDTH
                    and card['top'] <= y < card['top'] + CARD_HEIGHT):
                return index
        return None

    def _motion(self, event):
        self._set_hover(self._card_at(event.x, event.y))

    def _set_hover(self, index):
        if index == self.hovered:
            return
        if self.hovered is not None:
            previous = self.cards[self.hovered]
            self.canvas.itemconfigure(previous['image'], image=previous['idle'])
        self.hovered = index
        if index is None or not self.cards[index]['enabled']:
            self.canvas.configure(cursor='arrow')
            return
        card = self.cards[index]
        self.canvas.itemconfigure(card['image'], image=card['hover'])
        self.canvas.configure(cursor='hand2')

    def _release(self, event):
        index = self._card_at(event.x, event.y)
        if index is None:
            return
        game = self.cards[index]['game']
        if game.available():
            self.launch(game)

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
