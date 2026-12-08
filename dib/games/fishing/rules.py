"""钓鱼 v0.3 的纯规则层：鱼种、咬钩、挣扎（方向 / 张力 / 连点）、抛竿几何与结算。

这个模块**刻意不导入 win32 / tkinter / PIL，也不读写任何文件**：全部是纯函数或
纯内存状态转移，所以能在没有桌面会话的机器上完整单测（``tests/test_fishing_rules.py``）。
运行期的一切副作用（建窗口、读光标、取缩略图、画像素）都在
:mod:`dib.games.fishing.overlay` / :mod:`dib.games.fishing.runner` 里。

v0.3 与 v2 的规则完全不同（所有者拍板的新玩法）::

    甩杆：点击水线以上任意位置 → 鱼竿转向 → 鱼线抛物线甩出 → 浮漂落水（涟漪）
    咬钩：落水后随机 1.2–2.6s，浮漂抖动 + 涟漪
    普通鱼（约 3/4）：鱼身上出方向箭头（↑↓←→ 之一），显示 1.2s、间隔 0.8s 换下一个
                     玩家按住左键朝**反方向**拖 ≥60px → 记 1 段，满 3 段收杆
                     拖错方向 → 张力 +34%，满 100% 脱钩（鱼逃走）
    懒鱼（约 1/4）：  不挣扎、不出箭头；浮漂脉冲闪 3 次，玩家在浮漂 40px 内
                     连点三次（每点一次浮漂下沉 8px）→ 直接上岸
    收杆成功：拉上岸（0.6s，空中甩尾）→ 战利品卡（1.8s，可点skip）→ 收进鱼篓（0.45s）

「类别」（普通 / 懒鱼）与「物种」（草鱼 / 鲫鱼 / 鲤鱼 / 河豚 / 鲨鱼）是两个正交的轴：
类别决定玩法，物种决定长相、体形和难度（鲨鱼 0.9s / +48%，河豚 1.5s / +25%）。

一条重要的设计取舍：**方向判定只在箭头可见时生效**（显示 1.2s 的那段），箭头之间的
0.8s 空档里拖动既不记分也不罚张力 —— 否则玩家在空档里手一抖就被扣 34%，那不叫难度。
"""

from __future__ import annotations

import math
import random
import zlib

# --------------------------------------------------------------------------- 类别
# 「类别」决定**玩法**：普通鱼拼方向 + 张力，懒鱼连点三下。两类互相正交。
COMMON = 'common'
LAZY = 'lazy'
SPECIES_LABELS = {COMMON: '普通鱼', LAZY: '懒鱼'}
# 普通鱼占 3/4（所有者拍板）：懒鱼是「不用反应」的放松环节，不能比普通鱼多。
COMMON_RATIO = 0.75

# --------------------------------------------------------------------------- 物种（外皮）
# 「物种」决定**长相、体形、难度**，与「类别」正交：懒鱼也可以披任意物种的皮。
# 所有者拍板的权重：草鱼 30% / 鲫鱼 30% / 鲤鱼 20% / 河豚 12% / 鲨鱼 8%。
GRASS_CARP = 'grass_carp'
CRUCIAN = 'crucian'
CARP = 'carp'
PUFFER = 'puffer'
SHARK = 'shark'
VARIETIES = (GRASS_CARP, CRUCIAN, CARP, PUFFER, SHARK)
DEFAULT_VARIETY = CRUCIAN
VARIETY_LABELS = {
    GRASS_CARP: '草鱼', CRUCIAN: '鲫鱼', CARP: '鲤鱼', PUFFER: '河豚', SHARK: '鲨鱼',
}
VARIETY_WEIGHTS = (
    (GRASS_CARP, 30), (CRUCIAN, 30), (CARP, 20), (PUFFER, 12), (SHARK, 8),
)
# 体形倍率（所有者给的映射）：鲨鱼 1.25×、草鱼 1.1×、鲫鱼/鲤鱼 1.0×、河豚 0.9×。
VARIETY_SCALE = {GRASS_CARP: 1.10, CRUCIAN: 1.00, CARP: 1.00, PUFFER: 0.90, SHARK: 1.25}
# 体长 / 体高。所有者最初给的是 3.2 : 2.2 : 2.6 : 2.9 : 1.05，太细长装不进白窗；
# 收了一档但**保留相对差别**（草鱼最长、鲨鱼次之、鲤鱼中等、鲫鱼圆胖、河豚最圆）：
# 这样在游戏尺寸下五种也能一眼分开（实测见 scratch/shots/08-species.png）。
VARIETY_RATIO = {GRASS_CARP: 2.40, CRUCIAN: 1.50, CARP: 1.70, PUFFER: 1.30, SHARK: 2.60}
# 难度只随物种变（数值是所有者拍的）：箭头亮多久 / 拖错一次涨多少张力。
ARROW_SHOW_BY_VARIETY = {SHARK: 0.9, PUFFER: 1.5}
WRONG_TENSION_BY_VARIETY = {SHARK: 0.48, PUFFER: 0.25}
# 摆尾频率（Hz，一个完整来回算一次）。五位物种各不相同：鲨鱼慢悠悠、鲫鱼抖得快，
# 这是「不看颜色也能认出是谁」的第二条线索（第一条是体形 + 独有特征）。
TAIL_HZ = {SHARK: 0.8, CRUCIAN: 2.2, CARP: 1.4, GRASS_CARP: 1.1, PUFFER: 1.6}
# 尾鳍摆动离散成 3 个姿态（左/中/右）：再多张精灵，缓存与预热都会翻倍，而 90px 高的
# 鱼身上 3 帧已经能看出「在摆」，玩家不会去数帧。
TAIL_PHASES = 3


