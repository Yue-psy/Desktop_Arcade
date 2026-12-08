"""可插拔的鱼皮：**换风格只改这一个文件**。

对外只有一个函数 :func:`sprite`：给一张图标、一个角度、一个物种，还一张 RGBA 精灵。

风格是**卡通向**（所有者拍板的那一版），统一遵守同一套造型语言：

* **粗描边**：4–6px 深墨色，所有形体都用它勾边（超采样 2× 再缩回来，所以边是滑的）；
* **大眼**：白眼球 + 墨色瞳孔 + 一点白高光；
* **微笑弧线**：嘴在眼睛下面，一条向上的弧；
* **白肚窗**：肚子正中一个白色圆窗（直径 = 48px 图标 + 两侧 7px 白边 = 62px），
  图标透过圆窗显示。圆窗四周有 2px 墨色「舷窗圈」，所以它看起来像嵌进去的。
* **纵深三档**：后排的鱼体色向水色靠（``haze``）、饱和度 ×0.55、整体缩到 0.88 倍。
  但**白窗和图标永远是原色** —— 雾化只改鱼身配色，图标是画完才贴上去的。缩到最后
  一档图标是 42px（>40px 的下限），仍能认出是哪个文件。

五个物种（草鱼 / 鲫鱼 / 鲤鱼 / 河豚 / 鲨鱼）不是同一张皮换颜色：体形比例、背鳍位置、
尾鳍形状、鳍的颜色、身上的纹样（鲤鱼扇形鳞、鲨鱼鳃裂、河豚斑点+短刺、草鱼侧线、
鲫鱼银灰肚皮）都各不相同。

约定（换实现时必须守住）：

* 精灵是**正方形画布**，边长 = ``size``，鱼的几何中心在画布中心：``overlay`` 直接按
  画布中心贴图，旋转/翻转都不会偏心。画布边长由 :func:`canvas_size` 给（它已经按
  24° 倾斜留够了余量），所以画布里不需要再 expand；
* 鱼头朝**右**（+x）；``angle`` 单位是度，正 = 头朝**下**（屏幕 y 向下），
  所以鱼往上游时传负值；
* ``mirror=True`` 时鱼头朝左（往左游），**肚子里的图标不镜像**（图标里的文字翻过来
  就不像图标了），只跟着鱼身一起微转；
* 返回图必须带 alpha，鱼身以外全透明。

性能约定：鱼身（不含图标）按 ``(物种, 角度, 画布, 镜像)`` 缓存 —— 一条鱼每帧都可能换
倾斜档位，若每帧重画鱼身（超采样 + 缩回 + 旋转）要 1ms 以上，50 条鱼根本到不了 60fps。
缓存后单条鱼换档只要一次画布拷贝 + 一次 48² 图标旋转（≈0.3ms）。

一个几何上的妥协，写在这里免得以后有人当成 bug：白色圆窗的直径被 48px 图标钉死在 62px，
于是**所有鱼的体高都绕不过 76px 这条下限**，3.2:1 的草鱼就要 290px 长的画布，50 条铺在
1920×490 的水带里会糊成一片。所以体长比压到 2.4 / 1.6 / 2.0 / 2.2 / 1.05
（见 :func:`rules.body_box`），体长再按图标总数缩（>30 条 ×0.75、>60 条 ×0.6）。
"""

from __future__ import annotations

import math
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw

from . import rules

ICON_SIZE = rules.ICON_SIZE          # 图标恒 48px（所有者点名，不再随拥挤度缩）
RING = rules.ICON_RING               # 白窗四周的白边 3px
# 「白窗」= 图标 + 白边。它决定了鱼身的最小体高，所以两个数都从规则层来，别在这里改。
ICON_PX = int(ICON_SIZE)
WINDOW_PX = float(rules.WINDOW)
SUPERSAMPLE = 2                      # 2× 画再缩回：描边和圆窗的边才不锯齿

# 「拥挤度」只影响**体长**（占地），不影响体高和图标 —— 见 :func:`configure`。
_CROWD = 1.0

GRASS_CARP = rules.GRASS_CARP
CRUCIAN = rules.CRUCIAN
CARP = rules.CARP
PUFFER = rules.PUFFER
SHARK = rules.SHARK

