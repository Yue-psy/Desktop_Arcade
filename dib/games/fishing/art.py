"""每帧都要重画的小件：水面条、鱼竿、鱼线、浮漂、涟漪、方向箭头、张力条、提示条。

这里全是纯绘制函数（输入数值，输出 RGBA 图），不碰窗口、不碰鼠标。之所以单独成文件，
是因为它们的大小/颜色要反复调，而 :mod:`dib.games.fishing.overlay` 里混着窗口生命
周期，改起来容易误伤。
"""

from __future__ import annotations

import math

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .scene import ACCENT, FOAM, SURFACE_FLAT, SURFACE_WATER, load_font, water_line

BOBBER_FILL = (255, 247, 214)
BOBBER_RING = (240, 120, 60)
LINE_COLOR = (226, 244, 255)
TENSION_LOW = (108, 214, 148)
TENSION_MID = (244, 206, 108)
TENSION_HIGH = (238, 96, 84)
STROKE = (10, 22, 32)

# 水面条的厚度：水线基准线以上 26px 到以下 18px。上面装得下 ±6px 的水线振幅，
# 下面装得下最厚 10px 的白沫带 —— 并且这一段高度在底图里恒等于 SURFACE_WATER
# （见 ``scene.SURFACE_FLAT``），接缝处不会有色差横线。
SURFACE_ABOVE = 26
SURFACE_BELOW = SURFACE_FLAT


def strip_height():
    return SURFACE_ABOVE + SURFACE_BELOW


