"""水带里的「鱼」= 真实桌面图标，以及它们被搬动时的每一段动画。

C 方案把红线从「不写坐标」换成了「写了必须百分之百还原」，所以这个模块是
**唯一**决定图标该在哪里的地方，且它是纯算术：不认识 COM、不认识 win32、不写盘。
runner 每帧把 :meth:`Stage.positions` 的结果交给 ``LayoutSession.place`` 去落盘，
状态机本身可以直接单测。

状态一览（每个图标独立走）：

``idle``    容量溢出 → 留在原位，永不参与浮动，也不会被写一次坐标
``float``   在水带格心里浮动（正弦，相位按索引错开，整片不会一起呼吸）
``hooked``  咬钩：从格心飞到钩子（250ms 缓出）
``hold``    挂在钩子上等玩家点够三段；此时抖动幅度是浮动时的 1.5 倍
``home``    钓中：从钩子飞回**快照里的原始坐标**（350ms 缓入）
``shake``   脱杆：原地抖 200ms，然后回到格心继续当鱼
``exit``    本局结束：还留在水里的图标缓缓浮回原位（600ms）
``gone``    已经在原位了，不再产生任何坐标

``suspended``（Tab）是叠在上面的全局开关：一开，所有图标立刻按原位坐标上报，
一关，全部回到各自状态该在的地方。它必须永远可用 —— 这是这套方案能被日常使用的前提。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import layout as layout_module
from . import rules

IDLE = 'idle'
FLOAT = 'float'
HOOKED = 'hooked'
HOLD = 'hold'
HOME = 'home'
SHAKE = 'shake'
EXIT = 'exit'
GONE = 'gone'

HOOK_SECONDS = 0.25
HOME_SECONDS = 0.35
SHAKE_SECONDS = 0.20
EXIT_SECONDS = 0.60

FLOAT_AMPLITUDE = (3.0, 5.0)     # 垂直振幅区间（像素），上限受「行间净空」约束，见下
SIDE_JITTER = 0.0                # 水平抖动幅度：**必须是 0**，见下
STRUGGLE_GAIN = 1.5              # 挣扎时抖动放大
SHAKE_AMPLITUDE = 12.0
ICON_SIZE = 48                   # 图标视觉尺寸，只用来做命中判定

# 振幅上限为什么是 5：Explorer 的格子是 76 × 100（实测），图标框高 52px +
# 1px 间隔 + 最多 36px 的两行文件名 = 89px，行距 100 只留下 **11px** 净空。
# 相邻两行是**相向**浮动的，最坏情况吃掉的净空是 2 × 振幅，所以 2 × 5 = 10 ≤ 11；
# 上限若取 7，则 14 > 11，会把上一行的名字压进下一行图标 3px。
# 这条不是审美，改大之前先看 tests 里 GridSpacingRedLineTests 的断言。

# 水平抖动为什么是 0：文件名最宽正好等于整格宽度（76px，Explorer 按条目宽换行），
# 列距也是 76 —— 横向一点富余都没有，任何左右抖动都会让左右两个文件名互压。
# 「水在推」的观感由垂直浮动 + 相位错开提供，不需要横向位移。


def ease_out(value):
    """缓出：起步快、收尾慢，飞向钩子时看起来像被拽过去。"""
    return 1 - (1 - value) ** 3


def ease_in(value):
    """缓入：起步慢、收尾快，飞回原位时看起来像被吸回去。"""
    return value ** 3


@dataclass
class Fish:
    """一个图标在游戏里的化身。``home`` 是快照里的原始坐标，绝不改写。

    坐标语义全篇统一：``x``/``y``（以及 ``home``/``slot``）都是图标的**左上角**，
    和 Shell ``GetItemPosition`` / ``SelectAndPositionItems`` 一致，写坐标时不用换算。
    画圈、命中判定这类「以图标本体为准」的地方自己加 ``size / 2``。
    """

    identity: str
    name: str
    extension: str
    rarity: float
    tier: str
    color: tuple
    home_x: float
    home_y: float
    slot_x: float
    slot_y: float
    amplitude: float
    speed: float
    phase: float
    size: int = ICON_SIZE
    rect: tuple = ()
    state: str = FLOAT
    since: float = 0.0
    from_x: float = 0.0
    from_y: float = 0.0
    x: float = 0.0
    y: float = 0.0
    hooked: bool = False       # 正在被拉：叠加挣扎抖动

    def __post_init__(self):
        # 进场就是「已经在格心」，不需要一段飞入动画：开局一次 place 直接落位，
        # 玩家看到的是「图标全部沉进水里」，比 48 个图标各飞各的干净得多。
        self.x = self.slot_x
        self.y = self.slot_y
        self.from_x = self.slot_x
        self.from_y = self.slot_y

    def as_mapping(self):
        """交给规则层的纯数据（规则层只认 dict）。"""
        return {
            'identity': self.identity,
            'name': self.name,
            'extension': self.extension,
            'rarity': self.rarity,
            'tier': self.tier,
            'color': self.color,
            'size': self.size,
            'rect': self.rect,
        }

    def hit(self, x, y, pad=0.0):
        """``x``/``y`` 是钩子位置；``self.x``/``self.y`` 是图标**左上角**，
        所以命中框要以图标本体中心为准 —— 否则玩家得瞄准图标的左上角才钓得到。"""
        half = self.size / 2 + pad
        return (abs(x - (self.x + self.size / 2)) <= half
                and abs(y - (self.y + self.size / 2)) <= half)

    # -- 动画 --------------------------------------------------------------
    def float_at(self, now):
        """格心附近的正弦浮动：只做上下。

        横向固定为 0 不是偷懒 —— 文件名最宽等于整格宽（76px），列距也是 76，
        横向没有任何富余，左右抖动会让相邻两个文件名互压。见模块顶部的说明。
        """
        self.x = self.slot_x
        self.y = self.slot_y + self.amplitude * math.sin(self.phase + now * self.speed)

    def advance(self, now, hook=None, suspended=False):
        if self.state in (IDLE, GONE):
            self.x, self.y = self.home_x, self.home_y
            return
        if suspended:
            # Tab 复位：不认当前状态，直接坐在原位。恢复时各状态按自己的进度继续，
            # 所以「切回来」不会把已经钓上来的鱼又拽回水里。
            self.x, self.y = self.home_x, self.home_y
            return
        if self.state == FLOAT:
            self.float_at(now)
        elif self.state == HOOKED:
            if hook is None:
                self.x, self.y = self.slot_x, self.slot_y
                return
            ratio = rules.clamp((now - self.since) / HOOK_SECONDS, 0.0, 1.0)
            eased = ease_out(ratio)
            self.x = self.from_x + (hook[0] - self.from_x) * eased
            self.y = self.from_y + (hook[1] - self.from_y) * eased
        elif self.state == HOLD:
            if hook is not None:
                self.x, self.y = hook
            if self.hooked:
                # 挣扎期间图标跟着抖：幅度比平时浮动大，玩家能看出「这条正在拉」。
                wobble = SHAKE_AMPLITUDE * STRUGGLE_GAIN * 0.5
                self.x += wobble * math.sin(now * 34.0)
                self.y += wobble * math.cos(now * 41.0)
        elif self.state in (HOME, EXIT):
            duration = HOME_SECONDS if self.state == HOME else EXIT_SECONDS
            easing = ease_in if self.state == HOME else (lambda value: value)
            ratio = rules.clamp((now - self.since) / duration, 0.0, 1.0)
            eased = easing(ratio)
            self.x = self.from_x + (self.home_x - self.from_x) * eased
            self.y = self.from_y + (self.home_y - self.from_y) * eased
            if ratio >= 1.0:
                self.state = GONE
                self.x, self.y = self.home_x, self.home_y
        elif self.state == SHAKE:
            ratio = rules.clamp((now - self.since) / SHAKE_SECONDS, 0.0, 1.0)
            swing = math.sin(ratio * math.pi * 6) * (1 - ratio)
            self.x = self.slot_x + SHAKE_AMPLITUDE * swing
            self.y = self.slot_y + SHAKE_AMPLITUDE * 0.5 * abs(swing)
            if ratio >= 1.0:
                self.state = FLOAT
                self.x, self.y = self.slot_x, self.slot_y


@dataclass
class Stage:
    """一池「图标鱼」。"""

    band: layout_module.Band
    fishes: list = field(default_factory=list)
    suspended: bool = False
    degraded: bool = False       # 影子模式：一个坐标都不写
    overflow: list = field(default_factory=list)

    @property
    def by_id(self):
        return {fish.identity: fish for fish in self.fishes}

    def update(self, now, hook=None):
        """推进所有图标；返回**必须写给 Shell 的坐标**（屏幕坐标）。

        ``degraded``（自动排列开着）时一律返回空字典：一个图标都不动，
        玩家看到的是一条空水带 + 钩子，鱼就是原地不动的那些图标。
        """
        if self.degraded:
            return {}
        for fish in self.fishes:
            fish.advance(now, hook, self.suspended)
        return self.positions()

    def positions(self):
        """还没归位的图标的坐标。已经回去的不再写（推回原位没有意义，还会拖慢 Shell）。"""
        if self.degraded:
            return {}
        return {fish.identity: (fish.x, fish.y) for fish in self.fishes if fish.state != GONE}

    @property
    def exiting(self):
        return bool(self.fishes) and all(fish.state in (EXIT, GONE, IDLE) for fish in self.fishes)

    @property
    def settled(self):
        """所有图标都停在原位、且没有动画在跑 —— 可以停止写坐标了。"""
        return all(fish.state in (GONE, IDLE) for fish in self.fishes)

    def remaining(self):
        """还在水里的图标数（结算时用来告诉玩家还剩多少要还原）。"""
        return sum(1 for fish in self.fishes if fish.state in (FLOAT, HOOKED, HOLD, SHAKE))

    def fish_at(self, x, y, pad=0.0):
        """钩子碰到的最近一条鱼；跳过已经回原位/原地的。"""
        best = None
        best_distance = None
        for fish in self.fishes:
            if fish.state not in (FLOAT, HOLD, SHAKE):
                continue
            if not fish.hit(x, y, pad):
                continue
            distance = math.hypot(fish.x - x, fish.y - y)
            if best_distance is None or distance < best_distance:
                best, best_distance = fish, distance
        return best

    def take(self, identity):
        for index, fish in enumerate(self.fishes):
            if fish.identity == identity:
                return self.fishes.pop(index)
        return None

    # -- 事件 --------------------------------------------------------------
    def enter(self, now):
        """开局落位：所有能装下的图标直接坐在格心，等一次 place 把它们搬进水里。"""
        for fish in self.fishes:
            if fish.state == IDLE:
                continue
            fish.state = FLOAT
            fish.since = now
            fish.x, fish.y = fish.slot_x, fish.slot_y

    def catch(self, identity, now):
        """咬钩：从格心飞向钩子。"""
        fish = self.by_id.get(identity)
        if fish is None or fish.state in (IDLE, GONE, HOME):
            return
        fish.state = HOOKED
        fish.since = now
        fish.from_x, fish.from_y = fish.x, fish.y
        fish.hooked = True

    def release(self, identity, now):
        """脱杆：原地抖 200ms，然后继续当鱼（鱼篓不变）。"""
        fish = self.by_id.get(identity)
        if fish is None:
            return
        fish.hooked = False
        if fish.state in (IDLE, GONE):
            return
        fish.state = SHAKE
        fish.since = now
        fish.from_x, fish.from_y = fish.slot_x, fish.slot_y

    def land(self, identity, now, hook=None):
        """钓中：挂在钩子上不动（等玩家看完 1 秒高亮），然后飞回原位。

        这里把「挂住」实现成 HOLD，飞回原位由 :meth:`send_home` 触发，
        两段分开是为了让高亮那一秒图标确实停在钩子上 —— 玩家才知道自己钓到了哪个。
        """
        fish = self.by_id.get(identity)
        if fish is None:
            return
        fish.hooked = False
        if fish.state in (IDLE, GONE):
            return
        fish.state = HOLD
        fish.since = now
        if hook is not None:
            fish.from_x, fish.from_y = hook
        else:
            fish.from_x, fish.from_y = fish.x, fish.y

    def send_home(self, identity, now):
        fish = self.by_id.get(identity)
        if fish is None or fish.state in (IDLE, GONE, HOME):
            return
        fish.state = HOME
        fish.since = now
        fish.from_x, fish.from_y = fish.x, fish.y

    def send_home_all(self, now):
        """一局结束：水里剩下的全部缓缓浮回原位。"""
        for fish in self.fishes:
            if fish.state in (IDLE, GONE, HOME):
                continue
            fish.state = EXIT
            fish.since = now
            fish.from_x, fish.from_y = fish.x, fish.y


def build_stage(items, band, degraded=False, rng=None):
    """由图标快照造一池鱼。

    ``items`` 是 ``[{'id', 'name', 'x', 'y'}]``，``x``/``y`` 是**快照里的原始屏幕坐标**
    （也就是 ``session.baseline``）。名字为空（大概率正在改名）的图标不参与：
    名字决定稀有度与挣扎窗口，读不到名字的条目会让参数在局中跳动。
    """
    import random

    generator = rng if rng is not None else random.Random()
    usable = [item for item in items if (item.get('name') or '').strip()]
    if not usable:
        raise RuntimeError('桌面上没有可用的图标，钓场开不了张。')
    if degraded:
        # 影子模式：图标一个都不动，所以「格心」直接取图标自己的位置 ——
        # 鱼就在玩家眼前那些原地不动的图标上，钩子碰到它们时坐标不用换算。
        placed = {item['id']: (item['x'], item['y']) for item in usable}
        overflow = []
    else:
        placed, overflow = layout_module.assign(usable, band)

    fishes = []
    for index, item in enumerate(sorted(usable, key=lambda row: (int(row['x']), int(row['y'])))):
        slot = placed.get(item['id'])
        if slot is None:
            slot_x, slot_y = item['x'], item['y']
        else:
            slot_x, slot_y = slot
        name = item.get('name') or ''
        rarity = rules.rarity_of(name)
        tier = rules.tier_of(rarity)
        fishes.append(Fish(
            identity=item['id'],
            name=name,
            extension=rules.extension_of(name),
            rarity=rarity,
            tier=tier.name,
            color=tier.color,
            home_x=float(item['x']),
            home_y=float(item['y']),
            slot_x=float(slot_x),
            slot_y=float(slot_y),
            amplitude=generator.uniform(*FLOAT_AMPLITUDE),
            speed=generator.uniform(0.55, 1.15),
            phase=(index % 7) * (math.tau / 7) + generator.uniform(0.0, 0.35),
            state=IDLE if item['id'] in overflow else FLOAT,
        ))
    return Stage(band=band, fishes=fishes, degraded=degraded, overflow=overflow)