# 每个物种一套配色：主体 / 亮部 / 肚皮 / 鳍 / 墨线 / 纹样。
#
# v0.3 第二轮：**去灰**。上一版五个物种都往灰橄榄方向跑（草鱼 82° 橄榄绿、鲫鱼
# 饱和只有 0.17），缩到 110px 一排时五条鱼像五块脏抹布。这一版的做法是「先定色相
# 再反解 RGB」—— 每物种的色相是有意排开的，保证相邻两种差 ≥25°（拼一排不会看混）：
#
#   草鱼 168°（青绿，不是橄榄）→ 鲫鱼 203°（冷银蓝）→ 鲤鱼 22°（暖橙）
#   → 河豚 50°（亮米黄）→ 鲨鱼 214°（冷灰蓝，肚子泛白）
#
# 相邻色相角差：34.7° / 179.4° / 27.7° / 164.4°（单测
# ``test_fishing_art.FishHueTests`` 守着）。饱和度普遍抬高 25~60%（鲫鱼原本 0.17，
# 只提 25% 还是灰的，提到 0.24）；明度上河豚最亮（0.96）、鲨鱼最暗（0.54）。
PALETTES = {
    GRASS_CARP: {
        'body': (83, 143, 131, 255), 'light': (128, 177, 166, 255),
        'belly': (233, 240, 239, 255), 'fin': (58, 114, 106, 255),
        'ink': (28, 40, 37, 255), 'mark': (61, 100, 91, 255),
    },
    CRUCIAN: {
        'body': (145, 173, 190, 255), 'light': (199, 223, 236, 255),
        'belly': (241, 244, 247, 255), 'fin': (110, 134, 152, 255),
        'ink': (33, 37, 40, 255), 'mark': (104, 123, 133, 255),
    },
    CARP: {
        'body': (214, 106, 43, 255), 'light': (255, 165, 120, 255),
        'belly': (250, 236, 227, 255), 'fin': (171, 77, 10, 255),
        'ink': (40, 26, 17, 255), 'mark': (150, 76, 40, 255),
    },
    PUFFER: {
        'body': (245, 224, 122, 255), 'light': (255, 238, 171, 255),
        'belly': (254, 251, 238, 255), 'fin': (196, 182, 80, 255),
        'ink': (40, 37, 26, 255), 'mark': (171, 156, 93, 255),
    },
    SHARK: {
        'body': (80, 105, 138, 255), 'light': (123, 146, 171, 255),
        'belly': (238, 240, 243, 255), 'fin': (56, 76, 110, 255),
        'ink': (28, 33, 40, 255), 'mark': (59, 77, 96, 255),
    },
}

# 纵深三档：``(雾化强度, 饱和度倍率, 缩放)``。
#
# 白窗零重叠（``stage.separate``）解决的是「图标被压住」，解决不了「一坨」——
# 51 条鱼在同一个平面上互不重叠，看起来仍然是一张挤满的网。真正让叠压读起来像
# 纵深的是这三档：后排的鱼更小、更淡、压在水色后面，交叠处自然成「前后关系」。
#
# **雾化只降对比度，不降白窗的不透明度**：白窗里的图标是识别对象，见 :func:`_fog`。
DEPTH_BANDS = 3
DEPTH_LOOKS = ((0.00, 1.00, 1.00),     # 最前：原色原大
               (0.26, 0.78, 0.94),     # 中景
               (0.52, 0.55, 0.88))     # 最后：饱和度 ×0.55、缩到 88%
# 雾化时向哪个颜色靠：中层的海水色（不是天空色，也不是浅滩的暖色）—— 后排的鱼
# 本来就该和它背后的水一个调子。
HAZE_COLOR = (34, 92, 122)


# 满员（拥挤度 1.0）时的体高基准由规则层给（64px = 白窗 54 + 上下各 5px 描边）。
BODY_HEIGHT = rules.BODY_HEIGHT
# 尾鳍从体后端再伸出多少（按体高比例）—— 与 :func:`rules.body_box` 共用同一张表，
# 否则「画布算出来装得下的体长」和「这里实际画的体长」会不一致，鱼会被裁掉尾巴。
TAIL_RATIO = rules.TAIL_RATIO
# 吻端锐利程度：鲨鱼尖嘴，其余圆钝。
NOSE = {GRASS_CARP: 0.10, CRUCIAN: 0.06, CARP: 0.14, PUFFER: 0.0, SHARK: 0.42}
# 背鳍 / 腹鳍：(起点 u, 终点 u, 尖端 u, 高度系数) —— 五种各不相同，是「一眼分得开」的主力。
DORSAL = {
    # 草鱼：背鳍**靠后且窄**（起 0.46 收 0.57），低平，像一条镶边
    GRASS_CARP: (0.46, 0.57, 0.52, 0.18),
    # 鲫鱼：背高、起点靠前，整个背拱起来
    CRUCIAN: (0.30, 0.60, 0.42, 0.30),
    CARP: (0.32, 0.64, 0.44, 0.24),           # 鲤鱼：长而低的连续背鳍
    PUFFER: (0.34, 0.52, 0.42, 0.16),         # 河豚：小圆鳍
    # 鲨鱼：三角背鳍，尖高过体高的一半（0.62），这是它最认得出的特征
    SHARK: (0.42, 0.56, 0.50, 0.62),
}
VENTRAL = {
    GRASS_CARP: (0.40, 0.56, 0.46, 0.22),
    CRUCIAN: (0.38, 0.54, 0.44, 0.26),
    CARP: (0.38, 0.56, 0.44, 0.24),
    PUFFER: (0.34, 0.50, 0.40, 0.18),
    SHARK: (0.26, 0.46, 0.34, 0.30),
}
# 腹部浅色带的高度：从体中线往下这一段开始泛白（占半高的比例，0.5 = 正好半个身子）。
# 鲨鱼给到 0.62 —— 「整条鲨鱼一个灰度」是所有者点名的问题，冷灰蓝的背 + 明显泛白的
# 肚子才认得出是鲨鱼。其余四种给 0.42~0.52，只是让鱼身不要一块平涂。
BELLY_LIFT = {GRASS_CARP: 0.46, CRUCIAN: 0.50, CARP: 0.44, PUFFER: 0.52, SHARK: 0.66}