def surface_strip(width, strip_top, water_y, phase, sky_crop, pier_crop, pier_width):
    """水面条：水线以上是壁纸，以下是水；再画一道会随正弦摆动的高光。

    每帧都要重画，所以这里**只做一次拷贝 + 一次多边形填充 + 一条折线**：
    早先用「多边形蒙版 + paste + 高斯模糊发光」实现，一次要 10ms 以上，直接吃掉
    60fps 的预算。现在整条 1920×34 的构造在 1ms 上下（真机实测写在验收记录里）。

    ``pier_crop`` 是底图在同样高度上的切片 —— 桥桩和它的倒影**跨过**水线，
    必须盖回来，否则每帧重画的水面会把桥桩的上半截擦掉。
    """
    height = strip_height()
    frame = sky_crop.copy() if sky_crop is not None else Image.new('RGB', (width, height),
                                                                 SURFACE_WATER)
    points = water_line(width, water_y, phase)
    local = [(x, max(-2.0, min(height + 2.0, y - strip_top))) for x, y in points]
    # RGBA 模式：下面几层半透明的白沫/反光要靠它做 alpha 混合（RGB 模式下 4 元组
    # 颜色会被直接截成不透明，白沫带就成了一条死白的粗线）。
    draw = ImageDraw.Draw(frame, 'RGBA')
    # 1) 水线以下填水色（多边形一次填完，不做蒙版）
    draw.polygon([(0, height + 2), (width, height + 2)] + list(reversed(local)),
                 fill=SURFACE_WATER)
    # 2) 桥桩与倒影跨过水线：桥那一段直接用底图裁片盖回来
    if pier_crop is not None and pier_width > 0:
        frame.paste(pier_crop, (0, 0))
    # 3) 白沫带：6~10px 厚，厚度跟着 x 正弦变化 —— 上一版是一条硬直的 2px 线，
    #    水线看着像用尺子画的。厚度也走正弦，「浪头」处厚、浪谷处薄。
    foam = [(x, y + 7.0 + 3.0 * math.sin(x / 73.0 + phase * 2.3)) for x, y in local]
    draw.polygon(foam + list(reversed(local)), fill=FOAM + (182,))
    #    再压一道更亮的「浪尖」：厚度和相位都换一条更短的波长，边缘才会碎成一片一片，
    #    而不是跟着水线画一条等宽的弧。
    crest = [(x, y + 2.5 + 2.0 * math.sin(x / 31.0 - phase * 1.9)) for x, y in local]
    draw.polygon(crest + list(reversed(local)), fill=FOAM + (228,))
    # 4) 水面反光：水线以上一条很淡的亮带（12px，跟着另一条正弦），
    #    让水面「有厚度」而不是一张纸的边。
    reflect = [(x, y - 9.0 - 2.5 * math.sin(x / 51.0 - phase * 1.4)) for x, y in local]
    draw.polygon(local + list(reversed(reflect)), fill=(206, 238, 255, 26))
    # 5) 水面高光：一条亮线 + 线上方一条更淡的线（代替模糊发光）
    draw.line([(x, y - 2) for x, y in local], fill=(198, 236, 255, 120), width=1, joint='curve')
    draw.line(local, fill=FOAM + (238,), width=2, joint='curve')
    # 6) 水面碎光：几段会漂移的短亮线
    for index in range(max(6, width // 190)):
        x = (index * 263 + phase * 42.0) % (width + 120) - 60
        y = water_y + math.sin(index * 1.7 + phase * 1.3) * 3.0 - strip_top
        span = 18 + (index % 4) * 9
        draw.line([(x, y), (x + span, y)], fill=(236, 250, 255, 210), width=1)
    return frame


# 水面条一次性构造要 4.2ms（960 个采样点 × 两次 sin + 两条 960 段的折线）。相位是
# 单调递增的，所以把相位切成 1/90 弧度的桶（每桶约 82ms、水面最多挪 0.07px），每个桶
# 只算一次 —— overlay 那边按桶取，命中就是一次贴图。
SURFACE_BUCKETS = 90


def surface_bucket(phase):
    """相位 → 桶号（看清 ``SURFACE_BUCKETS`` 的注释：这是省掉 4.2ms/帧的关键）。"""
    return int(math.floor(float(phase) / (math.tau / SURFACE_BUCKETS)))


def rod(length, angle, thickness=6):
    """鱼竿：从支点竖直向上、再转 ``angle`` 度（正 = 向右）。

    画布是 ``2L × (L + pad)``，支点在**底边中点**：转到 ±100° 也不会被裁。
    """
    length = max(40, int(length))
    pad = 10
    width = length * 2 + pad * 2
    height = length + pad * 2
    frame = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)
    pivot = (width / 2.0, height - pad)
    radians = math.radians(angle)
    tip = (pivot[0] + math.sin(radians) * length, pivot[1] - math.cos(radians) * length)
    # 竿身：靠近手的一端粗、竿梢细
    base_half = max(2.0, thickness / 2.0)
    tip_half = 1.0
    nx, ny = math.cos(radians), math.sin(radians)          # 竿的法线方向
    draw.polygon([
        (pivot[0] - nx * base_half, pivot[1] - ny * base_half),
        (tip[0] - nx * tip_half, tip[1] - ny * tip_half),
        (tip[0] + nx * tip_half, tip[1] + ny * tip_half),
        (pivot[0] + nx * base_half, pivot[1] + ny * base_half),
    ], fill=(196, 152, 96, 255))
    # 竿梢一点点亮，竿尾（手把）压深
    draw.line([(pivot[0] - nx * base_half, pivot[1] - ny * base_half),
               (tip[0], tip[1])], fill=(232, 200, 150, 200), width=1)
    handle = 0.16
    draw.line([(pivot[0], pivot[1]),
               (pivot[0] + math.sin(radians) * length * handle,
                pivot[1] - math.cos(radians) * length * handle)],
              fill=(62, 42, 28, 255), width=max(4, int(thickness)))
    # 绕线轮
    reel = (pivot[0] + math.sin(radians) * length * 0.18 + nx * 7,
            pivot[1] - math.cos(radians) * length * 0.18 + ny * 7)
    draw.ellipse((reel[0] - 5, reel[1] - 5, reel[0] + 5, reel[1] + 5),
                 fill=(70, 82, 92, 255), outline=(200, 220, 232, 220), width=1)
    return frame


def line_box_point(rod_tip, bobber, sag=None):
    """鱼线在两点之间的控制点：``sag`` 为 None 时用「抬高」的抛物线（甩杆飞行）。"""
    mid = ((rod_tip[0] + bobber[0]) / 2.0, (rod_tip[1] + bobber[1]) / 2.0)
    if sag is None:
        return (mid[0], min(rod_tip[1], bobber[1]) - 40.0)
    return (mid[0], mid[1] + sag)


def fishing_line(start, control, end, spacing=1.0):
    """贝塞尔鱼线的一串采样点（画到 bbox 图层里）。"""
    from .rules import quadratic_point

    length = math.hypot(end[0] - start[0], end[1] - start[1])
    steps = max(8, int(length / max(2.0, spacing)))
    return [quadratic_point(start, control, end, index / steps) for index in range(steps + 1)]


def bobber(flash=0.0):
    """浮漂：上红下白的圆球 + 顶上一根小天线。``flash`` 0–1 让它发光（咬钩提示）。"""
    size = 22
    frame = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)
    center = size / 2.0
    radius = size / 2.0 - 2
    draw.ellipse((center - radius, center - radius, center + radius, center + radius),
                 fill=BOBBER_FILL + (255,), outline=BOBBER_RING + (255,), width=2)
    draw.pieslice((center - radius, center - radius, center + radius, center + radius),
                  180, 360, fill=BOBBER_RING + (255,))
    draw.line([(center, 1), (center, center - radius + 1)], fill=(52, 60, 70, 255), width=2)
    if flash > 0:
        alpha = int(150 * min(1.0, flash))
        glow = Image.new('RGBA', (size, size), (0, 0, 0, 0))
        ImageDraw.Draw(glow).ellipse((center - radius - 2, center - radius - 2,
                                      center + radius + 2, center + radius + 2),
                                     outline=(255, 236, 168, alpha), width=2)
        frame = Image.alpha_composite(frame, glow.filter(ImageFilter.GaussianBlur(1.2)))
    return frame


