"""钓场覆盖层：**把 Explorer 图标层藏起来，自己以 60fps 合成全部画面**。

这是 v0.3 与 v2 的根本区别，也是这一版能「鱼在水里自由游动」的唯一原因：

* v2 用 ``SelectAndPositionItems`` 真搬图标，Explorer 重绘跟不上（实测必须 ≥280ms
  写一次），所以图标只能当格子里的静态东西；
* v3 照搬台球已验证的路线：``ShowWindow(listview, SW_HIDE)`` 藏掉图标层，用分层子窗口
  自己画全部像素。**一个图标坐标都不写**，因此退出还原是零风险的 ——
  ``restore()`` 只需要把藏起来的图标层放回去（``overlay_only=True`` 的会话）。

分层窗口的划分决定了能不能跑到 60fps（本机实测，见 ``docs`` 里的验收记录）：

============  ====================================================  ==========
层名           内容                                                    刷新
============  ====================================================  ==========
``scene``     壁纸 / 水下的暗化与光柱 / 栈桥 / 渔夫 / 鱼篓           只贴一次
``surface``   水线正弦 + 水面高光 + 碎光                             每帧
``fish-*``    每条鱼一个窗口，内容是预渲染的精灵                      换档位时才重贴
``line``      鱼线（贝塞尔），只在有竿线时存在                        每帧
``rod``       鱼竿，转到新角度才重画                                  按需
``hook``      浮漂 + 涟漪 + 脉冲                                      每帧
``arrow``     挣扎方向箭头                                            每帧
``tension``   右侧张力条                                              变化时
``toast``     提示条                                                  变化时
``panel``     开局图解 / 结算（整幅）                                 状态切换时
============  ====================================================  ==========

为什么鱼不画进一个大图层：50 条鱼每帧都要动，而「每帧重合成一块整屏区域」在本机要
10ms 以上（1MPix 的拷贝 + 通道重排 + UpdateLayeredWindow），够不上 60fps。
改成「一条鱼一个分层窗口 + 内容只换档位才重贴 + 移动走 ``SetWindowPos``」后，
每帧的固定开销是 50 次 SetWindowPos ≈ 1.6ms，剩下全是小图层的传输。
"""

from __future__ import annotations

import ctypes
import math
import random
import time
from collections import deque
from ctypes import wintypes as W

import comtypes
import win32api
import win32con
import win32gui
from PIL import Image, ImageDraw

from ... import config, diag
from ...display import monitors
from ...overlay import LayerSurface, artwork, desktop_listview, listview_count, map_rect
from ...wallpaper import primary_wallpaper
from . import art, rules, scene as scene_module, skin, stage as stage_module

WS_EX_LAYERED = 0x80000
WS_EX_TRANSPARENT = 0x20
WS_EX_NOACTIVATE = 0x08000000
SM_SWAPBUTTON = 23
LAYER_CLASS = f'{config.INTERNAL_NAME}FishingScene'
# 移动子窗口时**不发** WM_WINDOWPOSCHANGING。Explorer 的 SHELLDLL_DefView 收到这条消息
# 会把图标网格重排一遍，50 条鱼每帧就是 9ms；不发就很便宜（真机 0.22ms，见 Mover）。
SWP_NOSENDCHANGING = 0x0400

# 每种鱼的画布边长由 ``skin.canvas_size`` 按「物种体形 × 拥挤度」算（120–330px），
# 这里只留一个建窗用的名义尺寸：图层第一次 upload 时会按精灵真实尺寸重建 DIB。
FISH_SIZE = 160
# 精灵预渲染的倾斜档位（度）。档位越少，缓存越小；5 档的观感已经足够「鱼在摆」
TILTS = (-24.0, -12.0, 0.0, 12.0, 24.0)
# 每条鱼最多缓存几张精灵（当前档位 + 上一档 + 反向）：一张 260² 的精灵约 270KB，
# 50 条鱼 × 4 张 ≈ 54MB，不能再多了。
SPRITES_PER_FISH = 4
# 换倾斜档位的滞回（度）。
TILT_HYSTERESIS = 7.0
# 每帧最多重画几张精灵：一张 260² 的精灵（拷贝 + 图标旋转 + 合成 + 上传）要 2–3ms，
# 一帧里同时有 3 条鱼转向就会掉出 16.6ms。所以一帧只重画一张，其余的鱼先用上一张
# 精灵顶一帧（只差一个倾斜档位，肉眼看不出来）—— 这是把尖峰摊平的关键。
REGEN_PER_FRAME = 1

WATER_AMPLITUDE = 6.0
WATER_SPEED = 0.85
ROD_LENGTH = 168
ROD_BOX = ROD_LENGTH * 2 + 24
CAST_REACH = 0.46          # 最远抛竿距离 = 工作区宽度 × 该比例（鱼竿有射程）
HOOK_BOX = 200             # 浮漂层边长（涟漪最大直径装得下）
ARROW_BOX = 96
TENSION_WIDTH = 34
TENSION_HEIGHT = 250
TENSION_GAP = 26
PANEL_NONE = ''