def configure(crowd=1.0):
    """按图标总数定「拥挤度」。**只收体长，图标与体高都不动。**

    所有者这次的原话是「图标恒 48px，缩的是鱼体不是图标」。几何上能动的只有体长：
    体高被白窗（54px）钉死在 62px 以上，再缩就包不住图标；图标本身就是识别对象，
    缩到 29px 就认不出是哪个文件了。
    """
    global _CROWD
    _CROWD = rules.clamp(float(crowd), 0.5, 1.0)
    body_canvas.cache_clear()
    circle_mask.cache_clear()


def palette(species):
    return PALETTES.get(species, PALETTES[CRUCIAN])


def depth_level(depth):
    """``depth`` ∈ [0, 1]（1 = 最靠近镜头）→ 纵深刻 0/1/2（0 = 最前）。"""
    value = rules.clamp(float(depth), 0.0, 1.0)
    return min(DEPTH_BANDS - 1, int((1.0 - value) * DEPTH_BANDS))


def depth_scale(level):
    """这一档的精灵缩放（0.88 ~ 1.00）—— ``overlay`` 拿它算贴着不放大的图标。"""
    return DEPTH_LOOKS[int(level) % DEPTH_BANDS][2]


def _fog(colors, haze, sat):
    """按纵深把一套体色往水色靠：先压饱和（向灰），再向 ``HAZE_COLOR`` 混。

    只作用在**鱼身配色**上，白窗和图标不经过这里 —— 白窗是直接写死纯白 + 墨圈的
    （见 :func:`_draw_window`），图标是画完之后才贴的。所以后排的鱼再怎么淡，
    肚子里那个文件图标还是原色，认得出是谁。
    """
    if haze <= 0.0 and sat >= 1.0:
        return colors
    fogged = {}
    for key, rgba in colors.items():
        red, green, blue = rgba[0], rgba[1], rgba[2]
        grey = 0.299 * red + 0.587 * green + 0.114 * blue
        red = grey + (red - grey) * sat
        green = grey + (green - grey) * sat
        blue = grey + (blue - grey) * sat
        red += (HAZE_COLOR[0] - red) * haze
        green += (HAZE_COLOR[1] - green) * haze
        blue += (HAZE_COLOR[2] - blue) * haze
        fogged[key] = (int(max(0, min(255, round(red)))),
                       int(max(0, min(255, round(green)))),
                       int(max(0, min(255, round(blue)))), rgba[3])
    return fogged



def label(species):
    return rules.VARIETY_LABELS.get(species, '鱼')


# --------------------------------------------------------------------------- 几何
def _limits():
    """白窗决定的两条硬下限：体高 / 体长都必须容得下白窗 + 描边。"""
    return rules.WINDOW + 8, rules.WINDOW + 16


def body_height(species):
    """这个物种的体高（px）：白窗下限 + 体形倍率（拥挤度不参与）。"""
    return _box(species)[2]


def canvas_size(species):
    """画布边长：装得下「体长 + 尾鳍」和「倾斜 24° 后的外框」，取大者。"""
    return _box(species)[0]


def body_of(species, canvas):
    """已知画布边长时的 ``(体长, 体高)`` —— :func:`_box` 的逆运算，严格一致。"""
    _, length, height = _box(species)
    tail = round(height * TAIL_RATIO.get(species, 0.28))
    room = max(1, int(canvas) - 2 * tail - 8)
    return min(length, room), height