def ripple(radius, alpha):
    """一圈涟漪（同心圆环）。"""
    radius = max(2.0, float(radius))
    size = int(radius * 2 + 6)
    frame = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)
    center = size / 2.0
    draw.ellipse((center - radius, center - radius * 0.45, center + radius, center + radius * 0.45),
                 outline=(214, 240, 255, int(max(0, min(255, alpha)))), width=2)
    return frame


def splash(size=110, color=(226, 246, 255)):
    """落水水花：中心一圈亮盘 + 放射状短线（一次性小动画，用一次就丢）。"""
    frame = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)
    center = size / 2.0
    draw.ellipse((center - size * 0.18, center - size * 0.06,
                  center + size * 0.18, center + size * 0.06),
                 fill=color + (70,))
    for index in range(7):
        angle = math.tau * index / 7.0
        x0 = center + math.cos(angle) * size * 0.10
        y0 = center + math.sin(angle) * size * 0.04
        x1 = center + math.cos(angle) * size * 0.30
        y1 = center + math.sin(angle) * size * 0.13
        draw.line([(x0, y0), (x1, y1)], fill=color + (150,), width=2)
    return frame


ARROW_ART = {'up': 0, 'right': 90, 'down': 180, 'left': 270}
ARROW_SIZE = 148          # 箭头层边长：够大（≥64px 的箭头本体）又不至于遮住鱼


