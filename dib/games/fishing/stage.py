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

from . import rules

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

# 白窗排斥：任意两条鱼的**白窗**（48px 图标 + 白边）不许重叠 —— 图标被别的鱼身压住
# 一半，那个文件就认不出来了，这比「鱼可以随便叠」重要。
WINDOW_RADIUS = rules.WINDOW / 2.0 + 2.0
MIN_GAP = WINDOW_RADIUS * 2.0        # 两个白窗中心的最小距离（含 4px 余量）
# 排斥实际瞄的距离：比「刚好不叠」再多 8px。只按 MIN_GAP 推，稳定下来两条鱼就是
# 「差 2px 挨着」—— 数值上不重叠，截图上还是一排白圈贴着，看着仍然像压住了。
COMFORT_GAP = MIN_GAP + 8.0
SEPARATION = 0.62        # 每轮最多消掉这么多重叠比例（一轮推完会肉眼可见地抖）
SEPARATION_ROUNDS = 3    # 每帧三轮：(1-0.62)^3 = 5.5%，残差压到 1px 以内
# 泳道是**游动偏好**，不是硬夹子。上一版把鱼硬夹在自己那条带子里，于是 51 条鱼被压成
# 六条横带、下半屏经常空着；现在只给一个「软回位」：超出自由区之后慢慢往回飘。
LANE_SOFT_RATIO = 0.55   # 自由区半径（占一条泳道高度）：band 80px → ±44px
LANE_PULL = 26.0         # 往回飘的速度上限（px/s）—— 慢到看不出来是「被拽回去」
# 纵深：每条鱼一个 depth ∈ [0,1]（1 = 最靠近镜头），出生按低差异序列摊开，
# 之后用一条 40~130 秒的正弦缓慢起伏（横着游的鱼不会突然「前后跳」）。
DEPTH_SWING = (0.05, 0.13)       # 起伏幅度
DEPTH_RATE = (0.05, 0.16)        # 角速度（rad/s）→ 周期 39~126 秒


def lane_slack(band):
    """一条泳道里鱼能自由上下多少（px）—— 超过这个距离才开始往回飘。

    注意这是**软**边界：``separate()`` 才是「白窗不许重叠」的硬保证。所以这里不需要
    保证「相邻两道的自由区不重叠」（那会把鱼重新压成横带），只要自由区比鱼身大一点，
    鱼在自己那条带子里上下游动时不会一直被拽。
    """
    return max(0.0, band * LANE_SOFT_RATIO)


def halton(index, base):
    """第 ``index`` 个 low-discrepancy 采样（``index`` 从 1 起）。"""
    value, fraction = 0.0, 1.0
    index = max(1, int(index))
    while index > 0:
        fraction /= base
        value += fraction * (index % base)
        index //= base
    return value


def _by_y(fish):
    """``separate()`` 的扫描键：按 y 排序后，竖直方向够不着的鱼可以直接跳出。"""
    return fish.y


def _clamp(fish, bounds):
    """推完压回自己的泳道：排斥不能把鱼挤到别的道上去（那会连锁挤压）。"""
    if bounds is None:
        return
    low, high = fish.limits(bounds[1], bounds[3])
    fish.y = min(max(fish.y, low), high)


