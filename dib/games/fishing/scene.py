"""钓场场景：壁纸、水下、木质栈桥、甩杆的渔夫、鱼篓，以及开局图解/结算面板。

**这里只画「不会每帧变的东西」**：整张场景在开局时合成一次，之后当成静态底图贴在
最底层窗口上，60fps 只重画水线、鱼、鱼线、浮漂这些小层。这是 60fps 的关键 ——
全屏每帧重新合成一次（1920×1040）在一台普通机器上要 10ms 以上，够不上 60fps。

所有坐标都是**画面内坐标**：工作区左上角为 ``(0, 0)``。壁纸按工作区裁好后铺满
水线以上；水线以下压暗 + 蓝色叠加 + 光柱 + 气泡 + 水面反光，这些都在合成时一次做完。
"""

from __future__ import annotations

import math
import random

from PIL import Image, ImageDraw, ImageFont, ImageFilter

# 配色（都在一处，换风格只改这里）
SKY_FALLBACK = ((104, 156, 190), (58, 96, 128))
WATER_BLUE = (18, 74, 112)
WATER_DEEP = (6, 26, 44)
# 水面附近的水色：水面条（每帧重画）和底图的水下第一层都用它，两者之间不会有色差缝。
SURFACE_WATER = (46, 108, 146)
SHAFT = (188, 232, 255)
FOAM = (226, 246, 255)
WOOD = (96, 66, 44)
WOOD_LIGHT = (146, 106, 70)
WOOD_DARK = (54, 36, 24)
WOOD_LINE = (38, 25, 17)
SILHOUETTE = (16, 24, 34)
SILHOUETTE_LIGHT = (58, 82, 104)
BASKET = (120, 84, 48)
BASKET_DARK = (78, 52, 30)
BASKET_LIGHT = (166, 122, 74)
PANEL_FILL = (12, 22, 30)
PANEL_TEXT = (232, 245, 252)
ACCENT = (124, 198, 255)
DIM = (2, 8, 14)

# 水面占整个工作区的高度比例（所有者要求水线在 52% 附近）。
WATER_RATIO = 0.52
PIER_WIDTH_RATIO = 0.30
PIER_DECK = 62          # 栈桥桥面厚度
PIER_RAIL = 128         # 桥面以上栏杆高度


def load_font(size, bold=False):
    """微软雅黑；取不到就退到 Pillow 自带位图字体（不崩、只是丑）。"""
    name = 'msyhbd.ttc' if bold else 'msyh.ttc'
    try:
        return ImageFont.truetype(f'C:/Windows/Fonts/{name}', max(8, int(size)))
    except OSError:
        try:
            return ImageFont.truetype('C:/Windows/Fonts/msyh.ttc', max(8, int(size)))
        except OSError:
            return ImageFont.load_default(max(8, int(size)))


def water_line(width, water_y, phase, amplitude=6.0):
    """水线：一条正弦扰动的水面，返回每个像素列上的 y（帧内坐标）。

    ``amplitude`` 必须和 :mod:`dib.games.fishing.overlay` 里给浮漂/鱼用的水线一致，
    否则鱼会游到水面之上、浮漂会离开水面。
    """
    points = []
    for x in range(0, width + 1, 2):
        # 两个不同波长叠加：单一正弦看起来像机器画的，叠加后像水。
        y = water_y + amplitude * math.sin(x / 118.0 + phase) + amplitude * 0.45 * math.sin(
            x / 47.0 - phase * 1.7)
        points.append((x, y))
    return points


def darken(image, factor):
    """把一张图按比例压暗（不引入 ImageEnhance 的额外对象）。"""
    return Image.eval(image, lambda value: int(value * factor))


# --------------------------------------------------------------------------- 场景
class Scene:
    """一整张静态底图 + 后续要用的几何（鱼竿支点、鱼篓、水线）。"""

    def __init__(self, image, width, height, water_y, rod_pivot, basket, pier):
        self.image = image
        self.width = width
        self.height = height
        self.water_y = water_y
        self.rod_pivot = rod_pivot
        self.basket = basket
        self.pier = pier

    @property
    def water_bounds(self):
        """水下可游区域（鱼的中心不会越界）。"""
        return (0.0, float(self.water_y) + 6.0, float(self.width), float(self.height) - 6.0)


