"""钓鱼玩法的分层窗口：水面、浮标（钩子）、挣扎圈与水面 HUD。

**C 方案（v2）的红线变了，读这段之前先记住这条**：以前是「一个坐标都不写」，
现在是「写了必须百分之百还原」。真实图标会被搬进底部水带当鱼（搬动由
:mod:`dib.games.fishing.stage` 算、由 ``LayoutSession.place`` 落盘），
本文件只负责**画**：水面、钩子、力度、挣扎圈、钓中高亮、提示文字。

三个仍然必须守住的设计：

* 水带窗口**故意不加** ``WS_EX_TRANSPARENT``，自己接管鼠标。否则玩家「按住拖动蓄力」
  会变成真的拖动桌面图标 —— 那不是本模块写坐标，但玩家看到的结果一样糟；
* ``draw()`` 每帧把「图标该在哪」交给 runner 去写，绘制与写坐标分在不同线程/不同层，
  这样动画掉帧不会影响坐标正确性；
* 本文件不认识 ``LayoutSession``，也就不可能偷偷绕过它去动图标。
"""
from __future__ import annotations

import queue
import random
import time

import comtypes
import win32api
import win32con
import win32gui
from PIL import Image, ImageDraw, ImageFont

from ... import config, diag
from ...display import monitors
from ...overlay import LayerSurface, desktop_listview, listview_count, map_rect
from . import layout as layout_module
from . import rules
from . import stage as stage_module

WS_EX_LAYERED = 0x80000
WS_EX_TRANSPARENT = 0x20
WS_EX_NOACTIVATE = 0x08000000
SM_SWAPBUTTON = 23
# 类名带产品内部名，跟随后续改名（不要写死旧产品名）。
LAYER_CLASS = f'{config.INTERNAL_NAME}FishingOverlay'
LAYER_ORDER = ('water', 'life', 'power')

HOOK_RADIUS = 7

# 极简扁平配色：纯色块 + 几何形状，没有渐变、没有贴图。
WATER_BODY = (10, 38, 58, 132)
WATER_SURFACE = (22, 68, 100, 168)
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
    return layout_module.Band(band.left + dx, band.top + dy, band.right + dx, band.bottom + dy,
                              band.rows, band.columns, band.cell_x, band.cell_y)


def fallback_spacing(desktop):
    """快照里量不出格子间距时的回退值：**先问 Explorer**，再退回写死的常量。

    为什么不能一直用 ``76 × 100``：那是本机 100% DPI 的实测值。150% 缩放的桌面上
    Explorer 的格子约 ``114 × 150``，而我们需要的垂直占高（图标框 52 + 间隔 1 +
    两行名字 36 = 89px）在 100px 的行距里只余 11px —— 别人的桌面上就会把上一行
    的文件名压进下一行的图标里。``ShellDesktop.icon_spacing()`` 读的是同一个
    ListView 的格子间距，与 DPI/图标大小天然一致。
    """
    try:
        spacing = desktop.icon_spacing()
    except Exception as exc:  # noqa: BLE001 - 读不到就用默认值，不该拦住开局
        diag.log(f'fishing: 读取桌面格子间距失败，用默认值：{exc}')
        spacing = None
    return spacing or (layout_module.CELL_X, layout_module.CELL_Y)