# --------------------------------------------------------------------------- 时间与阈值
BITE_MIN = 1.2              # 咬钩最短等待（秒）
BITE_MAX = 2.6              # 咬钩最长等待
ARROW_SHOW = 1.2            # 一个方向箭头显示多久
ARROW_GAP = 0.8             # 两个箭头之间的空档（此时拖动不判）
ARROW_PERIOD = ARROW_SHOW + ARROW_GAP
SEGMENTS = 3                # 普通鱼需要几段反向拖动
DRAG_MIN = 60.0             # 一段拖动的最小距离（px）
WRONG_TENSION = 0.34         # 拖错一次涨多少张力（34% → 三次脱钩）
LAZY_CLICKS = 3             # 懒鱼要连点几下
LAZY_RADIUS = 40.0          # 连点的有效半径（以浮漂为圆心，px）
LAZY_SINK = 8.0             # 每点一次浮漂下沉多少像素
ROD_TURN_SECONDS = 0.18     # 甩杆的「提竿」预示动作耗时（立绘倾斜 + 上抬 4px）
CAST_FLY_SECONDS = 0.42     # 鱼线抛物线飞行时长
LAND_SECONDS = 0.85         # 挣扎结束后的反馈动画时长（Fight.feedback_until 用）
ESCAPE_SECONDS = 0.55       # 脱钩后鱼逃走的表现时长
BOB_DEPTH = 16.0            # 浮漂停在水线下面多少像素
TOAST_SECONDS = 1.8

DIRECTIONS = ('up', 'down', 'left', 'right')
DIRECTION_VECTORS = {
    'up': (0.0, -1.0),
    'down': (0.0, 1.0),
    'left': (-1.0, 0.0),
    'right': (1.0, 0.0),
}
# 箭头方向上「雪佛龙尖朝上」时对应的旋转角（度，顺时针）—— 画面上用的角度。
ARROW_ANGLE = {'up': 0.0, 'right': 90.0, 'down': 180.0, 'left': 270.0}
# 换方向时的旋转过渡时长：120ms，刚好够眼睛跟上，又不至于慢半拍。
ARROW_TURN_SECONDS = 0.12
# 一个显示窗的最后这么长时间里箭头变红闪一下，提示「马上要换方向了」。
ARROW_WARN = 0.30
OPPOSITE = {'up': 'down', 'down': 'up', 'left': 'right', 'right': 'left'}
ARROW_GLYPH = {'up': '↑', 'down': '↓', 'left': '←', 'right': '→'}

# --------------------------------------------------------------------------- 上鱼展示
# 所有者点名要的「钓鱼成功时刻」。以前鱼一挣扎完就直接飞进鱼篓，没有成就感；
# 现在拆成三段，每段都有明确的时长（这样单测能断言，画面也知道自己在哪一段）：
#
#   拉上岸 0.60s ─ 鱼被拽出水面、在空中甩尾 2–3 次、落到栈桥上（水花 + 水珠）
#   战利品卡 1.80s ─ 屏幕中央浮出一张卡（左：2.2× 鱼身；右：128px 图标 + 体长/重量）
#   收进鱼篓 0.45s ─ 卡片淡出 160ms，鱼沿弧线进篓，鱼篓挤压回弹，计数 +1
SHOW_LAND = 0.60
SHOW_CARD = 1.80
SHOW_PACK = 0.45
SHOW_FADE = 0.16            # 卡片淡出（落在「收进鱼篓」的前 160ms 里）
SHOW_SKIP_AFTER = 0.25      # 卡片浮出多久之后才允许点击跳过（防手滑把卡片秒关）
SHOW_TOTAL = SHOW_LAND + SHOW_CARD + SHOW_PACK
# 展示期间赛道上的其它鱼不该继续咬钩 —— 状态机里靠「不在 WAITING 状态」自然保证，
# 这里只是把意图写成常量，免得以后有人把展示做成 WAITING 上的装饰层。
SHOWCASE_PAUSES_BITES = True

# 体长 cm / 重量 kg 的区间（按物种），由图标 id 的 crc32 决定落点 —— 同一条鱼
# 每次钓到都是同一组数字（玩家会截图对比，随机数每次变就不像「这条鱼」了）。
LOOT_RANGE = {
    GRASS_CARP: ((46, 78), (1.4, 4.6)),
    CRUCIAN: ((14, 27), (0.18, 0.62)),
    CARP: ((30, 62), (0.9, 3.8)),
    PUFFER: ((12, 24), (0.10, 0.42)),
    SHARK: ((120, 260), (22.0, 95.0)),
}

# --------------------------------------------------------------------------- 回合状态
READY = 'ready'          # 没线在水里，等玩家甩杆
FLYING = 'flying'        # 鱼线在抛物线飞行
WAITING = 'waiting'      # 浮漂在水里，等咬钩
FIGHT = 'fight'          # 咬钩了，正在拉鱼
SHOWCASE = 'showcase'    # 拉上岸 → 战利品卡 → 收进鱼篓（这条鱼已经归你了，正在展示）
FINISHED = 'finished'    # 全部鱼钓完


# --------------------------------------------------------------------------- 纯函数
def clamp(value, low, high):
    return max(low, min(high, value))


# 图标恒 48px（所有者点名），白窗只留 3px 白边 —— v0.3 把白窗从 62 收到 54、
# 体高定在 70（见下面的 BODY_HEIGHT），就是为了让 50 条鱼都塞进水里还不互相压住图标。
ICON_SIZE = 48
ICON_MIN = 40           # 图标绝不再往下缩：29px 的图标已经认不出是哪个文件了
ICON_RING = 3
WINDOW = ICON_SIZE + 2 * ICON_RING          # 白窗直径 54
# 体高的基准（鲫鱼/鲤鱼 1.0×）：白窗 54 + 上下各 8px 描边/鳍根。
BODY_HEIGHT = 70
# 尾鳍从体后端再伸出多少（按体高比例）。放在规则层是因为画布尺寸要用它 ——
# 两个模块各写一份的话，算出来的体长会比画布装得下的长，鱼就会被裁掉一截。
TAIL_RATIO = {GRASS_CARP: 0.26, CRUCIAN: 0.30, CARP: 0.28, PUFFER: 0.22, SHARK: 0.30}
TILT_LIMIT = 24.0

# 泳道：整片水竖着切成若干条带子（浅 / … / 深），鱼按权重分道。**它只是「游动偏好」**
# —— v0.3 发布前那一轮把「硬夹」去掉了：鱼可以在整片水里上下游动，超出自己那条带子的
# 自由区之后才有一条 26px/s 的软回位（见 ``stage.Fish._lane_pull``），白窗不重叠由
# ``stage.Stage.separate`` 负责。所以这里不再需要「带子比白窗宽」这种几何约束。
# 三条太挤（鱼会被压成三条横带），六条：1920×495 的水面下每条约 80px。
# 权重略微中间厚（中间的水层最厚），洗牌后看不出配额。
LANE_WEIGHTS = (0.13, 0.17, 0.20, 0.20, 0.17, 0.13)
LANES = len(LANE_WEIGHTS)


