"""水里的鱼：每条鱼 = 一个桌面图标 + 一层可插拔的鱼皮，在水下自由游动。

这个模块只管**运动与状态**，不碰 PIL / win32 / 窗口：坐标是「画面内坐标」
（工作区左上角为 ``(0, 0)``），画精灵由 :mod:`dib.games.fishing.overlay` 负责，
鱼皮由 :mod:`dib.games.fishing.skin` 负责。因此游动逻辑（转向噪声、出界回绕、
不穿水线）可以直接单测。

v0.3 的关键差别：**图标不再被搬动**（Explorer 图标层被藏起来了），所以鱼是真的
在动，而不是「水带格子里的静态图标」。
"""

from __future__ import annotations

import math
import random

SWIM = 'swim'          # 自由游动
HOOKED = 'hooked'      # 咬钩了，正被拽向浮漂
HOLD = 'hold'          # 挂在浮漂上挣扎
ESCAPING = 'escaping'  # 脱钩后逃走
GONE = 'gone'          # 已经上岸（进鱼篓）

HOOK_SECONDS = 0.35
ESCAPE_SECONDS = 0.55

# 速度（像素/秒）：普通鱼快、懒鱼慢（懒鱼本来就该看起来懒得动）。
SPEED = {'common': (78.0, 132.0), 'lazy': (26.0, 46.0)}
# 物种对游速的微调：鲨鱼巡游、河豚几乎飘着，其余中性。只影响观感，不影响难度。
VARIETY_SPEED = {'shark': 1.25, 'grass_carp': 1.0, 'crucian': 0.9, 'carp': 0.95, 'puffer': 0.7}
TURN_RATE = 2.4          # 最大转向角速度（弧度/秒），越大越灵活
TURN_INTERVAL = (0.9, 2.6)
WANDER = 0.85            # 每次换向的最大偏转（弧度）
EDGE_MARGIN = 26.0       # 距水线 / 底边的安全距离


class Fish:
    """一条鱼。``x``/``y`` 是**鱼身中心**（精灵画在中心上，旋转不会偏心）。"""

    def __init__(self, identity, species, x, y, heading, speed, size, rng,
                 state=SWIM, since=0.0, half_extent=None, variety=None):
        self.identity = identity
        self.species = species
        self.variety = variety or 'crucian'
        self.x = float(x)
        self.y = float(y)
        self.heading = float(heading)
        self.target_heading = float(heading)
        self.speed = float(speed)
        self.size = int(size)
        # 鱼身**可见部分**的半高：精灵画布比方块大一圈（留旋转余量），
        # 不能拿画布半高当边界，否则鱼会悬在水线下面老远。
        self.half_extent = float(half_extent if half_extent is not None else size * 0.34)
        self.state = state
        self.since = float(since)
        self.rng = rng
        self.turn_at = 0.0
        self.from_x = self.x
        self.from_y = self.y
        self.vx = math.cos(self.heading) * self.speed
        self.vy = math.sin(self.heading) * self.speed
        self.hooked = False

    # -- 视觉 --------------------------------------------------------------
    @property
    def tilt(self):
        """精灵的倾斜角（度，正 = 头朝下）：由竖直速度分量决定，游动时头会跟着摆。"""
        return max(-26.0, min(26.0, math.degrees(math.atan2(self.vy, abs(self.vx) or 1e-6))))

    @property
    def facing_left(self):
        return self.vx < 0

    # -- 运动 --------------------------------------------------------------
    def swim(self, now, dt, bounds):
        """自由游动：转向噪声 + 出界回绕 + 不穿水线。"""
        if now >= self.turn_at:
            self.turn_at = now + self.rng.uniform(*TURN_INTERVAL)
            if self.rng.random() < 0.18:
                # 偶尔整条掉头：池子里全是朝一个方向游的鱼会很假。
                self.target_heading = self.heading + math.pi + self.rng.uniform(-0.5, 0.5)
            else:
                self.target_heading = self.heading + self.rng.uniform(-WANDER, WANDER)
        self.heading = self._turn_toward(self.heading, self.target_heading, TURN_RATE * dt)
        left, top, right, bottom = bounds
        half = self.half_extent
        top = top + half
        bottom = max(top + 1, bottom - half)
        self.x += math.cos(self.heading) * self.speed * dt
        self.y += math.sin(self.heading) * self.speed * dt
        # 出界回绕：从左边出去就从右边进来（比原地掉头自然，也不会在角落打转）。
        if self.x < left - half:
            self.x = right + half
        elif self.x > right + half:
            self.x = left - half
        # 上下是**反射**而不是穿越：鱼不能游出水面，也不能钻进任务栏底下。
        if self.y < top:
            self.y = top
            self.heading = -abs(self.heading)
            self.target_heading = self.heading
        elif self.y > bottom:
            self.y = bottom
            self.heading = abs(self.heading)
            self.target_heading = self.heading
        self._velocity()

    def _turn_toward(self, current, target, step):
        """把 ``current`` 朝 ``target`` 转最多 ``step`` 弧度（走最短的那一侧）。"""
        delta = (target - current + math.pi) % (2 * math.pi) - math.pi
        if abs(delta) <= step:
            return current + delta
        return current + math.copysign(step, delta)

    def _velocity(self):
        self.vx = math.cos(self.heading) * self.speed
        self.vy = math.sin(self.heading) * self.speed

    def approach(self, point, ratio):
        """被拽向浮漂：``ratio`` 0→1，缓出。"""
        self.x = self.from_x + (point[0] - self.from_x) * ratio
        self.y = self.from_y + (point[1] - self.from_y) * ratio
        self.vx = self.vy = 0.0

    def wobble(self, now):
        """挂在浮漂上的挣扎抖动：幅度比平时大，玩家能看出「这条正在拉」。"""
        self.x += 3.2 * math.sin(now * 27.0)
        self.y += 2.4 * math.cos(now * 33.0)

    def dash(self, now, dt, bounds):
        """脱钩后逃走：短暂提速＋上下乱窜，然后恢复正常游动。"""
        self.heading += math.sin(now * 21.0) * TURN_RATE * dt * 2.0
        self.speed = max(self.speed, 190.0)
        left, top, right, bottom = bounds
        half = self.half_extent
        self.x += math.cos(self.heading) * self.speed * dt
        self.y += math.sin(self.heading) * self.speed * dt
        self.y = min(max(self.y, top + half), bottom - half)
        if self.x < left - half:
            self.x = right + half
        elif self.x > right + half:
            self.x = left - half
        self._velocity()


