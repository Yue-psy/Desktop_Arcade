"""每帧都要重画的小件：水面条、鱼竿、鱼线、浮漂、涟漪、方向箭头、张力条、提示条。

这里全是纯绘制函数（输入数值，输出 RGBA 图），不碰窗口、不碰鼠标。之所以单独成文件，
是因为它们的大小/颜色要反复调，而 :mod:`dib.games.fishing.overlay` 里混着窗口生命
周期，改起来容易误伤。
"""

from __future__ import annotations

import math

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .scene import ACCENT, FOAM, SURFACE_WATER, load_font, water_line

BOBBER_FILL = (255, 247, 214)
BOBBER_RING = (240, 120, 60)
LINE_COLOR = (226, 244, 255)
TENSION_LOW = (108, 214, 148)
TENSION_MID = (244, 206, 108)
TENSION_HIGH = (238, 96, 84)
STROKE = (10, 22, 32)

# 水面条的厚度：水线基准线以上 26px 到以下 8px（水线振幅 ±6px，都装得下）。
SURFACE_ABOVE = 26
SURFACE_BELOW = 8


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
    draw = ImageDraw.Draw(frame)
    # 1) 水线以下填水色（多边形一次填完，不做蒙版）
    draw.polygon([(0, height + 2), (width, height + 2)] + list(reversed(local)),
                 fill=SURFACE_WATER)
    # 2) 桥桩与倒影跨过水线：桥那一段直接用底图裁片盖回来
    if pier_crop is not None and pier_width > 0:
        frame.paste(pier_crop, (0, 0))
    # 3) 水面高光：一条亮线 + 线上方一条更淡的线（代替模糊发光）
    draw.line([(x, y - 2) for x, y in local], fill=(198, 236, 255), width=1, joint='curve')
    draw.line(local, fill=FOAM, width=2, joint='curve')
    # 4) 水面碎光：几段会漂移的短亮线
    for index in range(max(6, width // 190)):
        x = (index * 263 + phase * 42.0) % (width + 120) - 60
        y = water_y + math.sin(index * 1.7 + phase * 1.3) * 3.0 - strip_top
        span = 18 + (index % 4) * 9
        draw.line([(x, y), (x + span, y)], fill=(236, 250, 255), width=1)
    return frame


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


def arrow(direction, size=92, progress=1.0, hot=False):
    """方向箭头：一个粗雪佛龙 + 外描边，``progress`` 让箭头随倒计时缩短。"""
    size = max(40, int(size))
    frame = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)
    center = size / 2.0
    fill = (255, 240, 168, 255) if hot else (255, 255, 255, 240)
    shadow = (12, 26, 38, 210)
    reach = size * 0.34
    thick = max(6.0, size * 0.13)
    span = size * 0.30 * max(0.35, progress)

    def chevron(offset, color):
        draw.line([(center - span, center + reach * 0.55 + offset),
                   (center, center - reach * 0.55 + offset)], fill=color,
                  width=int(thick), joint='curve')
        draw.line([(center, center - reach * 0.55 + offset),
                   (center + span, center + reach * 0.55 + offset)], fill=color,
                  width=int(thick), joint='curve')

    chevron(3, shadow)
    chevron(0, fill)
    if progress < 0.999:
        # 倒计时环：外圈画一段弧，剩余时间越少越短
        box = (4, 4, size - 4, size - 4)
        draw.arc(box, start=-90, end=-90 + 360 * progress, fill=ACCENT + (200,), width=2)
    rotated = frame.rotate(-ARROW_ART.get(direction, 0), resample=Image.Resampling.BICUBIC)
    return rotated


def tension_bar(value, width=34, height=260):
    """右侧竖版张力条：绿→琥珀→红渐变，随时可见。``value`` 0–1。"""
    value = max(0.0, min(1.0, float(value)))
    frame = Image.new('RGBA', (width, height + 26), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)
    track = (10, 22, 30, 205)
    draw.rounded_rectangle((1, 1, width - 2, height), radius=width // 2, fill=track,
                           outline=(120, 180, 214, 190), width=1)
    inner = width - 10
    fill_height = int((height - 10) * value)
    for offset in range(fill_height):
        ratio = offset / max(1, height - 10)
        if ratio < 0.5:
            color = _mix(TENSION_LOW, TENSION_MID, ratio / 0.5)
        else:
            color = _mix(TENSION_MID, TENSION_HIGH, (ratio - 0.5) / 0.5)
        y = height - 5 - offset
        draw.line((5, y, 5 + inner, y), fill=color + (240,))
    # 三档刻度：34% / 68% / 100%（三次拖错就满）
    for step in (WRONG_STEPS[0], WRONG_STEPS[1], 1.0):
        y = height - 5 - int((height - 10) * step)
        draw.line((3, y, width - 3, y), fill=(255, 255, 255, 90), width=1)
    return frame


WRONG_STEPS = (0.34, 0.68)


def _mix(first, second, ratio):
    ratio = max(0.0, min(1.0, ratio))
    return tuple(round(first[index] + (second[index] - first[index]) * ratio) for index in range(3))


def toast(text, font=None, padding=12, color=(232, 245, 252)):
    """提示条：圆角深色底 + 一行字，画在画面下方中间。"""
    font = font or load_font(16)
    probe = ImageDraw.Draw(Image.new('RGBA', (1, 1)))
    box = probe.textbbox((0, 0), text, font=font)
    width = box[2] - box[0] + padding * 2
    height = box[3] - box[1] + padding * 2
    frame = Image.new('RGBA', (max(24, width), max(20, height)), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)
    draw.rounded_rectangle((0, 0, frame.width - 1, frame.height - 1), radius=frame.height // 2,
                           fill=(8, 18, 26, 210), outline=ACCENT + (140,), width=1)
    draw.text((frame.width / 2, frame.height / 2), text, font=font, anchor='mm', fill=color)
    return frame