def _load_icon(identity, size=48):
    """取一个图标的 48px 缩略图；取不到就用一块带首字母的色块兜底。

    兜底是必须的：桌面快捷方式指向的目标可能已卸载，Shell 缩略图会失败，
    而「少一条鱼」比「鱼肚子里是个色块」糟得多。
    """
    try:
        image = artwork(identity, max(64, size * 2))
        image.thumbnail((size, size), Image.Resampling.LANCZOS)
        if image.mode != 'RGBA':
            image = image.convert('RGBA')
        if not image.getchannel('A').getbbox():
            raise ValueError('空图标')
        return image
    except Exception as error:  # noqa: BLE001 - 任何一个图标失败都不该拦住开局
        diag.log(f'fishing: 图标载入失败，使用占位图：{type(error).__name__}')
        stamp = Image.new('RGBA', (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(stamp)
        draw.rounded_rectangle((2, 2, size - 3, size - 3), radius=max(6, size // 7),
                               fill=(58, 92, 122, 255), outline=(150, 200, 232, 255), width=2)
        draw.ellipse((size * 0.34, size * 0.28, size * 0.66, size * 0.60), fill=(206, 230, 245, 255))
        return stamp


class Mover:
    """把这一帧所有「移动窗口」攒起来，用一次 ``EndDeferWindowPos`` 提交。

    真机实测（本机 1920×1032、Explorer 桌面父窗口、50 个分层子窗口，``bench_move.py``）：

    ==========================================  ==========
    逐个 ``SetWindowPos``                       20.9 ms/帧
    逐个 ``SetWindowPos`` + ``NOREDRAW``         9.3 ms/帧
    一次 ``DeferWindowPos``（``NOREDRAW``）      9.0 ms/帧
    一次 ``DeferWindowPos``（不 ``NOREDRAW``）   8.7 ms/帧
    一次 ``DeferWindowPos`` + ``NOSENDCHANGING``  **0.22 ms/帧**
    逐个 ``UpdateLayeredWindow``（内容不变）      21.6 ms/帧
    ==========================================  ==========

    关键不是批量、是 ``SWP_NOSENDCHANGING``：父窗口是 Explorer 的 ``SHELLDLL_DefView``，
    每移动一个子窗口它都要处理 ``WM_WINDOWPOSCHANGING`` 并重排一遍图标网格（50 个子窗口
    × 每个都触发一次 = 9ms）。加了 ``SWP_NOSENDCHANGING`` 这条消息根本不发，同一个
    事务从 9.0ms 掉到 0.22ms —— 这就是「50 条鱼 60fps」成败的那 9ms。
    代价只是父窗口不能再通过 WM_WINDOWPOSCHANGING 修正我们的坐标，而我们自己算坐标，
    本来也不需要它修正。
    """

    FLAGS = (win32con.SWP_NOSIZE | win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE
             | win32con.SWP_NOREDRAW | SWP_NOSENDCHANGING)

    def __init__(self):
        self.user32 = ctypes.WinDLL('user32', use_last_error=True)
        self.user32.BeginDeferWindowPos.argtypes = [ctypes.c_int]
        self.user32.BeginDeferWindowPos.restype = ctypes.c_void_p
        self.user32.DeferWindowPos.argtypes = [ctypes.c_void_p, W.HWND, W.HWND, ctypes.c_int,
                                               ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                               ctypes.c_uint]
        self.user32.DeferWindowPos.restype = ctypes.c_void_p
        self.user32.EndDeferWindowPos.argtypes = [ctypes.c_void_p]
        self.user32.EndDeferWindowPos.restype = W.BOOL
        self.queue = []

    def add(self, hwnd, x, y):
        self.queue.append((hwnd, int(x), int(y)))

    def flush(self):
        if not self.queue:
            return
        handle = self.user32.BeginDeferWindowPos(len(self.queue))
        try:
            for hwnd, x, y in self.queue:
                if not hwnd:
                    continue
                handle = self.user32.DeferWindowPos(handle, hwnd, 0, x, y, 0, 0, self.FLAGS)
                if not handle:
                    return          # 事务失败就放弃这一帧的移动，下一帧会再排
            self.user32.EndDeferWindowPos(handle)
        finally:
            self.queue.clear()


def as_rgba(frame):
    """``LayerSurface`` 只吃 RGBA（它要做 premultiply）；RGB 图在这里统一转换。"""
    return frame if frame.mode == 'RGBA' else frame.convert('RGBA')


class Layer:
    """一个分层子窗口 + 复用的 DIB。

    ``upload`` 只在内容真的换了的时候调（``overlay`` 自己按 key 判断），``move`` 走
    ``SetWindowPos`` —— 移动一个分层窗口比重新上传一张同样大小的图便宜一个数量级
    （0.03ms vs 0.2ms），50 条鱼每秒 60 帧全指望这一点。
    """

    def __init__(self, parent, classname, frame, x, y, name='', mover=None):
        frame = as_rgba(frame)
        self.mover = mover
        self.name = name
        self.hwnd = win32gui.CreateWindowEx(
            WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE, classname, '',
            win32con.WS_CHILD, 0, 0, 1, 1, parent, 0, win32api.GetModuleHandle(None), None)
        if not self.hwnd:
            raise RuntimeError(f'无法创建分层窗口：{name}')
        self.surface = LayerSurface(self.hwnd, frame.size, int(x), int(y))
        self.surface.present(frame, int(x), int(y))
        self.size = frame.size
        self.pos = (int(x), int(y))
        self.visible = False

    def upload(self, frame, x=None, y=None):
        frame = as_rgba(frame)
        px = self.pos[0] if x is None else int(x)
        py = self.pos[1] if y is None else int(y)
        if frame.size != self.size:
            self.surface.close()
            self.surface = LayerSurface(self.hwnd, frame.size, px, py)
            self.size = frame.size
        self.surface.present(frame, px, py)
        self.pos = (px, py)
        self.show()

    def move(self, x, y):
        point = (int(x), int(y))
        if point == self.pos:
            return
        self.pos = point
        if self.mover is not None:
            self.mover.add(self.hwnd, point[0], point[1])
        else:
            win32gui.SetWindowPos(self.hwnd, 0, point[0], point[1], 0, 0,
                                  win32con.SWP_NOSIZE | win32con.SWP_NOZORDER
                                  | win32con.SWP_NOACTIVATE | win32con.SWP_NOOWNERZORDER
                                  | SWP_NOSENDCHANGING)

    def show(self):
        if not self.visible and win32gui.IsWindow(self.hwnd):
            win32gui.ShowWindow(self.hwnd, win32con.SW_SHOWNOACTIVATE)
            self.visible = True

    def hide(self):
        if self.visible and win32gui.IsWindow(self.hwnd):
            win32gui.ShowWindow(self.hwnd, win32con.SW_HIDE)
            self.visible = False

    def close(self):
        try:
            self.surface.close()
        except Exception:  # noqa: BLE001 - 退出路径尽力而为
            pass
        if win32gui.IsWindow(self.hwnd):
            win32gui.DestroyWindow(self.hwnd)
        self.hwnd = 0


class FishingOverlay:
    """拥有钓场的全部窗口与一局的动画状态。"""

    def __init__(self, desktop, items):
        self.desktop = desktop
        self.items = list(items)
        self.layers = {}
        self.fish_layers = {}
        self.sprites = {}
        self.icons = {}
        self.rng = random.Random()
        self.visible = False
        self.hidden = False
        self.want_hidden = False
        self.input_suspended = False
        self.was_down = False
        self.blocked_by = None
        self.last_blocked = None
        self.mover = Mover()
        self.rod_angle = 0.0
        self.rod_target = 0.0
        self.rod_key = None
        self.pending_cast = None
        self.turn_started = 0.0
        self.phase = 0.0
        self.started = None
        self.hidden_at = None
        self.round = None
        self.stage = None
        self.scene = None
        self.guide = None
        self.settlement = None
        self.hooked = None
        self.flying = None
        self.effects = []
        self.panel_key = None
        self.tension_key = None
        self.toast_key = None
        self.strip_sky = None
        self.strip_pier = None
        self.frame_samples = deque(maxlen=240)
        # 分步耗时（每个 render 子步骤累加 / 计数），perf() 里给平均值。
        self.steps = {}
        self.counters = {}
        self.last_frame_ms = 0.0
        self.first_frame_ms = None
        self.frames = 0
        self.slow_frames = 0
        self.monitor_checked = 0.0
        self.regen_budget = REGEN_PER_FRAME
        self.parent, self.listview = desktop_listview()
        self.geometry = desktop.get_geometry()
        self.monitor_state = monitors()
        primary = next((monitor for monitor in self.monitor_state if monitor[4]), None)
        if primary is None:
            raise RuntimeError('没有找到主显示器，钓鱼只在主屏展开。')
        self.primary = primary
        self.work = primary[2]
        self.width = int(self.work[2] - self.work[0])
        self.height = int(self.work[3] - self.work[1])
        self.parent_origin = win32gui.ClientToScreen(self.parent, (0, 0))
        self.origin = (self.work[0] - self.parent_origin[0], self.work[1] - self.parent_origin[1])
        self.was_visible = win32gui.IsWindowVisible(self.listview)
        if not self.was_visible:
            raise RuntimeError('桌面图标当前已隐藏，钓鱼需要先把图标显示出来。'
                               '请在桌面右键菜单里勾选「查看 → 显示桌面图标」。')
        self.button = win32con.VK_RBUTTON if win32api.GetSystemMetrics(SM_SWAPBUTTON) \
            else win32con.VK_LBUTTON
        self.font = scene_module.load_font(max(13, round(15 * primary[3] / 96)))
        self.register_class()

    # -- 准备（工作线程，COM 需要初始化）---------------------------------
    def register_class(self):
        window_class = win32gui.WNDCLASS()
        window_class.hInstance = win32api.GetModuleHandle(None)
        window_class.lpszClassName = LAYER_CLASS
        window_class.lpfnWndProc = win32gui.DefWindowProc
        try:
            win32gui.RegisterClass(window_class)
        except win32gui.error as error:
            if error.winerror != 1410:      # 1410 = 类已注册
                raise

    def prepare(self):
        comtypes.CoInitialize()
        try:
            wallpaper = self.load_wallpaper()
            self.scene = scene_module.build_scene(wallpaper, self.width, self.height)
            # 拥挤度必须在取图标之前定下来：它决定鱼多大、图标在白窗里多小。
            skin.configure(rules.crowd_scale(len(self.items)))
            self.icons = {item['id']: _load_icon(item['id'], skin.ICON_PX) for item in self.items}
            self.guide = scene_module.guide_panel(self.width, self.height, self.scene.water_y)
            strip_top = self.scene.water_y - art.SURFACE_ABOVE
            height = art.strip_height()
            if wallpaper is not None:
                self.strip_sky = wallpaper.crop((0, strip_top, self.width, strip_top + height))
            else:
                self.strip_sky = self.scene.image.crop((0, max(0, strip_top), self.width,
                                                        max(0, strip_top) + height))
            self.strip_pier = self.scene.image.crop((0, max(0, strip_top), self.scene.pier[2],
                                                     max(0, strip_top) + height))
            self.build_pool()
            self.warm_sprites()
        finally:
            comtypes.CoUninitialize()

    def warm_sprites(self):
        """在工作线程里把每条鱼的初档精灵（正反两个朝向）先画好。

        不预热的话，第一帧要现画 50 张精灵（约 2 秒前的那 500ms 卡顿就来自这里），
        而且之后任何一帧撞上几条鱼同时转向都会掉出 60fps。
        """
        started = time.perf_counter()
        count = 0
        for fish in self.stage:
            cache = self.sprites.setdefault(fish.identity, {})
            tilt = rules.clamp(fish.tilt, TILTS[0], TILTS[-1])
            bucket = min(TILTS, key=lambda value: abs(value - tilt))
            fish.tilt_bucket = bucket
            for mirror in (False, True):
                key = (bucket, mirror)
                if key in cache:
                    continue
                cache[key] = skin.sprite(self.icons.get(fish.identity), bucket, fish.variety,
                                         fish.size, mirror=mirror)
                count += 1
        diag.log(f'fishing: 预热精灵 {count} 张 {(time.perf_counter() - started) * 1000:.0f}ms')

    def load_wallpaper(self):
        """主屏工作区那块壁纸；读不到就交给 scene 用渐变天色兜底。"""
        screens = [monitor[1] for monitor in self.monitor_state]
        desktop_bounds = (min(rect[0] for rect in screens), min(rect[1] for rect in screens),
                          max(rect[2] for rect in screens), max(rect[3] for rect in screens))
        image = primary_wallpaper(self.primary[1], desktop_bounds)
        if image is None:
            diag.log('fishing: 读不到壁纸，改用渐变天色')
            return None
        try:
            return image.crop(map_rect(self.work, (0, 0), self.primary[1][:2]))
        except (ValueError, OSError) as error:
            diag.log(f'fishing: 壁纸裁剪失败：{error}')
            return None

    def build_pool(self):
        """造一池鱼：条数 = 图标数；类别 3/4 普通 + 1/4 懒鱼；物种按图标 id 定。"""
        schedule = rules.species_schedule(len(self.items), self.rng)
        varieties = rules.variety_schedule(self.items)
        sizes = [skin.canvas_size(variety) for variety in varieties]
        halves = [skin.visible_half(variety, size) for variety, size in zip(varieties, sizes)]
        self.stage = stage_module.build_stage(
            self.items, self.scene.water_bounds, FISH_SIZE, rng=self.rng,
            schedule=schedule, varieties=varieties, sizes=sizes, halves=halves)
        self.round = rules.Round(len(self.items), self.scene.water_y, self.scene.basket, self.rng)
        self.rod_angle = 0.0
        self.rod_target = 0.0
        counts = {}
        for variety in varieties:
            counts[variety] = counts.get(variety, 0) + 1
        census = ' '.join(f'{rules.VARIETY_LABELS[variety]}={counts[variety]}'
                          for variety in rules.VARIETIES if variety in counts)
        diag.log(f'fishing: 鱼={len(self.stage)} 普通={schedule.count(rules.COMMON)} '
                 f'懒鱼={schedule.count(rules.LAZY)} 水线={self.scene.water_y} '
                 f'工作区={self.width}x{self.height} dpi={self.primary[3]} '
                 f'拥挤度={rules.crowd_scale(len(self.items)):.2f} 画布={min(sizes)}-{max(sizes)} '
                 f'物种[{census}]')

    # -- 生命周期 ----------------------------------------------------------
    def show(self, snapshot, journal):
        """建窗、贴底图、藏起 Explorer 图标层。返回 False 表示这一帧不能显示。"""
        if self.read_pointer() is None:
            return False        # 输入桌面不可用（锁屏/UAC）：先把图标留着
        try:
            now = time.perf_counter()
            self.round.start(now)
            self.started = now
            # 起手按真实按键状态初始化：否则「无按键」会被当成一次松手，
            # 开局第一帧就把图解跳过了（真机踩过）。
            self.was_down = bool(win32api.GetAsyncKeyState(self.button) & 0x8000)
            self.create_layers()
            self.layers['scene'].upload(self.scene.image, *self.to_parent(0, 0))
            self.layers['tension'].upload(
                art.tension_bar(0.0, TENSION_WIDTH, TENSION_HEIGHT), *self.tension_pos(0.0))
            self.upload_panel(self.guide, 'guide')
            # journal 里记下「被藏的图标层」：本进程被强杀时，看门狗读 journal 就能
            # 把 SysListView32 放回来（``LayoutSession.restore`` 认这个键）。
            from ...shell import atomic_json

            snapshot['hidden_listview'] = self.listview
            atomic_json(journal, snapshot)
            win32gui.ShowWindow(self.listview, win32con.SW_HIDE)
            for layer in self.layers.values():
                layer.show()
            self.visible = True
            diag.log(f'fishing overlay shown: work={self.work} layers={len(self.layers)} '
                     f'fish={len(self.fish_layers)} listview_items={listview_count(self.listview)}')
            return True
        except Exception:
            self.close()
            raise

    def create_layers(self):
        parent = self.parent
        self.create_layer('scene', self.scene.image, 0, 0)
        self.create_layer('surface', self.strip_frame(0.0), 0, self.scene.water_y - art.SURFACE_ABOVE)
        # 鱼窗口：每条鱼一个空图层，位置在第一次 draw 时摆好
        blank = Image.new('RGBA', (FISH_SIZE, FISH_SIZE), (0, 0, 0, 0))
        for index, item in enumerate(self.items):
            position = self.to_parent(0, 0)
            layer = Layer(parent, LAYER_CLASS, blank, position[0], position[1],
                          name=f'fish{index}', mover=self.mover)
            self.fish_layers[item['id']] = layer
        self.create_layer('line', self.line_frame((4, 4), (4, 4), (4, 4)), 0, 0).hide()
        self.create_layer('rod', art.rod(ROD_LENGTH, 0.0), 0, 0).hide()
        self.create_layer('hook', Image.new('RGBA', (HOOK_BOX, HOOK_BOX)), 0, 0).hide()
        self.create_layer('arrow', art.arrow('up', ARROW_BOX), 0, 0).hide()
        self.create_layer('tension', art.tension_bar(0.0, TENSION_WIDTH, TENSION_HEIGHT), 0, 0)
        self.create_layer('toast', art.toast(' ', self.font), 0, 0).hide()
        self.create_layer('panel', self.guide, 0, 0)
        self.stack()

    # 从底到顶的层序。**这一步不能省**：新建的子窗口默认落在兄弟窗口的顶部，
    # 于是「先建的场景层」会被后面的层级压住 —— 真机第一次跑就是这个症状：
    # 水面、栈桥、鱼篓都在（都画在场景层里），鱼、张力条、鱼竿全不见。
    STACK = ('scene', 'surface')

    def stack(self):
        """按「底 → 顶」的顺序把各层重新摞一遍（每次 HWND_TOP 都会置顶，所以顺序即结果）。"""
        order = [self.layers[name] for name in self.STACK if name in self.layers]
        order += list(self.fish_layers.values())
        order += [self.layers[name] for name in
                  ('line', 'rod', 'hook', 'arrow', 'tension', 'toast', 'panel')
                  if name in self.layers]
        for layer in order:
            if layer.hwnd:
                win32gui.SetWindowPos(layer.hwnd, win32con.HWND_TOP, 0, 0, 0, 0,
                                      win32con.SWP_NOMOVE | win32con.SWP_NOSIZE
                                      | win32con.SWP_NOACTIVATE)

    def create_layer(self, name, frame, x, y):
        position = self.to_parent(x, y)
        layer = Layer(self.parent, LAYER_CLASS, frame, position[0], position[1], name=name,
                      mover=self.mover)
        self.layers[name] = layer
        return layer

    def close(self):
        # 本进程把 Explorer 图标层藏起来了，退出必须放回去。即使 ``LayoutSession``
        # 那边也会放（它读 journal 里的 hidden_listview），这里也要再做一次：
        # 任何一步失败都不能把用户桌面留成空的。
        try:
            if self.was_visible and win32gui.IsWindow(self.listview):
                win32gui.ShowWindow(self.listview, win32con.SW_SHOWNA)
        except Exception as error:  # noqa: BLE001 - 退出路径尽力而为
            diag.log(f'fishing close: 放回图标层失败：{error}')
        for layer in self.fish_layers.values():
            layer.close()
        self.fish_layers = {}
        for layer in list(self.layers.values()):
            layer.close()
        self.layers = {}
        self.visible = False
        self.sprites = {}

    def read_pointer(self):
        try:
            return win32gui.GetCursorPos()
        except win32gui.error as error:
            if error.winerror != 5:
                raise
            if not self.input_suspended:
                self.input_suspended = True
                self.was_down = True
                diag.log('fishing: 读不到光标（锁屏/UAC），本帧跳过输入')
            return None

    def set_hidden(self, hidden, now):
        """Tab：把桌面还给玩家（隐藏所有分层窗口、放回图标层），再按一次回到水里。"""
        if hidden:
            for layer in self.layers.values():
                layer.hide()
            for layer in self.fish_layers.values():
                layer.hide()
            win32gui.ShowWindow(self.listview, win32con.SW_SHOWNA)
            self.hidden_at = now
            diag.log('fishing: 桌面已还给玩家（计时暂停）')
        else:
            win32gui.ShowWindow(self.listview, win32con.SW_HIDE)
            if self.hidden_at is not None and self.round is not None:
                self.round.shift(max(0.0, now - self.hidden_at))
            self.hidden_at = None
            for layer in self.layers.values():
                layer.show()
            for layer in self.fish_layers.values():
                layer.show()
            # 重新贴一次：分层窗口 hide/show 后内容还在，但位置/内容可能已落后一帧
            self.tension_key = self.panel_key = self.toast_key = None
            self.rod_key = None
            diag.log('fishing: 回到水里')
        self.hidden = hidden

    # -- 坐标 --------------------------------------------------------------
    def to_parent(self, x, y):
        return (self.origin[0] + int(x), self.origin[1] + int(y))

    def to_local(self, screen):
        return (screen[0] - self.work[0], screen[1] - self.work[1])

    def to_screen(self, local):
        return (int(self.work[0] + local[0]), int(self.work[1] + local[1]))

    @property
    def rod_pivot(self):
        return self.scene.rod_pivot

    def rod_tip(self):
        radians = math.radians(self.rod_angle)
        pivot = self.rod_pivot
        return (pivot[0] + math.sin(radians) * ROD_LENGTH,
                pivot[1] - math.cos(radians) * ROD_LENGTH)

    # -- 每帧 --------------------------------------------------------------
    def draw(self, now, dt=0.0):
        if not self.visible:
            return
        started = time.perf_counter()
        if self.desktop.get_geometry() != self.geometry:
            raise RuntimeError('显示器布局变化，已停止钓鱼并恢复桌面。')
        if now - self.monitor_checked >= 0.5:
            self.monitor_checked = now
            if monitors() != self.monitor_state:
                raise RuntimeError('屏幕布局或 DPI 缩放变化，已恢复桌面，请重新开始。')
        if self.want_hidden != self.hidden:
            self.set_hidden(self.want_hidden, now)
        if self.hidden:
            return
        screen = self.read_pointer()
        if screen is None:
            return
        if self.input_suspended:
            self.input_suspended = False
            diag.log('fishing: 光标恢复可用，继续')
        dt = max(0.0, min(0.05, float(dt)))
        self.phase += dt * WATER_SPEED
        self.frames += 1
        self.regen_budget = REGEN_PER_FRAME if self.frames > 1 else len(self.stage) * 2
        local = self.to_local(screen)
        self.update_input(now, local)
        self.update_world(now, dt)
        self.render(now)
        self.last_frame_ms = (time.perf_counter() - started) * 1000.0
        if self.first_frame_ms is None:
            # 首帧含「建 50 个分层窗口 + 首贴 50 张精灵」，是一次性开销（开图解时发生），
            # 混进稳定态统计会把 p95 拖成 200ms+，单独记一笔。
            self.first_frame_ms = self.last_frame_ms
        else:
            self.frame_samples.append(self.last_frame_ms)
            if self.last_frame_ms > 1000.0 / 55.0:
                self.slow_frames += 1

    def update_input(self, now, local):
        down = bool(win32api.GetAsyncKeyState(self.button) & 0x8000)
        pressed = down and not self.was_down
        released = self.was_down and not down
        self.was_down = down
        if self.panel_visible():
            if pressed:
                self.dismiss_panel(now)
            return
        if self.round is None:
            return
        if pressed and not self.pointer_blocked(local):
            if (self.round.can_cast() and local[1] < self.scene.water_y - 6
                    and local[0] > 8):
                self.begin_cast(local, now)
            else:
                self.round.press(local, now)
        if down:
            self.round.drag(local, now)
        if released:
            self.round.release(now)

    def pointer_blocked(self, local):
        """光标下面不是桌面就不吃这次点击。

        判据只看**根窗口的类名**：桌面（Progman / WorkerW）放行，其它一律算挡住 ——
        包括我们自己的工具条（Tk 窗口）。否则玩家在顶部工具条上点一下，既会按到
        按钮、又会往水里甩杆，两件事同时发生。
        """
        hwnd = win32gui.WindowFromPoint(self.to_screen(local))
        root = win32gui.GetAncestor(hwnd, win32con.GA_ROOT) if hwnd else 0
        if not root:
            return False
        name = win32gui.GetClassName(root)
        blocked = name not in ('Progman', 'WorkerW')
        if blocked:
            self.blocked_by = name
        elif self.blocked_by:
            self.blocked_by = None
        if self.blocked_by != self.last_blocked:
            self.last_blocked = self.blocked_by
            if blocked:
                diag.log(f'fishing: 点击被其它窗口挡住（{name}），本次不甩杆')
        return blocked

    def begin_cast(self, local, now):
        """点击水线以上：鱼竿转向该点（180ms），转向完成才把线甩出去。"""
        pivot = self.rod_pivot
        self.rod_target = rules.waterfall_angle(pivot, local)
        self.turn_started = now
        reach = self.width * CAST_REACH
        x = rules.clamp(float(local[0]), 40.0, self.width - 40.0)
        x = rules.clamp(x, pivot[0] - reach, pivot[0] + reach)
        self.pending_cast = (x, float(self.scene.water_y) + rules.BOB_DEPTH)

    def update_world(self, now, dt):
        if self.pending_cast is not None:
            self.rod_angle = rules.spin_angle(self.rod_angle, self.rod_target,
                                              now - self.turn_started)
            if now - self.turn_started >= rules.ROD_TURN_SECONDS:
                target = self.pending_cast
                self.pending_cast = None
                self.rod_angle = self.rod_target
                events = self.round.cast(target, now, origin=self.rod_tip())
                if events:
                    diag.log(f'fishing cast: target=({target[0]:.0f},{target[1]:.0f}) '
                             f'casts={self.round.casts}')
        events = self.round.update(now, self.scene.water_y)
        fight = self.round.fight
        if fight is not None and self.round.state == rules.FIGHT:
            # 箭头换了才记一行：真机验收的驱动脚本靠这一行知道该往哪边拖，
            # 平时也是排查「为什么这一杆特别难」的唯一线索。
            arrow = fight.note_arrow(now)
            if arrow is not None:
                diag.log(f'fishing arrow: direction={arrow} segments={fight.segments} '
                         f'tension={fight.tension:.2f} species={fight.species}')
        # 咬钩：挑离浮漂最近的那条鱼，鱼种决定「拼方向」还是「连点三下」
        if self.round.bite_due:
            bobber = self.round.bobber
            fish = self.stage.nearest(bobber) if bobber else None
            if fish is None:
                diag.log(f'fishing nibble: 没有可咬钩的鱼（state={self.round.state} '
                         f'bobber={bobber} fish={len(self.stage)}）')
            else:
                self.hooked = fish.identity
                self.round.bite(fish.species, fish.identity, now, variety=fish.variety)
                self.stage.hook(fish.identity, now)
                self.add_effect('ripple', bobber, now, 0.9)
                diag.log(f'fishing bite: species={fish.species} variety={fish.variety} '
                         f'canvas={fish.size} bobber={bobber} fish={len(self.stage)}')
        self.handle_events(events, now)
        self.stage.update(now, dt, self.scene.water_bounds, self.round.bobber)
        self.effects = [effect for effect in self.effects if now - effect[2] < effect[3]]

    def handle_events(self, events, now):
        for event in events:
            if event in ('splash', 'nibble'):
                self.add_effect('splash' if event == 'splash' else 'ripple',
                                self.round.bobber, now, 0.8 if event == 'splash' else 0.6)
            elif event == 'bite':
                self.add_effect('ripple', self.round.bobber, now, 0.8)
            elif event == 'escape':
                # 脱钩要在 diag 里留一行：真机验收靠它判断「张力满 → 鱼跑了」有没有发生。
                diag.log(f'fishing escape: tension={self.round.escape_tension:.2f} '
                         f'misses={self.round.misses} variety={self.round.escape_variety}')
                if self.hooked:
                    self.stage.escape(self.hooked, now)
                self.hooked = None
            elif event == 'land':
                if self.hooked:
                    fish = self.stage.take(self.hooked)
                    self.flying = fish
                    self.add_effect('splash', self.round.bobber, now, 0.6)
                self.hooked = None
            elif event == 'caught':
                self.flying = None
                view = self.round.view(now)
                diag.log(f'fishing catch: caught={view["caught"]}/{view["total"]} '
                         f'clock={view["clock"]} miss={view["misses"]}')
            elif event == 'finish':
                self.build_settlement(now)

    def add_effect(self, kind, point, now, seconds):
        if point is None:
            return
        self.effects.append((kind, (float(point[0]), float(point[1])), now, seconds))

    # -- 绘制 --------------------------------------------------------------
    def render(self, now):
        for name in ('surface', 'rod', 'line', 'fish', 'hook', 'arrow', 'tension', 'toast'):
            started = time.perf_counter()
            getattr(self, 'paint_' + name)(now)
            self.note_step(name, time.perf_counter() - started)
        started = time.perf_counter()
        self.mover.flush()      # 本帧所有窗口移动在这里一次提交
        self.note_step('move', time.perf_counter() - started)

    def note_step(self, name, seconds):
        total, count = self.steps.get(name, (0.0, 0))
        self.steps[name] = (total + seconds, count + 1)

    def paint_surface(self, now=None):
        """水面那条带子：1920×34 的整幅上传约 3ms，所以每两帧贴一次。

        水线正弦的速度是 0.85 rad/s，30Hz 下每帧位移不到 0.5px —— 看不出差别，
        但省下的 1.5ms 是「能不能稳在 60fps」的余量。
        """
        if self.frames % 2:
            return
        top = self.scene.water_y - art.SURFACE_ABOVE
        frame = self.strip_frame(self.phase)
        self.layers['surface'].upload(frame, *self.to_parent(0, top))

    def strip_frame(self, phase):
        return art.surface_strip(self.width, self.scene.water_y - art.SURFACE_ABOVE,
                                 self.scene.water_y, phase, self.strip_sky, self.strip_pier,
                                 self.scene.pier[2])

    def paint_rod(self, now):
        key = round(self.rod_angle * 2) / 2.0
        layer = self.layers['rod']
        if key != self.rod_key:
            self.rod_key = key
            frame = art.rod(ROD_LENGTH, self.rod_angle)
            pivot = self.rod_pivot
            x = pivot[0] - frame.width / 2.0
            y = pivot[1] - frame.height + 10
            layer.upload(frame, *self.to_parent(x, y))
        layer.move(*self.to_parent(self.rod_pivot[0] - layer.size[0] / 2.0,
                                   self.rod_pivot[1] - layer.size[1] + 10))

    def line_endpoints(self, now):
        """鱼线的三个点（起点 / 控制点 / 终点）；没有线就返回 None。"""
        if self.round.cast_to is None:
            return None
        start = self.rod_tip()
        if self.round.state == rules.FLYING:
            end = self.round.line_point(now)
            control = self.round.cast_control
        else:
            end = self.round.bobber
            control = art.line_box_point(start, end, sag=26.0)
        if end is None:
            return None
        return (start, control, end)

    def paint_line(self, now):
        layer = self.layers['line']
        points = self.line_endpoints(now)
        if points is None:
            layer.hide()
            return
        start, control, end = points
        left = min(start[0], end[0], control[0]) - 6
        top = min(start[1], end[1], control[1]) - 6
        right = max(start[0], end[0], control[0]) + 6
        bottom = max(start[1], end[1], control[1]) + 6
        box = (max(0, int(left)), max(0, int(top)),
               min(self.width, int(right)), min(self.height, int(bottom)))
        if box[2] - box[0] < 2 or box[3] - box[1] < 2:
            layer.hide()
            return
        frame = self.line_frame((start[0] - box[0], start[1] - box[1]),
                                (control[0] - box[0], control[1] - box[1]),
                                (end[0] - box[0], end[1] - box[1]), box)
        layer.upload(frame, *self.to_parent(box[0], box[1]))

    def line_frame(self, start, control, end, box=(0, 0, 4, 4)):
        width = max(4, int(box[2] - box[0]))
        height = max(4, int(box[3] - box[1]))
        frame = Image.new('RGBA', (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(frame)
        points = art.fishing_line(start, control, end, spacing=6.0)
        if len(points) >= 2:
            draw.line([(round(x, 1), round(y, 1)) for x, y in points],
                      fill=art.LINE_COLOR + (215,), width=1, joint='curve')
        return frame

    def sprite_for(self, fish):
        """取（必要时生成）这条鱼当前档位的精灵。

        档位带**滞回**：只有偏离当前档位超过 ``TILT_HYSTERESIS`` 度才换档。鱼在 0°
        附近抖一下（竖直速度刚过零点）就来回升档的话，每升一次档都要重画一张
        260² 的精灵（约 2ms），50 条鱼叠起来直接掉出 60fps。
        """
        tilt = rules.clamp(fish.tilt, TILTS[0], TILTS[-1])
        current = getattr(fish, 'tilt_bucket', None)
        if current is None or abs(tilt - current) > TILT_HYSTERESIS:
            current = min(TILTS, key=lambda value: abs(value - tilt))
            fish.tilt_bucket = current
        bucket = current
        mirror = bool(fish.facing_left)
        key = (bucket, mirror)
        cache = self.sprites.setdefault(fish.identity, {})
        sprite = cache.get(key)
        if sprite is None:
            previous = getattr(fish, 'sprite', None)
            if previous is not None and self.regen_budget <= 0:
                return previous          # 本帧预算用完：先沿用上一张，下一帧再画
            self.regen_budget -= 1
            sprite = skin.sprite(self.icons.get(fish.identity), bucket, fish.variety,
                                 fish.size, mirror=mirror)
            cache[key] = sprite
            while len(cache) > SPRITES_PER_FISH:
                cache.pop(next(iter(cache)))
        fish.sprite = sprite
        return sprite

    def paint_fish(self, now):
        """每条鱼一个窗口：位置每帧跟，内容只在倾斜档位/朝向变了才重贴。"""
        for fish in self.stage:
            layer = self.fish_layers.get(fish.identity)
            if layer is None:
                continue
            self.place_sprite(layer, fish.x, fish.y, self.sprite_for(fish))
        if self.flying is not None:
            # 上鱼弧线：同一条鱼换成沿抛物线飞，不再由 stage 管位置
            point = self.round.landing_point(now)
            layer = self.fish_layers.get(self.flying.identity)
            if layer is not None and point is not None:
                self.place_sprite(layer, point[0], point[1], self.sprite_for(self.flying))
            return
        for identity, layer in self.fish_layers.items():
            if identity not in self.stage.fishes:
                layer.hide()

    def place_sprite(self, layer, x, y, sprite):
        key = id(sprite)
        position = self.to_parent(x - sprite.width / 2.0, y - sprite.height / 2.0)
        if layer.visible is False or getattr(layer, 'sprite_key', None) != key:
            layer.sprite_key = key
            self.bump('fish_upload')
            layer.upload(sprite, *position)
        else:
            self.bump('fish_move')
            layer.move(*position)
        layer.show()

    def bump(self, name, amount=1):
        self.counters[name] = self.counters.get(name, 0) + amount

    def paint_hook(self, now):
        layer = self.layers['hook']
        bobber = self.round.bobber
        fight = self.round.fight
        if bobber is None:
            layer.hide()
            return
        frame = self.hook_frame(now, bobber, fight)
        layer.upload(frame, *self.to_parent(bobber[0] - HOOK_BOX / 2.0, bobber[1] - HOOK_BOX / 2.0))

    def hook_frame(self, now, bobber, fight):
        frame = Image.new('RGBA', (HOOK_BOX, HOOK_BOX), (0, 0, 0, 0))
        center = HOOK_BOX / 2.0
        for kind, point, started, seconds in self.effects:
            ratio = rules.clamp((now - started) / max(1e-3, seconds), 0.0, 1.0)
            offset = (point[0] - bobber[0] + center, point[1] - bobber[1] + center)
            if kind == 'ripple':
                for index in range(2):
                    phase = rules.clamp(ratio - index * 0.25, 0.0, 1.0)
                    if phase <= 0:
                        continue
                    ring = art.ripple(8 + phase * 54, 190 * (1 - phase))
                    # paste 会自己裁掉越界部分，alpha_composite 会直接抛 ValueError
                    frame.paste(ring, (int(offset[0] - ring.width / 2),
                                       int(offset[1] - ring.height / 2)), ring)
            elif kind == 'splash':
                splash = art.splash(int(60 + 60 * ratio))
                splash.putalpha(splash.getchannel('A').point(lambda value: int(value * (1 - ratio))))
                frame.paste(splash, (int(offset[0] - splash.width / 2),
                                     int(offset[1] - splash.height / 2)), splash)
        flash = 0.0
        if fight is not None:
            flash = max(fight.pulse(now), fight.feedback_strength(now) if fight.feedback == 'click' else 0.0)
        sink = fight.sink if (fight is not None and fight.species == rules.LAZY) else 0.0
        shake = 0.0
        if fight is not None and self.round.state == rules.FIGHT:
            shake = math.sin(now * 26.0) * (3.0 if fight.species == rules.COMMON else 1.5)
        bobber_image = art.bobber(flash)
        position = (int(center - bobber_image.width / 2.0 + shake),
                    int(center - bobber_image.height / 2.0 + sink))
        frame.alpha_composite(bobber_image, position)
        return frame

    def paint_arrow(self, now):
        layer = self.layers['arrow']
        fight = self.round.fight
        direction = fight.arrow_at(now) if fight is not None else None
        if direction is None or self.round.state != rules.FIGHT:
            layer.hide()
            return
        progress = fight.arrow_progress(now)
        fish = self.stage.fishes.get(self.hooked) if self.hooked else None
        if fish is not None:
            position = (fish.x, fish.y)
            half = fish.half_extent
        else:
            position = self.round.bobber or (self.width / 2.0, self.scene.water_y + 60.0)
            half = FISH_SIZE * 0.34
        frame = art.arrow(direction, ARROW_BOX, progress=progress,
                          hot=fight.feedback == 'segment')
        x = position[0] - ARROW_BOX / 2.0
        y = position[1] - half - ARROW_BOX * 0.72
        layer.upload(frame, *self.to_parent(x, y))

    def tension_pos(self, value):
        x = self.width - TENSION_WIDTH - TENSION_GAP
        y = self.scene.water_y + 26
        return (x, y)

    def paint_tension(self, now):
        fight = self.round.fight
        value = fight.tension if fight is not None else 0.0
        key = (round(value * 100), self.round.state)
        if key == self.tension_key:
            return
        self.tension_key = key
        frame = art.tension_bar(value, TENSION_WIDTH, TENSION_HEIGHT)
        self.layers['tension'].upload(frame, *self.to_parent(*self.tension_pos(value)))

    def paint_toast(self, now):
        layer = self.layers['toast']
        message = self.round.message
        if not message:
            layer.hide()
            self.toast_key = None
            return
        if message == self.toast_key:
            return
        self.toast_key = message
        frame = art.toast(message, self.font)
        x = (self.width - frame.width) / 2.0
        y = self.height - 176.0
        layer.upload(frame, *self.to_parent(x, y))

    # -- 面板（开局图解 / 结算）-------------------------------------------
    def panel_visible(self):
        return self.panel_key in ('guide', 'settlement')

    def upload_panel(self, frame, key):
        """整幅面板只贴一次（1920×1040 的图每帧重贴就别想 60fps 了）。"""
        self.panel_key = key
        self.layers['panel'].upload(frame, *self.to_parent(0, 0))

    def dismiss_panel(self, now):
        """图解：点一下跳过。结算面板不在这里收 —— 它等玩家按 Esc。"""
        if self.panel_key == 'guide':
            self.panel_key = None
            self.layers['panel'].hide()
            diag.log('fishing: 图解已跳过')

    def build_settlement(self, now):
        view = self.round.view(now)
        lines = view['settlement'] or [f'用时 {view["clock"]}', f'钓到 {view["caught"]} 条']
        self.settlement = scene_module.settlement_panel(self.width, self.height, lines)
        self.upload_panel(self.settlement, 'settlement')

    # -- 给工具条的一帧 ----------------------------------------------------
    def snapshot(self, now):
        view = self.round.view(now)
        view['hidden'] = self.hidden
        view['fish_left'] = len(self.stage)
        view['frame_ms'] = self.last_frame_ms
        return view

    def perf(self):
        """最近若干帧的耗时分布（avg / p95 / max）+ 各绘制步骤的平均耗时。"""
        if not self.frame_samples:
            return {}
        samples = sorted(self.frame_samples)
        count = len(samples)
        steps = {}
        for name, (total, calls) in self.steps.items():
            if calls:
                steps[name] = total / calls * 1000.0
        self.steps = {}
        counters = dict(self.counters)
        self.counters = {}
        return {
            'frames': self.frames,
            'first': self.first_frame_ms or 0.0,
            'state': self.round.state if self.round else '?',
            'avg': sum(samples) / count,
            'p95': samples[min(count - 1, int(count * 0.95))],
            'max': samples[-1],
            'slow': self.slow_frames,
            'steps': steps,
            'counters': counters,
        }