def arrow(angle=0.0, size=ARROW_SIZE, progress=1.0, scale=1.0, hot=True, warn=False):
    """挣扎方向箭头：**一块深色圆底板 + 一个粗雪佛龙**。

    和上一版的三点不同（都是实机截图逼出来的）：
    * 底板是深色半透明的 —— 箭头要压在壁纸/水面上，没有底板在浅色天空里会糊掉；
    * ``angle`` 是**连续角度**：换方向时由 overlay 做 120ms 的插值，箭头是转过去的，
      不是「啪」一下换一个；
    * ``scale`` 让箭头随剩余时间轻微脉动（呼吸感），``warn`` 时整支变红并闪。

    判定窗口的倒计时用底板外圈的一段弧表示（``progress`` 1→0）。
    """
    size = max(72, int(size))
    frame = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)
    radius = size / 2.0 - 2
    plate = (6, 18, 28, 172)
    draw.ellipse((2, 2, size - 2, size - 2), fill=plate,
                 outline=(124, 198, 255, 110) if not warn else (255, 120, 108, 150), width=2)
    if progress > 0.02:
        draw.arc((4, 4, size - 4, size - 4), start=-90, end=-90 + 360 * progress,
                 fill=ACCENT + (235,), width=4)

    chevron = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    pen = ImageDraw.Draw(chevron)
    center = size / 2.0
    # 雪佛龙本体：宽 2*span、高 2*reach。所有者要求箭头 ≥64px，148 的底板下取
    # 0.24/0.23 → 71×68px，再加 13px 的粗描边，远看是一块很硬的图形。
    span = size * 0.24 * max(0.7, min(1.35, scale))
    reach = size * 0.23 * max(0.7, min(1.35, scale))
    thick = max(13, int(size * 0.125 * max(0.8, min(1.3, scale))))
    outline = (10, 22, 32, 225)
    if warn:
        color = (255, 108, 96, 255)
    elif hot:
        color = (255, 240, 176, 255)
    else:
        color = (176, 206, 226, 210)          # 空档：亮度压下去，但仍然看得见
    points = [(center - span, center + reach), (center, center - reach),
              (center + span, center + reach)]
    draw_points = points + [points[0]]
    pen.line(draw_points, fill=outline, width=thick + 7, joint='curve')
    pen.line(draw_points, fill=color, width=thick, joint='curve')
    if abs(angle) > 0.01:
        chevron = chevron.rotate(-float(angle), resample=Image.Resampling.BICUBIC)
    frame.alpha_composite(chevron)
    return frame


TENSION_WIDTH = 18
TENSION_HEIGHT = 240
# 填充的内边距：上下各 8px（槽的圆头要留出来），左右各 4px —— **不是各 8px**：
# 槽总共才 18px 宽，左右各让 8px 就只剩 2px 的绿线，那正是上一版「几乎看不见」的
# 原因之一。左右各 4px 之后填充有 10px 宽，远看是一条实心绿柱。
TENSION_PAD = 8
TENSION_SIDE = 4
TENSION_SLOT = (9, 20, 30, 190)          # 槽底：深到能在蓝天/水面两种背景上都立住
TENSION_RIM = (180, 220, 255, 90)        # 1px 描边：只勾个边，不抢填充
TENSION_TICK = (255, 255, 255, 110)