def plan_water(desktop, items):
    """在主屏底部规划水带；返回 ``(band, degraded_reason)``。

    格子间距优先从 ``items`` 实测（``layout.measure``），量不出来时用
    :func:`fallback_spacing` 问 Explorer，**而不是直接退回本机的 76×100**。
    原因见 :mod:`layout` 的模块说明：行距一旦小于「图标 + 名字」的高度，
    上一行的文件名就会压进下一行的图标里。

    ``degraded_reason`` 非空 = 这一局必须降级成影子模式（图标一个都不动）：

    * ``'small'`` —— 工作区太小，一行图标都排不下（远程会话/极大缩放的常见情况）。
      这时仍然给一条窄水带，让水面、钩子和 HUD 有落脚处，玩家还能玩「原地不动的鱼」；
    * 自动排列由调用方处理：``begin(overlay_only=False)`` 关得掉就正常玩，关不掉
      抛 ``ArrangeLocked`` 后调用方传 ``degraded=True`` 进来 —— 这个函数不读 flags，
      因为它要在 ``begin()`` 之前跑，那时读到的排列状态还没有意义；

    ``desktop`` 除了取坐标上下文的一致来源，还用来读 Explorer 的格子间距。
    """
    primary = next((monitor for monitor in monitors() if monitor[4]), None)
    if primary is None:
        raise RuntimeError('没有找到主显示器，钓鱼只在主屏展开水带。')
    cell_x, cell_y = layout_module.measure(items, fallback=fallback_spacing(desktop))
    band = layout_module.plan_band(primary[2], len(items), cell_x=cell_x, cell_y=cell_y)
    if band is not None:
        return band, ''
    band = layout_module.fallback_band(primary[2])
    if band is None:
        raise RuntimeError('主屏可用空间太小，连一条水带都放不下。'
                           '请调高分辨率或减少缩放后再试。')
    diag.log(f'fishing: 主屏工作区 {primary[2]} 装不下 {len(items)} 个图标，降级成影子模式')
    return band, 'small'