class Fish:
    """一条鱼。``x``/``y`` 是**鱼身中心**（精灵画在中心上，旋转不会偏心）。"""

    def __init__(self, identity, species, x, y, heading, speed, size, rng,
                 state=SWIM, since=0.0, half_extent=None, variety=None, lane=0,
                 lane_bounds=None, lane_slack_px=0.0, depth=1.0):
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
        # 泳道：整片水切成若干条带子，鱼倾向于在自己那条带子附近上下游动。
        # ``lane_slack`` 是自由区半径 —— **不是硬边界**，只在超出之后施加一个很轻的
        # 回位漂移（见 :meth:`swim`）。0 表示不施加任何偏好。
        self.lane = int(lane)
        self.lane_bounds = tuple(lane_bounds) if lane_bounds else None
        self.lane_slack = float(lane_slack_px)
        self.lane_home = ((self.lane_bounds[0] + self.lane_bounds[1]) * 0.5
                          if self.lane_bounds else None)
        # 纵深：1 = 最靠近镜头。出生位置由 ``build_stage`` 的低差异序列给，之后
        # 沿一条慢正弦起伏（``drift_depth``），不会一帧一跳。
        self.depth_base = float(depth)
        self.depth = float(depth)
        self.depth_swing = rng.uniform(*DEPTH_SWING)
        self.depth_rate = rng.uniform(*DEPTH_RATE)
        self.depth_phase = rng.uniform(0.0, math.tau)
        self.state = state
        self.since = float(since)
        self.rng = rng
        self.turn_at = 0.0
        self.from_x = self.x
        self.from_y = self.y
        self.vx = math.cos(self.heading) * self.speed
        self.vy = math.sin(self.heading) * self.speed
        self.hooked = False
        self.tail_phase = rng.randrange(rules.TAIL_PHASES)

    # -- 视觉 --------------------------------------------------------------
    @property
    def tilt(self):
        """精灵的倾斜角（度，正 = 头朝下）：由竖直速度分量决定，游动时头会跟着摆。"""
        return max(-26.0, min(26.0, math.degrees(math.atan2(self.vy, abs(self.vx) or 1e-6))))

    @property
    def facing_left(self):
        return self.vx < 0

    def limits(self, water_top, water_bottom):
        """这条鱼 y 的合法范围 ``(低, 高)``：水面到水底，各让开半个鱼身。

        v0.3 第二轮**去掉了泳道硬夹**。上一版这里返回「泳道中线 ± lane_slack」，
        于是 51 条鱼被压成六条横带、水面下第一道和底边上那两道还因为鱼比泳道高被
        钉死在中线上（同道的几条鱼 y 完全相同，横向怎么推都排不开）。现在这里只
        管「不许出水线、不许钻到任务栏底下」，泳道降级成 :meth:`swim` 里的一条
        很轻的回位漂移。
        """
        low = water_top + self.half_extent
        high = water_bottom - self.half_extent
        if high < low:
            high = low = (water_top + water_bottom) * 0.5
        return low, high

    def drift_depth(self, now):
        """纵深厚度的缓慢起伏：一条 40~130 秒的正弦，幅度 ±0.05~0.13。

        慢到玩家不会注意到「鱼在前后动」，但足够让同一条鱼在几十秒里换一次纵深档
        （``overlay`` 的绘制顺序跟着它变），整池鱼的前后关系一直在慢慢洗牌。
        """
        self.depth = min(1.0, max(0.0, self.depth_base
                                  + self.depth_swing * math.sin(now * self.depth_rate
                                                                 + self.depth_phase)))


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
        half_w = self.size / 2.0
        low, high = self.limits(top, bottom)
        self.x += math.cos(self.heading) * self.speed * dt
        self.y += math.sin(self.heading) * self.speed * dt
        # 出界回绕：从左边出去就从右边进来（比原地掉头自然，也不会在角落打转）。
        if self.x < left - half_w:
            self.x = right + half_w
        elif self.x > right + half_w:
            self.x = left - half_w
        # 上下是**反射**而不是穿越：鱼不能游出水面，也不能钻进任务栏底下，
        # 也不能跑出自己的泳道（那会撞上隔壁道的鱼）。
        if self.y < low:
            self.y = low
            self.heading = -abs(self.heading)
            self.target_heading = self.heading
        elif self.y > high:
            self.y = high
            self.heading = abs(self.heading)
            self.target_heading = self.heading
        self._velocity()
        self._lane_pull(dt)
        self.y = min(max(self.y, low), high)      # 回位漂移也不许把鱼拽出水/出底

    def _lane_pull(self, dt):
        """泳道的「游动偏好」：离自己那条带子太远时，很轻地往回飘。

        只加在 y 上、不改朝向 —— 改朝向会让鱼像被线牵着走，加一点点竖直漂移看起来
        只是「这条鱼想回自己那片水域」。速度上限 26px/s，比最慢的懒鱼还慢，肉眼
        基本察觉不到，但它保证了 51 条鱼不会全都聚到某个角落去。
        """
        if self.lane_home is None or self.lane_slack <= 0.0:
            return
        drift = self.lane_home - self.y
        if abs(drift) <= self.lane_slack:
            return
        step = min(LANE_PULL, (abs(drift) - self.lane_slack) * 1.6) * dt
        self.y += math.copysign(step, drift)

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

    def __init__(self, fishes, rng=None, bounds=None):
        self.fishes = {fish.identity: fish for fish in fishes}
        self.rng = rng if rng is not None else random.Random()
        # 最近一次已知的可游区域：``separate()`` 单独调用（单测、预热）时也要知道
        # 水面和底边在哪，否则推完的鱼会被夹回一个过期范围。
        self.bounds = tuple(bounds) if bounds else None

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
        self.bounds = tuple(bounds)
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
        for fish in list(self.fishes.values()):
            fish.drift_depth(now)
        self.separate()

    def settle(self, rounds=6):
        """开局先把出生点推到互不咬边，别让玩家看见「头两秒自己挤开」。

        一帧本来就跑三轮，所以这只是把前两秒的活提前做完（每轮约 0.12ms，
        六轮不到 1ms，只在建池时跑一次）。
        """
        for _ in range(max(0, int(rounds))):
            self.separate()

    def separate(self):
        """白窗排斥：任意两条鱼的图标窗口不许重叠。

        **对整片水的鱼两两比较**，不再是「只比同一条泳道」。同道的比较是必要的但不
        充分 —— 相邻两道边界上的两条鱼照样会咬边，而这正是 51 条同屏时看得见的那种压。
        代价靠**按 y 排序后扫一遍**控住：只有竖直距离小于 MIN_GAP 的鱼才可能相撞，
        排序后这些对是相邻的，跳出条件一到就停。50 条鱼每轮约 300 次距离计算。

        每帧跑 ``SEPARATION_ROUNDS`` 轮、每轮只消掉 ``SEPARATION`` 比例的叠压：一轮推完
        会在两条鱼身上来回弹，看起来像在抖。推的方向偏向水平（鱼本来就是横着游的），
        垂直方向只分到一小部分，免得把鱼挤出自己的泳道。
        """
        moving = [fish for fish in self.fishes.values() if fish.state == SWIM]
        if len(moving) < 2:
            return
        limit = COMFORT_GAP
        bounds = self.bounds
        for _ in range(SEPARATION_ROUNDS):
            moving.sort(key=_by_y)
            count = len(moving)
            for index in range(count - 1):
                first = moving[index]
                ceiling = first.y + limit
                for other in range(index + 1, count):
                    second = moving[other]
                    if second.y >= ceiling:     # 已按 y 排序，后面的只会更远
                        break
                    dx = second.x - first.x
                    if dx >= limit or dx <= -limit:
                        continue
                    dy = second.y - first.y
                    distance = math.hypot(dx, dy)
                    if distance >= limit:
                        continue
                    if distance < 1e-3:             # 完全重合：随便给个方向
                        dx, dy, distance = 1.0, 0.0, 1.0
                    overlap = (limit - distance) * SEPARATION
                    nx, ny = dx / distance, dy / distance
                    push_x = nx * overlap * 0.85
                    push_y = ny * overlap * 0.35
                    first.x -= push_x
                    first.y -= push_y
                    second.x += push_x
                    second.y += push_y
                    _clamp(first, bounds)
                    _clamp(second, bounds)
        for fish in moving:
            _clamp(fish, bounds)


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