def build_scene(wallpaper, width, height, rng=None):
    """合成整张钓场。``wallpaper`` 可以是 ``None``（读不到壁纸时用渐变天色兜底）。"""
    rng = rng if rng is not None else random.Random(0x46697368)
    width = max(320, int(width))
    height = max(240, int(height))
    water_y = int(round(height * WATER_RATIO))

    sky = _sky(wallpaper, width, height)
    image = sky.copy()
    _paint_water(image, sky, width, height, water_y, rng)
    pier_box = _paint_pier(image, width, height, water_y)
    rod_pivot = _paint_fisherman(image, width, water_y, pier_box)
    basket = _paint_basket(image, width, height)
    _paint_reflection(image, width, height, water_y, pier_box)
    _paint_vignette(image, width, height)
    return Scene(image, width, height, water_y, rod_pivot, basket, pier_box)


def _sky(wallpaper, width, height):
    """水线以上的底：真实壁纸按工作区铺满；读不到就用一条竖直渐变。"""
    if wallpaper is not None:
        try:
            source = wallpaper.convert('RGB')
            if source.size != (width, height):
                source = source.resize((width, height), Image.Resampling.LANCZOS)
            return source.copy()
        except (OSError, ValueError):
            pass
    top, bottom = SKY_FALLBACK
    strip = Image.new('RGB', (1, height))
    draw = ImageDraw.Draw(strip)
    for y in range(height):
        ratio = y / max(1, height - 1)
        draw.point((0, y), fill=tuple(
            round(top[index] + (bottom[index] - top[index]) * ratio) for index in range(3)))
    return strip.resize((width, height), Image.Resampling.BILINEAR)