def visible_half(species, canvas):
    """鱼身可见部分的半高（px）：鱼能游到离水线／底边多近由它决定。

    不能拿画布半高当边界（四角是留给旋转的空白），也不能只算体高一半
    （背鳍会顶出水面），所以取「体高一半」和「背鳍尖」的大者。
    """
    _, height = body_of(species, canvas)
    lift = DORSAL.get(species, DORSAL[CRUCIAN])[3]
    return max(height / 2.0, height / 2.0 + height * lift * 0.92) + 2.0


@lru_cache(maxsize=64)
def _box(species):
    return rules.body_box(species, _CROWD)


# --------------------------------------------------------------------------- 对外
def sprite(icon_rgba, angle, species, size, mirror=False, phase=0, depth=1.0):
    """画一条鱼：``size`` 见方的画布，头朝右（或按 ``mirror`` 朝左），转 ``angle`` 度。

    ``phase`` 是尾鳍姿态（0 中 / 1 上 / 2 下），摆尾频率由 ``rules.TAIL_HZ`` 决定 ——
    五种鱼摆尾快慢不同，这是「不看颜色也能认出是谁」的第二条线索。

    ``depth`` ∈ [0, 1]：1 = 最靠近镜头，画原始大小；越靠后越小越淡（见
    :data:`DEPTH_LOOKS`）。**画布边长会跟着缩**（0.88 档是 141²而不是 160²），
    调用方按 ``sprite.size`` 定位即可，不要假设它等于 ``size``。

    纯函数（不读文件）：同一组参数永远得到同一张图 —— ``overlay`` 靠这一点把结果
    缓存进自己的表里。
    """
    phase = int(phase) % rules.TAIL_PHASES
    level = depth_level(depth)
    scale = DEPTH_LOOKS[level][2]
    body = body_canvas(species, round(float(angle)), int(size), bool(mirror), phase,
                       level).copy()
    canvas = max(1, int(round(int(size) * scale)))
    return _place_icon(body, icon_rgba, angle, canvas, mirror, grow=scale)


def big_sprite(icon_rgba, species, factor=2.2, phase=0):
    """战利品卡用的**放大**精灵：整条鱼（含白窗）按 ``factor`` 倍渲染。

    为什么不直接 ``resize(×2.2)``：鱼身上的描边是 4–6px 的硬边，插值放大之后变成
    一圈 10px 的糊边，卡片是玩家盯着看 1.8 秒的东西，糊不得。所以这里是拿 ``factor``
    重新画一遍几何（同一条曲线、同一套配色），边仍然是硬的。

    不进 ``body_canvas`` 的 LRU：一张 500² 的图约 1MB，缓存里放几张就把预算吃光了；
    调用方（``overlay``）每张卡只留当前这一张。
    """
    base = canvas_size(species)
    canvas = max(base, int(round(base * float(factor))))
    frame = _render(species, base, int(phase) % rules.TAIL_PHASES, grow=float(factor))
    return _place_icon(frame, icon_rgba, 0.0, canvas, False, grow=float(factor))


@lru_cache(maxsize=460)
def body_canvas(species, angle, size, mirror=False, phase=0, level=0):
    """鱼身（不含图标），带缓存。返回的对象**不能被调用方修改**（用前先 copy）。

    缓存键里有 ``phase``：三条尾鳍姿态各一份。容量必须盖住**整个工作集**：
    5 物种 × 5 倾斜档 × 2 朝向 × 3 姿态 = 150，而 51 条鱼是分散在这 150 个格子上
    **共用**的。实测 160 时刚好卡在边界上抖动 —— 每帧都有一条鱼撞上淘汰，重新画一张
    480² 的鱼身要 3.9ms，`fish` 那一步就常年停在 4ms。放到 320 之后工作集全部命中，
    内存代价约 25MB（平均一张 170²×4 ≈ 115KB），换回来的是整帧预算。

    v0.3 第二轮加了 ``level``（纵深三档），工作集变成 450 —— 容量跟着提到 460，
    否则每帧都有一档被淘汰（这批缓存的价值全在「不重画」，淘汰一次就是 3.9ms）。
    """
    size = max(int(WINDOW_PX) + 18, int(size))
    level = int(level) % DEPTH_BANDS
    scale = DEPTH_LOOKS[level][2]
    canvas = max(1, int(round(size * scale)))
    frame = _render(species, size, int(phase) % rules.TAIL_PHASES, grow=scale, level=level)
    if angle:
        # rotate() 正角是逆时针；屏幕坐标 y 向下，所以「头朝下（正角）」要传负的旋转量。
        frame = frame.rotate(-float(angle), resample=Image.Resampling.BICUBIC,
                             center=(canvas / 2.0, canvas / 2.0))
    if mirror:
        frame = frame.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    return frame