def lane_for(index, count):
    """第 ``index`` 条鱼分到哪条泳道（0 = 最上面那条，``LANES-1`` = 最下面）。

    按权重切分而不是 ``index % LANES``：中间的道要略微多几条，而且相邻的两条鱼不该
    总是分到不同的道（那样看起来像列队）。调用方会把结果洗一遍牌，这里只保证**配额**。
    """
    count = max(1, int(count))
    total = sum(LANE_WEIGHTS)
    pick = (int(index) + 0.5) / count * total
    running = 0.0
    for lane, weight in enumerate(LANE_WEIGHTS):
        running += weight
        if pick < running:
            return lane
    return LANES - 1


def crowd_scale(count):
    """鱼多的时候收**体长**（占地），体高与图标都不动。

    所有者这次把话说死了：「图标恒 48px，缩的是鱼体不是图标」。体高被白窗钉死，
    能收的只有体长 —— 鱼多时鱼变「短」，而不是变成一堆小球。
    """
    count = int(count)
    if count > 90:
        return 0.72
    if count > 60:
        return 0.85
    return 1.0


def body_box(variety, crowd=1.0):
    """一条鱼的几何：``(画布边长, 体长, 体高)``，单位像素。

    为什么要这么一个「算尺寸」的纯函数：鱼皮（``skin``）要按它画、游动（``stage``）
    要按它算「能游到离水线多近」、覆盖层要按它建窗口。三处必须用同一个数，
    又不能互相 import（``stage`` 不许碰 PIL），所以放在纯规则层。

    体高的下限是白窗（54）+ 两侧描边，即 62px；``crowd`` 只压体长。
    """
    scale = VARIETY_SCALE.get(variety, 1.0)
    height = max(WINDOW + 8, round(BODY_HEIGHT * scale))
    length = max(WINDOW + 16, round(height * VARIETY_RATIO.get(variety, 2.0) * float(crowd)))
    tail = round(height * TAIL_RATIO.get(variety, 0.28))
    wide = length + tail * 2 + 8
    radians = math.radians(TILT_LIMIT)
    tall = length * math.sin(radians) + height * math.cos(radians) + 8
    canvas = int(math.ceil(max(wide, tall, height + 22, WINDOW + 22)))
    return canvas, length, height


def variety_of(identity):
    """一个桌面图标永远是同一个物种（确定性的，跟进程/顺序无关）。

    用 ``crc32`` 而不是 ``hash()``：后者每个进程加盐，同一个图标今天钓到草鱼、
    明天变成鲨鱼，玩家会觉得游戏在乱来。
    """
    key = zlib.crc32(str(identity).encode('utf-8', 'ignore')) & 0xFFFFFFFF
    pick = key % sum(weight for _, weight in VARIETY_WEIGHTS)
    for variety, weight in VARIETY_WEIGHTS:
        if pick < weight:
            return variety
        pick -= weight
    return DEFAULT_VARIETY


def variety_schedule(items):
    """按图标 id 逐条分配物种（顺序与 ``items`` 一致）。"""
    return [variety_of(item['id'] if isinstance(item, dict) else item) for item in items]


def arrow_show(variety):
    """这个物种的箭头亮多久（秒）。"""
    return float(ARROW_SHOW_BY_VARIETY.get(variety, ARROW_SHOW))


def wrong_tension(variety):
    """这个物种拖错一次涨多少张力。"""
    return float(WRONG_TENSION_BY_VARIETY.get(variety, WRONG_TENSION))


def kind_schedule(count, rng=None):
    """一次开局里每条鱼的**类别**表：约 3/4 普通鱼、1/4 懒鱼，顺序打乱。

    用「先算数量再洗牌」而不是「逐条按概率抽」：后者在 50 条的小样本上经常
    抽出 20 条懒鱼（二项分布的尾巴），所有者要求的「约占 3/4」就落不了地。
    """
    count = max(0, int(count))
    generator = rng if rng is not None else random.Random()
    lazy = int(round(count * (1.0 - COMMON_RATIO)))
    if count >= 4:
        lazy = int(clamp(lazy, 1, count - 1))
    schedule = [LAZY] * lazy + [COMMON] * (count - lazy)
    generator.shuffle(schedule)
    return schedule


# 旧名：v0.3 前半程叫 species_schedule（那时物种还只有普通/懒鱼两类），保留别名免得
# 日志与老测试跟着改。新增代码一律用 kind_schedule / variety_schedule 的区分。
species_schedule = kind_schedule


def bite_delay(rng=None):
    """咬钩等待：``[1.2, 2.6)`` 秒。"""
    generator = rng if rng is not None else random.Random()
    return generator.uniform(BITE_MIN, BITE_MAX)


def arrow_sequence(count, rng=None, directions=DIRECTIONS):
    """一串方向箭头：**同一个方向不允许连续出现 3 次**。

    为什么不是「四向轮换」了事：箭头是给玩家反向拖动的指令，连着 3 个「↑」意味着
    玩家要连拖三次「↓」，指令没有任何变化，玩家会怀疑自己按错了。所有者要的是
    「方向随机、但不能赖在同一个上」。四向里随机 + 连续两次封顶，既随机又不会卡住。
    """
    generator = rng if rng is not None else random.Random()
    result = []
    directions = tuple(directions) or DIRECTIONS
    while len(result) < max(0, int(count)):
        options = list(directions)
        if len(result) >= 2 and result[-1] == result[-2]:
            options = [value for value in options if value != result[-1]]
        result.append(generator.choice(options))
    return result


def direction_of(dx, dy):
    """拖动向量 → 四向之一（取主导轴）。零向量返回 ``None``。"""
    dx, dy = float(dx), float(dy)
    if dx == 0.0 and dy == 0.0:
        return None
    if abs(dx) >= abs(dy):
        return 'right' if dx > 0 else 'left'
    return 'down' if dy > 0 else 'up'


def opposite(direction):
    """箭头的反方向 —— 玩家要拖的方向。"""
    return OPPOSITE.get(direction, direction)


def required_drag(arrow):
    """箭头 → 玩家应该拖的方向。"""
    return opposite(arrow)


