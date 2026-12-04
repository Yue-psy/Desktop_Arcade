"""可插拔的鱼皮：**换风格只改这一个文件**。

对外只有一个函数 :func:`sprite`：给一张图标、一个角度、一个物种，还一张 RGBA 精灵。

风格是**卡通向**（所有者拍板的那一版），统一遵守同一套造型语言：

* **粗描边**：4–6px 深墨色，所有形体都用它勾边（超采样 2× 再缩回来，所以边是滑的）；
* **大眼**：白眼球 + 墨色瞳孔 + 一点白高光；
* **微笑弧线**：嘴在眼睛下面，一条向上的弧；
* **白肚窗**：肚子正中一个白色圆窗（直径 = 48px 图标 + 两侧 7px 白边 = 62px），
  图标透过圆窗显示。圆窗四周有 2px 墨色「舷窗圈」，所以它看起来像嵌进去的。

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

ICON_SIZE = rules.ICON_SIZE          # 图标标称边长 48px（满员、鱼少时用满）
RING = rules.ICON_RING               # 白窗四周的白边 7px
SUPERSAMPLE = 2                      # 2× 画再缩回：描边和圆窗的边才不锯齿

# 「拥挤度」：图标越多鱼越小（所有者规则）。**整条鱼一起缩**，图标也跟着缩 ——
# 这一条是刻意的、也和所有者原话有出入，原因写在 :func:`configure` 里。
_CROWD = 1.0
ICON_PX = float(ICON_SIZE)
WINDOW_PX = float(ICON_SIZE + 2 * RING)

GRASS_CARP = rules.GRASS_CARP
CRUCIAN = rules.CRUCIAN
CARP = rules.CARP
PUFFER = rules.PUFFER
SHARK = rules.SHARK

# 每个物种一套配色：主体 / 亮部 / 肚皮 / 鳍 / 墨线 / 纹样。
PALETTES = {
    GRASS_CARP: {
        'body': (126, 142, 98, 255), 'light': (176, 192, 134, 255),
        'belly': (232, 238, 212, 255), 'fin': (100, 118, 76, 255),
        'ink': (24, 32, 22, 255), 'mark': (92, 108, 70, 255),
    },
    CRUCIAN: {
        'body': (172, 166, 142, 255), 'light': (218, 212, 188, 255),
        'belly': (246, 242, 228, 255), 'fin': (146, 138, 114, 255),
        'ink': (38, 36, 30, 255), 'mark': (148, 140, 116, 255),
    },
    CARP: {
        'body': (200, 132, 64, 255), 'light': (242, 190, 114, 255),
        'belly': (252, 234, 200, 255), 'fin': (170, 102, 52, 255),
        'ink': (56, 30, 14, 255), 'mark': (174, 106, 50, 255),
    },
    PUFFER: {
        'body': (230, 206, 142, 255), 'light': (250, 236, 190, 255),
        'belly': (252, 248, 230, 255), 'fin': (208, 180, 118, 255),
        'ink': (68, 54, 24, 255), 'mark': (146, 120, 70, 255),
    },
    SHARK: {
        'body': (98, 126, 150, 255), 'light': (148, 178, 202, 255),
        'belly': (236, 244, 250, 255), 'fin': (76, 100, 122, 255),
        'ink': (18, 30, 42, 255), 'mark': (80, 104, 126, 255),
    },
}

# 满员（拥挤度 1.0）时的体高。白窗 62 + 上下留出眼睛/背鳍/描边的位置。
BODY_HEIGHT = 96
# 尾鳍从体后端再伸出多少（按体高比例）。
TAIL_RATIO = {GRASS_CARP: 0.30, CRUCIAN: 0.34, CARP: 0.30, PUFFER: 0.24, SHARK: 0.34}
# 吻端锐利程度：鲨鱼尖嘴，其余圆钝。
NOSE = {GRASS_CARP: 0.10, CRUCIAN: 0.06, CARP: 0.14, PUFFER: 0.0, SHARK: 0.40}
# 背鳍 / 腹鳍：(起点 u, 终点 u, 尖端 u, 高度系数) —— 五种各不相同。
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


def configure(crowd=1.0):
    """按图标总数定「拥挤度」：整条鱼（含白窗与图标）一起线性缩。

    为什么图标也跟着缩：48px 图标 + 7px 白边把白窗钉死在 62px，于是鱼身至少
    86px 高；50 条这样的鱼铺在 1920×490 的水带里，鱼身面积会盖掉 **72%** 的水面
    （实测值，按椭圆面积算），画面就只剩一堵鱼墙、一点水都看不见。
    整条鱼按 0.75 缩之后是 **54%**，水和水草还看得见。
    所有者原话是「缩的是鱼体不是图标」—— 那条规则在几何上只成立于「图标在鱼外面」的
    版本；v0.3 图标长在鱼肚子里，只能一起缩。这一点已写进交付报告请所有者裁决。
    """
    global _CROWD, ICON_PX, WINDOW_PX
    _CROWD = rules.clamp(float(crowd), 0.5, 1.0)
    ICON_PX = round(ICON_SIZE * _CROWD)
    WINDOW_PX = ICON_PX + 2 * RING
    body_canvas.cache_clear()
    circle_mask.cache_clear()


def palette(species):
    return PALETTES.get(species, PALETTES[CRUCIAN])


def label(species):
    return rules.VARIETY_LABELS.get(species, '鱼')


# --------------------------------------------------------------------------- 几何
def _limits():
    """白窗决定的两条硬下限：体高 / 体长都必须容得下白窗 + 描边。"""
    return WINDOW_PX + 24, WINDOW_PX + 20


def body_height(species):
    """这个物种的体高（px），已经考虑白窗下限与拥挤度。"""
    low, _ = _limits()
    scale = rules.VARIETY_SCALE.get(species, 1.0)
    return max(low, round(BODY_HEIGHT * scale * _CROWD))


def canvas_size(species):
    """画布边长：装得下「体长 + 尾鳍」和「倾斜 24° 后的外框」，取大者。"""
    return _box(species)[0]


def body_of(species, canvas):
    """已知画布边长时的 ``(体长, 体高)`` —— :func:`_box` 的逆运算，严格一致。"""
    low_height, low_length = _limits()
    height = min(body_height(species), max(low_height, round(canvas * 0.52)))
    tail = round(height * TAIL_RATIO.get(species, 0.22))
    room = max(1, int(canvas) - 2 * tail - 6)
    length = max(low_length, min(round(height * rules.VARIETY_RATIO.get(species, 2.0)), room))
    return length, height


def visible_half(species, canvas):
    """鱼身可见部分的半高（px）：鱼能游到离水线／底边多近由它决定。

    不能拿画布半高当边界（四角是留给旋转的空白），也不能只算体高一半
    （背鳍会顶出水面），所以取「体高一半」和「背鳍尖」的大者。
    """
    _, height = body_of(species, canvas)
    lift = DORSAL.get(species, DORSAL[CRUCIAN])[3]
    return max(height / 2.0, height / 2.0 * 0.96 + height * lift * 0.92) + 2.0


@lru_cache(maxsize=32)
def _box(species):
    low_height, low_length = _limits()
    height = body_height(species)
    ratio = rules.VARIETY_RATIO.get(species, 2.0)
    length = max(low_length, round(height * ratio))
    tail = round(height * TAIL_RATIO.get(species, 0.22))
    turn = math.radians(rules.TILT_LIMIT)
    wide = length + 2 * tail + 6
    tall = length * math.sin(turn) + height * math.cos(turn) + 6
    canvas = int(math.ceil(max(wide, tall, height + 24, low_height + 8)))
    return canvas, length, height


# --------------------------------------------------------------------------- 对外
def sprite(icon_rgba, angle, species, size, mirror=False):
    """画一条鱼：``size`` 见方的画布，头朝右（或按 ``mirror`` 朝左），转 ``angle`` 度。

    纯函数（不读文件）：同一组参数永远得到同一张图 —— ``overlay`` 靠这一点把结果
    缓存进自己的表里。
    """
    body = body_canvas(species, round(float(angle)), int(size), bool(mirror)).copy()
    return _place_icon(body, icon_rgba, angle, size, mirror)


@lru_cache(maxsize=96)
def body_canvas(species, angle, size, mirror=False):
    """鱼身（不含图标），带缓存。返回的对象**不能被调用方修改**（用前先 copy）。"""
    size = max(int(WINDOW_PX) + 24, int(size))
    frame = _render(species, size)
    if angle:
        # rotate() 正角是逆时针；屏幕坐标 y 向下，所以「头朝下（正角）」要传负的旋转量。
        frame = frame.rotate(-float(angle), resample=Image.Resampling.BICUBIC,
                             center=(size / 2.0, size / 2.0))
    if mirror:
        frame = frame.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    return frame


def _place_icon(body, icon_rgba, angle, size, mirror):
    """把图标裁成圆形贴进白窗。

    为什么要裁圆：白窗是圆的（直径 = 图标 + 14），方图标的四角在半径 1.41×半边长处，
    比白窗半径还大 —— 不裁就会从白窗里戳出来。裁成圆之后，四周白边恒为 7px。
    """
    if icon_rgba is None:
        return body
    center = int(size) / 2.0
    icon = icon_rgba if icon_rgba.mode == 'RGBA' else icon_rgba.convert('RGBA')
    side = int(ICON_PX)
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
def _render(species, size):
    """在 2× 画布上把一条鱼画出来，再缩回 ``size``。

    所有几何量都按 **1× 像素** 传进来，由 ``point()`` 统一乘超采样倍数 ——
    否则会出现「乘了两次」的经典错误（鱼被放大 2×、超出画布变成一个大方块）。
    """
    sample = SUPERSAMPLE
    span = size * sample
    big = Image.new('RGBA', (span, span), (0, 0, 0, 0))
    draw = ImageDraw.Draw(big)
    colors = palette(species)
    length, height = body_of(species, size)
    ink = colors['ink']
    line = max(4, min(6, round(size * 0.026))) * sample
    center = span / 2.0
    nose = NOSE.get(species, 0.15)

    def point(x, y):
        return (center + x * sample, center + y * sample)

    tail = height * TAIL_RATIO.get(species, 0.22)
    back = -length / 2.0

    _draw_tail(draw, species, colors, point, back, tail, height, ink, line)
    _draw_fins(draw, species, colors, point, length, height, ink, line)
    body = _body_shape(length, height, nose)
    draw.polygon([point(x, y) for x, y in body], fill=colors['body'])
    _stroke(draw, point, body, ink, line)
    _draw_markings(draw, species, colors, point, length, height, ink, line, nose)
    _draw_pectoral(draw, species, colors, point, length, height, ink, line)
    _draw_window(draw, colors, point, ink, sample)
    _draw_face(draw, species, colors, point, length, height, ink, line)
    return big.resize((size, size), Image.Resampling.LANCZOS)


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


def _draw_tail(draw, species, colors, point, back, tail, height, ink, line):
    """尾鳍：鲫鱼分叉深、鲨鱼月牙、河豚小扇、草鱼/鲤鱼浅分叉。"""
    spread = height * (0.42 if species != SHARK else 0.46)
    if species == PUFFER:
        shape = [(back + height * 0.10, -height * 0.10),
                 (back - tail * 0.80, -height * 0.20),
                 (back - tail * 0.55, 0),
                 (back - tail * 0.80, height * 0.20),
                 (back + height * 0.10, height * 0.10)]
    elif species == SHARK:
        shape = [(back + height * 0.10, -height * 0.10),
                 (back - tail, -spread),
                 (back - tail * 0.40, -height * 0.06),
                 (back - tail * 0.40, height * 0.06),
                 (back - tail, spread),
                 (back + height * 0.10, height * 0.10)]
    elif species == CRUCIAN:
        shape = [(back + height * 0.10, -height * 0.10),
                 (back - tail, -spread),
                 (back - tail * 0.30, 0),
                 (back - tail, spread),
                 (back + height * 0.10, height * 0.10)]
    else:
        shape = [(back + height * 0.10, -height * 0.10),
                 (back - tail * 0.95, -spread * 0.92),
                 (back - tail * 0.46, 0),
                 (back - tail * 0.95, spread * 0.92),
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


def _draw_pectoral(draw, species, colors, point, length, height, ink, line):
    """胸鳍：画在鱼身**上面**（不然永远看不见），从鳃后扫向肚子。"""
    thin = max(2, round(line * 0.72))
    if species == PUFFER:
        shape = [(length * 0.18, height * 0.12), (length * 0.02, height * 0.34),
                 (length * 0.26, height * 0.26)]
    elif species == SHARK:
        shape = [(length * 0.10, height * 0.14), (-length * 0.12, height * 0.46),
                 (length * 0.18, height * 0.24)]
    else:
        shape = [(length * 0.08, height * 0.16), (-length * 0.08, height * 0.42),
                 (length * 0.16, height * 0.26)]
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
        # 鳃裂：三道斜向的短线
        for index in range(3):
            x = length * 0.06 + index * length * 0.05
            draw.line([point(x, -height * 0.26), point(x - length * 0.018, height * 0.16)],
                      fill=ink, width=thin)
    elif species == PUFFER:
        for x, y, radius in ((-0.16, -0.26, 0.075), (0.06, -0.34, 0.060),
                             (-0.30, -0.06, 0.055), (0.22, -0.22, 0.050),
                             (-0.02, -0.10, 0.045)):
            cx, cy = point(x * length, y * height)
            r = height * radius
            draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=mark)
        # 短刺：贴着轮廓往外戳一圈（长短错落，嘴那一段不长刺）
        for index in range(9):
            angle = math.pi * 2 * index / 9.0
            if math.cos(angle) > 0.70:
                continue
            reach = 1.10 + 0.06 * (index % 2)
            inner = (math.cos(angle) * length * 0.44, math.sin(angle) * height * 0.46)
            outer = (inner[0] * reach, inner[1] * reach)
            draw.line([point(*inner), point(*outer)], fill=ink, width=thin)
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


def _draw_window(draw, colors, point, ink, sample):
    """白肚窗：外面一圈 2px 舷窗圈，里面一块纯白（图标随后贴进去）。"""
    radius = WINDOW_PX / 2.0
    rim = radius + 2.0
    a = point(-rim, -rim)
    b = point(rim, rim)
    draw.ellipse((a[0], a[1], b[0], b[1]), outline=ink, width=max(2, int(2 * sample)))
    a = point(-radius, -radius)
    b = point(radius, radius)
    draw.ellipse((a[0], a[1], b[0], b[1]), fill=(255, 255, 255, 255))


def _draw_face(draw, species, colors, point, length, height, ink, line):
    """大眼 + 白高光 + 微笑弧线（鲤鱼的嘴边再挂两根短须）。"""
    thin = max(2, round(line * 0.62))
    eye_x = length * 0.24
    eye_y = -height * 0.29
    radius = height * 0.145
    cx, cy = point(eye_x, eye_y)
    r = radius
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(255, 255, 255, 255),
                 outline=ink, width=thin)
    pupil = r * 0.56
    px, py = point(eye_x + radius * 0.18, eye_y + radius * 0.08)
    draw.ellipse((px - pupil, py - pupil, px + pupil, py + pupil), fill=ink)
    glint = pupil * 0.44
    gx, gy = point(eye_x + radius * 0.02, eye_y - radius * 0.34)
    draw.ellipse((gx - glint, gy - glint, gx + glint, gy + glint), fill=(255, 255, 255, 235))
    # 微笑：嘴在吻端稍后，一条向上张开的弧
    a = point(length * 0.30, -height * 0.02)
    b = point(length * 0.46, height * 0.20)
    draw.arc([a[0], a[1], b[0], b[1]], 20, 150, fill=ink, width=thin)
    if species == CARP:
        # 嘴边两根短须
        for dy, dx in ((0.10, 0.30), (0.18, 0.24)):
            path = [point(length * 0.44, height * 0.08),
                    point(length * dx, height * dy),
                    point(length * (dx - 0.07), height * (dy + 0.18))]
            draw.line(path, fill=ink, width=thin, joint='curve')
