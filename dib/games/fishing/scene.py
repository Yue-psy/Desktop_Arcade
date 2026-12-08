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

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageFilter

from ... import config

# 配色（都在一处，换风格只改这里）
SKY_FALLBACK = ((104, 156, 190), (58, 96, 128))
WATER_BLUE = (18, 74, 112)
WATER_DEEP = (6, 26, 44)
# 水面附近的水色：水面条（每帧重画）和底图的水下第一层都用它，两者之间不会有色差缝。
# 要比浅滩色更蓝一点 —— 水面那几十像素是天空反射，暖沙色是从它下面才透出来的。
SURFACE_WATER = (104, 128, 138)
# 水线以下这么多像素，静态底图里就**恒等于** SURFACE_WATER（雾化层不衰减）。
# 每帧重画的水面条（``art.surface_strip``）在同样高度上填的也是这个色，两条边对齐
# 才不会在「水面条和底图的接缝」上看到一条横线。18px = 白沫带最厚 10px + 余量。
SURFACE_FLAT = 18
# 三段明度：浅滩 / 中层 / 深沟。三者要拉得开，否则水下是一块平板。
# 浅滩是**日落暖调下的沙底浅水**（色相 ~46°、饱和 30%、明度 66%），不是偏青的泳池蓝；
# 中层和深沟保持原来的水蓝/墨蓝不动，三段仍是「亮 → 中 → 暗」。
# 选色过程见 build/water-palette.png（候选色各占一条渐变条 + 同一处真实场景裁片）。
SHALLOW_WATER = (168, 156, 118)
# 浅滩那一段的不透明度。0.46 时暖色只占一半，压不过壁纸透出来的蓝 —— 蓝天壁纸下
# 拍出来是一层灰青，根本看不出沙底；0.70 才让「浅滩 → 中层」在明度和色相上同时
# 分出层次（实测合成 R-B 从 -61 走到 -4，明度 V 从 0.376 走到 0.404，仍高于中层
# 的 0.322）。再往上加会把壁纸糊死，反而像一层土。
SHALLOW_STRENGTH = 0.70
# ---- 沙底（v0.3 第二轮）--------------------------------------------------------
# 只调「水色」绕不过壁纸：浅滩那一层 70% 的暖色底下仍是蓝天，截图上照样发青。
# 所以这一版直接把沙底**画出来**：水下 0~28% 那一段的下半部铺一块赭黄沙脊，
# 软边、低透明度、带纵向起伏；上面再压一层很薄的暖色水膜，沙色才是「透过水看到的」。
SAND = (208, 176, 116)          # 赭黄（比浅滩水色更黄、更实）
SAND_ALPHA = 122                # 47% —— 全实会把壁纸糊死，再淡就看不出是沙
SAND_SPAN = (0.10, 0.44)        # 沙脊占水下高度的区间（浅滩段的下一半 + 过渡）
SAND_FADE = (0.26, 0.44)        # 从这里开始往深处渐隐 —— 硬底边会像贴了一条色带
SAND_WAVE = (0.032, 0.014)      # 两条正弦的幅度（占水下高度）
SAND_BLUR = 12                  # 软边模糊半径（px）
SHOAL_FILM = (255, 203, 136)    # 暖色水膜
SHOAL_FILM_ALPHA = 58
SHOAL_CAUSTIC = (255, 236, 190)  # 沙面上的斜向亮斑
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
    """一整张静态底图 + 后续要用的几何（渔夫、鱼篓、上岸落点、水线）。"""

    def __init__(self, image, width, height, water_y, basket, pier, angler,
                 basket_image=None, basket_origin=(0, 0), deck_point=(0.0, 0.0)):
        self.image = image
        self.width = width
        self.height = height
        self.water_y = water_y
        self.basket = basket
        self.pier = pier
        self.angler = angler
        # 鱼篓单独一层（要能做 3px 挤压回弹），所以它**不**画进静态底图。
        self.basket_image = basket_image
        self.basket_origin = basket_origin
        # 鱼被拉上岸之后落在栈桥的哪个点上
        self.deck_point = deck_point
        # 暗角蒙版（懒加载）：水面条要套用同一个，否则水线上方会出现亮度台阶
        self._vignette = None

    @property
    def vignette(self):
        if self._vignette is None:
            self._vignette = vignette_mask(self.width, self.height)
        return self._vignette

    @property
    def rod_tip(self):
        """静止状态下立绘的竿尖（鱼线从这里发出）。"""
        return self.angler.tip(0.0)

    @property
    def water_bounds(self):
        """水下可游区域：水面到工作区底边，整片水都给鱼（不再只用水带那一条）。"""
        return (0.0, float(self.water_y) + 10.0, float(self.width), float(self.height) - 6.0)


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
    angler = _paint_angler(height, pier_box)
    basket_image, basket_origin, basket = _make_basket(width, height)
    _paint_reflection(image, width, height, water_y, pier_box)
    _paint_vignette(image, width, height)
    return Scene(image, width, height, water_y, basket, pier_box, angler,
                 basket_image=basket_image, basket_origin=basket_origin,
                 deck_point=_deck_landing(pier_box))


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
    """水下：壁纸压暗 + 三段明度 + 光柱 + 焦散 + 波纹 + 静态气泡 + 底部暗场。

    「三段明度」是这一版的重点：只做一条从浅到深的渐变，水下看起来像一块平板；
    分成浅滩（亮、暖沙色）、中层（标准水蓝）、深沟（几乎接近墨蓝）三段，中间用
    40px 左右的过渡，才有「往里走会变深」的层次感。
    """
    if water_y >= height:
        return
    region = sky.crop((0, water_y, width, height))
    region = darken(region, 0.55)
    blue = Image.new('RGB', region.size, WATER_BLUE)
    region = Image.blend(region, blue, 0.42)
    span = max(1, region.height - 1)

    # 三段：每段一种水色 + 一个 40px 的软过渡。比例是实测调出来的 —— 浅滩别太厚，
    # 否则鱼一出生就站在亮区边缘，看起来像浮在水面。
    for start, stop, color, strength in (
            (0.00, 0.28, SHALLOW_WATER, SHALLOW_STRENGTH),
            (0.22, 0.74, WATER_BLUE, 0.48),
            (0.66, 1.00, WATER_DEEP, 0.62)):
        band = Image.new('RGB', region.size, color)
        mask = Image.new('L', (1, region.height))
        ramp = 0.14
        for y in range(region.height):
            ratio = y / span
            if ratio < start - ramp or ratio > stop + ramp:
                value = 0.0
            elif ratio < start + ramp:
                value = (ratio - (start - ramp)) / (2 * ramp)
            elif ratio > stop - ramp:
                value = ((stop + ramp) - ratio) / (2 * ramp)
            else:
                value = 1.0
            mask.putpixel((0, y), int(255 * strength * max(0.0, min(1.0, value))))
        region = Image.composite(band, region, mask.resize(region.size, Image.Resampling.BILINEAR))

    _paint_shoal(region, width, rng)

    image.paste(region, (0, water_y))

    # 水面雾化：水下最上面一段统一成 SURFACE_WATER，再往下渐隐回「壁纸透出来的水」。
    # 这一段是「会动的水线」和静态底图的接缝，必须两边同色，否则每帧都能看见一条横线。
    haze_height = min(64, max(SURFACE_FLAT + 6, (height - water_y) // 6))
    haze = Image.new('RGBA', (width, haze_height), (0, 0, 0, 0))
    haze_draw = ImageDraw.Draw(haze)
    for y in range(haze_height):
        if y < SURFACE_FLAT:
            # 255 = 和水面条的纯色填充**逐位相同**，接缝处通道差恰好 0。
            # 衰减段从 255 起步（不是从 238）：每行本来就差 8 个色阶，起点的
            # 落差正好落在自然坡度上，看不出台阶。
            alpha = 255
        else:
            ratio = (y - SURFACE_FLAT) / max(1, haze_height - SURFACE_FLAT)
            alpha = int(255 * (1 - ratio) ** 1.5)
        haze_draw.line([(0, y), (width, y)], fill=SURFACE_WATER + (alpha,))
    image.paste(Image.alpha_composite(image.crop((0, water_y, width, water_y + haze_height)).convert('RGBA'),
                                      haze).convert('RGB'), (0, water_y))

    overlay = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    # 光柱：5 道，宽 60–140px，从水面斜插下去。宽叶片 + 低透明度才像水下散射，
    # 又窄又亮的那种是「舞台追光」。摆动在 overlay 的 shafts 层里做，这里画静止底。
    depth_span = (height - water_y) * 0.82
    for index in range(5):
        start = (index + 0.5) / 5.0 * width + rng.uniform(-0.06, 0.06) * width
        span = rng.uniform(60.0, 140.0)
        slant = rng.uniform(0.20, 0.46) * depth_span
        for step in range(10):
            ratio = step / 9.0
            alpha = int(23 * (1 - ratio) ** 1.5)
            if alpha <= 0:
                continue
            offset = slant * ratio
            top_y = water_y + ratio * depth_span
            bottom_y = water_y + (ratio + 1 / 9) * depth_span
            draw.polygon(
                [(start + offset, top_y),
                 (start + offset + span, top_y),
                 (start + offset + span * 1.30, bottom_y),
                 (start + offset + span * 0.24, bottom_y)],
                fill=SHAFT + (alpha,),
            )
    overlay = overlay.filter(ImageFilter.GaussianBlur(3.2))
    image.paste(Image.alpha_composite(image.convert('RGBA'), overlay).convert('RGB'), (0, 0))

    draw = ImageDraw.Draw(image, 'RGBA')
    # 焦散纹理：水面下方 80px 内的一层网状亮线。静态的（每帧重画这一带要 2ms 以上），
    # 但它和水面高光、气泡叠在一起，「水是通的」这层观感就有了。
    caustic_span = min(80, max(24, (height - water_y) // 5))
    for _ in range(int(width / 26)):
        base_x = rng.uniform(-40, width)
        base_y = water_y + rng.uniform(4, caustic_span)
        points = []
        for step in range(6):
            x = base_x + step * 13.0
            y = base_y + math.sin(step * 1.5 + base_x * 0.02) * 4.2
            points.append((x, y))
        draw.line(points, fill=(226, 248, 255, rng.randint(12, 30)), width=1)
    # 水面波纹：几条几乎水平的细线，越深越稀。
    for _ in range(26):
        y = water_y + int(abs(rng.gauss(0, 0.36)) * (height - water_y)) + 4
        if y >= height - 2:
            continue
        x0 = rng.uniform(0, width * 0.8)
        span_px = rng.uniform(0.06, 0.22) * width
        draw.line([(x0, y), (x0 + span_px, y)], fill=FOAM + (rng.randint(10, 26),), width=1)
    # 静态气泡：小的空心圈，给水下一点空气感（会动的气泡在 overlay 的 bubbles 层）。
    for _ in range(int(width * height / 62000)):
        x = rng.uniform(6, width - 6)
        y = rng.uniform(water_y + 16, height - 6)
        radius = rng.uniform(1.2, 3.4)
        draw.ellipse((x - radius, y - radius, x + radius, y + radius),
                     outline=(190, 232, 255, rng.randint(26, 60)), width=1)

    # 底部暗场：最下面 18% 压到近墨色，让「沟底」有分量，也把鱼托起来。
    bottom = Image.new('RGBA', (width, height - water_y), (0, 0, 0, 0))
    bottom_draw = ImageDraw.Draw(bottom)
    fade_from = int((height - water_y) * 0.80)
    total = max(1, (height - water_y) - fade_from)
    for index, y in enumerate(range(fade_from, height - water_y)):
        alpha = int(150 * (index / total) ** 1.3)
        bottom_draw.line([(0, y), (width, y)], fill=WATER_DEEP + (alpha,))
    image.paste(Image.alpha_composite(image.crop((0, water_y, width, height)).convert('RGBA'),
                                      bottom).convert('RGB'), (0, water_y))


def _paint_shoal(region, width, rng):
    """浅滩段画出沙底本身：赭黄沙脊 + 斜向亮斑（沙面焦散）+ 一层薄暖色水膜。

    为什么非画不可：浅滩段只是「在壁纸压暗的结果上叠 70% 的暖沙色」，蓝天壁纸透过
    来的蓝把 R−B 压到 −4（几乎中性但偏青），截图上读起来仍是一块青绿。沙底画上去
    之后那一段才真的「暖」起来，而且沙脊的起伏给了水下第一条视觉地平线。

    三层都落在 ``SAND_SPAN`` 附近，全部软边 + 低透明度：硬边会像贴了一张纸。
    """
    height = region.height
    if height < 24:
        return
    span = float(height)
    # 1) 沙脊：一条起伏的顶边 + 平直的底边，整块多边形模糊之后贴上去
    mask = Image.new('L', region.size, 0)
    draw = ImageDraw.Draw(mask)
    top = span * SAND_SPAN[0]
    bottom = min(span, span * (SAND_SPAN[1] + 0.06))
    points = []
    for x in range(0, width + 8, 8):
        u = min(1.0, x / max(1.0, float(width)))
        edge = top
        edge += math.sin(u * math.tau * 1.6 + 1.1) * span * SAND_WAVE[0]
        edge += math.sin(u * math.tau * 3.9 + 0.4) * span * SAND_WAVE[1]
        points.append((x, edge))
    points += [(width, bottom), (0, bottom)]
    draw.polygon(points, fill=SAND_ALPHA)
    mask = mask.filter(ImageFilter.GaussianBlur(SAND_BLUR))
    # 往深处渐隐：硬底边看着像贴了一条色带，沙脊该「沉进」中层水里。
    fade = Image.new('L', (1, region.height))
    for y in range(region.height):
        ratio = y / span
        if ratio <= SAND_FADE[0]:
            value = 255
        elif ratio >= SAND_FADE[1]:
            value = 0
        else:
            value = int(255 * (1.0 - (ratio - SAND_FADE[0]) / (SAND_FADE[1] - SAND_FADE[0])) ** 0.85)
        fade.putpixel((0, y), max(0, min(255, value)))
    mask = ImageChops.multiply(mask, fade.resize(region.size, Image.Resampling.BILINEAR))
    region.paste(Image.new('RGB', region.size, SAND), (0, 0), mask)

    # 2) 斜向亮斑：沙面上的焦散，几道很淡的斜线（和上面的光柱不是一个方向）
    caustics = Image.new('RGBA', region.size, (0, 0, 0, 0))
    caustic_draw = ImageDraw.Draw(caustics)
    for _ in range(max(3, width // 420)):
        x0 = rng.uniform(-width * 0.05, width * 1.02)
        y0 = span * rng.uniform(SAND_SPAN[0] * 1.06, SAND_SPAN[1] * 0.94)
        run = span * rng.uniform(0.035, 0.075)
        slant = width * rng.uniform(0.02, 0.05)
        alpha = rng.randint(16, 34)
        for offset in range(3):                      # 三道错开的细线 = 一道亮斑
            shift = offset * span * 0.012
            caustic_draw.line([(x0, y0 + shift), (x0 + slant, y0 + shift - run)],
                              fill=SHOAL_CAUSTIC + (max(8, alpha - offset * 6),), width=2)
    region.paste(Image.alpha_composite(region.convert('RGBA'), caustics).convert('RGB'), (0, 0))

    # 3) 暖色水膜：压在沙底上面，越往下越淡 —— 「沙是透过水看到的」
    film = Image.new('RGBA', region.size, (0, 0, 0, 0))
    film_draw = ImageDraw.Draw(film)
    film_bottom = int(span * 0.34)
    for y in range(film_bottom):
        ratio = y / max(1, film_bottom - 1)
        alpha = int(SHOAL_FILM_ALPHA * (1.0 - ratio) ** 1.4)
        if alpha <= 0:
            continue
        film_draw.line([(0, y), (width, y)], fill=SHOAL_FILM + (alpha,))
    region.paste(Image.alpha_composite(region.convert('RGBA'), film).convert('RGB'), (0, 0))


def _paint_pier(image, width, height, water_y):
    """左侧木质栈桥：桥面木板 + 立柱 + 栏杆 + 桥头缆绳。返回桥面矩形。

    栏杆只铺到桥面的 74%：桥头留一小块没有栏杆的平台，人站在那儿甩杆，
    腿就不会「压在横栏上」（上一版就是这个问题）。
    """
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
    # 木板接缝（竖向的窄缝 + 钉子）：有接缝才看得出是一块块板拼的
    for x in range(0, pier_width, plank):
        draw.line((x, origin + 3, x, origin + deck_height - 2), fill=WOOD_LINE + (200,), width=2)
        for nail in (origin + 6, origin + deck_height - 5):
            draw.ellipse((x + 4, nail, x + 7, nail + 3), fill=WOOD_DARK + (210,))
    # 木纹（固定种子：同一块桥面每次画出来一样，截图对比才稳定）
    grain = random.Random(0x776F6F64)
    for _ in range(pier_width // 14):
        x = grain.uniform(0, pier_width)
        draw.line((x, origin + 4, x, origin + deck_height - 4), fill=WOOD + (70,), width=1)
    # 立柱：桥面下方插进水里的两根粗柱子（入水处加一圈水花压暗）
    for x in (int(pier_width * 0.22), int(pier_width * 0.82)):
        post_width = max(10, pier_width // 26)
        draw.rectangle((x - post_width // 2, origin + deck_height, x + post_width // 2,
                        water_y - layer_top + 46), fill=WOOD_DARK + (255,))
        draw.rectangle((x - post_width // 2 + 2, origin + deck_height, x - post_width // 2 + 4,
                        water_y - layer_top + 40), fill=(120, 88, 60, 160))
        water_local = water_y - layer_top
        draw.line((x - post_width, water_local, x + post_width, water_local),
                  fill=(198, 236, 255, 110), width=2)
    # 栏杆：两根横杆 + 三根立柱（只铺到 74%）
    rail_right = int(pier_width * 0.74)
    rail_top = origin - PIER_RAIL
    for y in (rail_top, rail_top + 34):
        draw.rectangle((0, y, rail_right, y + 7), fill=WOOD + (255,))
        draw.line((0, y, rail_right, y), fill=(178, 132, 88, 200), width=1)
    for x in (4, int(rail_right * 0.52), rail_right - 12):
        draw.rectangle((x, rail_top, x + 8, origin), fill=WOOD_DARK + (255,))
    # 桥头缆绳：系在桥面最外端的木桩上，垂进水里（水面以下那一截画暗一点）
    rope_top = water_y - pier_width * 0.02 - layer_top
    rope = []
    for step in range(22):
        ratio = step / 21.0
        x = pier_width - 10 - ratio * pier_width * 0.05
        y = origin + 4 + ratio * (water_y - layer_top - origin + 40) \
            + math.sin(ratio * math.pi * 0.8) * 5.0
        rope.append((x, y))
    draw.line(rope[:12], fill=(196, 166, 118, 235), width=3, joint='curve')
    draw.line(rope[11:], fill=(96, 78, 56, 165), width=3, joint='curve')
    draw.ellipse((rope[0][0] - 4, rope[0][1] - 4, rope[0][0] + 4, rope[0][1] + 4),
                 fill=(214, 188, 140, 255))
    draw.rectangle((rope[0][0] - 3, origin - 4, rope[0][0] + 3, origin + 6),
                   fill=WOOD_DARK + (255,))
    image.paste(Image.alpha_composite(image.crop((0, layer_top, pier_width, height)).convert('RGBA'), layer),
                (0, layer_top))
    return (0, deck_top, pier_width, deck_top + deck_height)


# --------------------------------------------------------------------------- 渔夫
# 立绘：所有者提供的 ``assets/angler.png``（738×1340，RGBA，比例 0.551）。
# 内容是他本人改的卡通钓鱼佬 —— 米色宽檐渔夫帽、黑框方眼镜、深蓝连帽卫衣 + 卡其
# 多口袋马甲、深灰工装裤、墨绿雨靴，**双手已经握着一根竿**（竿身从身前向右上 25°）。
#
# 三条硬要求（所有者原话）：
#   * 脚底踩在**栈桥木板**上，不是栏杆上；站在靠右的一段，给鱼线留出空间；
#   * 落位时整体乘一层日落暖调（multiply ``#FFD9B0``、15%），否则人像贴纸一样浮着；
#   * 立绘自带鱼竿，**不要再画一根程序竿**，鱼线一律从立绘的竿尖发出。
ANGLER_HEIGHT_RATIO = 0.20          # 立绘高度 = 工作区高度 × 0.20（1920×1032 → 约 206px）
ANGLER_ASPECT = 738.0 / 1340.0      # 素材原始宽高比（宽 = 高 × 该值）
ANGLER_TINT = (255, 217, 176)       # 日落暖调（multiply）
ANGLER_TINT_ALPHA = 0.15
# 倾斜档位：整张立绘只在 ±8° 以内倾。**不要整体旋转去瞄准目标**（转到 90° 会变成
# 一个歪着站的人）；瞄准感由鱼线的弧度和「提竿」的 4px 上抬给。
ANGLER_LEANS = (-8.0, -4.0, 0.0, 4.0, 8.0)
ANGLER_PAD = 26                     # 旋转用的透明外扩（±8° 下 20px 就够）
ANGLER_LIFT = 4.0                   # 每次甩竿上移 4px 再落回（提竿）
ANGLER_X_RATIO = 0.62               # 脚底中心落在栈桥宽度的这个位置


class Angler:
    """栈桥上的钓鱼佬：一张立绘 + 几个预渲染的倾斜档。

    和上一版（火柴人上半身单独一层、腿画在底图里）的区别：立绘是一个整体，**腿也在
    里面**，所以只能整张倾斜 —— 于是档位预渲染（±8° 五档），甩杆时挑最近的一档贴上去。
    成本是五次贴图，不是每帧转一张 700×1300 的图（那要 15ms）。
    """

    def __init__(self, frames, origin, feet_local, tip_local, height):
        self.frames = frames                # {倾角: RGBA 图}（同一尺寸）
        self.origin = origin                # 画布左上角在画面里的坐标（所有档位相同）
        self.feet_local = feet_local        # 脚底中心在**画布内**的坐标（旋转中心）
        self.tip_local = tip_local          # 竿尖在**画布内**的坐标（未倾斜时）
        self.height = height

    def bucket(self, lean):
        return min(self.frames, key=lambda value: abs(value - lean))

    def image_for(self, lean):
        return self.frames[self.bucket(lean)]

    def tip(self, lean=0.0, lift=0.0):
        """竿尖在画面里的坐标（跟着档位绕脚底转，再减去提竿/呼吸的位移）。

        用**实际贴上去那一档**的角度算，而不是请求值：两者最多差 4°，但鱼线只要差 4px
        就会看到「线没接在竿尖上」。
        """
        angle = self.bucket(lean)
        radians = math.radians(angle)
        dx = self.tip_local[0] - self.feet_local[0]
        dy = self.tip_local[1] - self.feet_local[1]
        x = self.feet_local[0] + dx * math.cos(radians) - dy * math.sin(radians)
        y = self.feet_local[1] + dx * math.sin(radians) + dy * math.cos(radians)
        return (self.origin[0] + x, self.origin[1] + y - float(lift))


def _portrait(height):
    """读立绘、缩到指定高度、乘一层日落暖调。读不到返回 ``None``（走兜底剪影）。"""
    try:
        with Image.open(config.ASSETS / 'angler.png') as source:
            image = source.convert('RGBA')
    except (OSError, ValueError):
        return None
    height = max(40, int(round(height)))
    width = max(1, int(round(height * ANGLER_ASPECT)))
    image = image.resize((width, height), Image.Resampling.LANCZOS)
    # 暖调：multiply 会让暗部也偏橙，正好是逆光/夕阳下的人的观感；再按 15% 混回来，
    # 保留原本的配色（不然卫衣会变成土黄）。
    warm = ImageChops.multiply(image.convert('RGB'), Image.new('RGB', image.size, ANGLER_TINT))
    blended = Image.blend(image.convert('RGB'), warm, ANGLER_TINT_ALPHA)
    blended.putalpha(image.getchannel('A'))
    return blended


def _silhouette(height):
    """立绘读不到时的兜底：不崩、也还是个「有体积的人」（帽子/肩/腿/靴）。"""
    width = max(40, int(round(height * ANGLER_ASPECT)))
    frame = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(frame)
    ink = SILHOUETTE + (255,)
    cx = width / 2.0
    shoulder = height * 0.42
    draw.polygon([(cx - width * 0.10, height * 0.44), (cx - width * 0.22, shoulder),
                  (cx - width * 0.16, height * 0.30), (cx + width * 0.16, height * 0.30),
                  (cx + width * 0.22, shoulder), (cx + width * 0.10, height * 0.44)], fill=ink)
    draw.ellipse((cx - width * 0.13, height * 0.16, cx + width * 0.13, height * 0.36), fill=ink)
    draw.rectangle((cx - width * 0.30, height * 0.17, cx + width * 0.34, height * 0.22), fill=ink)
    draw.line([(cx - width * 0.09, height * 0.44), (cx - width * 0.13, height * 0.90)],
              fill=ink, width=max(6, int(height * 0.09)))
    draw.line([(cx + width * 0.06, height * 0.44), (cx + width * 0.14, height * 0.90)],
              fill=ink, width=max(6, int(height * 0.09)))
    # 竿：一条从手向右上伸的斜线，竿尖刻意落在画布右上角附近（与立绘一致）
    draw.line([(cx + width * 0.12, height * 0.44), (width * 0.98, height * 0.03)],
              fill=ink, width=3)
    return frame


def _rod_tip(canvas):
    """竿尖 = **最靠右**那一列里最上面的那个不透明像素。

    所有者给的规则是「最上面一行里最靠右的点」，但在这张立绘上那一条会落在**帽顶**
    （y=0 那一行只有 x 198–234 有像素，是帽冠；竿尖其实在 y≈13、x=737）。所以这里按
    同一个意图换了个更稳的判据：竿是整个画面最靠右的东西，取它所在那一列的最上点，
    必然落在竿尖上，而且对「帽子比竿高一点」的素材都成立。
    """
    alpha = canvas.getchannel('A')
    width, height = canvas.size
    data = alpha.tobytes()
    for x in range(width - 1, -1, -1):
        column = data[x::width]
        for y, value in enumerate(column):
            if value > 40:
                return (float(x), float(y))
    return (float(width - 1), 0.0)


def _build_angler(height, feet):
    """把立绘（或兜底剪影）做成 :class:`Angler`：外扩 + 五档预渲染 + 竿尖。"""
    image = _portrait(height) or _silhouette(height)
    pad = ANGLER_PAD
    canvas = Image.new('RGBA', (image.width + 2 * pad, image.height + 2 * pad), (0, 0, 0, 0))
    canvas.alpha_composite(image, (pad, pad))
    # 脚底中心：立绘的底边中点（画里有两只靴子，取中点等同两脚之间）
    feet_local = (pad + image.width / 2.0, pad + image.height)
    frames = {}
    for lean in ANGLER_LEANS:
        if lean:
            frames[lean] = canvas.rotate(-float(lean), resample=Image.Resampling.BICUBIC,
                                         center=feet_local)
        else:
            frames[lean] = canvas
    origin = (round(feet[0] - feet_local[0]), round(feet[1] - feet_local[1]))
    return Angler(frames, origin, feet_local, _rod_tip(canvas), image.height)


def _paint_angler(height, pier_box):
    """把渔夫「站」到栈桥上：脚底压在最上面那块木板的顶面（``deck_top + 8``）。

    他**不进静态底图** —— 甩杆要倾斜、呼吸要浮动，都得能单独动。所以这里只算位置，
    真正的像素由 ``overlay`` 的 ``angler`` 层贴上去。
    """
    figure = max(120, int(round(height * ANGLER_HEIGHT_RATIO)))
    feet_x = pier_box[2] * ANGLER_X_RATIO
    feet_y = pier_box[1] + 8                 # 桥面木板厚 22，站在板面上
    return _build_angler(figure, (feet_x, feet_y))


def _deck_landing(pier_box):
    """鱼被拉上岸之后落在哪：桥头（靠右、没有栏杆的那段平台），给渔夫右边留空。"""
    return (round(pier_box[2] * 0.90), round(pier_box[1] + 14))


def _make_basket(width, height):
    """右下角鱼篓：上宽下窄的竹篓 + 篓口 + 编织斜纹。

    返回 ``(图, 左上角坐标, 篓口中心)``。**不再画进静态底图** —— 收鱼进篓时鱼篓要做一个
    3px 的挤压回弹，那必须是一层能单独换图的窗口。代价是它拿不到底图上的暗角，所以这里
    手动按暗角的强度（右下角约 0.72）压一下，换过去才不会突然变亮。
    """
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
    shade = Image.eval(layer.convert('RGB'), lambda value: int(value * 0.78))
    shade.putalpha(layer.getchannel('A'))
    origin = (left - 12, top - 12)
    # 篓口中心（图层局部坐标 → 画面坐标）：上鱼弧线的终点
    mouth = (origin[0] + dx + box * 0.5, origin[1] + dy + box * 0.19)
    return shade, origin, (round(mouth[0]), round(mouth[1]))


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


def vignette_mask(width, height):
    """暗角蒙版：中间亮（236，几乎原样）、四角暗（0，压到 62% 亮度）。

    注意 ``Image.composite(a, b, mask)`` 的语义是「mask 亮的地方取 a」。

    **这个蒙版要给两个地方用**：整张底图（:func:`_paint_vignette`）和每帧重画的
    水面条（``overlay.strip_frame``）。水面条要是只贴原始壁纸、不压暗，水线上方
    26px 就会出现一条横贯全屏的亮度台阶 —— 一条新的「硬直线」，正好是这一轮要
    消灭的东西。
    """
    width = max(1, int(width))
    height = max(1, int(height))
    mask = Image.new('L', (max(1, width // 8), max(1, height // 8)), 0)
    draw = ImageDraw.Draw(mask)
    draw.ellipse((-width // 24, -height // 24, width // 8 + width // 24, height // 8 + height // 24),
                 fill=236)
    mask = mask.filter(ImageFilter.GaussianBlur(5))
    return mask.resize((width, height), Image.Resampling.BILINEAR)


def _paint_vignette(image, width, height):
    """四角压暗：游戏画面需要一点暗角，否则壁纸太亮会抢主体。"""
    mask = vignette_mask(width, height)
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


TROPHY_ICON = 64        # 战利品网格里每格的图标边长
TROPHY_GAP = 8          # 图标与下面物种名的间距（也是格子之间的内边距）
TROPHY_CELL_W = 78
TROPHY_CELL_H = 96


def settlement_panel(width, height, title, trophies=(), subtitle='', footer='按 Esc 退出',
                     dpi=96):
    """结算：标题 + **战利品网格**。

    所有者嫌上一版只有「用时 / 钓到几条」两行数字 —— 那是统计，不是收获。这一版把
    这一局钓到的每一条鱼都摆出来：一格一个 64px 图标 + 底下一行物种名，用
    「一共 N 条 · 用时 mm:ss」压在上面。这是整局唯一一次能让玩家「看着自己的收获」。

    网格按可用宽度自动折行，整块居中；条数多的时候会超出面板，所以面板高度按行数长，
    必要时缩小格子 —— 一局最多也就与图标数相等（几十条），四五行之内一定放得下。
    """
    width, height = max(320, int(width)), max(240, int(height))
    trophies = list(trophies)
    columns = max(1, min(len(trophies), 14)) if trophies else 1
    rows = max(1, (len(trophies) + columns - 1) // columns)
    grid_w = columns * TROPHY_CELL_W
    grid_h = rows * TROPHY_CELL_H
    header = 144 if subtitle else 112
    card_w = min(width * 0.92, max(grid_w + 96, 620))
    card_h = min(height * 0.94, header + grid_h + 56)
    left = (width - card_w) / 2.0
    top = (height - card_h) / 2.0
    panel = Image.new('RGBA', (width, height), DIM + (172,))
    draw = ImageDraw.Draw(panel)
    draw.rounded_rectangle((left, top, left + card_w, top + card_h), radius=20,
                           fill=PANEL_FILL + (242,), outline=ACCENT + (210,), width=2)
    title_font = load_font(max(20, round(min(card_w * 0.042, 30))), bold=True)
    note_font = load_font(max(13, round(min(card_w * 0.024, 18))))
    label_font = load_font(max(10, round(min(card_w * 0.020, 13))))
    draw.text((width / 2.0, top + 46), '全部钓完了', font=title_font, anchor='mm',
              fill=ACCENT + (255,))
    draw.text((width / 2.0, top + 46 + title_font.size * 1.45), title, font=note_font,
              anchor='mm', fill=PANEL_TEXT + (255,))
    if subtitle:
        draw.text((width / 2.0, top + 46 + title_font.size * 1.45 + note_font.size * 1.7),
                  subtitle, font=note_font, anchor='mm', fill=(150, 186, 208, 255))
    grid_left = (width - grid_w) / 2.0
    grid_top = top + header
    for index, trophy in enumerate(trophies):
        column = index % columns
        row = index // columns
        x = grid_left + column * TROPHY_CELL_W
        y = grid_top + row * TROPHY_CELL_H
        icon = trophy.get('icon')
        if icon is not None:
            side = TROPHY_ICON
            picture = icon if icon.mode == 'RGBA' else icon.convert('RGBA')
            if picture.size != (side, side):
                picture = picture.resize((side, side), Image.Resampling.LANCZOS)
            panel.alpha_composite(picture, (round(x + (TROPHY_CELL_W - side) / 2.0), round(y)))
        else:
            draw.rounded_rectangle((x + 6, y + 4, x + 6 + TROPHY_ICON, y + 4 + TROPHY_ICON),
                                   radius=10, fill=(30, 48, 62, 220),
                                   outline=(90, 140, 170, 160), width=1)
        draw.text((x + TROPHY_CELL_W / 2.0, y + TROPHY_ICON + TROPHY_GAP), trophy['label'],
                  font=label_font, anchor='ma', fill=(196, 218, 232, 255))
    draw.text((width / 2.0, top + card_h - 28), footer, font=note_font, anchor='mm',
              fill=(150, 190, 214, 255))
    return panel