def _assign_lanes(water_bounds, halves, rng):
    """把每条鱼分到哪条泳道：**大鱼进中间，小鱼靠上下两边**。

    配额还是按 ``rules.LANE_WEIGHTS`` 切（谁分到几条是不变的），但「哪条鱼去哪个
    位置」按体高排：最上面那条泳道被水线吃掉一块垂直空间，最下面那条被工作区底边
    吃掉一块，只有中间几条能上下都用满。以前是纯洗牌，于是经常有鲨鱼（连背鳍 166px）
    落到第一条道上，被水面顶到 y=630，和第二条道的鱼只剩三十来像素的竖直距离 ——
    横向怎么推都补不回来，实测最近的一对卡在 57px，而目标是 66px。

    同体高的鱼之间先洗一次牌，免得「第几条鱼」和泳道出现固定关系。
    """
    count = len(halves)
    order = list(range(count))
    rng.shuffle(order)
    order.sort(key=lambda index: -halves[index])          # 稳定排序：同高的保持洗牌后的次序
    quota = [rules.lane_for(index, count) for index in range(count)]
    top, bottom = water_bounds[1], water_bounds[3]
    band = max(1.0, (bottom - top) / max(1, rules.LANES))
    # 泳道「宽裕度」= 中线到最近一条水界（水线 / 底边）的距离，越大越放得开
    room = {lane: min(top + band * (lane + 0.5) - top,
                      bottom - (top + band * (lane + 0.5)))
            for lane in range(rules.LANES)}
    slots = sorted(quota, key=lambda lane: -room[lane])   # 最宽裕的道排前面
    lanes = [0] * count
    for index, lane in zip(order, slots):
        lanes[index] = lane
    return lanes