def add_tension(tension, wrong=WRONG_TENSION):
    """张力累计：夹在 ``[0, 1]``。"""
    return clamp(float(tension) + float(wrong), 0.0, 1.0)


def quadratic_point(p0, p1, p2, t):
    """二次贝塞尔曲线上的点：``p0`` 竿尖 → ``p1`` 控制点 → ``p2`` 落点。

    鱼线甩出去必须是一条**抛物线**而不是直线：直线甩杆看起来像传送。
    控制点由调用方给（通常是起点与落点中点上方一段），这里只算点。
    """
    t = clamp(float(t), 0.0, 1.0)
    inverse = 1.0 - t
    return (
        inverse * inverse * p0[0] + 2 * inverse * t * p1[0] + t * t * p2[0],
        inverse * inverse * p0[1] + 2 * inverse * t * p1[1] + t * t * p2[1],
    )


def arc_point(start, end, t, lift=120.0):
    """上鱼弧线：从水里抛到鱼篓，``t`` 0→1，``lift`` 是抛物线顶点高度。

    与 :func:`quadratic_point` 的区别是这里只给起点/终点和高，控制点自动取
    「中点再抬高 ``lift``」——上鱼弧线只需要「弹出来」的观感。
    """
    t = clamp(float(t), 0.0, 1.0)
    control = ((start[0] + end[0]) / 2.0, min(start[1], end[1]) - abs(float(lift)))
    return quadratic_point(start, control, end, t)


def waterfall_angle(pivot, target):
    """从「竖直向上」量起的鱼竿角度（度）：向右为正，向左为负。

    鱼竿只能在这条弧里转：``-100°``（几乎水平向左）到 ``+100°``（几乎水平向右）。
    再往下就是往栈桥里戳了，没有意义。
    """
    dx = float(target[0]) - float(pivot[0])
    dy = float(pivot[1]) - float(target[1])       # 屏幕 y 向下，向上为正
    angle = math.degrees(math.atan2(dx, dy)) if (dx or dy) else 0.0
    return clamp(angle, -100.0, 100.0)


def spin_angle(current, target, elapsed, seconds=ROD_TURN_SECONDS):
    """鱼竿转向：``seconds`` 秒内从 ``current`` 平滑转到 ``target``（缓出）。"""
    if seconds <= 0:
        return target
    ratio = clamp(float(elapsed) / float(seconds), 0.0, 1.0)
    eased = 1.0 - (1.0 - ratio) ** 3
    return current + (target - current) * eased


def clock_text(seconds):
    """秒数 → ``mm:ss``。"""
    seconds = max(0, int(seconds))
    minutes, rest = divmod(seconds, 60)
    return f'{minutes:02d}:{rest:02d}'


def settlement_lines(elapsed, caught, total, misses):
    """结算文案（面板与日志共用）。"""
    lines = [f'用时 {clock_text(elapsed)}', f'钓到 {len(caught)} 条（共 {total} 条）']
    if misses:
        lines.append(f'脱钩 {misses} 次')
    return lines


def loot_stats(identity, variety):
    """这条鱼的「体长 cm / 重量 kg」，由 ``identity`` 的 crc32 决定 —— **稳定且唯一**。

    为什么不用 ``random``：同一条鱼每次收杆都该是同一组数字，否则玩家截图对比会发现
    「刚才那条 2.3kg 的鲤鱼」变成了 1.7kg，战利品就不像战利品了。crc32 是确定性的，
    又足够散（相邻的两个快捷方式不会得到几乎一样的数字）。

    重量不是独立随机出来的，而是随体长按 ``ratio ** 2.6`` 涨 —— 3D 体积大致是长度的
    三次方，取 2.6 是让大鱼的重量看起来「吓人」但还不至于离谱。
    """
    seed = zlib.crc32(str(identity).encode('utf-8')) or 1
    rng = random.Random(seed)
    (low_length, high_length), (low_weight, high_weight) = LOOT_RANGE.get(
        variety, LOOT_RANGE[DEFAULT_VARIETY])
    ratio = rng.random()
    length = low_length + (high_length - low_length) * ratio
    weight = low_weight + (high_weight - low_weight) * ratio ** 2.6
    return round(length), round(weight, 1)


def loot_text(length, weight):
    """战利品卡第二行：``体长 62 cm · 重量 2.7 kg``。"""
    return f'体长 {int(length)} cm · 重量 {float(weight):.1f} kg'


def loot_label(variety):
    """战利品卡第一行：物种名（草鱼 / 鲫鱼 / 鲤鱼 / 河豚 / 鲨鱼）。"""
    return VARIETY_LABELS.get(variety, '鱼')


