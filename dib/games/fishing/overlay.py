"""钓鱼玩法的分层窗口：水面、鱼影、浮标（钩子）、力度弧与「钓到」高亮。

与 :mod:`dib.overlay`（台球）的关键区别 —— **本文件永不隐藏桌面图标列表**：

* 台球把真实图标换成球，所以它 ``ShowWindow(listview, SW_HIDE)`` 再自己画一遍；
* 钓鱼的鱼影只是图标在水里的倒影，**真图标必须一直可见、位置一直不动**，
  所以我们只在图标层上面叠几个半透明分层窗口。

因此本文件（以及整个 ``dib/games/fishing`` 包）**一行写坐标的调用都没有**：
``ShellDesktop.move`` / ``ShellDesktop.set_flags`` / ``LayoutSession.apply``
一次都不出现，``tests/test_fishing_rules.py`` 里有一条源码扫描测试守着这件事。
这是这款玩法存在的理由，后面谁想「顺手把图标对齐一下」，请先看这条注释。

另一处必须保持的设计：水带窗口**故意不加 ``WS_EX_TRANSPARENT``**，自己接管鼠标
（见 :meth:`FishingOverlay._message`）。如果让点击穿透到桌面，玩家「按住拖动蓄力」
就会变成真的拖动桌面图标 —— 那不是本模块写坐标，但同样是「动了图标」，
与被禁止的行为只差一个责任人。水带就那一小条，挡住它是可以接受的代价。
"""
from __future__ import annotations

import queue
import random
import time

import comtypes
import win32api
import win32con
import win32gui
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from ... import config, diag
from ...display import monitors
from ...overlay import LayerSurface, artwork, desktop_listview, item_rects, listview_count, map_rect
from . import pond as pond_module
from . import rules

WS_EX_LAYERED = 0x80000
WS_EX_TRANSPARENT = 0x20
WS_EX_NOACTIVATE = 0x08000000
SM_SWAPBUTTON = 23
# 类名带产品内部名，跟随后续改名（不要写死旧产品名）。
LAYER_CLASS = f'{config.INTERNAL_NAME}FishingOverlay'
LAYER_ORDER = ('water', 'life', 'power', 'spark')

HOOK_RADIUS = 7
SPARK_PAD = 10
RECT_BATCH = 64

# 极简扁平配色：纯色块 + 几何形状，没有渐变、没有贴图。
WATER_BODY = (10, 38, 58, 202)
WATER_SURFACE = (22, 68, 100, 214)
WATER_LINE = (128, 214, 255, 170)
BUBBLE = (150, 205, 235, 60)
LINE_COLOR = (200, 235, 255, 150)
BOBBER_FILL = (255, 247, 214, 245)
BOBBER_RING = (255, 158, 88, 245)
TEXT_COLOR = (228, 245, 255, 238)
TEXT_DIM = (150, 190, 214, 230)
PIP_DONE = (124, 198, 255, 245)
PIP_TODO = (66, 104, 132, 200)
ACCENT = (124, 198, 255)
SPARK = (255, 241, 180)
PANEL_FILL = (9, 20, 30, 238)
PANEL_LINE = (62, 106, 134, 230)
BAR_FILL = (124, 198, 255, 245)
BAR_TRACK = (34, 58, 76, 235)


def _load_font(size):
    """同 :func:`dib.overlay._load_font`，这里复制一份避免依赖私有符号。"""
    try:
        return ImageFont.truetype('C:/Windows/Fonts/msyh.ttc', max(8, int(size)))
    except OSError:
        return ImageFont.load_default(max(8, int(size)))


def _shift_band(band, origin):
    """屏幕坐标的水带 → 桌面父窗口客户区坐标（分层子窗口按客户区定位）。"""
    dx, dy = -int(origin[0]), -int(origin[1])
    return pond_module.Band(band.left + dx, band.top + dy, band.right + dx, band.bottom + dy,
                            band.placement)


