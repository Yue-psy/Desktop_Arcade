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
# 泳道里的垂直抖动：不能超过「两条相邻泳道还留得出 COMFORT_GAP」的余量，否则相邻两道
# 的鱼会在竖直方向撞上。band 约 80px 时这里给出 ±7px，够鱼上下游动了。
LANE_SLACK_RATIO = 0.34



def lane_slack(band):
    """一条泳道里鱼能上下偏离中线多少（px）。

    两个上限取小：``band*LANE_SLACK_RATIO``（太自由就不像「分道」了）和
    ``(band-COMFORT_GAP)*0.45``（再大一点，相邻两道的鱼就会在竖直方向够到
    ``COMFORT_GAP`` 以内，白窗又会咬边）。band 比 COMFORT_GAP 还窄时返回 0 ——
    那就老老实实排在行上。
    """
    return max(0.0, min(band * LANE_SLACK_RATIO, (band - COMFORT_GAP) * 0.45))


def spread(count, salt=0.0):
    """把 ``count`` 条鱼在 [0, 1) 上摊开：每个单元一条，单元内偏一个黄金比小数。

    纯随机会聚成一团（v0.2 的老毛病），等距排列又像列队。切单元保证**任意两条鱼的
    间距 ≥ 0.66 个单元宽**（抖动幅度 ±0.17 单元），单元内再抖一下消掉机械感；
    ``salt`` 让不同泳道、不同轴的抖动序列互不相同。
    """
    count = max(1, int(count))
    offsets = []
    for index in range(count):
        wobble = ((index * 0.6180339887498949 + salt) % 1.0 - 0.5) * 0.34
        offsets.append((index + 0.5 + wobble) / count)
    return offsets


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
                 lane_bounds=None, lane_slack_px=0.0):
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
        # 泳道：整片水切成若干条带子，鱼只在自己那条带子的中线附近上下游动。
        # ``lane_slack`` 是中线的上下抖动幅度；0 表示「就排在行上」。
        self.lane = int(lane)
        self.lane_bounds = tuple(lane_bounds) if lane_bounds else None
        self.lane_slack = float(lane_slack_px)
        self.lane_home = ((self.lane_bounds[0] + self.lane_bounds[1]) * 0.5
                          if self.lane_bounds else None)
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
        """这条鱼 y 的合法范围 ``(低, 高)``：泳道抖动区间 ∩ 水面/底边留给鱼身的位置。

        旧版用「泳道上下界各内缩半个鱼身」，遇到「鱼比泳道还高」时会算出 ``低 > 高``，
        兜底的 ``max(top+1, ...)`` 把整条鲨鱼钉死在泳道顶下方 —— 同道的几条鲨鱼 y
        完全相同，横向怎么推都排不开。现在这种挤爆的情况直接**钉在泳道中线**（再被水面/
        底边修正一次），至少上下相邻的道之间仍然差着一整个 band。
        """
        low = water_top + self.half_extent
        high = water_bottom - self.half_extent
        if high < low:
            high = low = (water_top + water_bottom) * 0.5
        if self.lane_home is None or self.lane_slack <= 0.0:
            return low, high
        lane_low = max(low, self.lane_home - self.lane_slack)
        lane_high = min(high, self.lane_home + self.lane_slack)
        if lane_low <= lane_high:
            return lane_low, lane_high
        middle = min(max(self.lane_home, low), high)     # 泳道被水面/底边挤没了
        return middle, middle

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

    泳道：整片水竖着切成 ``rules.LANES`` 条（现在六条），配额按 ``rules.LANE_WEIGHTS``
    分，分完再洗牌 —— 不然「第 1、7、13 条都在最上面」会看得出规律。每条鱼只在自己
    那条带子的中线附近上下游动（幅度见 :func:`lane_slack`），跨道靠白窗排斥兜住
    （见 :meth:`Stage.separate`）。

    出生点**不用纯随机**：纯随机在 51 条时会聚成几坨，开局头两秒全靠排斥硬推开，
    推的过程肉眼可见。做法是把每条泳道横着切成「每条鱼一个格子」，格子顺序用黄金比
    小数错开（不是从左到右排队），格子里再抖 ±17% —— 间距有下界，看起来又不整齐。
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
    # 左右留边按**最大的那条鱼**算：整条泳道用同一套格子，格子宽才有下界。
    margin_x = max(max(canvas / 2.0 for canvas in canvases), max(halves) + 8) + 4
    usable = max(1.0, (right - left) - 2 * margin_x)
    band = max(1.0, (bottom - top) / max(1, rules.LANES))
    slack = lane_slack(band)

    members = {lane: [] for lane in range(rules.LANES)}
    for index in range(count):
        members[lanes[index]].append(index)

    places = [None] * count
    for lane, group in members.items():
        if not group:
            continue
        # 每条泳道整体左右错开一点，五、六条道都不对齐，才不会看出「一行一行」。
        phase = (lane * 0.37) % 1.0
        shares = spread(len(group), salt=phase)
        for order, index in enumerate(group):
            x = left + margin_x + shares[order] * usable
            # 垂直偏移走另一条序列（和 x 的抖动互不相关），同道的鱼才不会排成一条斜线
            offset = ((order * 0.7548776662466927 + phase * 1.7) % 1.0) * 2.0 - 1.0
            places[index] = (x, offset)

    fishes = []
    lane_bounds_of = {lane: (top + band * lane, top + band * (lane + 1))
                      for lane in range(rules.LANES)}
    for index, item in enumerate(items):
        species = schedule[index % len(schedule)]
        variety = varieties[index % len(varieties)]
        lane = lanes[index]
        lane_bounds = lane_bounds_of[lane]
        x, offset = places[index]
        house = Fish(
            identity=item['id'], species=species, x=x, y=(lane_bounds[0] + lane_bounds[1]) * 0.5,
            heading=generator.uniform(-math.pi, math.pi), speed=1.0,
            size=canvases[index], rng=random.Random(generator.getrandbits(30)),
            half_extent=halves[index], variety=variety, lane=lane,
            lane_bounds=lane_bounds, lane_slack_px=slack)
        low, high = house.limits(top, bottom)
        house.y = min(max(house.lane_home + offset * slack, low), high)
        low, high = SPEED.get(species, SPEED['common'])
        house.speed = generator.uniform(low, high) * VARIETY_SPEED.get(variety, 1.0)
        house._velocity()
        house.turn_at = 0.0
        fishes.append(house)
    return Stage(fishes, generator, bounds=water_bounds)
