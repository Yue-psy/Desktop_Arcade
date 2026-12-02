"""钓场模型：把「图标快照」变成水面上的鱼群（纯数据，无 I/O、无 win32）。

三个必须守住的约定（破了就是白做）：

1. **只在构造时读一次快照**。位置、显示名、扩展名全部来自参数，
   构造完之后这个模块再也不需要桌面 —— 游戏途中用户把图标拖走了，
   大不了鱼影和真实图标错位，**不会有任何坐标写回**。
2. **稀有度用快照里保存的显示名**，不在游戏中重新读名字：
   用户正在给图标改名时，实时读到的名字可能是空串或半截，
   会让稀有度抖动、窗口时长跟着跳。因此名字为空（很可能正在改名）的条目直接跳过。
3. **只在主屏出现**。水带矩形由主显示器的工作区算出来，副屏永远没有水带。
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

from . import rules

MAX_FISH = 12               # 一屏最多这么多鱼影，再多就看不清了
BAND_INSET = 8              # 水带离屏幕边缘的留白
BAND_MIN_PLAY_HEIGHT = 180  # 水带之外至少还要留这么高给图标活动
FLOATING_BALL_GUARD = 56    # 右侧竖带整体内缩，避开贴边悬浮球/贴边工具条
FISH_SIZE_MIN = 20
FISH_SIZE_MAX = 38


@dataclass(frozen=True)
class Band:
    """水带矩形（调用方坐标系）。``placement`` 是 ``bottom`` / ``right`` / ``top``。"""

    left: int
    top: int
    right: int
    bottom: int
    placement: str = 'bottom'

    @property
    def width(self):
        return self.right - self.left

    @property
    def height(self):
        return self.bottom - self.top

    def as_tuple(self):
        return (self.left, self.top, self.right, self.bottom)

    def contains(self, x, y):
        return self.left <= x < self.right and self.top <= y < self.bottom


def water_band(work, height=None, min_play_height=BAND_MIN_PLAY_HEIGHT,
               inset=BAND_INSET, guard=FLOATING_BALL_GUARD):
    """由主显示器**工作区**算出水带矩形。

    为什么用工作区而不是整屏：工作区已经把任务栏扣掉了，水带贴底不会压到任务栏。
    底边放不下时依次降级：右侧竖带（内缩 ``guard`` 避开贴边悬浮球）→ 顶部窄带。
    ``height`` 会被夹进合法范围 80–160。
    """
    left, top, right, bottom = (int(value) for value in work)
    low, high = rules.LIMITS['water_height']
    height = int(rules.clamp(int(height if height is not None else rules.SETTINGS.water_height), low, high))
    usable_width = (right - left) - 2 * inset
    usable_height = (bottom - top) - 2 * inset
    if usable_width < 120 or usable_height < 40:
        raise RuntimeError('主屏工作区太小，放不下钓场水带。请调高分辨率或减少缩放后再试。')
    if usable_height - height >= min_play_height:
        return Band(left + inset, bottom - inset - height, right - inset, bottom - inset, 'bottom')
    if usable_width - height >= guard + 80:
        return Band(right - guard - height, top + inset, right - guard, bottom - inset, 'right')
    shrink = max(40, min(height, usable_height // 2))
    return Band(left + inset, top + inset, right - inset, top + inset + shrink, 'top')


@dataclass
class Fish:
    """一条鱼影。``rect`` 是真实图标的矩形，只用来画 1 秒高亮，绝不写回。"""

    identity: str
    name: str
    extension: str
    rarity: float
    tier: str
    color: tuple
    size: int
    rect: tuple
    home_x: float
    home_y: float
    amplitude: float
    speed: float
    phase: float
    x: float = 0.0
    y: float = 0.0

    def __post_init__(self):
        self.x = self.home_x
        self.y = self.home_y

    def as_mapping(self):
        """交给规则层的纯数据（规则层只认 dict，不认识 Fish 类型）。"""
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
        half = self.size / 2 + pad
        return abs(x - self.x) <= half and abs(y - self.y) <= half


@dataclass
class Pond:
    """一池鱼。位置随 ``update(now)`` 摆动，全部是纯数学。"""

    band: Band
    fishes: list

    def update(self, now):
        for fish in self.fishes:
            fish.y = fish.home_y + fish.amplitude * math.sin(fish.phase + now * fish.speed)
            fish.x = fish.home_x + fish.amplitude * 0.45 * math.cos(
                fish.phase * 1.7 + now * fish.speed * 0.6)

    def fish_at(self, x, y, pad=0.0):
        """返回钩子（含 ``pad`` 半径）碰到的最近一条鱼，没有则 ``None``。"""
        best = None
        best_distance = None
        for fish in self.fishes:
            if not fish.hit(x, y, pad):
                continue
            distance = math.hypot(fish.x - x, fish.y - y)
            if best_distance is None or distance < best_distance:
                best, best_distance = fish, distance
        return best

    def take(self, identity):
        """把一条鱼从池子里拿走（钓到 / 脱钩逃走都用它）。"""
        for index, fish in enumerate(self.fishes):
            if fish.identity == identity:
                return self.fishes.pop(index)
        return None


def build_pond(items, rects, band, rng=None, limit=MAX_FISH):
    """由图标快照与图标矩形造一池鱼。

    ``items`` 是 ``[{'id', 'name', ...}]``（name 已经由调用方在快照阶段填好），
    ``rects`` 是与 ``items`` 等长的矩形列表，读不到的条目为 ``None``。
    """
    generator = rng if rng is not None else random.Random()
    pairs = []
    for item, rect in zip(items, rects):
        if rect is None:
            continue  # 读不到矩形的图标：不画鱼，避免鱼影落在错误的位置
        name = (item.get('name') or '').strip()
        if not name:
            # 名字为空通常意味着用户正在给这个图标改名（或 Shell 没给名字）。
            # 快照阶段就跳过，不在游戏途中重读名字。
            continue
        pairs.append((item, rect))
    if not pairs:
        raise RuntimeError('桌面上没有可用的图标，钓场开不了张。')

    if len(pairs) > limit:
        # 按稀有度权重抽「谁变成鱼」，而不是取前 N 个：桌面按列排序，
        # 取前 N 个会让鱼全挤在左上角；而权重抽样正好落回需求里那条
        # 「rarity 当权重用，.lnk 满地都是」的规则。
        pool = list(pairs)
        weights = [rules.weight_of(rules.rarity_of(item.get('name'))) for item, _ in pool]
        chosen = []
        while pool and len(chosen) < limit:
            index = rules.pick_index(weights, generator.random())
            chosen.append(pool.pop(index))
            weights.pop(index)
        chosen.sort(key=lambda pair: pair[1][0])   # 按横坐标铺开，避免鱼叠在一起
        pairs = chosen

    pad = 14
    fishes = []
    for item, rect in pairs:
        center_x = (rect[0] + rect[2]) / 2
        center_y = (rect[1] + rect[3]) / 2
        extension = rules.extension_of(item.get('name'))
        rarity = rules.rarity_of(item.get('name'))
        tier = rules.tier_of(rarity)
        size = int(rules.clamp((rect[3] - rect[1]) * 0.55, FISH_SIZE_MIN, FISH_SIZE_MAX))
        if band.placement == 'right':
            # 竖带：沿纵向排布，横向落在带中央，鱼看起来是自上而下漂的。
            home_x = band.left + band.width * 0.5
            home_y = rules.clamp(center_y, band.top + pad, band.bottom - pad)
        else:
            home_x = rules.clamp(center_x + generator.uniform(-12.0, 12.0),
                                 band.left + pad, band.right - pad)
            home_y = band.top + band.height * (0.45 + 0.30 * generator.random())
        fishes.append(Fish(
            identity=item['id'],
            name=item['name'],
            extension=extension,
            rarity=rarity,
            tier=tier.name,
            color=tier.color,
            size=size,
            rect=tuple(rect),
            home_x=home_x,
            home_y=home_y,
            amplitude=generator.uniform(3.5, 7.0),
            speed=generator.uniform(0.55, 1.15),
            phase=generator.uniform(0.0, math.tau),
        ))
    return Pond(band=band, fishes=fishes)