class FishingOverlay:
    """拥有水带窗口与一局的全部可绘制状态。"""

    def __init__(self, desktop, items, degraded=False):
        self.desktop = desktop
        self.windows = {}
        self.surfaces = {}
        self.water_background = None
        self.visible = False
        self.input_suspended = False
        self.input_events = queue.SimpleQueue()
        self.monitor_checked = 0.0
        self.hooked_identity = None
        self.highlight_identity = None
        self.highlight_until = 0.0
        self.release_sent = False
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
            raise RuntimeError('桌面图标当前已隐藏，钓鱼需要图标可见才能把它们搬进水里。'
                               '请先在桌面右键菜单里勾选「查看 → 显示桌面图标」。')
        band_screen, reason = plan_water(desktop, items)
        # 装不下 → 影子模式：这一局绝不写坐标，鱼就是原地不动的那些图标。
        degraded = bool(degraded or reason)
        self.degraded_reason = reason
        self.band_screen = band_screen
        self.band = _shift_band(band_screen, self.parent_origin)
        self.clip_bounds = map_rect(primary[1], (0, 0), self.parent_origin)
        if self.band.width < 80 or self.band.height < 32:
            raise RuntimeError('主屏可用空间不足，水带放不下。请调整任务栏或缩放后重试。')
        # 快照里的 x/y 是**屏幕坐标**，也是所有动画的唯一参照系；
        # 绘制时再换算到客户区，避免两套坐标系各自记一套。
        self.stage = stage_module.build_stage(items, band_screen, degraded=degraded)
        self.degraded = degraded
        self.round = rules.FishingRound(self.band.as_tuple(), rules.SETTINGS, random.Random())
        self.pad = max(8, round(12 * self.dpi / 96))
        self.font = _load_font(max(11, round(12 * self.dpi / 96)))
        self.small_font = _load_font(max(10, round(11 * self.dpi / 96)))
        self.surface_height = max(16, min(30, self.band.height // 5))
        self.bubbles = self.make_bubbles()
        self.register_class()
        diag.log(f'fishing: band={self.band_screen.as_tuple()} rows={band_screen.rows} '
                 f'columns={band_screen.columns} cell={band_screen.cell_x}x{band_screen.cell_y} '
                 f'capacity={band_screen.capacity} '
                 f'fish={len(self.stage.fishes)} overflow={len(self.stage.overflow)} '
                 f'degraded={self.degraded} listview_items={listview_count(self.listview)} '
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
        """在工作线程里预先画好静态水面（不在 Tk 线程里跑）。

        C 方案不再需要图标缩略图：鱼就是真实图标本身，水带只画「水」。
        """
        comtypes.CoInitialize()
        try:
            self.water_background = self.water_art()
        finally:
            comtypes.CoUninitialize()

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
            # 开局落位：所有装得下的图标直接坐在格心，靠第一帧的 place 一次搬完。
            self.stage.enter(time.perf_counter())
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
    def hook_screen(self):
        """钩子的屏幕坐标（规则层用客户区坐标，写图标要用屏幕坐标）。"""
        hook = self.round.hook
        if hook is None:
            return None
        return (hook[0] + self.parent_origin[0], hook[1] + self.parent_origin[1])

    def draw(self, now, dt=0.0):
        """推进一帧：喂输入 → 推进规则 → 把事件翻成图标的动作 → 画。

        返回**这一帧该写给 Shell 的坐标**（屏幕坐标，``{identity: (x, y)}``）。
        真正落盘由 runner 在 Tk 线程里调 ``LayoutSession.place`` 完成 ——
        本方法只算不动手，这样掉帧不会影响坐标正确性，坐标错误也不会把绘制搞崩。
        """
        if not self.visible:
            return {}
        if self.desktop.get_geometry() != self.geometry:
            raise RuntimeError('显示器布局变化，已停止钓鱼并恢复桌面。')
        if now - self.monitor_checked >= 0.5:
            self.monitor_checked = now
            if monitors() != self.monitor_state:
                raise RuntimeError('屏幕布局或 DPI 缩放变化，已恢复桌面，请重新开始。')
        events = list(self.update_pointer(now))
        events.extend(self.round.update(now))
        hook = self.hook_screen()
        if self.round.state == rules.SINKING and hook is not None:
            fish = self.stage.fish_at(hook[0], hook[1], HOOK_RADIUS)
            if fish is not None:
                events.extend(self.round.bite(fish.as_mapping(), now))
        for event in events:
            self._handle(event, now, hook)
        # 高亮满 1 秒 → 这条鱼飞回快照原位；从此它就在桌面上了，不再参与浮动。
        if self.highlight_identity and now >= self.highlight_until:
            self.stage.send_home(self.highlight_identity, now)
            self.highlight_identity = None
        if self.round.state == rules.CLOSED and not self.release_sent:
            # 本局结束：**水里剩下的全部**浮回原位，不能只还原钓到的，
            # 否则局结束时桌面还是半空的（玩家会以为游戏把图标弄丢了）。
            self.release_sent = True
            self.stage.send_home_all(now)
        struggle = self.round.state == rules.STRUGGLE
        positions = self.stage.update(now, hook if struggle or self.highlight_identity else None)
        # 已经回到原位的图标不再参与浮动，``Stage.positions()`` 也就不会再报它们。
        # 但写坐标是被限速的（见 ``fishing.IconWriteGate``）：钓中的那条「飞回原位」
        # 可能只写到半路就停了。补一次原位坐标，Shell 才会把它放回开局时的格子里 ——
        # 已经写过的坐标会被 ``LayoutSession.place`` 的去重挡掉，不产生额外 Shell 调用。
        positions.update(self.returned_positions())
        self.draw_life(now)
        self.draw_power(now)
        return positions

    def returned_positions(self):
        """已经归位（``GONE``）的图标：再报一次它们的**原始**坐标。"""
        return {fish.identity: (fish.home_x, fish.home_y)
                for fish in self.stage.fishes if fish.state == stage_module.GONE}

    def _handle(self, event, now, hook):
        """把规则层的事件翻成图标动作。规则层只吐字符串，不认识 stage。"""
        if event == 'bite':
            self.hooked_identity = (self.round.fish or {}).get('identity')
            if self.hooked_identity:
                self.stage.catch(self.hooked_identity, now)
            return
        if event not in ('catch', 'miss'):
            return
        identity = self.hooked_identity
        self.hooked_identity = None
        if event == 'catch':
            fish = self.round.basket[-1] if self.round.basket else None
            if identity:
                self.stage.land(identity, now, hook)
                self.highlight_identity = identity
                self.highlight_until = now + rules.HIGHLIGHT_SECONDS
            # 只记扩展名与稀有度，不落用户的文件名（与 diag 的既有隐私取向一致）。
            diag.log(f'fishing catch: '
                     f'extension={fish.get("extension") if fish else "-"} '
                     f'rarity={fish.get("rarity") if fish else "-"} '
                     f'basket={len(self.round.basket)}/{self.round.settings.basket_limit} '
                     f'score={self.round.score} misses={self.round.misses}')
        else:
            if identity:
                self.stage.release(identity, now)
            diag.log(f'fishing miss: basket={len(self.round.basket)}/'
                     f'{self.round.settings.basket_limit} score={self.round.score} '
                     f'misses={self.round.misses}')

    def draw_life(self, now):
        """水面上的一切动态内容：钩子、挣扎圈、段数条、提示文字、钓中高亮圈。

        **不再画鱼**：C 方案里鱼就是真实图标本身，图标由 Shell 摆在格心上，
        本层只在水面上叠半透明的水色，玩家透过水看到的是真图标。
        """
        hwnd = self.windows['life']
        if self.round.state == rules.CLOSED and self.stage.settled:
            # 本局结束且图标全部归位：水带整体收起（桌面回到原样），结算写在工具条上。
            self.hide(hwnd)
            self.hide(self.windows['water'])
            return
        frame = self.water_background.copy()
        draw = ImageDraw.Draw(frame)
        self.draw_hud(draw, now)
        self.draw_catch_ring(draw, now)
        self.draw_hook(draw)
        self.draw_struggle(draw, now)
        self.draw_toast(draw, now)
        self.present(hwnd, frame, self.band.left, self.band.top)

    def draw_hud(self, draw, now):
        view = self.round.view(now)
        text = f'{view["clock"]}   鱼篓 {view["basket"]}/{view["limit"]}   得分 {view["score"]}'
        draw.text((self.pad, self.surface_height / 2), text, font=self.font,
                  anchor='lm', fill=TEXT_COLOR)
        hint = f'{view["label"]}'
        draw.text((self.band.width - self.pad, self.surface_height / 2), hint,
                  font=self.small_font, anchor='rm', fill=TEXT_DIM)

    def frame_point(self, x, y):
        """屏幕坐标 → 水带帧内坐标（分层窗口按客户区贴图，帧原点即水带左上角）。"""
        return (x - self.parent_origin[0] - self.band.left,
                y - self.parent_origin[1] - self.band.top)

    def draw_catch_ring(self, draw, now):
        """被钩住 / 刚钓到的那条鱼：在它**当前**位置套一圈。

        高亮 1 秒是钓中的唯一正反馈，位置取的是图标这一帧真实所在的位置，
        所以它飞向钩子的整段路上圈都跟着走。
        """
        identity = self.highlight_identity or self.hooked_identity
        fish = self.stage.by_id.get(identity) if identity else None
        if fish is None or fish.state in (stage_module.IDLE, stage_module.GONE):
            return
        x, y = self.frame_point(fish.x + fish.size / 2, fish.y + fish.size / 2)
        radius = fish.size / 2 + 6
        lit = bool(self.highlight_identity) or self.round.state == rules.STRUGGLE
        color = SPARK if self.highlight_identity else ACCENT
        draw.ellipse((x - radius, y - radius, x + radius, y + radius),
                     outline=color + (240 if lit else 150,), width=3)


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
        """咬住的鱼在水带帧内的位置（图标当前位置 > 钩子位置 > 水带中央）。"""
        identity = (self.round.fish or {}).get('identity')
        fish = self.stage.by_id.get(identity) if identity else None
        if fish is not None and fish.state not in (stage_module.IDLE, stage_module.GONE):
            # fish.x/y 是图标左上角，圈的圆心要落在图标本体中间。
            return self.frame_point(fish.x + fish.size / 2, fish.y + fish.size / 2)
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
        view['remaining'] = self.stage.remaining()
        view['degraded'] = self.degraded
        view['suspended'] = self.stage.suspended
        return view