def tension_bar(value, width=TENSION_WIDTH, height=TENSION_HEIGHT, flash=0.0):
    """右侧竖版张力条：圆角深槽 + 从下往上的渐变填充 + 每 25% 一道刻度。

    这一版按所有者给的尺寸重做：内缩 24px（``TENSION_INSET``）、槽宽 18px、高 240px，
    槽底 ``rgba(9,20,30,190)`` 圆角 + 1px ``rgba(180,220,255,90)``，填充上下各留 8px、
    左右各 4px（见 ``TENSION_SIDE`` 的说明），每 25% 一道刻度，张力跳变时整条槽白闪
    200ms。槽顶那个「锚形小钩子」去掉了 —— 18px 宽之内画个钩子只会糊成一团墨点。

    ``flash`` 由 ``overlay`` 按「数值跳变 → 1.0，之后每帧 -0.09」推到 0，正好 ~200ms。
    """
    value = max(0.0, min(1.0, float(value)))
    flash = max(0.0, min(1.0, float(flash)))
    width = max(8, int(width))
    height = max(40, int(height))
    frame = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)
    radius = max(2, (width - 1) // 2)
    draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=radius,
                           fill=TENSION_SLOT, outline=TENSION_RIM, width=1)
    top = TENSION_PAD
    bottom = height - 1 - TENSION_PAD
    usable = max(1, bottom - top)
    inner_w = max(2, width - 2 * TENSION_SIDE)
    filled = int(round(usable * value))
    if filled > 0:
        bar = Image.new('RGBA', (inner_w, filled), (0, 0, 0, 0))
        bar_draw = ImageDraw.Draw(bar)
        for offset in range(filled):
            ratio = offset / float(usable)          # 0 = 槽底，1 = 槽顶
            color = _tension_colour(ratio)
            y = filled - 1 - offset
            bar_draw.line((0, y, inner_w - 1, y), fill=color + (255,))
        mask = Image.new('L', (inner_w, filled), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, inner_w - 1, filled - 1),
                                               radius=max(2, inner_w // 2 - 1), fill=255)
        frame.paste(bar, (TENSION_SIDE, bottom - filled + 1), mask)
    # 每 25% 一道刻度：压在填充之上，横跨整个槽宽
    for step in (0.25, 0.5, 0.75, 1.0):
        y = bottom - int(round(usable * step))
        draw.line((1, y, width - 2, y), fill=TENSION_TICK, width=1)
    if flash > 0:
        # 白闪用 composite 而不是「盖一层半透明白」：白色 alpha 叠在深色槽上会变成
        # 一片灰，看起来像「失效」；直接把整条槽向纯白混过去才是闪。
        veil = Image.new('RGBA', (width, height), (255, 255, 255, 255))
        mask = Image.new('L', (width, height), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, width - 1, height - 1), radius=radius,
            fill=max(0, min(255, int(215 * flash))))
        frame = Image.composite(veil, frame, mask)
    return frame


def _tension_colour(ratio):
    """张力→颜色：薄荷绿 → 琥珀 → 红。``ratio`` 是这一行在槽里的相对高度。"""
    if ratio < 0.5:
        return _mix(TENSION_LOW, TENSION_MID, ratio / 0.5)
    return _mix(TENSION_MID, TENSION_HIGH, (ratio - 0.5) / 0.5)


TENSION_INSET = 24         # 离屏幕右边缘多远（上一版贴边，被裁掉一半）

WRONG_STEPS = (0.34, 0.68)


def _mix(first, second, ratio):
    ratio = max(0.0, min(1.0, ratio))
    return tuple(round(first[index] + (second[index] - first[index]) * ratio) for index in range(3))


# 提示条的配色：正确＝薄荷绿、拖错＝琥珀、脱钩＝红、咬钩＝天蓝、上鱼＝金。
TOAST_COLORS = {
    'good': (132, 235, 180),
    'bad': (250, 196, 92),
    'escape': (255, 120, 108),
    'bite': (124, 198, 255),
    'catch': (255, 224, 140),
    'info': (216, 232, 240),
}
TOAST_FONT_PX = 24
TOAST_HEIGHT = 48


def toast(text, kind='info', font=None):
    """屏幕上部的提示条：24px 粗体白字 + 半透明深色圆角底板 + 左侧一道彩条。

    文字仍然是白色 —— 玩家在两种背景下（天空/水下）都要读得清；「是什么事」用左侧
    那道彩条和文字本身来说，比把字染成彩色清楚得多（彩字在深底上更花）。
    """
    font = font or load_font(TOAST_FONT_PX, bold=True)
    color = TOAST_COLORS.get(kind, TOAST_COLORS['info'])
    probe = ImageDraw.Draw(Image.new('RGBA', (1, 1)))
    box = probe.textbbox((0, 0), text, font=font)
    text_width = box[2] - box[0]
    text_height = box[3] - box[1]
    padding = 22
    height = max(TOAST_HEIGHT, text_height + 20)
    width = int(text_width + padding * 2 + 8)
    frame = Image.new('RGBA', (max(60, width), height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)
    draw.rounded_rectangle((0, 0, frame.width - 1, frame.height - 1), radius=height // 2,
                           fill=(8, 18, 26, 214), outline=(120, 186, 226, 120), width=1)
    draw.rounded_rectangle((6, 8, 11, frame.height - 9), radius=3, fill=color + (245,))
    draw.text(((frame.width + 8) / 2.0, frame.height / 2.0 - 1), text, font=font,
              anchor='mm', fill=(255, 255, 255, 250))
    return frame


def bubble(radius):
    """上浮气泡：一个半透明的小圆 + 一点高光。"""
    radius = max(2.0, float(radius))
    size = int(radius * 2 + 6)
    frame = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)
    center = size / 2.0
    draw.ellipse((center - radius, center - radius, center + radius, center + radius),
                 fill=(206, 240, 255, 46), outline=(226, 248, 255, 150), width=1)
    draw.ellipse((center - radius * 0.45, center - radius * 0.55,
                  center - radius * 0.05, center - radius * 0.15),
                 fill=(255, 255, 255, 190))
    return frame