def _place_icon(body, icon_rgba, angle, size, mirror, grow=1.0):
    """把图标裁成圆形贴进白窗。

    为什么要裁圆：白窗是圆的（直径 = 图标 + 14），方图标的四角在半径 1.41×半边长处，
    比白窗半径还大 —— 不裁就会从白窗里戳出来。裁成圆之后，四周白边恒为 7px。

    ``grow`` 只给战利品卡的大图用：白窗和图标一起按同倍率放大，否则一张 2.2 倍的鱼
    身上会嵌着一个 48px 的小窗，看起来像贴错了图。
    """
    if icon_rgba is None:
        return body
    center = int(size) / 2.0
    icon = icon_rgba if icon_rgba.mode == 'RGBA' else icon_rgba.convert('RGBA')
    side = int(round(ICON_PX * float(grow)))
    if icon.size != (side, side):
        icon = icon.resize((side, side), Image.Resampling.LANCZOS)
    icon = icon.copy()
    icon.putalpha(ImageChops.multiply(icon.getchannel('A'), circle_mask(side)))
    # 图标跟着鱼身微转（但不镜像）：镜像会把它里面的文字翻过来。
    effective = -float(angle) if mirror else float(angle)
    if effective:
        icon = icon.rotate(effective, resample=Image.Resampling.BICUBIC)
    body.alpha_composite(icon, (round(center - icon.width / 2.0),
                                round(center - icon.height / 2.0)))
    return body


@lru_cache(maxsize=4)
def circle_mask(diameter):
    """直径 ``diameter`` 的圆形 alpha 蒙版（4× 画再缩，边缘柔和）。"""
    sample = 4
    size = int(diameter)
    mask = Image.new('L', (size * sample, size * sample), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * sample - 1, size * sample - 1), fill=255)
    return mask.resize((size, size), Image.Resampling.LANCZOS)


# --------------------------------------------------------------------------- 画
def _render(species, size, phase=0, grow=1.0, level=0):
    """在 2× 画布上把一条鱼画出来，再缩回 ``size * grow``。

    所有几何量都按 **1× 像素** 传进来，由 ``point()`` 统一乘超采样倍数 ——
    否则会出现「乘了两次」的经典错误（鱼被放大 2×、超出画布变成一个大方块）。

    ``grow`` 是整体倍率：战利品卡的 2.2× 大图用它，纵深后排鱼的 0.88× 也用它，
    它同时放大/缩小画布、体长体高、描边宽度和白窗，所以不同大小是**同一个造型**，
    不是把缩略图拉大。

    ``level`` 只改配色（雾化 + 压饱和），不改几何 —— 白窗和图标不受影响。
    """
    sample = SUPERSAMPLE
    grow = max(0.2, float(grow))
    canvas = max(1, int(round(size * grow)))
    span = canvas * sample
    big = Image.new('RGBA', (span, span), (0, 0, 0, 0))
    draw = ImageDraw.Draw(big)
    haze, sat, _ = DEPTH_LOOKS[int(level) % DEPTH_BANDS]
    colors = _fog(palette(species), haze, sat)
    length, height = body_of(species, size)
    length *= grow
    height *= grow
    ink = colors['ink']
    line = max(4, min(6, round(canvas * 0.028))) * sample
    center = span / 2.0
    nose = NOSE.get(species, 0.15)

    def point(x, y):
        return (center + x * sample, center + y * sample)

    tail = height * TAIL_RATIO.get(species, 0.26)
    back = -length / 2.0

    _draw_tail(draw, species, colors, point, back, tail, height, ink, line,
               sway=_SWAY[phase % rules.TAIL_PHASES])
    _draw_fins(draw, species, colors, point, length, height, ink, line)
    body = _body_shape(length, height, nose)
    draw.polygon([point(x, y) for x, y in body], fill=colors['body'])
    _stroke(draw, point, body, ink, line)
    _draw_belly(draw, species, colors, point, length, height, nose)
    _draw_markings(draw, species, colors, point, length, height, ink, line, nose)
    _draw_pectoral(draw, species, colors, point, length, height, ink, line, grow)
    _draw_window(draw, colors, point, ink, sample, grow)
    _draw_face(draw, species, colors, point, length, height, ink, line)
    return big.resize((canvas, canvas), Image.Resampling.LANCZOS)


# 尾鳍三个姿态对应的横向摆动量（乘尾鳍长度）：中间 / 上扬 / 下压。
_SWAY = (0.0, 0.62, -0.62)