def _paint_water(image, sky, width, height, water_y, rng):
    """水下：壁纸压暗 + 蓝色叠加 + 越深越暗 + 光柱 + 水面波纹 + 气泡。"""
    if water_y >= height:
        return
    region = sky.crop((0, water_y, width, height))
    region = darken(region, 0.52)
    blue = Image.new('RGB', region.size, WATER_BLUE)
    region = Image.blend(region, blue, 0.46)
    # 越往下越暗：一条竖直渐变蒙版。
    depth = Image.new('L', (1, region.height))
    for y in range(region.height):
        ratio = y / max(1, region.height - 1)
        depth.putpixel((0, y), int(30 + 120 * ratio ** 0.9))
    deep = Image.new('RGB', region.size, WATER_DEEP)
    region = Image.composite(deep, region, depth.resize(region.size, Image.Resampling.BILINEAR))
    image.paste(region, (0, water_y))

    # 水面雾化：水下最上面一段统一成 SURFACE_WATER，再往下渐隐回「壁纸透出来的水」。
    # 这一段是「会动的水线」和静态底图的接缝，必须两边同色，否则每帧都能看见一条横线。
    haze_height = min(56, max(16, (height - water_y) // 6))
    haze = Image.new('RGBA', (width, haze_height), (0, 0, 0, 0))
    haze_draw = ImageDraw.Draw(haze)
    for y in range(haze_height):
        ratio = y / max(1, haze_height - 1)
        haze_draw.line([(0, y), (width, y)],
                       fill=SURFACE_WATER + (int(238 * (1 - ratio) ** 1.5),))
    image.paste(Image.alpha_composite(image.crop((0, water_y, width, water_y + haze_height)).convert('RGBA'),
                                      haze).convert('RGB'), (0, water_y))

    overlay = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    # 光柱：从水面斜插进水里。窄、多、淡 —— 宽叶片会变成「舞台追光」，不像水下。
    depth_span = (height - water_y) * 0.72
    for _ in range(9):
        start = rng.uniform(-0.05, 1.0) * width
        span = rng.uniform(0.018, 0.055) * width
        slant = rng.uniform(0.18, 0.42) * depth_span
        for step in range(8):
            ratio = step / 7.0
            alpha = int(15 * (1 - ratio) ** 1.6)
            if alpha <= 0:
                continue
            offset = slant * ratio
            top_y = water_y + ratio * depth_span
            bottom_y = water_y + (ratio + 1 / 8) * depth_span
            draw.polygon(
                [(start + offset, top_y),
                 (start + offset + span, top_y),
                 (start + offset + span * 1.25, bottom_y),
                 (start + offset + span * 0.25, bottom_y)],
                fill=SHAFT + (alpha,),
            )
    overlay = overlay.filter(ImageFilter.GaussianBlur(2.4))
    image.paste(Image.alpha_composite(image.convert('RGBA'), overlay).convert('RGB'), (0, 0))

    draw = ImageDraw.Draw(image, 'RGBA')
    # 水面波纹：几条几乎水平的细线，越深越稀。
    for _ in range(26):
        y = water_y + int(abs(rng.gauss(0, 0.36)) * (height - water_y)) + 4
        if y >= height - 2:
            continue
        x0 = rng.uniform(0, width * 0.8)
        span = rng.uniform(0.06, 0.22) * width
        draw.line([(x0, y), (x0 + span, y)], fill=FOAM + (rng.randint(10, 26),), width=1)
    # 静态气泡：小的空心圈，给水下一点空气感。
    for _ in range(int(width * height / 52000)):
        x = rng.uniform(6, width - 6)
        y = rng.uniform(water_y + 16, height - 6)
        radius = rng.uniform(1.2, 3.4)
        draw.ellipse((x - radius, y - radius, x + radius, y + radius),
                     outline=(190, 232, 255, rng.randint(26, 60)), width=1)


def _paint_pier(image, width, height, water_y):
    """左侧木质栈桥：桥面木板 + 立柱 + 栏杆。返回桥面矩形。"""
    deck_top = water_y - PIER_DECK
    pier_width = int(width * PIER_WIDTH_RATIO)
    # 图层顶端要留出栏杆的高度：栏杆画在桥面**上方**，图层从桥面起就会被裁掉。
    layer_top = max(0, deck_top - PIER_RAIL - 16)
    layer = Image.new('RGBA', (pier_width, height - layer_top), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    origin = deck_top - layer_top        # 桥面在图层内的 y

    deck_height = 22
    # 桥面：一块块木板，接缝处压深
    plank = max(26, (pier_width - 8) // 7)
    for index, x in enumerate(range(0, pier_width, plank)):
        shade = 1.0 - (index % 3) * 0.06
        color = tuple(round(channel * shade) for channel in WOOD_LIGHT)
        draw.rectangle((x, origin, x + plank - 2, origin + deck_height), fill=color + (255,))
        draw.line((x, origin, x, origin + deck_height), fill=WOOD_LINE + (170,), width=1)
    draw.line((0, origin + deck_height, pier_width, origin + deck_height), fill=WOOD_DARK + (255,), width=3)
    draw.line((0, origin + 2, pier_width, origin + 2), fill=(188, 150, 108, 220), width=2)
    # 木纹（固定种子：同一块桥面每次画出来一样，截图对比才稳定）
    grain = random.Random(0x776F6F64)
    for _ in range(pier_width // 14):
        x = grain.uniform(0, pier_width)
        draw.line((x, origin + 4, x, origin + deck_height - 4), fill=WOOD + (70,), width=1)
    # 立柱：桥面下方插进水里的两根粗柱子
    for x in (int(pier_width * 0.22), int(pier_width * 0.82)):
        post_width = max(10, pier_width // 26)
        draw.rectangle((x - post_width // 2, origin + deck_height, x + post_width // 2,
                        water_y - layer_top + 46), fill=WOOD_DARK + (255,))
        draw.rectangle((x - post_width // 2 + 2, origin + deck_height, x - post_width // 2 + 4,
                        water_y - layer_top + 40), fill=(120, 88, 60, 160))
    # 栏杆：两根横杆 + 三根立柱
    rail_top = origin - PIER_RAIL
    for y in (rail_top, rail_top + 34):
        draw.rectangle((0, y, pier_width - 6, y + 7), fill=WOOD + (255,))
        draw.line((0, y, pier_width - 6, y), fill=(178, 132, 88, 200), width=1)
    for x in (4, int(pier_width * 0.5), pier_width - 14):
        draw.rectangle((x, rail_top, x + 8, origin), fill=WOOD_DARK + (255,))
    image.paste(Image.alpha_composite(image.crop((0, layer_top, pier_width, height)).convert('RGBA'), layer),
                (0, layer_top))
    return (0, deck_top, pier_width, deck_top + deck_height)


def _paint_fisherman(image, width, water_y, pier_box):
    """栈桥上的甩杆小人（剪影）。返回肩/手的支点 —— 鱼竿从这里转。"""
    pier_right = pier_box[2]
    feet = water_y - PIER_DECK - 2
    fx = min(pier_right - 26, max(60, int(pier_right * 0.62)))
    height = max(96, min(150, int(width * 0.075)))
    head_r = height * 0.115
    hip_y = feet - height * 0.46
    shoulder_y = feet - height * 0.84
    layer = Image.new('RGBA', (width, feet + 8), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    # 腿：两条略微分开的粗线（前腿迈出去一点，看起来是在用力）
    for offset, lean in ((-height * 0.10, -0.06), (height * 0.10, 0.10)):
        draw.line([(fx + offset * 0.3, hip_y), (fx + offset, feet)],
                  fill=SILHOUETTE + (255,), width=max(6, int(height * 0.075)))
    # 身体：上宽下窄的梯形 + 圆肩
    draw.polygon([(fx - height * 0.13, shoulder_y), (fx + height * 0.13, shoulder_y),
                  (fx + height * 0.10, hip_y + 4), (fx - height * 0.10, hip_y + 4)],
                 fill=SILHOUETTE + (255,))
    draw.ellipse((fx - height * 0.15, shoulder_y - height * 0.06,
                  fx + height * 0.15, shoulder_y + height * 0.10), fill=SILHOUETTE + (255,))
    # 头 + 帽子
    draw.ellipse((fx - head_r, shoulder_y - height * 0.20 - head_r,
                  fx + head_r, shoulder_y - height * 0.20 + head_r), fill=SILHOUETTE + (255,))
    draw.pieslice((fx - head_r * 1.05, shoulder_y - height * 0.24 - head_r * 1.1,
                   fx + head_r * 1.05, shoulder_y - height * 0.24 + head_r * 0.9),
                  180, 360, fill=SILHOUETTE + (255,))
    draw.rectangle((fx + head_r * 0.2, shoulder_y - height * 0.235 - head_r * 0.2,
                    fx + head_r * 1.9, shoulder_y - height * 0.235 + head_r * 0.16),
                   fill=SILHOUETTE + (255,))
    # 持竿的手臂：从肩到支点
    pivot = (fx + height * 0.26, shoulder_y + height * 0.02)
    draw.line([(fx + height * 0.06, shoulder_y + height * 0.02), pivot],
              fill=SILHOUETTE + (255,), width=max(5, int(height * 0.062)))
    draw.ellipse((pivot[0] - 4, pivot[1] - 4, pivot[0] + 4, pivot[1] + 4), fill=SILHOUETTE + (255,))
    # 边缘光：右上角一层极淡的冷色，把剪影从壁纸上「拔」出来
    rim = layer.filter(ImageFilter.GaussianBlur(1.6))
    rim.putalpha(rim.getchannel('A').point(lambda value: value // 5))
    layer = Image.alpha_composite(layer, rim)
    image.paste(Image.alpha_composite(image.crop((0, 0, width, feet + 8)).convert('RGBA'), layer),
                (0, 0))
    return (round(pivot[0], 1), round(pivot[1], 1))


def _paint_basket(image, width, height):
    """右下角鱼篓：上宽下窄的竹篓 + 篓口 + 编织斜纹。返回上鱼弧线的终点。"""
    box = max(64, min(104, int(width * 0.055)))
    right = width - max(24, int(width * 0.03))
    bottom = height - max(16, int(height * 0.02))
    left = right - box
    top = int(round(bottom - box * 0.78))
    layer = Image.new('RGBA', (right - left + 24, bottom - top + 24), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    dx, dy = 12, 12
    draw.polygon([(dx + box * 0.06, dy + box * 0.18), (dx + box * 0.94, dy + box * 0.18),
                  (dx + box * 0.82, dy + box * 0.78), (dx + box * 0.18, dy + box * 0.78)],
                 fill=BASKET + (255,))
    for step in range(5):
        y = dy + box * (0.24 + step * 0.12)
        draw.line((dx + box * (0.08 + step * 0.012), y, dx + box * (0.92 - step * 0.012), y),
                  fill=BASKET_DARK + (150,), width=2)
    for step in range(6):
        x = dx + box * (0.14 + step * 0.14)
        draw.line((x, dy + box * 0.2, x + box * 0.06, dy + box * 0.76), fill=BASKET_LIGHT + (110,), width=2)
    draw.ellipse((dx + box * 0.02, dy + box * 0.08, dx + box * 0.98, dy + box * 0.30),
                 fill=BASKET_LIGHT + (255,), outline=BASKET_DARK + (255,), width=2)
    draw.ellipse((dx + box * 0.10, dy + box * 0.12, dx + box * 0.90, dy + box * 0.26),
                 fill=(30, 20, 14, 210))
    image.paste(Image.alpha_composite(image.crop((left - 12, top - 12, right + 12, bottom + 12)).convert('RGBA'), layer),
                (left - 12, top - 12))
    return (round((left + right) / 2), round(top - 2))


def _paint_reflection(image, width, height, water_y, pier_box):
    """栈桥在水里的倒影：把桥面以上一条横带垂直翻转、压扁、半透明地贴下去。"""
    band = 96
    top = max(0, water_y - band)
    # 倒影往右歪一点：水面的倒影几乎不会是正下方
    offset = max(2, int(pier_box[2] * 0.04))
    source = image.crop((0, top, pier_box[2], water_y)).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    squash = max(8, int(band * 0.55))
    source = source.resize((pier_box[2] + offset, squash), Image.Resampling.BILINEAR)
    source = source.filter(ImageFilter.GaussianBlur(2.2))
    layer = source.convert('RGBA')
    layer.putalpha(layer.getchannel('A').point(lambda value: value * 0 + 52))
    region = image.crop((0, water_y, min(width, pier_box[2] + offset), min(height, water_y + squash)))
    composed = Image.alpha_composite(region.convert('RGBA'),
                                     layer.crop((0, 0, region.width, min(squash, region.height))))
    image.paste(composed.convert('RGB'), (offset, water_y))


def _paint_vignette(image, width, height):
    """四角压暗：游戏画面需要一点暗角，否则壁纸太亮会抢主体。

    注意 ``Image.composite(a, b, mask)`` 的语义是「mask 亮的地方取 a」，
    所以蒙版必须是**中间亮、四角暗**：中间 236（几乎原样）、边缘 0（压到 62% 亮度）。
    """
    mask = Image.new('L', (max(1, width // 8), max(1, height // 8)), 0)
    draw = ImageDraw.Draw(mask)
    draw.ellipse((-width // 24, -height // 24, width // 8 + width // 24, height // 8 + height // 24),
                 fill=236)
    mask = mask.filter(ImageFilter.GaussianBlur(5)).resize((width, height), Image.Resampling.BILINEAR)
    dark = darken(image, 0.62)
    image.paste(Image.composite(image, dark, mask), (0, 0))


# --------------------------------------------------------------------------- 图解 / 结算
def guide_panel(width, height, water_y, dpi=96):
    """开局的三格图画说明书。所有者明确说「文字看不懂」，所以图为主、字极少。

    返回一张**整幅画面大小**的图：半透明压暗 + 中间三格卡片。点一下任意位置跳过。
    """
    width, height = max(320, int(width)), max(240, int(height))
    panel = Image.new('RGBA', (width, height), DIM + (150,))
    draw = ImageDraw.Draw(panel)
    card = min(width * 0.86, 1000)
    card_h = min(height * 0.62, 380)
    left = (width - card) / 2
    top = (height - card_h) / 2
    draw.rounded_rectangle((left, top, left + card, top + card_h), radius=18,
                           fill=PANEL_FILL + (238,), outline=ACCENT + (200,), width=2)
    title_font = load_font(max(16, card_h * 0.075), bold=True)
    label_font = load_font(max(12, card_h * 0.055))
    draw.text((width / 2, top + card_h * 0.10), '三 步 钓 上 鱼', font=title_font,
              anchor='mm', fill=ACCENT + (255,))
    cell = card / 3.0
    boxes = [
        ('点水面上方', _guide_cast),
        ('按住往反方向拖', _guide_drag),
        ('连点三下', _guide_clicks),
    ]
    for index, (label, painter) in enumerate(boxes):
        cx = left + cell * index + cell / 2
        art_box = (cx - cell * 0.36, top + card_h * 0.20, cell * 0.72, card_h * 0.46)
        painter(draw, art_box, label_font)
        draw.text((cx, top + card_h * 0.80), label, font=label_font, anchor='mm',
                  fill=PANEL_TEXT + (255,))
    hint_font = load_font(max(11, card_h * 0.045))
    draw.text((width / 2, top + card_h * 0.92), '点一下任意位置开始 · 按 Esc 退出',
              font=hint_font, anchor='mm', fill=(150, 190, 214, 255))
    return panel


def _guide_cast(draw, box, font):
    x, y, w, h = box
    # 鱼竿
    draw.line([(x + w * 0.08, y + h * 0.92), (x + w * 0.42, y + h * 0.10)],
              fill=ACCENT + (255,), width=4)
    # 抛物线
    points = []
    for step in range(21):
        t = step / 20.0
        points.append((x + w * 0.42 + (x + w * 0.92 - x - w * 0.42) * t,
                       y + h * 0.10 - math.sin(t * math.pi) * h * 0.42 + h * 0.52 * t))
    draw.line(points, fill=PANEL_TEXT + (220,), width=2)
    # 浮漂 + 涟漪
    bx, by = points[-1]
    draw.ellipse((bx - 5, by - 5, bx + 5, by + 5), fill=(255, 158, 88, 255))
    for radius in (10, 16):
        draw.ellipse((bx - radius, by - radius * 0.5, bx + radius, by + radius * 0.5),
                     outline=PANEL_TEXT + (150,), width=1)


def _guide_drag(draw, box, font):
    x, y, w, h = box
    # 鱼 + 箭头（要求的方向）
    draw.ellipse((x + w * 0.18, y + h * 0.30, x + w * 0.82, y + h * 0.66),
                 fill=(74, 143, 181, 255), outline=(24, 60, 78, 255), width=2)
    draw.polygon([(x + w * 0.18, y + h * 0.48), (x + w * 0.02, y + h * 0.30),
                  (x + w * 0.02, y + h * 0.66)], fill=(58, 118, 152, 255))
    _arrow(draw, (x + w * 0.5, y + h * 0.16), (0, -1), h * 0.20, ACCENT + (255,))
    # 玩家要拖的方向（相反）
    _arrow(draw, (x + w * 0.5, y + h * 0.88), (0, 1), h * 0.22, (255, 214, 120, 255))
    draw.ellipse((x + w * 0.46, y + h * 0.84, x + w * 0.54, y + h * 0.94),
                 fill=(255, 214, 120, 255))


def _guide_clicks(draw, box, font):
    x, y, w, h = box
    cx, cy = x + w * 0.5, y + h * 0.5
    draw.ellipse((cx - 6, cy - 6, cx + 6, cy + 6), fill=(255, 158, 88, 255))
    for index, radius in enumerate((18, 28, 38)):
        draw.ellipse((cx - radius, cy - radius * 0.6, cx + radius, cy + radius * 0.6),
                     outline=PANEL_TEXT + (200 - index * 40,), width=2)
    for index in range(3):
        px = x + w * (0.22 + index * 0.28)
        draw.ellipse((px - 9, y + h * 0.86 - 9, px + 9, y + h * 0.86 + 9),
                     fill=ACCENT + (255,))
        draw.text((px, y + h * 0.86), str(index + 1), font=font, anchor='mm', fill=(10, 20, 28, 255))


def _arrow(draw, center, vector, length, color):
    cx, cy = center
    ex, ey = cx + vector[0] * length, cy + vector[1] * length
    draw.line([(cx, cy), (ex, ey)], fill=color, width=5)
    size = length * 0.34
    if vector[1]:
        draw.polygon([(ex, ey), (ex - size * 0.8, ey - vector[1] * size),
                      (ex + size * 0.8, ey - vector[1] * size)], fill=color)
    else:
        draw.polygon([(ex, ey), (ex - vector[0] * size, ey - size * 0.8),
                      (ex - vector[0] * size, ey + size * 0.8)], fill=color)


def settlement_panel(width, height, lines, footer='按 Esc 退出', dpi=96):
    """结算：用时 / 钓到几条。只写两行数字，不做排行榜。"""
    width, height = max(320, int(width)), max(240, int(height))
    panel = Image.new('RGBA', (width, height), DIM + (168,))
    draw = ImageDraw.Draw(panel)
    card = min(width * 0.5, 520)
    card_h = min(height * 0.42, 260)
    left = (width - card) / 2
    top = (height - card_h) / 2
    draw.rounded_rectangle((left, top, left + card, top + card_h), radius=18,
                           fill=PANEL_FILL + (242,), outline=ACCENT + (210,), width=2)
    title_font = load_font(max(18, card_h * 0.13), bold=True)
    body_font = load_font(max(13, card_h * 0.085))
    draw.text((width / 2, top + card_h * 0.16), '全部钓完了', font=title_font, anchor='mm',
              fill=ACCENT + (255,))
    for index, line in enumerate(lines):
        draw.text((width / 2, top + card_h * (0.40 + index * 0.16)), line, font=body_font,
                  anchor='mm', fill=PANEL_TEXT + (255,))
    draw.text((width / 2, top + card_h * 0.90), footer, font=body_font, anchor='mm',
              fill=(150, 190, 214, 255))
    return panel