class Showcase:
    """一条鱼上岸之后的三段展示（纯时间轴 + 几何，不碰窗口）。

    为什么单独成类而不是塞进 :class:`Round`：这三段有**自己的时间轴**（拉上岸 / 卡片 /
    收进鱼篓），还要支持「点一下跳过卡片」把中段截短。放进 Round 会让那个本来就管着
    甩杆、咬钩、挣扎的状态机再长出三条分支；拆出来以后，画面只要问「现在是第几段、
    鱼在哪、卡片多不透明」就够了，单测也能直接拖着时间跑。
    """

    def __init__(self, catch, now, from_point, deck_point, basket):
        self.catch = dict(catch or {})
        self.variety = self.catch.get('variety') or DEFAULT_VARIETY
        self.opened = float(now)
        self.from_point = (float(from_point[0]), float(from_point[1])) if from_point else (0.0, 0.0)
        self.deck_point = (float(deck_point[0]), float(deck_point[1]))
        self.basket = (float(basket[0]), float(basket[1]))
        self.card_end = self.opened + SHOW_LAND + SHOW_CARD
        self.skipped = False

    # -- 时间轴 ------------------------------------------------------------
    def elapsed(self, now):
        return max(0.0, float(now) - self.opened)

    def card_start(self):
        return self.opened + SHOW_LAND

    def phase(self, now):
        """``land`` / ``card`` / ``pack`` / ``done``。"""
        moment = float(now)
        if moment < self.opened + SHOW_LAND:
            return 'land'
        if moment < self.card_end:
            return 'card'
        if moment < self.card_end + SHOW_PACK:
            return 'pack'
        return 'done'

    def done(self, now):
        return float(now) >= self.card_end + SHOW_PACK

    def pack_started(self, now=None):
        return self.card_end

    def skippable(self, now):
        """卡片浮出 ``SHOW_SKIP_AFTER`` 之后才吃点击 —— 否则收杆那一下的按键会顺手把卡关掉。"""
        moment = float(now)
        return self.phase(moment) == 'card' and moment >= self.card_start() + SHOW_SKIP_AFTER

    def skip(self, now):
        """点一下跳过卡片：直接把卡片的结束时刻拉到现在（淡出仍然走 160ms）。"""
        if not self.skippable(now):
            return False
        self.skipped = True
        self.card_end = float(now)
        return True

    # -- 第一段：拉上岸 ----------------------------------------------------
    def land_point(self, now):
        """鱼在空中的位置：抛物线 + 甩尾的横向抖动（2–3 个来回）。"""
        ratio = clamp((float(now) - self.opened) / SHOW_LAND, 0.0, 1.0)
        point = arc_point(self.from_point, self.deck_point, ratio, lift=96.0)
        # 甩尾：横向 ±11px，频率取「整段刚好甩 2.5 次」，落地那一下正好停在中间。
        sway = self._sway(ratio) * 11.0 * (1.0 - ratio * 0.35)
        return (point[0] + sway, point[1])

    @staticmethod
    def _sway(ratio):
        return math.sin(ratio * math.pi * 5.0)

    def land_mirror(self, now):
        """甩尾的朝向（每半个来回翻一次）：鱼身左右摆才像在挣扎，只平移像在飘。"""
        ratio = clamp((float(now) - self.opened) / SHOW_LAND, 0.0, 1.0)
        return self._sway(ratio) < 0

    # -- 第二段：战利品卡 --------------------------------------------------
    def card_elapsed(self, now):
        return max(0.0, float(now) - self.card_start())

    def card_alpha(self, now):
        """1.0（卡片在场）→ 淡出到 0（在「收进鱼篓」的前 ``SHOW_FADE`` 里）。"""
        moment = float(now)
        if moment < self.card_end:
            return 1.0
        ratio = clamp((moment - self.card_end) / SHOW_FADE, 0.0, 1.0)
        return 1.0 - ratio

    def card_scale(self, now):
        """入场：0.94 → 1.0，140ms 缓出（带一点回弹，所以前 60% 就冲到 1.005）。"""
        ratio = clamp(self.card_elapsed(now) / 0.14, 0.0, 1.0)
        eased = 1.0 - (1.0 - ratio) ** 3
        bounce = math.sin(ratio * math.pi) * 0.012
        return 0.94 + 0.06 * eased + bounce

    def card_rise(self, now):
        """入场：从下方 24px 处浮上来（返回的是**还需要往下偏多少**）。"""
        ratio = clamp(self.card_elapsed(now) / 0.14, 0.0, 1.0)
        return 24.0 * (1.0 - ratio) ** 3

    # -- 第三段：收进鱼篓 --------------------------------------------------
    def pack_point(self, now):
        """卡片淡出之后，鱼沿弧线飞进鱼篓（先慢后快，像被吸进去）。"""
        ratio = clamp((float(now) - self.card_end) / SHOW_PACK, 0.0, 1.0)
        eased = ratio ** 1.7
        return arc_point(self.deck_point, self.basket, eased, lift=78.0)

    def point(self, now):
        """展示期间这条鱼该画在哪（三段合一，画面只要问这个）。"""
        stage = self.phase(now)
        if stage == 'land':
            return self.land_point(now)
        if stage == 'card':
            return self.deck_point
        if stage == 'pack':
            return self.pack_point(now)
        return None

    def shift(self, delta):
        """Tab 暂停恢复：把时间轴整体**往后**挪 ``delta``。

        注意方向与 :meth:`Round.shift` 相反 —— 那边平移的是「某件事该发生的时刻」
        （deadline，往回挪等于推迟），这里 ``opened`` 是**起点标记**：往回挪会让已经
        过去的时间变多，卡片会在恢复的那一帧直接跳完。往后挪才能让「暂停前走到哪」
        在恢复后原地接着走。
        """
        delta = float(delta)
        if delta > 0:
            self.opened += delta
            self.card_end += delta