class Stage:
    """一池鱼。"""

    def __init__(self, fishes, rng=None):
        self.fishes = {fish.identity: fish for fish in fishes}
        self.rng = rng if rng is not None else random.Random()

    def __len__(self):
        return len(self.fishes)

    def __iter__(self):
        return iter(list(self.fishes.values()))

    @property
    def swimming(self):
        return [fish for fish in self.fishes.values() if fish.state == SWIM]

    def nearest(self, point, exclude=()):
        """离 ``point`` 最近的鱼（用来决定哪条鱼咬钩）。"""
        best, best_distance = None, None
        for fish in self.fishes.values():
            if fish.state == GONE or fish.identity in exclude:
                continue
            distance = math.hypot(fish.x - point[0], fish.y - point[1])
            if best_distance is None or distance < best_distance:
                best, best_distance = fish, distance
        return best

    def update(self, now, dt, bounds, bobber=None):
        """推进所有鱼；``bounds`` 是水下可游区域 ``(left, top, right, bottom)``。"""
        for fish in list(self.fishes.values()):
            if fish.state == SWIM:
                fish.swim(now, dt, bounds)
            elif fish.state == HOOKED:
                if bobber is None:
                    fish.state = SWIM
                    continue
                ratio = min(1.0, max(0.0, (now - fish.since) / HOOK_SECONDS))
                fish.approach(bobber, 1.0 - (1.0 - ratio) ** 2)
                if ratio >= 1.0:
                    fish.state = HOLD
                    fish.since = now
            elif fish.state == HOLD:
                if bobber is not None:
                    fish.x, fish.y = bobber
                fish.wobble(now)
            elif fish.state == ESCAPING:
                fish.dash(now, dt, bounds)
                if now - fish.since >= ESCAPE_SECONDS:
                    fish.state = SWIM
                    fish.speed = fish.rng.uniform(*SPEED.get(fish.species, SPEED['common']))

    # -- 事件 --------------------------------------------------------------
    def hook(self, identity, now):
        fish = self.fishes.get(identity)
        if fish is None or fish.state in (GONE, ESCAPING):
            return False
        fish.state = HOOKED
        fish.since = now
        fish.from_x, fish.from_y = fish.x, fish.y
        fish.target_heading = fish.heading
        return True

    def escape(self, identity, now):
        fish = self.fishes.get(identity)
        if fish is None or fish.state == GONE:
            return
        fish.state = ESCAPING
        fish.since = now
        fish.speed = max(fish.speed, 190.0)

    def take(self, identity):
        """上岸：从池子里摘掉（鱼篓 +1）。返回被摘掉的那条。"""
        fish = self.fishes.pop(identity, None)
        if fish is not None:
            fish.state = GONE
        return fish


def build_stage(items, water_bounds, size, half_extent=None, rng=None, schedule=None,
                varieties=None, sizes=None, halves=None):
    """按图标快照造一池鱼。

    ``items`` 是 ``[{'id', ...}]``（``LayoutSession.begin()`` 的返回值），
    条数就是鱼的数量 —— 所有者要求「鱼的数量 = 桌面图标数量」。
    ``schedule`` 是 :func:`rules.kind_schedule` 的结果（每条鱼是普通鱼还是懒鱼）；
    ``varieties`` 是 :func:`rules.variety_schedule` 的结果（每种鱼长什么样）；
    ``sizes`` 是每条鱼的画布边长（体形倍率 + 拥挤度算出来的），缺省全用 ``size``；
    ``halves`` 是每条鱼**可见部分**的半高（含背鳍），缺省按画布比例估。
    """
    from . import rules

    generator = rng if rng is not None else random.Random()
    items = list(items)
    if not items:
        raise RuntimeError('桌面上没有图标，钓场开不了张。')
    if not schedule:
        schedule = rules.kind_schedule(len(items), generator)
    if not varieties:
        varieties = rules.variety_schedule(items)
    left, top, right, bottom = water_bounds
    fishes = []
    for index, item in enumerate(items):
        species = schedule[index % len(schedule)]
        variety = varieties[index % len(varieties)]
        canvas = sizes[index] if sizes else size
        half = halves[index] if halves else (half_extent if half_extent is not None
                                            else canvas * 0.30)
        low, high = SPEED.get(species, SPEED['common'])
        boost = VARIETY_SPEED.get(variety, 1.0)
        margin = half + 8
        x = generator.uniform(left + margin, max(left + margin + 1, right - margin))
        y = generator.uniform(top + margin, max(top + margin + 1, bottom - margin))
        heading = generator.uniform(-math.pi, math.pi)
        fish = Fish(
            identity=item['id'],
            species=species,
            x=x,
            y=y,
            heading=heading,
            speed=generator.uniform(low, high) * boost,
            size=canvas,
            rng=random.Random(generator.getrandbits(30)),
            half_extent=half,
            variety=variety,
        )
        fish.turn_at = 0.0
        fishes.append(fish)
    return Stage(fishes, generator)