SHAFT_SAMPLE = 4          # 光柱层按 1/4 分辨率画，再放大回去

def shafts(width, height, phase):
    """水下的斜向光柱：一帧一层（半透明），overlay 按相位轮播做「缓慢摆动」。

    两个性能决定：
    * 按 **1/4 分辨率**画完再放大 —— 光柱本来就是软的，放大插值顺便把边磨圆，
      省掉的是一次 1920×300 的高斯模糊（实测 50–70ms，一次就够毁掉 60fps）；
    * 摆动幅度只有 ±2°：光柱一抖，水下就像开了迪厅；这个幅度下它只是「水在动」。
    """
    small_w = max(8, int(width / SHAFT_SAMPLE))
    small_h = max(8, int(height / SHAFT_SAMPLE))
    frame = Image.new('RGBA', (small_w, small_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)
    for index in range(5):
        swing = math.sin(phase * 0.9 + index * 1.7) * math.radians(2.0)
        base_x = (index + 0.5) / 5.0 * small_w + math.sin(phase * 0.35 + index) * small_w * 0.012
        span = (60.0 + (index % 3) * 26.0) / SHAFT_SAMPLE
        slant = math.tan(swing + 0.28) * small_h * 0.9
        for step in range(7):
            ratio = step / 6.0
            alpha = int(13 * (1 - ratio) ** 1.4)
            top_y = ratio * small_h
            bottom_y = (ratio + 1 / 6.0) * small_h
            draw.polygon([(base_x + slant * ratio, top_y),
                          (base_x + slant * ratio + span, top_y),
                          (base_x + slant * (ratio + 0.18) + span * 1.22, bottom_y),
                          (base_x + slant * (ratio + 0.18) + span * 0.26, bottom_y)],
                         fill=(188, 232, 255, alpha))
    return frame.resize((width, height), Image.Resampling.BILINEAR)


# --------------------------------------------------------------------------- 上鱼展示
CARD_WIDTH = 520
CARD_HEIGHT = 260
CARD_FILL = (9, 20, 30, 238)          # 半透明深色底（所有者给的值）
CARD_EDGE = (180, 220, 255, 90)       # 1px 冷白描边
CARD_SPLIT = 248                      # 左（鱼）/ 右（图标 + 数值）分界


def loot_card(icon, label, stats, fish_box=(18, 30, CARD_SPLIT - 14, CARD_HEIGHT - 26),
              width=CARD_WIDTH, height=CARD_HEIGHT, name_font=None, stat_font=None):
    """战利品卡的**底板**：面板 + 右半边的图标/物种名/体长重量。左边留给鱼。

    为什么底板和鱼分开：卡片要在场 1.8 秒，鱼身每 0.3 秒换一次摆尾姿态。把不动的部分
    （面板、图标、文字，约 0.4ms/张）和会动的部分（2.2× 鱼身，约 20ms/张，开局预渲染
    三张）拆开，之后每次换姿态只要一次 ``alpha_composite``（0.3ms）。

    返回 ``(base, fish_box)``：``base`` 是 RGBA 面板，``fish_box`` 是留给鱼的矩形。
    """
    width, height = int(width), int(height)
    base = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(base)
    draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=18,
                           fill=CARD_FILL, outline=CARD_EDGE, width=1)
    # 左半边一点极淡的冷光，把鱼从面板上「托」起来（不然深色底上的深色鱼会糊在一起）。
    # 这层光必须**裁进圆角面板内**：直接 alpha_composite 会让圆角外面也沾上 4% 的 alpha，
    # 卡片看起来就像蒙了一层灰。
    glow = Image.new('RGBA', (CARD_SPLIT, height), (36, 74, 104, 96))
    mask = Image.new('L', (48, 48), 0)
    ImageDraw.Draw(mask).ellipse((4, 4, 43, 43), fill=255)
    glow.putalpha(mask.filter(ImageFilter.GaussianBlur(6)).resize((CARD_SPLIT, height),
                                                                  Image.Resampling.BILINEAR))
    shape = Image.new('L', (CARD_SPLIT, height), 0)
    ImageDraw.Draw(shape).rounded_rectangle((-18, 0, CARD_SPLIT + 18, height - 1), radius=18,
                                            fill=255)
    glow.putalpha(Image.composite(glow.getchannel('A'), Image.new('L', glow.size, 0), shape))
    base.alpha_composite(glow, (0, 0))
    # 分界线：一条 1px 的竖向冷光
    draw.line((CARD_SPLIT, 26, CARD_SPLIT, height - 26), fill=(150, 200, 236, 60), width=1)
    # 右半边：128px 图标（居中）+ 两行字
    name_font = name_font or load_font(26, bold=True)
    stat_font = stat_font or load_font(17)
    icon_side = 128
    icon_left = CARD_SPLIT + (width - CARD_SPLIT - icon_side) / 2.0
    icon_top = 28
    if icon is not None:
        art_icon = icon if icon.mode == 'RGBA' else icon.convert('RGBA')
        if art_icon.size != (icon_side, icon_side):
            art_icon = art_icon.resize((icon_side, icon_side), Image.Resampling.LANCZOS)
        base.alpha_composite(art_icon, (round(icon_left), icon_top))
    center = (CARD_SPLIT + (width - CARD_SPLIT) / 2.0)
    draw.text((center, icon_top + icon_side + 20), label, font=name_font,
              anchor='mm', fill=(240, 248, 255, 255))
    draw.text((center, icon_top + icon_side + 52), stats, font=stat_font,
              anchor='mm', fill=(168, 200, 220, 255))
    return base, fish_box