def _profile(u, nose):
    """体高剖面：``u`` 从 0（尾柄）到 1（吻端），返回 0–1 的半高比例。

    鱼不是椭圆：尾柄细（0.30 起）、最高点在偏前（``u≈0.62``）、吻端圆钝。
    做成两段余弦：后段从尾柄抬到最高点，前段从最高点收向吻端（指数 <1 让吻端钝）。
    """
    if u <= 0.62:
        return 0.30 + 0.70 * math.sin(math.pi / 2.0 * (u / 0.62))
    k = (u - 0.62) / 0.38
    half = math.cos(math.pi / 2.0 * k) ** 0.62
    if nose:
        half *= 1.0 - nose * k ** 1.8
    return half


def _body_shape(length, height, nose):
    """鱼身轮廓（闭合多边形，点数够多所以边是滑的）。"""
    steps = 52
    top, bottom = [], []
    for index in range(steps + 1):
        u = index / steps
        x = -length / 2.0 + u * length
        half = height / 2.0 * _profile(u, nose)
        top.append((x, -half))
        bottom.append((x, half))
    return top + bottom[::-1]


def _stroke(draw, point, shape, ink, line):
    """闭合多边形描边（``joint='curve'`` 让拐角圆润，不然会看到棱角）。"""
    path = [point(x, y) for x, y in shape]
    draw.line(path + [path[0]], fill=ink, width=line, joint='curve')


def _draw_tail(draw, species, colors, point, back, tail, height, ink, line, sway=0.0):
    """尾鳍：鲫鱼分叉深、鲨鱼月牙、河豚小扇、草鱼/鲤鱼浅分叉。

    ``sway`` 只加在**离身体最远的那几个点**上（尾鳍外缘），尾柄不动 —— 这样摆起来
    像尾鳍在甩，而不像整条鱼在抖。
    """
    spread = height * (0.42 if species != SHARK else 0.46)
    shift = sway * tail
    if species == PUFFER:
        shape = [(back + height * 0.10, -height * 0.10),
                 (back - tail * 0.80, -height * 0.20 + shift),
                 (back - tail * 0.55, shift * 0.5),
                 (back - tail * 0.80, height * 0.20 + shift),
                 (back + height * 0.10, height * 0.10)]
    elif species == SHARK:
        shape = [(back + height * 0.10, -height * 0.10),
                 (back - tail, -spread + shift),
                 (back - tail * 0.40, -height * 0.06),
                 (back - tail * 0.40, height * 0.06),
                 (back - tail, spread + shift),
                 (back + height * 0.10, height * 0.10)]
    elif species == CRUCIAN:
        shape = [(back + height * 0.10, -height * 0.10),
                 (back - tail, -spread + shift),
                 (back - tail * 0.30, shift * 0.4),
                 (back - tail, spread + shift),
                 (back + height * 0.10, height * 0.10)]
    else:
        shape = [(back + height * 0.10, -height * 0.10),
                 (back - tail * 0.95, -spread * 0.92 + shift),
                 (back - tail * 0.46, shift * 0.45),
                 (back - tail * 0.95, spread * 0.92 + shift),
                 (back + height * 0.10, height * 0.10)]
    path = [point(x, y) for x, y in shape]
    draw.polygon(path, fill=colors['fin'])
    draw.line(path + [path[0]], fill=ink, width=line, joint='curve')


# 背鳍 / 腹鳍的位置与高度：(起点 u, 终点 u, 尖端 u, 高度系数) —— 五种各不相同。
DORSAL = {
    GRASS_CARP: (0.34, 0.58, 0.42, 0.20),     # 靠后、低而长
    CRUCIAN: (0.36, 0.62, 0.46, 0.26),        # 背高
    CARP: (0.30, 0.62, 0.42, 0.22),           # 长而低
    PUFFER: (0.32, 0.54, 0.40, 0.16),         # 小圆鳍
    SHARK: (0.44, 0.60, 0.52, 0.46),          # 明显三角
}
VENTRAL = {
    GRASS_CARP: (0.40, 0.56, 0.46, 0.22),
    CRUCIAN: (0.38, 0.54, 0.44, 0.26),
    CARP: (0.38, 0.56, 0.44, 0.24),
    PUFFER: (0.34, 0.50, 0.40, 0.18),
    SHARK: (0.30, 0.48, 0.36, 0.26),
}


def _x_of(u, length):
    return -length / 2.0 + u * length