class FishingOverlay:
    """拥有水带窗口与一局的全部可绘制状态。"""

    def __init__(self, desktop, items):
        self.desktop = desktop
        self.windows = {}
        self.surfaces = {}
        self.sprites = {}
        self.water_background = None
        self.visible = False
        self.input_suspended = False
        self.input_events = queue.SimpleQueue()
        self.monitor_checked = 0.0
        self.hooked_identity = None
        self.spark_key = None
        self.power_key = None
        # 交换鼠标键时，玩家的「左键」是物理右键，消息也要跟着换。
        swapped = bool(win32api.GetSystemMetrics(SM_SWAPBUTTON))
        self.down_message = win32con.WM_RBUTTONDOWN if swapped else win32con.WM_LBUTTONDOWN
        self.up_message = win32con.WM_RBUTTONUP if swapped else win32con.WM_LBUTTONUP
        self.parent, self.listview = desktop_listview()
        self.geometry = desktop.get_geometry()
        self.monitor_state = monitors()
        primary = next((monitor for monitor in self.monitor_state if monitor[4]), None)
        if primary is None:
            raise RuntimeError('没有找到主显示器，钓鱼只在主屏展开水带。')
        self.dpi = primary[3]
        self.parent_origin = win32gui.ClientToScreen(self.parent, (0, 0))
        self.list_origin = win32gui.ClientToScreen(self.listview, (0, 0))
        # 主屏可见性是硬前提：图标被隐藏时水带下面什么都没有，不如直接给出提示。
        if not win32gui.IsWindowVisible(self.listview):
            raise RuntimeError('桌面图标当前已隐藏，钓鱼需要图标可见才能画鱼影。'
                               '请先在桌面右键菜单里勾选「查看 → 显示桌面图标」。')
        band_screen = pond_module.water_band(primary[2], rules.SETTINGS.water_height)
        self.band = _shift_band(band_screen, self.parent_origin)
        self.clip_bounds = map_rect(primary[1], (0, 0), self.parent_origin)
        if self.band.width < 80 or self.band.height < 40:
            raise RuntimeError('主屏可用空间不足，水带放不下。请调整任务栏或缩放后重试。')
        rects = self.read_icon_rects(len(items))
        # 名字在快照阶段就已经填好（app 里 begin() 之后立刻取），这里只读快照。
        self.pond = pond_module.build_pond(items, rects, self.band)
        self.round = rules.FishingRound(self.band.as_tuple(), rules.SETTINGS, random.Random())
        self.pad = max(8, round(12 * self.dpi / 96))
        self.font = _load_font(max(11, round(12 * self.dpi / 96)))
        self.small_font = _load_font(max(10, round(11 * self.dpi / 96)))
        self.surface_height = max(16, min(30, self.band.height // 5))
        self.bubbles = self.make_bubbles()
        self.register_class()
        diag.log(f'fishing: band={self.band.as_tuple()} placement={self.band.placement} '
                 f'fish={len(self.pond.fishes)} listview_items={listview_count(self.listview)} '
                 f'dpi={self.dpi} monitor={primary[1]} work={primary[2]}')

    # -- 准备 --------------------------------------------------------------
    def register_class(self):
        window_class = win32gui.WNDCLASS()
        window_class.hInstance = win32api.GetModuleHandle(None)
        window_class.lpszClassName = LAYER_CLASS
        window_class.lpfnWndProc = self._message
        try:
            win32gui.RegisterClass(window_class)
        except win32gui.error as error:
            if error.winerror != 1410:  # already registered
                raise

    def _message(self, hwnd, message, wparam, lparam):
        """只关心左键的按下/松开：水带自己吃掉鼠标，点击就不会落到下面的图标上。

        蓄力要「按住并拖动」，如果让点击穿透到桌面，Explorer 会把这次拖动当成
        拖图标 —— 图标被挪走这件事虽然不是我写的坐标，但玩家看到的结果一样糟。
        """
        if message == self.down_message:
            win32gui.SetCapture(hwnd)
            self.input_events.put('down')
            return 0
        if message == self.up_message:
            win32gui.ReleaseCapture()
            self.input_events.put('up')
            return 0
        if message == win32con.WM_CAPTURECHANGED:
            # 捕获被抢走（Alt+Tab、UAC 弹窗…）：当作松手，避免状态卡在「按住」。
            self.input_events.put('up')
            return 0
        return win32gui.DefWindowProc(hwnd, message, wparam, lparam)

    def read_icon_rects(self, count):
        """读出每个图标的屏幕矩形，并换算到父窗口客户区坐标。

        这是本局**唯一一次**读图标位置；之后整局都不再读，更不会写。
        读不到的条目返回 ``None``（第三方桌面管理软件常见），由钓场跳过。
        """
        indexes = list(range(count))
        rows = []
        for start in range(0, len(indexes), RECT_BATCH):
            rows.extend(item_rects(self.listview, indexes[start:start + RECT_BATCH]))
        diag.log(f'fishing icon bounds: requested={count} returned={len(rows)}')
        result = []
        for row in rows:
            if row is None:
                result.append(None)
            else:
                result.append(map_rect(row[0], self.list_origin, self.parent_origin))
        return result

    def make_bubbles(self):
        """气泡位置用固定种子生成：每帧一致，不抖动也不需要重画。"""
        generator = random.Random(0x46697368)
        bubbles = []
        for _ in range(max(6, self.band.width // 150)):
            radius = generator.randint(1, 3)
            bubbles.append((
                generator.randint(self.pad, max(self.pad + 1, self.band.width - self.pad)),
                generator.randint(self.surface_height + 6, max(self.surface_height + 7, self.band.height - 6)),
                radius,
            ))
        return bubbles

    def prepare(self):
        """在工作线程里取图标缩略图并预先画好静态水面（不在 Tk 线程里跑）。"""
        comtypes.CoInitialize()
        try:
            for fish in self.pond.fishes:
                self.sprites[fish.identity] = self.fish_sprite(fish)
            self.water_background = self.water_art()
        finally:
            comtypes.CoUninitialize()

    def fish_sprite(self, fish):
        """图标缩略图压成「水下的影子」；取不到缩略图就退化成几何色块。

        水里是深蓝色，纯压暗的剪影会糊成一片，所以调亮 + 加一层浅色描边，
        保证在任何壁纸下都能一眼看出「这里有条鱼」。
        """
        try:
            picture = artwork(fish.identity, max(64, fish.size * 2))
            picture.thumbnail((fish.size, fish.size), Image.Resampling.LANCZOS)
            if not picture.getchannel('A').getbbox():
                raise ValueError('empty artwork')
        except Exception as error:  # noqa: BLE001 - 任何 Shell 扩展异常都不该让整局崩掉
            diag.log(f'fishing artwork fallback: identity skipped, error={type(error).__name__}')
            return self.shadow_block(fish)
        tinted = Image.new('RGBA', picture.size, (150, 214, 245, 255))
        blended = Image.blend(picture.convert('RGBA'), tinted, 0.62)
        blended.putalpha(picture.getchannel('A').point(lambda value: round(value * 0.86)))
        # 浅色描边：把 alpha 通道膨胀 1px 画在底下，鱼影才不会沉进水面里。
        halo_alpha = picture.getchannel('A').filter(ImageFilter.MaxFilter(3)).point(
            lambda value: round(value * 0.42))
        halo = Image.new('RGBA', picture.size, (198, 236, 255, 255))
        halo.putalpha(halo_alpha)
        frame = Image.new('RGBA', (picture.width + 4, picture.height + 4))
        frame.alpha_composite(halo, (1, 1))
        frame.alpha_composite(blended, (2, 2))
        return frame

    def shadow_block(self, fish):
        """没有缩略图时的替身：一个椭圆 + 尾巴，纯色块。"""
        size = fish.size
        frame = Image.new('RGBA', (size, size))
        draw = ImageDraw.Draw(frame)
        color = tuple(fish.color) + (205,)
        draw.ellipse((2, size * 0.25, size * 0.78, size * 0.78), fill=color)
        draw.polygon([(size * 0.74, size * 0.5), (size - 1, size * 0.24), (size - 1, size * 0.76)], fill=color)
        return frame

    def water_art(self):
        """静态水面：两层纯色 + 一条高光 + 几个气泡圈。画一次，之后每帧只做拷贝。"""
        width, height = max(1, self.band.width), max(1, self.band.height)
        frame = Image.new('RGBA', (width, height), WATER_BODY)
        draw = ImageDraw.Draw(frame)
        draw.rectangle((0, 0, width, self.surface_height), fill=WATER_SURFACE)
        draw.line((0, self.surface_height, width, self.surface_height), fill=WATER_LINE, width=2)
        for x, y, radius in self.bubbles:
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), outline=BUBBLE, width=1)
        return frame

    # -- 生命周期 ----------------------------------------------------------
    def show(self):
        """创建分层窗口并把静态水面贴上去。图标列表保持可见，这是本玩法的前提。"""
        if self.read_pointer() is None:
            return False
        try:
            for name in LAYER_ORDER:
                # 只有最下面的水面层接收鼠标（不加 WS_EX_TRANSPARENT）：
                # 它把点击挡在这里，游戏里的按住拖动就不会变成拖动真实图标。
                # 其余三层保持穿透，光标怎么动都不影响下面的水面层。
                style = WS_EX_LAYERED | WS_EX_NOACTIVATE
                if name != 'water':
                    style |= WS_EX_TRANSPARENT
                self.windows[name] = win32gui.CreateWindowEx(
                    style, LAYER_CLASS, '', win32con.WS_CHILD, 0, 0, 1, 1,
                    self.parent, 0, win32api.GetModuleHandle(None), None)
            self.round.start(time.perf_counter())
            self.present(self.windows['water'], self.water_background, self.band.left, self.band.top, True)
            self.position_layer(self.windows['water'], win32con.HWND_TOP)
            self.position_layer(self.windows['life'], win32con.HWND_TOP)
            self.visible = True
            diag.log(f'fishing overlay shown: band={self.band.as_tuple()} windows={len(self.windows)}')
            return True
        except Exception:
            self.close()
            raise

    def close(self):
        # 刻意没有 ``ShowWindow(self.listview, SW_SHOWNA)``：本模块从来没隐藏过它，
        # 所以退出时也不需要「恢复显示」—— 图标从头到尾都看得见。
        try:
            self.round.close(time.perf_counter())
        except Exception:  # noqa: BLE001 - 退出路径不允许因为规则层报错而中断
            pass
        try:
            win32gui.ReleaseCapture()
        except Exception:  # noqa: BLE001 - 没捕获或捕获在别的线程，忽略
            pass
        for surface in self.surfaces.values():
            surface.close()
        self.surfaces = {}
        for hwnd in self.windows.values():
            if win32gui.IsWindow(hwnd):
                win32gui.DestroyWindow(hwnd)
        self.windows = {}
        self.sprites.clear()
        self.water_background = None
        self.visible = False

    def read_pointer(self):
        """读全局光标。锁屏/UAC 切换期间会被拒绝访问，那就跳过这一帧而不是炸掉。"""
        try:
            return win32gui.GetCursorPos()
        except win32gui.error as error:
            if error.winerror != 5:
                raise
            if not self.input_suspended:
                self.input_suspended = True
                self.input_events = queue.SimpleQueue()
                diag.log('fishing: cursor access denied; input suspended')
            return None

    def update_pointer(self, now):
        """把水带窗口收到的按下/松开事件喂给状态机；位置继续用真实光标坐标。

        位置不取消息里的客户区坐标，而是每帧读一次光标：这样拖动时即使光标
        离开水带（捕获期间仍然收得到消息），算出来的方向和距离也还是对的。
        """
        screen = self.read_pointer()
        if screen is None:
            return ()
        if self.input_suspended:
            self.input_suspended = False
            diag.log('fishing: cursor access restored')
        x, y = win32gui.ScreenToClient(self.parent, screen)
        events = ()
        while True:
            try:
                kind = self.input_events.get_nowait()
            except queue.Empty:
                break
            if kind == 'down':
                events += self.round.press(x, y, now)
            else:
                events += self.round.release(x, y, now)
        if self.round.state == rules.CHARGING:
            # 蓄力中每帧都报一次位置，「退回起点 20px 内取消」才灵敏。
            events += self.round.drag(x, y, now)
        return events

    # -- 每帧 --------------------------------------------------------------
    def draw(self, now, dt=0.0):
        if not self.visible:
            return
        if self.desktop.get_geometry() != self.geometry:
            raise RuntimeError('显示器布局变化，已停止钓鱼并恢复桌面。')
        if now - self.monitor_checked >= 0.5:
            self.monitor_checked = now
            if monitors() != self.monitor_state:
                raise RuntimeError('屏幕布局或 DPI 缩放变化，已恢复桌面，请重新开始。')
        events = list(self.update_pointer(now))
        events.extend(self.round.update(now))
        if self.round.state == rules.SINKING and self.round.hook is not None:
            fish = self.pond.fish_at(self.round.hook[0], self.round.hook[1], HOOK_RADIUS)
            if fish is not None:
                events.extend(self.round.bite(fish.as_mapping(), now))
        for event in events:
            if event == 'bite':
                self.hooked_identity = (self.round.fish or {}).get('identity')
            elif event in ('catch', 'miss') and self.hooked_identity:
                self.pond.take(self.hooked_identity)
                self.hooked_identity = None
                # 只记扩展名与稀有度，不落用户的文件名（与 diag 的既有隐私取向一致）。
                fish = (self.round.basket[-1] if event == 'catch' and self.round.basket else None)
                diag.log(f'fishing {event}: '
                         f'extension={fish.get("extension") if fish else "-"} '
                         f'rarity={fish.get("rarity") if fish else "-"} '
                         f'basket={len(self.round.basket)}/{self.round.settings.basket_limit} '
                         f'score={self.round.score} misses={self.round.misses}')
        self.pond.update(now)
        self.draw_life(now)
        self.draw_power(now)
        self.draw_spark(now)

    def draw_life(self, now):
        """水面上的一切动态内容：鱼影、钩子、挣扎圈、段数条、提示文字。"""
        hwnd = self.windows['life']
        if self.round.state == rules.CLOSED:
            # 本局结束：水带整体收起（桌面回到原样），结算写在 Tk 工具条上。
            self.hide(hwnd)
            self.hide(self.windows['water'])
            return
        frame = self.water_background.copy()
        draw = ImageDraw.Draw(frame)
        band = self.band
        self.draw_hud(draw, now)
        for fish in self.pond.fishes:
            self.draw_fish(frame, fish)
        self.draw_hook(draw)
        self.draw_struggle(draw, now)
        self.draw_toast(draw, now)
        self.present(hwnd, frame, band.left, band.top)

    def draw_hud(self, draw, now):
        view = self.round.view(now)
        text = f'{view["clock"]}   鱼篓 {view["basket"]}/{view["limit"]}   得分 {view["score"]}'
        draw.text((self.pad, self.surface_height / 2), text, font=self.font,
                  anchor='lm', fill=TEXT_COLOR)
        hint = f'{view["label"]}'
        draw.text((self.band.width - self.pad, self.surface_height / 2), hint,
                  font=self.small_font, anchor='rm', fill=TEXT_DIM)

    def draw_fish(self, frame, fish):
        sprite = self.sprites.get(fish.identity)
        if sprite is None:
            return
        left = int(round(fish.x - self.band.left - sprite.width / 2))
        top = int(round(fish.y - self.band.top - sprite.height / 2))
        box = (max(0, left), max(0, top),
               min(frame.width, left + sprite.width), min(frame.height, top + sprite.height))
        if box[2] <= box[0] or box[3] <= box[1]:
            return
        if box != (left, top, left + sprite.width, top + sprite.height):
            # 贴边的鱼裁一刀再贴，避免 alpha_composite 报「源图超出目标」。
            sprite = sprite.crop((box[0] - left, box[1] - top,
                                  box[2] - left, box[3] - top))
        frame.alpha_composite(sprite, (box[0], box[1]))

    def draw_hook(self, draw):
        hook = self.round.hook
        if hook is None:
            return
        x = hook[0] - self.band.left
        y = hook[1] - self.band.top
        draw.line((x, self.surface_height + 2, x, y), fill=LINE_COLOR, width=1)
        radius = HOOK_RADIUS
        draw.ellipse((x - radius, y - radius, x + radius, y + radius),
                     fill=BOBBER_FILL, outline=BOBBER_RING, width=2)

    def draw_struggle(self, draw, now):
        round_ = self.round
        if round_.state != rules.STRUGGLE or not round_.fish:
            return
        # 圈的圆心必须落在**水带里**：用鱼影当前的位置，而不是真实图标的矩形
        # （图标在水带之外的桌面上，用它的坐标算会画到屏幕外面去）。
        center_x, center_y = self.struggle_center()
        segments = len(round_.windows)
        index = min(round_.segment, max(0, segments - 1))
        opened, closing = round_.windows[index] if round_.windows else (now, now + 1)
        remaining = max(0.0, closing - now)
        span = max(1e-3, closing - opened)
        progress = rules.clamp(remaining / span, 0.0, 1.0)
        # 窗口开着时圈是亮的并且向内收缩；窗口之间的空档圈是暗的 —— 玩家看圈判断该不该点。
        active = opened <= now < closing
        color = ACCENT if active else (110, 150, 178)
        alpha = 90 + round(140 * progress) if active else 60
        radius = 26 + 10 * (1 - progress)
        draw.ellipse((center_x - radius, center_y - radius, center_x + radius, center_y + radius),
                     outline=color + (alpha,), width=3)
        # 段数指示：底部居中的小方块，已过的填亮色。
        pip = 14
        gap = 8
        total = segments * pip + max(0, segments - 1) * gap
        start_x = (self.band.width - total) / 2
        y = self.band.height - self.pad - pip
        for position in range(segments):
            left = start_x + position * (pip + gap)
            filled = position < round_.segment
            draw.rectangle((left, y, left + pip, y + pip),
                           fill=PIP_DONE if filled else PIP_TODO,
                           outline=PIP_DONE if filled else PANEL_LINE)

    def struggle_center(self):
        """咬住的鱼在水带坐标系里的位置（鱼影位置 > 钩子位置 > 水带中央）。"""
        identity = (self.round.fish or {}).get('identity')
        for fish in self.pond.fishes:
            if fish.identity == identity:
                return (fish.x - self.band.left, fish.y - self.band.top)
        hook = self.round.hook
        if hook is not None:
            return (hook[0] - self.band.left, hook[1] - self.band.top)
        return (self.band.width / 2, self.band.height / 2)

    def draw_toast(self, draw, now):
        message = self.round.message
        if not message:
            return
        draw.text((self.band.width - self.pad, self.band.height - self.pad), message,
                  font=self.font, anchor='rb', fill=TEXT_COLOR)

    def draw_power(self, now):
        hwnd = self.windows['power']
        round_ = self.round
        if round_.state != rules.CHARGING or round_.charge_origin is None:
            self.hide(hwnd)
            self.power_key = None
            return
        percent = round(round_.power * 100)
        key = (round_.charge_origin, percent, round_.charge_armed)
        if key == self.power_key:
            return
        frame = self.power_art(percent, round_.charge_armed)
        left, top, right, bottom = self.clip_bounds
        gap = self.font.size
        x = round_.charge_origin[0] + gap
        y = round_.charge_origin[1] + gap
        if x + frame.width > right:
            x = round_.charge_origin[0] - gap - frame.width
        if y + frame.height > bottom:
            y = round_.charge_origin[1] - gap - frame.height
        x = rules.clamp(x, left, max(left, right - frame.width))
        y = rules.clamp(y, top, max(top, bottom - frame.height))
        self.present(hwnd, frame, int(x), int(y))
        if self.power_key is None:
            self.position_layer(hwnd, win32con.HWND_TOP, win32con.SWP_SHOWWINDOW | win32con.SWP_NOZORDER)
        self.power_key = key

    def power_art(self, percent, armed):
        """力度条：扁平面板 + 一条轨道 + 一条填充 + 百分比。

        还没拖出起点时把左侧标签换成提示语（不要叠字，叠了就看不清百分比）。
        """
        font = self.small_font
        label = '力度' if armed else '拖出起点定方向'
        width = max(150, font.size * 12)
        height = font.size * 3
        frame = Image.new('RGBA', (width, height))
        draw = ImageDraw.Draw(frame)
        radius = max(4, font.size // 2)
        draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=radius,
                               fill=PANEL_FILL, outline=PANEL_LINE)
        pad = max(4, font.size // 2)
        row = pad + font.size // 2
        draw.text((pad, row), label, font=font, anchor='lm',
                  fill=TEXT_DIM if armed else TEXT_COLOR)
        draw.text((width - pad, row), f'{percent}%', font=font,
                  anchor='rm', fill=TEXT_COLOR)
        track_top = height - pad - font.size // 2
        track_bottom = height - pad
        draw.rounded_rectangle((pad, track_top, width - pad - 1, track_bottom),
                               radius=max(2, font.size // 4), fill=BAR_TRACK)
        fill_width = round((width - 2 * pad - 1) * percent / 100)
        if fill_width > 0:
            draw.rounded_rectangle((pad, track_top, pad + fill_width, track_bottom),
                                   radius=max(2, font.size // 4), fill=BAR_FILL)
        return frame

    def draw_spark(self, now):
        """钓到的那一瞬间，在**真实图标**上套一个 1 秒的高亮框（不移动它）。"""
        hwnd = self.windows['spark']
        highlight = self.round.highlight
        left_edge = highlight.get('until', 0) - now if highlight else -1
        if not highlight or left_edge <= 0:
            self.hide(hwnd)
            self.spark_key = None
            return
        rect = tuple(highlight.get('rect') or ())
        if len(rect) != 4 or rect[2] <= rect[0]:
            self.hide(hwnd)
            return
        alpha = 255 if left_edge > 0.35 else max(0, round(255 * left_edge / 0.35))
        key = (rect, alpha)
        if key == self.spark_key:
            return
        width = rect[2] - rect[0] + SPARK_PAD * 2
        height = rect[3] - rect[1] + SPARK_PAD * 2
        frame = Image.new('RGBA', (max(1, width), max(1, height)))
        draw = ImageDraw.Draw(frame)
        radius = max(6, min(width, height) // 5)
        draw.rounded_rectangle((1, 1, frame.width - 2, frame.height - 2), radius=radius,
                               outline=SPARK + (alpha,), width=3)
        draw.rounded_rectangle((4, 4, frame.width - 5, frame.height - 5), radius=max(4, radius - 3),
                               outline=SPARK + (alpha // 3,), width=1)
        self.present(hwnd, frame, rect[0] - SPARK_PAD, rect[1] - SPARK_PAD)
        if self.spark_key is None:
            self.position_layer(hwnd, win32con.HWND_TOP, win32con.SWP_SHOWWINDOW | win32con.SWP_NOZORDER)
        self.spark_key = key

    # -- 绘制基础设施 ------------------------------------------------------
    @staticmethod
    def position_layer(hwnd, after, flags=0):
        win32gui.SetWindowPos(hwnd, after, 0, 0, 0, 0,
                              win32con.SWP_NOMOVE | win32con.SWP_NOSIZE
                              | win32con.SWP_NOACTIVATE | flags)

    @staticmethod
    def hide(hwnd):
        if hwnd and win32gui.IsWindow(hwnd) and win32gui.IsWindowVisible(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_HIDE)

    def present(self, hwnd, frame, x, y, show=False):
        """把一帧贴到分层窗口，超出主屏的部分裁掉（不允许画到副屏上去）。

        ``UpdateLayeredWindow`` 只管内容不管可见性：新建的分层窗口默认是隐藏的，
        所以贴完帧必须显式 ``ShowWindow``，否则会得到「水面画出来了、鱼和文字
        却不见了」这种最难查的 bug。
        """
        left, top, right, bottom = self.clip_bounds
        x0, y0 = max(left, x), max(top, y)
        x1, y1 = min(right, x + frame.width), min(bottom, y + frame.height)
        if x0 >= x1 or y0 >= y1:
            return
        if (x0, y0, x1, y1) != (x, y, x + frame.width, y + frame.height):
            frame = frame.crop((x0 - x, y0 - y, x1 - x, y1 - y))
        x, y = x0, y0
        if hwnd in self.surfaces and self.surfaces[hwnd].size != frame.size:
            self.surfaces.pop(hwnd).close()
        if hwnd not in self.surfaces:
            self.surfaces[hwnd] = LayerSurface(hwnd, frame.size, x, y)
        self.surfaces[hwnd].present(frame, x, y)
        if show or not win32gui.IsWindowVisible(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)

    def snapshot(self, now):
        """给 Tk 工具条的一帧状态（runner 负责搬运）。"""
        view = self.round.view(now)
        view['settlement'] = '  '.join(self.round.settlement()) if view['finished'] else ''
        return view