def fit_fish(image, box):
    """把 2.2× 的鱼按「等比装进 box」的方式缩小，返回 ``(图, 左上角坐标)``。"""
    left, top, right, bottom = box
    width, height = max(1, int(right - left)), max(1, int(bottom - top))
    scaled = image.copy()
    scaled.thumbnail((width, height), Image.Resampling.LANCZOS)
    return scaled, (round(left + (width - scaled.width) / 2.0),
                    round(top + (height - scaled.height) / 2.0))


def deck_splash(size=180, ratio=0.0):
    """鱼摔在栈桥上溅起的一小圈水花 + 几滴水珠（``ratio`` 0→1 是一次性的动画进度）。"""
    frame = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)
    center = size / 2.0
    fade = max(0.0, 1.0 - ratio) ** 1.4
    ring = 10.0 + 46.0 * ratio
    draw.ellipse((center - ring, center - ring * 0.34, center + ring, center + ring * 0.34),
                 outline=(214, 242, 255, int(150 * fade)), width=2)
    for index in range(7):
        angle = math.tau * index / 7.0 + 0.4
        reach = (0.18 + 0.30 * ratio) * size
        x = center + math.cos(angle) * reach
        y = center + math.sin(angle) * reach * 0.45 - 16.0 * math.sin(ratio * math.pi)
        radius = max(1.4, 4.2 * (1.0 - ratio * 0.6))
        draw.ellipse((x - radius, y - radius, x + radius, y + radius),
                     fill=(226, 246, 255, int(210 * fade)))
    return frame