def build_stage(items, water_bounds, size, half_extent=None, rng=None, schedule=None,
                varieties=None, sizes=None, halves=None):
    """按图标快照造一池鱼。

    ``items`` 是 ``[{'id', ...}]``（``LayoutSession.begin()`` 的返回值），
    条数就是鱼的数量 —— 所有者要求「鱼的数量 = 桌面图标数量」。
    ``schedule`` 是 :func:`rules.kind_schedule` 的结果（每条鱼是普通鱼还是懒鱼）；
    ``varieties`` 是 :func:`rules.variety_schedule` 的结果（每种鱼长什么样）；
    ``sizes`` 是每条鱼的画布边长（体形倍率 + 拥挤度算出来的），缺省全用 ``size``；
    ``halves`` 是每条鱼**可见部分**的半高（含背鳍），缺省按画布比例估。

    **出生点铺满整个水下矩形，不再按泳道撒点。** 上一版「每条泳道横向切片」正是
    「鱼全挤在上半屏、下面三分之一是空的」的元凶：几条横带把可用高度分完了，带内又
    只有 ±7px 抖动，纵向就只剩几条线。现在用 Halton 低差异序列（x 取 base 2、y 取
    base 3、纵深取 base 5），把 51 条鱼均匀铺满整个矩形 —— 任意一段高度、任意一段
    宽度里的条数都接近平均值；再抖 ±0.6% 消掉格子感。

    泳道降级成**游动偏好**（见 :meth:`Fish._lane_pull`）：``_assign_lanes`` 的配额与
    「大鱼进中间」照旧，但它只决定这条鱼平时爱待在哪一带，不再夹死 y。硬保证只有一个：
    白窗不许重叠（:meth:`Stage.separate`）。
    """
    generator = rng if rng is not None else random.Random()
    items = list(items)
    if not items:
        raise RuntimeError('桌面上没有图标，钓场开不了张。')
    if not schedule:
        schedule = rules.kind_schedule(len(items), generator)
    if not varieties:
        varieties = rules.variety_schedule(items)
    left, top, right, bottom = water_bounds
    count = len(items)
    canvases = [sizes[index] if sizes else size for index in range(count)]
    halves = [halves[index] if halves else (half_extent if half_extent is not None
                                            else canvases[index] * 0.30)
              for index in range(count)]
    lanes = _assign_lanes(water_bounds, halves, generator)
    # 左右留边按**最大的那条鱼**算：整片水用同一套采样点，格子宽才有下界。
    margin_x = max(max(canvas / 2.0 for canvas in canvases), max(halves) + 8) + 4
    usable_x = max(1.0, (right - left) - 2 * margin_x)
    usable_y = max(1.0, bottom - top)
    band = max(1.0, (bottom - top) / max(1, rules.LANES))
    slack = lane_slack(band)

    # 谁先落位也洗一下：否则「第 1 条鱼永远在 (0.50, 0.33)」这种规律会被看出来。
    slots = list(range(count))
    generator.shuffle(slots)

    fishes = []
    lane_bounds_of = {lane: (top + band * lane, top + band * (lane + 1))
                      for lane in range(rules.LANES)}
    # 采样点按「洗过的顺序」分配，但鱼本身仍然按 ``items`` 的次序建 —— 外面（species /
    # variety / sizes 的下标、单测里的 zip）都依赖「第 index 条鱼对应第 index 个图标」。
    places = [None] * count
    for slot, index in enumerate(slots):
        point = slot + 1
        places[index] = (
            left + margin_x + (halton(point, 2) + generator.uniform(-0.004, 0.004)) * usable_x,
            top + (halton(point, 3) + generator.uniform(-0.006, 0.006)) * usable_y,
            min(1.0, max(0.0, halton(point, 5) + generator.uniform(-0.02, 0.02))),
        )
    for index, item in enumerate(items):
        species = schedule[index % len(schedule)]
        variety = varieties[index % len(varieties)]
        lane = lanes[index]
        lane_bounds = lane_bounds_of[lane]
        x, y, depth = places[index]
        house = Fish(
            identity=item['id'], species=species, x=x, y=y,
            heading=generator.uniform(-math.pi, math.pi), speed=1.0,
            size=canvases[index], rng=random.Random(generator.getrandbits(30)),
            half_extent=halves[index], variety=variety, lane=lane,
            lane_bounds=lane_bounds, lane_slack_px=slack, depth=depth)
        low, high = house.limits(top, bottom)
        house.y = min(max(house.y, low), high)
        low, high = SPEED.get(species, SPEED['common'])
        house.speed = generator.uniform(low, high) * VARIETY_SPEED.get(variety, 1.0)
        house._velocity()
        house.turn_at = 0.0
        fishes.append(house)
    pool = Stage(fishes, generator, bounds=water_bounds)
    pool.settle()       # 出生点先自己推到互不咬边，别让玩家看见头两秒硬挤开
    return pool
