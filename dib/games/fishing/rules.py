"""钓鱼玩法的纯规则层：稀有度、鱼种抽取、窗口时长、计分、结算文案与回合状态机。

这个模块**刻意不导入 win32 / tkinter / PIL，也不读写任何文件**：
所有东西都是纯函数或纯内存状态转移，因此可以在没有桌面会话的机器上完整单测
（见 ``tests/test_fishing_rules.py``）。运行期的一切副作用（画窗口、读光标、
取缩略图）都在 :mod:`dib.games.fishing.overlay` / :mod:`dib.games.fishing.runner` 里。

一局的状态机（产品需求第 7.1 节，乱序或漏转移都是 bug）::

    待抛竿 --按下左键--> 蓄力中          开始蓄力，显示力度弧
    蓄力中 --松手------> 下沉            按蓄力换算落点，钩子从落点下沉
    蓄力中 --退回起点20px--> 待抛竿       取消，不消耗
    下沉   --碰到鱼影--> 挣扎            生成 N 段挣扎窗口
    下沉   --到底3秒无鱼--> 待抛竿        自动收线，不影响鱼篓
    挣扎   --某段窗口内点击--> 挣扎       该段通过，段数减一
    挣扎   --某段窗口内未点击--> 待抛竿   脱钩，鱼影逃走，不计分
    挣扎   --N 段全过--> 待抛竿          收线，鱼篓加一，真图标高亮 1 秒

额外两个终止态（产品文档没写，但必须有，否则「上限」和「单局时长」落不了地）：
鱼篓达到上限时立刻 ``closed`` 并结算；到 180 秒时同样 ``closed`` 并结算。
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

# --------------------------------------------------------------------------- 稀有度表
# 键是**小写**扩展名，查表前统一转成小写（大小写不敏感）。
# 语义注意：这里的数值是「稀有感」的权重，不是概率。数值越大 →
#   ① 抽取权重越高（.lnk 满地都是，.zip 少见）；
#   ② 挣扎窗口越短（600 - rarity*400 毫秒），越难收杆。
# 于是「最常见的 .lnk」同时是「最难抓住的垃圾鱼」：出现得多，但每次都很滑溜。
RARITY = {
    # 文档类：随处可见，最不值钱，也最好抓
    '.txt': 0.0, '.md': 0.0, '.rtf': 0.0, '.log': 0.0,
    # 压缩包 / 安装包：中等
    '.zip': 0.2, '.rar': 0.2, '.7z': 0.2, '.tar': 0.2, '.gz': 0.2,
    '.exe': 0.2, '.msi': 0.2,
    # 快捷方式：最常见也最容易钓到的「塑料垃圾」，按需求给 0.6
    '.lnk': 0.6,
}
# 目录、无扩展名、以及一切没列出的后缀。
DEFAULT_RARITY = 0.3

# 权重换算：把 0–0.6 的稀有度摊到 1.0–6.4 的正权重。
# 不能直接把 rarity 当权重用 —— '.txt' 的 0.0 会让文档类永远抽不到。
WEIGHT_FLOOR = 1.0
WEIGHT_SPAN = 9.0

# 单段挣扎窗口：600ms 基数，按稀有度递减 400ms。
WINDOW_BASE_MS = 600.0
WINDOW_RARITY_MS = 400.0

# --------------------------------------------------------------------------- 参数与合法范围
# 参数表（产品需求第 7.2 节）。第二、三项是**合法范围**，超出即拒绝启动，
# 宁可启动就抛错，也不要跑出一个「窗口 30ms 根本点不中」的局。
LIMITS = {
    'water_height': (80, 160),
    'charge_min': (0.3, 4.0),
    'charge_max': (0.3, 4.0),
    'struggle_segments': (2, 5),
    'window_base_ms': (200, 600),
    'round_seconds': (120, 300),
    'basket_limit': (5, 12),
}


@dataclass(frozen=True)
class Settings:
    """一款玩法的可调参数，默认值就是当前需求表的取值。"""

    water_height: int = 120
    charge_min: float = 0.5           # 短于这个时长的蓄力算「太轻」，直接取消
    charge_max: float = 3.0           # 满蓄力时长，power = 已蓄时长 / charge_max
    struggle_segments: int = 3
    window_base_ms: float = WINDOW_BASE_MS
    round_seconds: int = 180
    basket_limit: int = 8

    def __post_init__(self):
        for field, (low, high) in LIMITS.items():
            value = getattr(self, field)
            if not low <= value <= high:
                raise ValueError(f'钓鱼参数 {field}={value!r} 超出合法范围 {low}–{high}')
        if self.charge_min >= self.charge_max:
            raise ValueError('charge_min 必须小于 charge_max')


SETTINGS = Settings()

# --------------------------------------------------------------------------- 运行常量
CANCEL_RADIUS = 20.0        # 蓄力中退回起点这个半径内即取消（产品需求：20px）
SINK_SECONDS = 1.2          # 钩子从水面沉到水底的时间
BOTTOM_WAIT = 3.0           # 到底后仍无鱼，等这么久自动收线
HIGHLIGHT_SECONDS = 1.0     # 钓到后真图标高亮 1 秒（只画高亮，绝不动坐标）
TOAST_SECONDS = 1.6         # 提示文字停留时长
DROP_MIN = 60.0             # 最小抛竿距离
DROP_MAX = 420.0            # 最大抛竿距离

# --------------------------------------------------------------------------- 状态常量
READY = 'ready'
CHARGING = 'charging'
SINKING = 'sinking'
STRUGGLE = 'struggle'
CLOSED = 'closed'

STATE_LABELS = {
    READY: '待抛竿',
    CHARGING: '蓄力中',
    SINKING: '下沉',
    STRUGGLE: '挣扎',
    CLOSED: '本局结束',
}


# --------------------------------------------------------------------------- 纯函数
def clamp(value, low, high):
    """把 *value* 夹到 ``[low, high]``。"""
    return max(low, min(high, value))


def extension_of(display_name):
    """从显示名里取出 ``.小写扩展名``；目录、无扩展名、隐藏文件都返回空串。

    只做字符串处理、不碰文件系统：显示名是 Shell 快照，不是路径。
    """
    name = (display_name or '').strip()
    if not name:
        return ''
    head, dot, tail = name.rpartition('.')
    if not dot or not head or not tail:
        return ''  # '我的文档' / '.gitignore' / '结尾是点.'
    if any(character in tail for character in '\\/:*?"<>|'):
        return ''  # 名字里带路径分隔符，不当作扩展名
    return '.' + tail.lower()


def rarity_of(display_name):
    """按显示名的扩展名取稀有度；查不到就用默认值（目录/无扩展名/其它）。"""
    return RARITY.get(extension_of(display_name), DEFAULT_RARITY)


def weight_of(rarity):
    """稀有度 → 抽取权重。保证单调递增且永远为正。"""
    return WEIGHT_FLOOR + WEIGHT_SPAN * clamp(float(rarity), 0.0, 1.0)


def window_ms(rarity, base_ms=WINDOW_BASE_MS):
    """单段挣扎窗口时长（毫秒）：``base - rarity*400``，夹在 200–600 之间。

    ``.lnk``(0.6) → 360ms、``.zip``(0.2) → 520ms、``.txt``(0) → 600ms。
    稀有鱼窗口更短，更易脱钩。
    """
    low, high = LIMITS['window_base_ms']
    value = float(base_ms) - float(rarity) * WINDOW_RARITY_MS
    return clamp(value, low, high)


# 鱼的分级只看稀有度，颜色是绘制用的纯色块（极简扁平，零图片素材）。
@dataclass(frozen=True)
class Tier:
    low: float
    name: str
    color: tuple


TIERS = (
    Tier(0.0, '青鳞鱼', (126, 226, 255)),
    Tier(0.2, '银鳞鱼', (188, 208, 255)),
    Tier(0.5, '闪鳞鱼', (255, 226, 150)),
)


def tier_of(rarity):
    """稀有度 → 鱼的分级（越滑溜的鱼颜色越亮，方便玩家判断要不要下杆）。"""
    value = clamp(float(rarity), 0.0, 1.0)
    chosen = TIERS[0]
    for tier in TIERS:
        if value >= tier.low:
            chosen = tier
    return chosen


def score_of(rarity):
    """一条鱼的得分：越难抓的鱼分值越高（``.txt`` 1 分 … ``.lnk`` 7 分）。"""
    return 1 + int(round(clamp(float(rarity), 0.0, 1.0) * 10))


def pick_index(weights, roll):
    """按权重抽一个下标；*roll* 是 ``[0, 1)`` 的随机数（显式传入，便于单测）。

    权重和为零时回落第一个下标，避免除零。
    """
    weights = [max(0.0, float(weight)) for weight in weights]
    total = sum(weights)
    if total <= 0:
        return 0
    target = clamp(float(roll), 0.0, 0.999999) * total
    running = 0.0
    for index, weight in enumerate(weights):
        running += weight
        if target < running:
            return index
    return len(weights) - 1


def pick_fish(candidates, rng=None):
    """从 ``[{'rarity': ...}, ...]`` 里按稀有度权重抽一条鱼；空集合返回 ``None``。"""
    candidates = list(candidates)
    if not candidates:
        return None
    generator = rng if rng is not None else random
    weights = [weight_of(item.get('rarity', DEFAULT_RARITY)) for item in candidates]
    return candidates[pick_index(weights, generator.random())]


def cast_target(origin, pointer, power, arena, min_distance=DROP_MIN,
                max_distance=DROP_MAX, margin=10.0):
    """把「蓄力 + 拖拽方向」换算成落点（水面上的点，y 恒为水面）。

    规则：方向取拖拽的水平分量（往右拖就往右抛，往左拖就往左抛），
    距离由蓄力比例在 ``min_distance``–``max_distance`` 之间插值，再夹进水带里。
    """
    left, top, right, bottom = arena
    power = clamp(float(power), 0.0, 1.0)
    dx = float(pointer[0]) - float(origin[0])
    direction = 1.0 if dx >= 0 else -1.0
    distance = min_distance + (max_distance - min_distance) * power
    x = float(origin[0]) + direction * distance
    low, high = left + margin, right - margin
    if low > high:
        low, high = left, right
    return (clamp(x, low, high), float(top))


def clock_text(seconds):
    """秒数 → ``mm:ss``。"""
    seconds = max(0, int(seconds))
    minutes, rest = divmod(seconds, 60)
    return f'{minutes:02d}:{rest:02d}'


def settlement_lines(basket, score, casts, misses):
    """结算文案（纯文本，面板与日志共用）。"""
    if not basket:
        return [
            '这一局空手而归。',
            f'抛竿 {casts} 次，一条都没带回来。',
        ]
    best = max(basket, key=lambda item: item.get('rarity', DEFAULT_RARITY))
    name = best.get('tier') or '鱼'
    extension = best.get('extension') or '无扩展名'
    return [
        f'钓到 {len(basket)} 条鱼，得分 {score}。',
        f'最大的一条：{name}（{extension}）',
        f'抛竿 {casts} 次，脱钩 {misses} 次。',
    ]


# --------------------------------------------------------------------------- 状态机
class FishingRound:
    """一局钓鱼的全部状态。纯内存，可测；外部只需要喂时间和鼠标事件。

    ``arena`` 是水带矩形 ``(left, top, right, bottom)``（调用方坐标系）。
    鱼的几何在 :mod:`dib.games.fishing.stage` 里算，这里只接受一个 dict，
    因此规则层不认识 stage，也不会反向依赖绘制代码。
    """

    def __init__(self, arena, settings=SETTINGS, rng=None):
        self.arena = tuple(int(value) for value in arena)
        self.settings = settings
        self.rng = rng if rng is not None else random.Random()
        self.state = READY
        self.started = None
        self.ends_at = None
        self.finished = False
        self.last_now = None
        # 蓄力
        self.charge_started = None
        self.charge_origin = None
        self.charge_armed = False      # 指针离开过起点后才允许「退回起点取消」
        self.power = 0.0
        self.pointer = None
        # 钩子
        left, top, right, bottom = self.arena
        self.surface_y = float(top)
        self.sink_speed = max(1.0, float(bottom - top) / SINK_SECONDS)
        self.hook = None
        self.bottom_wait_until = None
        # 挣扎
        self.fish = None
        self.windows = []              # [(开窗时刻, 关窗时刻)]，绝对时间，预排
        self.settled = []              # 每段是否已结算，保证一段只结算一次
        self.segment = 0
        # 战果
        self.basket = []
        self.score = 0
        self.casts = 0
        self.catches = 0
        self.misses = 0
        self.highlight = None          # 钓到的那条鱼 + until，只用于画 1 秒高亮
        self.message = ''
        self.message_until = 0.0
        self.paused_at = None          # Tab 暂停：非 None 时一切时间冻结

    # -- 生命周期 ---------------------------------------------------------
    def start(self, now):
        self.started = now
        self.ends_at = now + self.settings.round_seconds
        self.finished = False
        self.last_now = now
        return ()

    def close(self, now):
        """结束本局（窗口关闭时调用）。"""
        self.state = CLOSED
        self.finished = True
        self.hook = None
        self.bottom_wait_until = None
        self._say('本局结束', now, 20.0)
        return ('closed',)

    # -- 鼠标事件 ---------------------------------------------------------
    def press(self, x, y, now):
        """左键按下。**只在开着的窗口内结算，且每段只结算一次** —— 见 F-04。"""
        self.pointer = (float(x), float(y))
        if self.state == READY:
            self.state = CHARGING
            self.charge_started = now
            self.charge_origin = (float(x), float(y))
            self.charge_armed = False
            self.power = 0.0
            return ('begin_charge',)
        if self.state == STRUGGLE:
            return self._settle(now)
        return ()

    def drag(self, x, y, now):
        """指针移动：蓄力中退回起点 20px 内即取消（产品需求 7.1）。"""
        self.pointer = (float(x), float(y))
        if self.state != CHARGING or self.charge_origin is None:
            return ()
        distance = math.hypot(x - self.charge_origin[0], y - self.charge_origin[1])
        if not self.charge_armed:
            # 刚按下时指针就在起点上，必须先离开过才谈得上「退回」。
            if distance > CANCEL_RADIUS:
                self.charge_armed = True
            return ()
        if distance <= CANCEL_RADIUS:
            self._reset_charge()
            self._say('已回到起点，抛竿取消', now)
            return ('cancel',)
        return ()

    def release(self, x, y, now):
        """左键松开：够力就抛竿，太轻或退回起点则取消（不消耗任何东西）。"""
        self.pointer = (float(x), float(y))
        if self.state != CHARGING:
            return ()
        origin = self.charge_origin
        elapsed = max(0.0, now - (self.charge_started if self.charge_started is not None else now))
        distance = math.hypot(x - origin[0], y - origin[1]) if origin else 0.0
        power = clamp(elapsed / self.settings.charge_max, 0.0, 1.0)
        self.power = power
        self._reset_charge()
        if distance <= CANCEL_RADIUS:
            self._say('已取消抛竿', now)
            return ('cancel',)
        if elapsed < self.settings.charge_min:
            self._say('蓄力不足，按住久一点', now)
            return ('weak',)
        target = cast_target(origin, (x, y), power, self.arena)
        self.state = SINKING
        self.hook = (target[0], self.surface_y)
        self.bottom_wait_until = None
        self.casts += 1
        self._say('抛竿', now, 0.8)
        return ('cast',)

    # -- 暂停 / 恢复（Tab） ------------------------------------------------
    def pause(self, now):
        """冻结一切计时。Tab 把桌面还给你时调用，回来还能接着钓。"""
        if self.paused_at is not None or self.state == CLOSED:
            return
        self.paused_at = now
        self.last_now = now

    def resume(self, now):
        """恢复：把所有**绝对时间**整体平移暂停时长，剩余时间一秒不少。

        蓄力、下沉、挣扎窗口、单局截止、高亮、提示，全部按绝对时刻计算，
        所以只要统一平移，就不需要在下沉到一半时记住「沉了多少」。
        """
        if self.paused_at is None:
            return
        shift = max(0.0, now - self.paused_at)
        self.paused_at = None
        if self.started is not None:
            self.started += shift
        if self.ends_at is not None:
            self.ends_at += shift
        if self.charge_started is not None:
            self.charge_started += shift
        if self.bottom_wait_until is not None:
            self.bottom_wait_until += shift
        self.windows = [(opened + shift, closing + shift) for opened, closing in self.windows]
        if self.highlight is not None:
            self.highlight['until'] = self.highlight.get('until', 0.0) + shift
        self.message_until += shift
        self.last_now = now

    # -- 每帧推进 ---------------------------------------------------------
    def update(self, now):
        """推进时间：蓄力进度、钩子下沉、挣扎窗口过期、单局计时。"""
        if self.paused_at is not None:
            # 暂停期间不接受时间推进：光标还能动，但钩子、计时、窗口一概不动。
            self.last_now = now
            return ()
        previous = self.last_now if self.last_now is not None else now
        # 不夹 dt：卡顿/锁屏回来后钩子该直接沉到底，而不是慢慢补帧。
        dt = max(0.0, now - previous)
        self.last_now = now
        events = []
        if self.state == CLOSED:
            self._expire_message(now)
            return ()
        if self.state == CHARGING:
            started = self.charge_started if self.charge_started is not None else now
            elapsed = max(0.0, now - started)
            self.power = clamp(elapsed / self.settings.charge_max, 0.0, 1.0)
        elif self.state == SINKING and self.hook is not None:
            x, y = self.hook
            bottom = float(self.arena[3])
            y = min(bottom, y + self.sink_speed * dt)
            self.hook = (x, y)
            if y >= bottom - 0.5:
                if self.bottom_wait_until is None:
                    self.bottom_wait_until = now + BOTTOM_WAIT
                elif now >= self.bottom_wait_until:
                    self._retrieve()
                    self._say('没鱼上钩，收线', now)
                    events.append('empty')
        elif self.state == STRUGGLE and self.segment < len(self.windows):
            if not self.settled[self.segment] and now >= self.windows[self.segment][1]:
                self._escape(now)
                events.append('miss')
        if self.ends_at is not None and not self.finished and now >= self.ends_at:
            self.state = CLOSED
            self.finished = True
            self.hook = None
            self.bottom_wait_until = None
            self._say('时间到', now, 20.0)
            events.append('timeout')
        self._expire_message(now)
        return tuple(events)

    # -- 咬钩与结算 -------------------------------------------------------
    def bite(self, fish, now):
        """钩子碰到鱼影：预排 N 段互不重叠的挣扎窗口，每段只结算一次。"""
        if self.state != SINKING:
            return ()
        segments = int(clamp(self.settings.struggle_segments, *LIMITS['struggle_segments']))
        duration = window_ms(fish.get('rarity', DEFAULT_RARITY), self.settings.window_base_ms) / 1000.0
        self.state = STRUGGLE
        self.fish = dict(fish)
        # 窗口在咬钩瞬间就把「开窗/关窗时刻」全部排死：连点时后面几段还没开窗，
        # 于是连点 10 次也只可能结算当前这一段（F-04 就是这么保证的）。
        self.windows = [(now + index * duration, now + (index + 1) * duration)
                        for index in range(segments)]
        self.settled = [False] * segments
        self.segment = 0
        self.bottom_wait_until = None
        self._say('咬钩！在圈内点击', now)
        return ('bite',)

    def _settle(self, now):
        if self.segment >= len(self.windows) or self.settled[self.segment]:
            return ()
        opened, closing = self.windows[self.segment]
        if not opened <= now < closing:
            # 太早（下一段还没开窗）或太晚（已经过窗口，交给 update 判脱钩）：不结算。
            return ()
        self.settled[self.segment] = True
        self.segment += 1
        if self.segment < len(self.windows):
            self._say(f'{self.segment}/{len(self.windows)}', now, 0.5)
            return ('pass',)
        return self._land(now)

    def _land(self, now):
        """三段全过：收线、鱼篓加一、真图标高亮 1 秒（只画高亮，不动坐标）。"""
        fish = dict(self.fish or {})
        self.state = READY
        self.hook = None
        self.bottom_wait_until = None
        self.fish = None
        self.windows = []
        self.settled = []
        self.segment = 0
        self.basket.append(fish)
        self.score += score_of(fish.get('rarity', DEFAULT_RARITY))
        self.catches += 1
        self.highlight = {**fish, 'until': now + HIGHLIGHT_SECONDS}
        name = fish.get('tier') or '鱼'
        events = ['catch']
        if len(self.basket) >= self.settings.basket_limit:
            self.state = CLOSED
            self.finished = True
            self._say('鱼篓满了，本局结束', now, 20.0)
            events.append('full')
        else:
            self._say(f'钓到{name}！', now)
        return tuple(events)

    def _escape(self, now):
        """窗口内没点：脱钩，鱼影逃走，鱼篓不变。"""
        fish = self.fish or {}
        self.state = READY
        self.hook = None
        self.bottom_wait_until = None
        self.fish = None
        self.windows = []
        self.settled = []
        self.segment = 0
        self.misses += 1
        name = fish.get('tier') or '鱼'
        self._say(f'{name}脱钩跑掉了', now)
        return ('miss',)

    def _retrieve(self):
        self.state = READY
        self.hook = None
        self.bottom_wait_until = None

    def cancel(self, now):
        """Esc / 收起水带：把正在进行的动作干净地收掉。"""
        if self.state == CHARGING:
            self._reset_charge()
            self._say('已取消抛竿', now)
            return ('cancel',)
        if self.state in (SINKING, STRUGGLE):
            self._retrieve()
            self.fish = None
            self.windows = []
            self.settled = []
            self.segment = 0
            self._say('收线', now)
            return ('retrieve',)
        return ()

    # -- 只读视图 ---------------------------------------------------------
    def view(self, now):
        """给 Tk 工具条用的一帧不可变数据（字典，调用方只读）。"""
        remaining = 0
        if self.ends_at is not None:
            remaining = max(0, int(math.ceil(self.ends_at - now)))
        return {
            'state': self.state,
            'label': STATE_LABELS.get(self.state, self.state),
            'remaining': remaining,
            'clock': clock_text(remaining),
            'basket': len(self.basket),
            'limit': self.settings.basket_limit,
            'score': self.score,
            'casts': self.casts,
            'catches': self.catches,
            'misses': self.misses,
            'segment': self.segment,
            'segments': len(self.windows),
            'message': self.message,
            'finished': self.finished,
        }

    def settlement(self):
        return settlement_lines(self.basket, self.score, self.casts, self.misses)

    # -- 内部 -------------------------------------------------------------
    def _reset_charge(self):
        self.state = READY
        self.charge_started = None
        self.charge_origin = None
        self.charge_armed = False
        self.power = 0.0

    def _say(self, text, now, seconds=TOAST_SECONDS):
        self.message = text
        self.message_until = now + seconds

    def _expire_message(self, now):
        if self.message and now >= self.message_until:
            self.message = ''