def _draw_belly(draw, species, colors, point, length, height, nose):
    """腹部浅色带：背深腹浅，鱼身才不是一块平涂。

    上一版 ``PALETTES`` 里一直留着一个 ``belly`` 键，但**没有任何地方用它** ——
    所以五条鱼都是单色平涂，鲨鱼尤其明显（整条一个灰度）。这里补上：沿下半轮廓
    铺两层半透明的浅色（外层淡、内层更实），边缘贴着轮廓的 97%，不会漏到描边外。
    """
    lift = BELLY_LIFT.get(species, 0.46)
    steps = 36
    # 直接把「体色 → 肚皮色」的中间色算出来填实色，而不是叠半透明层：ImageDraw 往
    # RGBA 上画是不做 alpha 合成的（写进去就是那个 alpha），半透明填会把鱼身戳个洞。
    # 这条带子整个落在鱼身内部，所以「叠半透明」和「填预混色」结果一样。
    for start, ratio in ((1.0 - 2.0 * lift, 0.40), (1.0 - lift, 0.70)):
        tint = _mix(colors['body'][:3], colors['belly'][:3], ratio)
        band = []
        for index in range(steps + 1):
            u = 0.02 + 0.96 * index / steps
            half = height / 2.0 * _profile(u, nose)
            band.append((-length / 2.0 + u * length, half * max(-0.9, start)))
        for index in range(steps, -1, -1):
            u = 0.02 + 0.96 * index / steps
            half = height / 2.0 * _profile(u, nose)
            band.append((-length / 2.0 + u * length, half * 0.97))
        draw.polygon([point(x, y) for x, y in band], fill=tint + (255,))


def _mix(first, second, ratio):
    ratio = max(0.0, min(1.0, float(ratio)))
    return tuple(int(round(first[index] + (second[index] - first[index]) * ratio))
                 for index in range(3))


def _draw_fins(draw, species, colors, point, length, height, ink, line):
    """背鳍 / 腹鳍（画在鱼身**下面**，只露出轮廓外面的部分，接缝自然）。"""
    fin = colors['fin']
    thin = max(2, round(line * 0.72))
    start, stop, tip, lift = DORSAL.get(species, DORSAL[CRUCIAN])
    top = -height / 2.0 * _profile((start + stop) / 2.0, 0.0)
    shape = [(_x_of(start, length), top + line),
             (_x_of(tip, length), top - height * lift),
             (_x_of(stop, length), top + line)]
    path = [point(x, y) for x, y in shape]
    draw.polygon(path, fill=fin)
    draw.line(path + [path[0]], fill=ink, width=thin, joint='curve')
    start, stop, tip, drop = VENTRAL.get(species, VENTRAL[CRUCIAN])
    bottom = height / 2.0 * _profile((start + stop) / 2.0, 0.0)
    shape = [(_x_of(start, length), bottom - line),
             (_x_of(tip, length), bottom + height * drop),
             (_x_of(stop, length), bottom - line)]
    path = [point(x, y) for x, y in shape]
    draw.polygon(path, fill=fin)
    draw.line(path + [path[0]], fill=ink, width=thin, joint='curve')


def _draw_pectoral(draw, species, colors, point, length, height, ink, line, grow=1.0):
    """胸鳍：画在鱼身**上面**，从白窗后面伸出来。

    起点定在**白窗边缘**（``WINDOW/2 + 2``）而不是按体长比例：白窗直径 54、体高 64，
    鱼身中间那一块全是窗口，按比例画的胸鳍会被随后贴上去的图标整个盖掉。
    从窗口边缘往外长，玩家看到的才是一个「从鱼肚子里伸出来的鳍」。
    """
    thin = max(2, round(line * 0.72))
    start = (WINDOW_PX / 2.0 + 2.0) * float(grow)
    reach = height * (0.30 if species == PUFFER else 0.24)
    shape = [(start, height * 0.10), (start + reach * 0.35, height * 0.42),
             (start + reach, height * 0.16)]
    path = [point(x, y) for x, y in shape]
    draw.polygon(path, fill=colors['fin'])
    draw.line(path + [path[0]], fill=ink, width=thin, joint='curve')