# --------------------------------------------------------------------------- 挣扎
class Fight:
    """一条咬钩的鱼：普通鱼拼方向 + 张力，懒鱼拼三连点。

    纯状态机：只吃时间与鼠标，不碰任何窗口。所有判定都能在单测里直接驱动。
    """

    def __init__(self, species, arrows, now, variety=None):
        self.species = species if species in (COMMON, LAZY) else COMMON
        self.variety = variety if variety in VARIETIES else DEFAULT_VARIETY
        self.arrows = tuple(arrows) or arrow_sequence(SEGMENTS, random.Random())
        # 难度随物种变：鲨鱼箭头只亮 0.9s、拖错 +48%；河豚给足 1.5s、拖错只 +25%。
        # 空档（ARROW_GAP）不变 —— 空档里拖动本来就不判，改它没有手感意义。
        self.arrow_show = arrow_show(self.variety)
        self.arrow_period = self.arrow_show + ARROW_GAP
        self.wrong_tension = wrong_tension(self.variety)
        self.opened = float(now)
        self.segments = 0
        self.tension = 0.0
        self.clicks = 0
        self.sink = 0.0
        self.origin = None
        self.armed = False
        self.landed = False
        self.escaped = False
        self.feedback = ''          # 'segment' / 'wrong' / 'click'，给画面做反馈
        self.feedback_at = 0.0
        self.feedback_until = 0.0
        self._seen_arrow = None
        self._arrow_at = 0.0

    # -- 箭头 --------------------------------------------------------------
    def arrow_state(self, now):
        """画面用的箭头状态：**整轮挣扎期间箭头一直挂着**。

        以前是「亮 1.2s 灭 0.8s」，实机截图里玩家找不到箭头，空档那 0.8s 又像卡住。
        现在箭头全程可见，只是把「能被判定的显示窗」画得亮、空档画得暗；显示窗最后
        ``ARROW_WARN`` 秒转红闪一下，预告要换方向了。判定规则没变（:meth:`arrow_at`）：
        空档里拖动既不记分也不罚张力。
        """
        if self.species != COMMON or self.landed or self.escaped:
            return None
        elapsed = max(0.0, float(now) - self.opened)
        index = int(elapsed // self.arrow_period)
        local = elapsed - index * self.arrow_period
        hot = local < self.arrow_show
        return {
            'direction': self.arrows[index % len(self.arrows)],
            'next': self.arrows[(index + 1) % len(self.arrows)],
            'index': index,
            'hot': hot,
            'progress': clamp(1.0 - local / self.arrow_show, 0.0, 1.0) if hot else 0.0,
            'leaving': local >= self.arrow_period - ARROW_WARN,
        }

    def arrow_at(self, now):
        """当前**会被判定**的箭头方向；空档期返回 ``None``。

        三段都收完之后就不再出箭头（``landed`` 之后立刻进入 ``SHOWCASE``）。
        """
        state = self.arrow_state(now)
        return state['direction'] if (state and state['hot']) else None

    def arrow_progress(self, now):
        """箭头还剩多少（0–1），画收缩的计时环用；没有箭头时返回 0。"""
        if self.arrow_at(now) is None:
            return 0.0
        elapsed = max(0.0, float(now) - self.opened) % self.arrow_period
        return clamp(1.0 - elapsed / self.arrow_show, 0.0, 1.0)

    def note_arrow(self, now):
        """箭头刚换时返回新方向（给「叮」一下的提示用），否则 ``None``。

        用 ``arrow_state`` 而不是 ``arrow_at``：箭头现在全程可见，空档里 ``arrow_at``
        是 ``None``，会把同一个方向记两遍（显示窗开始 + 空档开始各一次）。
        """
        state = self.arrow_state(now)
        current = state['direction'] if state else None
        if current is not None and current != self._seen_arrow:
            self._seen_arrow = current
            self._arrow_at = now
            return current
        if current is None:
            self._seen_arrow = None
        return None

    # -- 懒鱼的三连点 ------------------------------------------------------
    def in_lazy_radius(self, point, bobber):
        if self.species != LAZY or bobber is None:
            return False
        return math.hypot(point[0] - bobber[0], point[1] - bobber[1]) <= LAZY_RADIUS

    def pulse(self, now):
        """懒鱼提示：浮漂处脉冲闪 3 次。返回当前脉冲强度 0–1。"""
        if self.species != LAZY or self.landed or self.escaped:
            return 0.0
        elapsed = max(0.0, float(now) - self.opened)
        phase = elapsed % 0.45
        if elapsed > 0.45 * 3 * 2:      # 三下闪完就不再闪，避免一直闪
            return 0.0
        return clamp(1.0 - phase / 0.45, 0.0, 1.0)

    # -- 输入 --------------------------------------------------------------
    def press(self, point, now, bobber=None):
        """左键按下。普通鱼记起点；懒鱼判是否点在浮漂半径内。"""
        if self.landed or self.escaped:
            return ()
        if self.species == LAZY:
            if self.in_lazy_radius(point, bobber):
                self.clicks += 1
                self.sink = LAZY_SINK * self.clicks
                self._feedback('click', now, 0.25)
                if self.clicks >= LAZY_CLICKS:
                    self._land(now)
                    return ('click', 'land')
                return ('click',)
            return ()
        self.origin = (float(point[0]), float(point[1]))
        self.armed = True
        return ()

    def drag(self, point, now, bobber=None):
        """拖动：越过 ``DRAG_MIN`` 就判一次方向，**一次按住只判一次**。

        「一次按住只判一次」是刻意的：否则玩家一口气拖 180px 会在同一个箭头上
        连记三段，游戏就没了。判完必须松手再按，这也是玩家对「拖一下」的直觉。
        """
        if self.landed or self.escaped or not self.armed or self.origin is None:
            return ()
        dx = float(point[0]) - self.origin[0]
        dy = float(point[1]) - self.origin[1]
        if math.hypot(dx, dy) < DRAG_MIN:
            return ()
        arrow = self.arrow_at(now)
        if arrow is None:
            # 空档期：不记分也不罚。保留 armed，玩家可以继续拖到下一个箭头出现。
            return ()
        direction = direction_of(dx, dy)
        self.armed = False
        if direction == required_drag(arrow):
            self.segments += 1
            self._feedback('segment', now, 0.45)
            if self.segments >= SEGMENTS:
                self._land(now)
                return ('segment', 'land')
            return ('segment',)
        self.tension = add_tension(self.tension, self.wrong_tension)
        self._feedback('wrong', now, 0.45)
        if self.tension >= 1.0:
            self.escaped = True
            self._feedback('escape', now, ESCAPE_SECONDS)
            return ('wrong', 'escape')
        return ('wrong',)

    def release(self):
        self.armed = False
        self.origin = None
        return ()

    # -- 内部 --------------------------------------------------------------
    def _land(self, now):
        self.landed = True
        self.armed = False
        self.feedback = 'land'
        self.feedback_at = now
        self.feedback_until = now + LAND_SECONDS

    def _feedback(self, kind, now, seconds):
        self.feedback = kind
        self.feedback_at = now
        self.feedback_until = now + seconds

    def feedback_strength(self, now):
        """反馈动画的衰减强度 1→0。"""
        if not self.feedback or now >= self.feedback_until:
            return 0.0
        span = max(1e-3, self.feedback_until - self.feedback_at)
        return clamp((self.feedback_until - now) / span, 0.0, 1.0)


# --------------------------------------------------------------------------- 一局
class Round:
    """一局的全部状态：甩杆、咬钩、挣扎、上鱼、结算。

    ``water_y`` 是水线（**画面内坐标**，与 overlay 的帧坐标一致），浮漂始终挂在
    它下面 ``BOB_DEPTH`` 像素；水线本身每帧上下浮动 ±6px，所以浮漂会跟着浮动 ——
    这是「浮漂落在水里」最直接的观感来源。
    """

    def __init__(self, total, water_y, basket, rng=None, deck=None):
        self.total = max(0, int(total))
        self.water_y = float(water_y)
        self.basket = tuple(basket)
        # 上岸落点：栈桥桥面上（靠桥头那一小段没有栏杆的平台）。缺省放在鱼篓左侧，
        # 单测不需要知道真实的栈桥几何。
        self.deck = tuple(deck) if deck is not None else (self.basket[0] - 140.0,
                                                          self.basket[1] - 40.0)
        self.rng = rng if rng is not None else random.Random()
        self.state = READY
        self.started = None
        self.finished_at = None
        self.caught = []            # [{'species', 'identity'}]
        self.casts = 0
        self.misses = 0
        # 甩杆
        self.cast_from = None       # 竿尖坐标（甩出瞬间定下）
        self.cast_to = None         # 落点（水面上的点）
        self.cast_started = 0.0
        self.cast_control = None
        self.bite_at = None
        self.bite_due = False
        self.hooked = None          # 咬钩那条鱼的 identity（overlay 用来画）
        self.fight = None
        self.showcase = None        # 上鱼展示（拉上岸 → 卡片 → 进篓）
        self.land_started = None
        self.land_from = None
        self.last_event = ''
        self.message = ''
        self.message_kind = 'info'
        self.message_at = 0.0
        self.message_until = 0.0
        self.splash_at = None       # 最近一次落水涟漪的位置与时刻
        self.escape_tension = 0.0   # 最近一次脱钩时的张力（日志/验收用）
        self.escape_variety = ''

    # -- 生命周期 ----------------------------------------------------------
    def start(self, now):
        self.started = float(now)
        self.state = READY
        return ()

    @property
    def elapsed(self):
        end = self.finished_at if self.finished_at is not None else self._now
        if self.started is None:
            return 0.0
        return max(0.0, end - self.started)

    _now = 0.0

    def finish(self, now):
        if self.state == FINISHED:
            return ()
        self.state = FINISHED
        self.finished_at = float(now)
        self.fight = None
        self.bite_at = None
        self.cast_to = None
        self._say('全部钓完了', now, 30.0, 'info')
        return ('finish',)

    # -- 甩杆 --------------------------------------------------------------
    def can_cast(self):
        return self.state in (READY, WAITING) and len(self.caught) < self.total

    def cast(self, target, now, origin=None):
        """把线甩到 ``target``（水面上的落点）。

        ``origin`` 是竿尖；没给就用落点正上方一点（单测里不需要真算鱼竿几何）。
        起点 → 落点之间自动生成一个抬高的控制点，鱼线是一条真正的抛物线。
        """
        if not self.can_cast():
            return ()
        target = (float(target[0]), float(target[1]))
        origin = (float(origin[0]), float(origin[1])) if origin is not None else (target[0], target[1] - 80.0)
        self.cast_from = origin
        self.cast_to = target
        self.cast_started = float(now)
        self.cast_control = ((origin[0] + target[0]) / 2.0,
                             min(origin[1], target[1]) - 90.0)
        self.state = FLYING
        self.casts += 1
        self.fight = None
        self.hooked = None
        self.bite_at = None
        self.bite_due = False
        self._say('甩杆', now, 0.7, 'info')
        return ('cast',)

    def line_point(self, now):
        """鱼线当前所在的位置（抛物线上的点）；飞行结束后返回落点。"""
        if self.cast_from is None or self.cast_to is None:
            return None
        if self.state != FLYING:
            return self.cast_to
        ratio = clamp((float(now) - self.cast_started) / CAST_FLY_SECONDS, 0.0, 1.0)
        return quadratic_point(self.cast_from, self.cast_control, self.cast_to, ratio)

    def bite(self, species, identity, now, variety=None):
        """咬钩：生成 :class:`Fight`。鱼种由 overlay 按「离浮漂最近的那条」决定。"""
        if self.state != WAITING or self.fight is not None:
            return ()
        self.state = FIGHT
        self.hooked = identity
        self.bite_at = None
        self.bite_due = False
        arrows = arrow_sequence(SEGMENTS + 3, self.rng)
        self.fight = Fight(species, arrows, now, variety=variety)
        self.splash_at = (self.bobber, now)
        if species == COMMON:
            self._say(f'{VARIETY_LABELS.get(self.fight.variety, "鱼")}咬钩！按住往箭头的反方向拖',
                      now, 2.0, 'bite')
        else:
            self._say('这条不动 —— 在浮漂上连点三下', now, 2.0, 'bite')
        return ('bite',)

    # -- 输入 --------------------------------------------------------------
    def press(self, point, now):
        self._now = max(self._now, float(now))
        if self.state == FIGHT and self.fight is not None:
            events = self.fight.press(point, now, self.bobber)
            self._narrate(events, now)
            return events
        return ()

    def drag(self, point, now):
        self._now = max(self._now, float(now))
        if self.state == FIGHT and self.fight is not None:
            events = self.fight.drag(point, now, self.bobber)
            self._narrate(events, now)
            return events
        return ()

    def _narrate(self, events, now):
        """把挣扎事件翻成屏幕上部那一条提示（文案 + 颜色都不同，见 ``MESSAGE_KINDS``）。

        为什么提示要在这里生成而不是在 overlay 里：让它能被单测断言，也保证「提示说的」
        和「规则判的」是同一句话。
        """
        fight = self.fight
        if fight is None:
            return
        if 'land' in events:
            return                      # 上鱼有自己的提示，别再盖一层
        if 'segment' in events:
            self._say(f'好！反向拖 {fight.segments}/{SEGMENTS}', now, 0.9, 'good')
        elif 'wrong' in events and not fight.escaped:
            self._say(f'方向反了 · 张力 {int(round(fight.tension * 100))}%', now, 1.1, 'bad')
        elif 'click' in events:
            self._say(f'再点 {fight.clicks}/{LAZY_CLICKS}', now, 0.8, 'good')

    def release(self, now):
        self._now = max(self._now, float(now))
        if self.fight is not None:
            self.fight.release()
        return ()

    def shift(self, delta):
        """把所有**绝对时刻**整体平移 ``delta`` 秒（Tab 把桌面还给你时用）。

        一切都是绝对时刻（咬钩、退场、落地、提示），所以暂停恢复只需要统一平移，
        不需要记住「咬钩还剩多少」。
        """
        delta = float(delta)
        if delta <= 0:
            return
        if self.started is not None:
            self.started -= delta
        if self.finished_at is not None:
            self.finished_at -= delta
        if self.cast_to is not None:
            self.cast_started -= delta
        if self.bite_at is not None:
            self.bite_at -= delta
        if self.land_started is not None:
            self.land_started -= delta
        self.message_at -= delta
        self.message_until -= delta
        if self.fight is not None:
            self.fight.opened -= delta
            self.fight.feedback_at -= delta
            self.fight.feedback_until -= delta
        if self.showcase is not None:
            self.showcase.shift(delta)
        if self.splash_at is not None:
            self.splash_at = (self.splash_at[0], self.splash_at[1] - delta)

    # -- 每帧 --------------------------------------------------------------
    def update(self, now, water_y=None):
        """推进时间；返回本帧发生的事件元组。"""
        now = float(now)
        self._now = max(self._now, now)
        if water_y is not None:
            self.water_y = float(water_y)
        events = []
        if self.state == FLYING:
            if now - self.cast_started >= CAST_FLY_SECONDS:
                self.state = WAITING
                self.bite_at = now + bite_delay(self.rng)
                self.splash_at = (self.cast_to, now)
                events.append('splash')
        elif self.state == WAITING:
            if self.bite_at is not None and now >= self.bite_at and not self.bite_due:
                self.bite_due = True          # overlay 拿来挑鱼并调用 bite()
                events.append('nibble')
        elif self.state == FIGHT and self.fight is not None:
            if self.fight.escaped:
                self._escape(now)
                events.append('escape')
            elif self.fight.landed:
                self._begin_landing(now)
                events.append('land')
        elif self.state == SHOWCASE:
            # 展示期间这一局没有任何别的计时在跑（浮漂已经离开水面、状态也不是
            # WAITING），所以「暂停其它鱼的咬钩」是结构上成立的，不需要额外的开关。
            if self.showcase is not None and self.showcase.done(now):
                self._finish_landing(now)
                events.append('caught')
                if self.state == FINISHED:
                    events.append('finish')
        self._expire_message(now)
        return tuple(events)

    def _begin_landing(self, now):
        """挣扎满了：鱼被拽出水面，进入三段展示（不是直接飞进鱼篓）。"""
        self.state = SHOWCASE
        self.land_started = now
        self.land_from = self.bobber
        self.splash_at = (self.bobber, now)
        species = self.fight.species if self.fight else COMMON
        variety = self.fight.variety if self.fight else DEFAULT_VARIETY
        identity = self.hooked
        self._pending_catch = {'species': species, 'variety': variety, 'identity': identity}
        self.showcase = Showcase(self._pending_catch, now, self.land_from, self.deck, self.basket)
        self._say(f'上鱼！{VARIETY_LABELS.get(variety, "鱼")}', now, 1.4, 'catch')

    def skip_showcase(self, now):
        """玩家点一下：跳过战利品卡（拉上岸那 0.6s 不给跳，那是「钓到了」本身）。"""
        if self.showcase is None:
            return False
        return self.showcase.skip(now)

    def _finish_landing(self, now):
        catch = getattr(self, '_pending_catch', None) or {'species': COMMON, 'identity': None}
        self.caught.append(catch)
        self._pending_catch = None
        self.showcase = None
        self.state = READY
        self.cast_to = None
        self.cast_from = None
        self.cast_control = None
        self.fight = None
        self.hooked = None
        if len(self.caught) >= self.total:
            self.finish(now)
        else:
            self._say(f'进篓！{len(self.caught)}/{self.total}', now, 1.2, 'catch')

    def _escape(self, now):
        # 先把「脱钩时的张力/物种」定格下来：再过一帧 fight 就被清掉了，日志里只能看到 0。
        if self.fight is not None:
            self.escape_tension = self.fight.tension
            self.escape_variety = self.fight.variety
        self.misses += 1
        self.state = READY
        self.cast_to = None
        self.cast_from = None
        self.cast_control = None
        self.fight = None
        self.hooked = None
        self._say('脱钩了，鱼跑了', now, TOAST_SECONDS, 'escape')

    # -- 画面要用的几何 ----------------------------------------------------
    @property
    def bobber(self):
        """浮漂位置：水线下方 ``BOB_DEPTH`` + 懒鱼被点下去的那几格。"""
        if self.cast_to is None:
            return None
        sink = self.fight.sink if (self.fight is not None and self.fight.species == LAZY) else 0.0
        return (self.cast_to[0], self.water_y + BOB_DEPTH + sink)

    @property
    def catch_point(self):
        """上鱼弧线的终点：右下角的鱼篓。"""
        return self.basket

    def landing_point(self, now):
        """展示期间这条鱼的位置（拉上岸 / 卡片期间停在桥上 / 收进鱼篓）；否则 ``None``。

        三段合一放在这里，是为了让 ``overlay`` 不用知道展示的时间轴 —— 它只管把鱼画在
        ``landing_point`` 上，剩下的（什么时候换段、卡片什么时候淡出）都由规则层说。
        """
        if self.state != SHOWCASE or self.showcase is None:
            return None
        return self.showcase.point(now)

    # -- 只读视图 ----------------------------------------------------------
    def view(self, now):
        now = float(now)
        self._now = max(self._now, now)
        fight = self.fight
        arrow = fight.arrow_at(now) if (fight and self.state == FIGHT) else None
        showcase = self.showcase
        return {
            'state': self.state,
            'caught': len(self.caught),
            'total': self.total,
            'elapsed': self.elapsed,
            'clock': clock_text(self.elapsed),
            'casts': self.casts,
            'misses': self.misses,
            'arrow': arrow,
            'tension': fight.tension if fight else 0.0,
            'segments': fight.segments if fight else 0,
            'clicks': fight.clicks if fight else 0,
            'species': fight.species if fight else '',
            'variety': fight.variety if fight else '',
            'variety_label': VARIETY_LABELS.get(fight.variety, '') if fight else '',
            'message': self.message,
            'message_kind': self.message_kind,
            'message_age': max(0.0, now - self.message_at) if self.message else 0.0,
            'showcase': showcase.phase(now) if showcase is not None else '',
            'showcase_variety': showcase.variety if showcase is not None else '',
            'finished': self.state == FINISHED,
            'settlement': settlement_lines(self.elapsed, self.caught, self.total, self.misses)
            if self.state == FINISHED else [],
        }

    # -- 内部 --------------------------------------------------------------
    def _say(self, text, now, seconds=TOAST_SECONDS, kind='info'):
        self.message = text
        self.message_kind = kind
        self.message_at = float(now)
        self.message_until = float(now) + float(seconds)

    def _expire_message(self, now):
        if self.message and now >= self.message_until:
            self.message = ''