def _draw_markings(draw, species, colors, point, length, height, ink, line, nose):
    """纹样：鲤鱼扇形鳞、鲨鱼鳃裂、河豚斑点+短刺、草鱼侧线、鲫鱼背部暗带。"""
    mark = colors['mark']
    thin = max(2, round(line * 0.62))
    if species == CARP:
        # 三片扇形鳞：一道道向左张开的弧，暗示鳞片覆盖
        for index in range(3):
            x = -length * 0.22 + index * length * 0.15
            a = point(x, -height * 0.34)
            b = point(x + height * 0.20, height * 0.06)
            draw.arc([a[0], a[1], b[0], b[1]], 190, 340, fill=mark, width=thin)
    elif species == SHARK:
        # 鳃裂：三道紧贴头部、略斜的短线（画在体前半截，不然会飘到肚子中间像窗口）
        for index in range(3):
            x = length * 0.10 + index * length * 0.042
            draw.line([point(x, -height * 0.20), point(x - length * 0.014, height * 0.10)],
                      fill=ink, width=thin)
    elif species == PUFFER:
        for x, y, radius in ((-0.16, -0.30, 0.075), (0.06, -0.36, 0.060),
                             (-0.30, -0.10, 0.055), (0.22, -0.26, 0.050),
                             (-0.02, -0.14, 0.045)):
            cx, cy = point(x * length, y * height)
            r = height * radius
            draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=mark)
        # 短刺：**沿体轮廓取样**再往外戳（不是画个圆环 —— 圆环会戳到白窗上去，
        # 白窗里的图标是后贴的，会把刺盖掉）。这是河豚「一眼认得出」的特征。
        for u in (0.10, 0.22, 0.34, 0.46, 0.58, 0.70, 0.82):
            half = height / 2.0 * _profile(u, 0.0)
            x = _x_of(u, length)
            spike = height * (0.17 if int(u * 100) % 2 else 0.13)
            for sign in (-1.0, 1.0):
                draw.line([point(x, sign * half * 0.94),
                           point(x - spike * 0.34, sign * (half + spike))],
                          fill=ink, width=thin)
    elif species == GRASS_CARP:
        # 侧线 + 背部一条暗带
        draw.line([point(-length * 0.36, height * 0.04), point(length * 0.26, -height * 0.02)],
                  fill=mark, width=thin)
        a = point(-length * 0.44, -height * 0.40)
        b = point(length * 0.20, -height * 0.04)
        draw.arc([a[0], a[1], b[0], b[1]], 195, 342, fill=mark, width=thin)
    else:   # 鲫鱼：背上一道银灰暗带
        a = point(-length * 0.42, -height * 0.44)
        b = point(length * 0.24, -height * 0.08)
        draw.arc([a[0], a[1], b[0], b[1]], 196, 344, fill=mark, width=thin)


def _draw_window(draw, colors, point, ink, sample, grow=1.0):
    """白肚窗：外面一圈 2px 舷窗圈，里面一块纯白（图标随后贴进去）。"""
    radius = WINDOW_PX / 2.0 * float(grow)
    rim = radius + 2.0
    a = point(-rim, -rim)
    b = point(rim, rim)
    draw.ellipse((a[0], a[1], b[0], b[1]), outline=ink, width=max(2, int(2 * sample)))
    a = point(-radius, -radius)
    b = point(radius, radius)
    draw.ellipse((a[0], a[1], b[0], b[1]), fill=(255, 255, 255, 255))


def _draw_face(draw, species, colors, point, length, height, ink, line):
    """大眼 + 白高光 + 微笑弧线（鲤鱼的嘴边再挂两根须）。

    眼睛必须让到**白窗外面**去：白窗直径 54、体高 64，鱼身中间那一块全是窗口，
    能放脸的地方只有吻端那一段。所以眼睛比上一版更靠前（``0.33L``）也更小，
    贴着嘴画 —— 这也更像卡通鱼，而不是「一个圆盘上贴两只眼」。
    """
    thin = max(2, round(line * 0.62))
    eye_x = length * 0.33
    eye_y = -height * 0.15
    radius = height * 0.13
    cx, cy = point(eye_x, eye_y)
    r = radius
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(255, 255, 255, 255),
                 outline=ink, width=thin)
    pupil = r * 0.56
    px, py = point(eye_x + radius * 0.20, eye_y + radius * 0.10)
    draw.ellipse((px - pupil, py - pupil, px + pupil, py + pupil), fill=ink)
    glint = pupil * 0.44
    gx, gy = point(eye_x + radius * 0.02, eye_y - radius * 0.32)
    draw.ellipse((gx - glint, gy - glint, gx + glint, gy + glint), fill=(255, 255, 255, 235))
    # 微笑：嘴在吻端稍后，一条向上张开的弧
    a = point(length * 0.35, height * 0.02)
    b = point(length * 0.50, height * 0.24)
    draw.arc([a[0], a[1], b[0], b[1]], 20, 150, fill=ink, width=thin)
    if species == CARP:
        # 嘴边两根短须（鲤鱼独有）：从嘴角向下垂一点再回勾，像胡须而不是尖刺
        whisker = max(2, round(thin * 0.8))
        for index, (drop, out) in enumerate(((0.16, 0.44), (0.24, 0.40))):
            path = [point(length * 0.46, height * 0.16),
                    point(length * out, height * drop),
                    point(length * (out + 0.05), height * (drop + 0.18))]
            draw.line(path, fill=ink, width=whisker, joint='curve')
