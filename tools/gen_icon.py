"""用代码绘制合集品牌图标：512×512 master PNG + 多尺寸 Windows ICO。

为什么用代码而不是设计稿/AI 生图
--------------------------------
图标内容只有「一块深色圆角底板 + 三个彩色圆角方块」，且验收标准是**缩到 16×16
三个方块的颜色仍要分得出来**。生成式图片会带渐变噪点、阴影与密集细节，缩到 16px
必然糊成一团。几何绘制可以做到「任意尺寸都由同一套浮点几何 + 超采样」得出，
换尺寸不会变形，也不会因为重跑一次就变样。

视觉规格（2026-12 产品定版）
----------------------------
* 底板：``#0E1A18`` → ``#162926`` 的竖向渐变圆角方块，圆角半径 = 边长 × 18%
  （与启动器同一套墨绿配色，不再用旧的深藏青 ``#2B3440``）
* 内容：三个**等大、等距、水平居中**的圆角方块，圆角半径 = 方块边长 × 22%
* 三块按阅读方向左→右依次为 R / G / B：
  ``#E5484D``（红）、``#3DDC84``（绿）、``#4C8DFF``（蓝）
* 中间那枚绕自身中心顺时针 15°，保留原本「三块错落、中间一块歪」的构图
* 每块右下角压一点点更深的同色投影，做出厚度感，但不做拟物高光/内发光

为什么中间那块必须倾斜、且 16px 下放弃倾斜（重要，别当 bug 修）
--------------------------------------------------------------
三枚等大方块并排且不许溢出图标 ⇒ ``3b + 2g ≤ 1``（归一化）。要让方块之间有
可分辨空隙，``g`` 至少占 1px，于是 16px 下 ``b ≤ 0.25``，方块只有 4×4px。
4px 方块旋转 15° 的角点位移约 0.45px，**小于半个像素**，任何量化都会退回正放矩形。
所以 16×16 只保证「三块分离 + 颜色可分辨」，倾斜从 24px 起才出现
（``TILT_VISIBLE_MIN_SIZE``）。Windows 任务栏在 100% DPI 下取 24×24 这一档。

超采样与降采样
--------------
几何在 ``size × SUPERSAMPLE`` 的放大网格上按浮点绘制（16px 也用 4×，保证色块中心
是接近纯色的像素），再用 LANCZOS 降采样。降采样走**预乘 alpha**：PIL 对 RGBA 直接
resize 不会预乘，透明边会被当成黑色参与平均，圆角外沿出现一圈脏边。

用法::

    .venv\\Scripts\\python.exe tools\\gen_icon.py            # 生成 png + ico
    .venv\\Scripts\\python.exe tools\\gen_icon.py --preview  # 额外打印 16/32 点阵

验收不靠肉眼：每帧都数「墨水连通域」必须正好 3 个（粘连立即失败），并逐块比对
主色通道确实是 R/G/B；``tests/test_icon.py`` 还会把产物与 ``render()`` 的当前输出
逐像素比对，挡住「改了脚本忘了重新生成」。
"""
from __future__ import annotations

import io
import math
import struct
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ASSETS = Path(__file__).resolve().parent.parent / 'assets'
PNG_PATH = ASSETS / 'desk-arcade.png'
ICO_PATH = ASSETS / 'desk-arcade.ico'

PNG_SIZE = 512                       # README / 文档用的 master 图
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
PNG_MIN_SIZE = 256                   # ≥ 这个尺寸的档位用 PNG 编码（Windows 官方推荐）

# 底板：与启动器同一套墨绿。
BASE_TOP = (0x0E, 0x1A, 0x18)
BASE_BOTTOM = (0x16, 0x29, 0x26)
BASE_RADIUS_RATIO = 0.18

# 三个方块，按阅读方向左→右 = R / G / B。
ACCENTS = ((0xE5, 0x48, 0x4D), (0x3D, 0xDC, 0x84), (0x4C, 0x8D, 0xFF))
CHANNEL_OF_BLOCK = (0, 1, 2)         # 第 i 块的主通道：R / G / B
BLOCK_RADIUS_RATIO = 0.22            # 圆角半径 / 方块边长
TILTED_INDEX = 1
TILT_DEGREES = 15.0                  # 顺时针
SHADOW_OFFSET_RATIO = 0.055          # 投影位移 / 方块边长
SHADOW_DARKEN = 0.42                 # 投影 = 该块颜色压暗 42%
SHADOW_MIN_SIZE = 32                 # 低于这个边长不画投影，理由见 render()

# 按尺寸分档的比例 (方块边长比例, 间距比例)。
# 16px 的像素预算刚好是 3 枚 4px 方块 + 2 条 1px 间距 + 两侧各 1px 边距 = 16px，
# 所以这一档只能取 0.25/0.0625；24px 起改用 0.24/0.10，留白更接近视觉预期。
OPTICS = (
    (16, 0.250, 0.0625),
    (None, 0.240, 0.1000),
)

EXPECTED_BLOCKS = 3
TILT_VISIBLE_MIN_SIZE = 24           # 低于这个边长，15° 倾斜在像素预算下无法表示

SUPERSAMPLE = 4                      # 几何放大倍数（≥ 规格要求的 2×）
ARC_STEPS = 10                       # 每个圆角的采样段数
# 轮廓整体内缩半个超采样像素再画。原因：ImageDraw.polygon 会把落在像素边界上的
# 边也算进相邻那一列/行（坐标被截断成整数），于是一块「正好 4px 宽」的方块实际画成
# 5px，把 1px 的间隙吃掉 —— 16px 下三块当场粘成一个连通域。内缩 0.5 个**超采样**像素
# = 0.125 个成品像素，肉眼看不见，但边界不再压线。
EDGE_INSET = 0.5

# 「墨水」判据：高于底板的亮度 + 足够饱和。底板两色最高通道都 < 50，安全。
INK_MIN_LUMA = 70
INK_MIN_SATURATION = 40


def optics(size: int) -> tuple[float, float]:
    """返回该尺寸下应使用的 (方块比例, 间距比例)。"""
    for limit, block_ratio, gap_ratio in OPTICS:
        if limit is None or size <= limit:
            return block_ratio, gap_ratio
    raise AssertionError('OPTICS 必须有一条兜底档（limit=None）')


def _mix(first, second, weight: float) -> tuple:
    return tuple(
        max(0, min(255, round(first[index] + (second[index] - first[index]) * weight)))
        for index in range(3))


def _shade(color, darken: float) -> tuple:
    """把颜色压暗（darken=0.42 表示乘 0.58）。"""
    return tuple(max(0, min(255, round(value * (1 - darken)))) for value in color)


def _rounded_box(cx: float, cy: float, side: float, radius: float,
                 degrees: float = 0.0) -> list:
    """圆角方块的轮廓点（以 (cx, cy) 为中心，``degrees`` 顺时针旋转）。"""
    half = side / 2
    radius = max(0.0, min(radius, half))
    inner = half - radius
    points = []
    # 四个圆角，从右上角开始顺时针（屏幕坐标 y 向下）。
    for arc_x, arc_y, start in ((inner, -inner, -90), (inner, inner, 0),
                                (-inner, inner, 90), (-inner, -inner, 180)):
        for step in range(ARC_STEPS + 1):
            angle = math.radians(start + 90 * step / ARC_STEPS)
            points.append((arc_x + radius * math.cos(angle),
                           arc_y + radius * math.sin(angle)))
    radians = math.radians(degrees)
    cos, sin = math.cos(radians), math.sin(radians)
    return [(cx + x * cos - y * sin, cy + x * sin + y * cos) for x, y in points]


def blocks(size: int) -> list:
    """三块方块的几何：[(中心x, 中心y, 边长, 角度, 颜色)]，单位为像素。

    低于 ``TILT_VISIBLE_MIN_SIZE`` 时中间那块**不倾斜**：4px 方块转 15°，外接框会从
    4px 涨到 4.9px，挤进只有 1px 的间隙里，与邻居的颜色混成一个连通的色团 ——
    16px 下就只剩两个连通域，三种颜色分不出来了。倾斜在这个尺寸本来就无法表示，
    与其画一个必然糊掉的角度，不如让三块干干净净地分开（验收也要求这一档能分清颜色）。
    """
    block_ratio, gap_ratio = optics(size)
    side = size * block_ratio
    gap = size * gap_ratio
    left = (size - (3 * side + 2 * gap)) / 2
    centre_y = size / 2
    result = []
    for index in range(3):
        centre_x = left + index * (side + gap) + side / 2
        tilted = index == TILTED_INDEX and size >= TILT_VISIBLE_MIN_SIZE
        result.append((centre_x, centre_y, side, TILT_DEGREES if tilted else 0.0,
                       ACCENTS[index]))
    return result


def _base_layer(big: int) -> Image.Image:
    """竖向渐变的圆角底板（RGBA，圆角外透明）。"""
    column = Image.new('RGB', (1, big))
    pixels = column.load()
    for y in range(big):
        pixels[0, y] = _mix(BASE_TOP, BASE_BOTTOM, y / max(1, big - 1))
    # 从 1×big 横向拉伸成 big×big：NEAREST 逐列复制，不会在竖向引入额外插值。
    gradient = column.resize((big, big), Image.NEAREST)
    mask = Image.new('L', (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, big - 1, big - 1), radius=big * BASE_RADIUS_RATIO, fill=255)
    layer = Image.new('RGBA', (big, big), (0, 0, 0, 0))
    layer.paste(gradient, (0, 0), mask)
    return layer


def _resize_rgba(image: Image.Image, size: int, edge_colour=None) -> Image.Image:
    """预乘 alpha 后再 LANCZOS 缩放：否则透明圆角外沿会出现一圈暗边。

    ``edge_colour(y)`` 用来修 LANCZOS 的振铃：半透明的像素只出现在底板圆角的外沿，
    那里的真实颜色就是该行的底板渐变色。预乘 → 缩放 → 反预乘会在 alpha 很小的地方
    把通道误差放大（实测能在圆角外侧凭空造出单个饱和像素，把「三块方块」数成 20 个
    连通域），所以半透明像素的 RGB 直接按几何算，A 用缩放结果。
    """
    red, green, blue, alpha = image.split()
    blank = Image.new('L', image.size, 0)
    premultiplied = [Image.composite(channel, blank, alpha) for channel in (red, green, blue)]
    small_alpha = alpha.resize((size, size), Image.LANCZOS)
    small = [channel.resize((size, size), Image.LANCZOS) for channel in premultiplied]
    alpha_pixels = small_alpha.load()
    pixels = [channel.load() for channel in small]
    result = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    out = result.load()
    for y in range(size):
        edge = edge_colour(y) if edge_colour is not None else None
        for x in range(size):
            cover = alpha_pixels[x, y]
            if cover == 0:
                continue
            if cover == 255:
                out[x, y] = (pixels[0][x, y], pixels[1][x, y], pixels[2][x, y], 255)
                continue
            if edge is not None:
                out[x, y] = edge + (cover,)
                continue
            scale = 255 / cover
            out[x, y] = (min(255, round(pixels[0][x, y] * scale)),
                         min(255, round(pixels[1][x, y] * scale)),
                         min(255, round(pixels[2][x, y] * scale)), cover)
    return result


def render(size: int = PNG_SIZE) -> Image.Image:
    """渲染一帧 ``size × size`` 的 RGBA 图标。"""
    if size < 8:
        raise ValueError(f'icon size too small to stay legible: {size}')

    big = size * SUPERSAMPLE
    image = _base_layer(big)
    draw = ImageDraw.Draw(image)
    geometry = blocks(size)
    # 先铺满三块投影，再压三块本体：避免某块的投影盖到邻居身上。
    # 小尺寸不画投影：16px 下位移只有 0.22px，肉眼完全看不出，但它会漏进 1px 的
    # 间隙，把间隙像素染成饱和色 —— 「三块分离」的连通域判据当场变成两块。
    if size >= SHADOW_MIN_SIZE:
        for centre_x, centre_y, side, degrees, color in geometry:
            offset = side * SHADOW_OFFSET_RATIO * SUPERSAMPLE
            side_big = side * SUPERSAMPLE - 2 * EDGE_INSET
            shadow = _rounded_box(centre_x * SUPERSAMPLE + offset, centre_y * SUPERSAMPLE + offset,
                                  side_big, side_big * BLOCK_RADIUS_RATIO, degrees)
            draw.polygon(shadow, fill=_shade(color, SHADOW_DARKEN) + (255,))
    for centre_x, centre_y, side, degrees, color in geometry:
        side_big = side * SUPERSAMPLE - 2 * EDGE_INSET
        outline = _rounded_box(centre_x * SUPERSAMPLE, centre_y * SUPERSAMPLE,
                               side_big, side_big * BLOCK_RADIUS_RATIO, degrees)
        draw.polygon(outline, fill=color + (255,))
    return _resize_rgba(image, size, lambda y: _mix(BASE_TOP, BASE_BOTTOM, y / max(1, size - 1)))


def is_ink(pixel) -> bool:
    """该像素算不算「三个方块上的墨水」（底板渐变与透明都不算）。"""
    red, green, blue = pixel[:3]
    highest = max(red, green, blue)
    return highest >= INK_MIN_LUMA and highest - min(red, green, blue) >= INK_MIN_SATURATION


def components(image: Image.Image) -> int:
    """数墨水的 4-连通域个数 —— 这就是「三枚方块有没有粘在一起」的客观判据。"""
    frame = image.convert('RGBA')
    width, height = frame.size
    pixels = frame.load()
    seen = [[False] * width for _ in range(height)]
    total = 0
    for start_y in range(height):
        for start_x in range(width):
            if seen[start_y][start_x]:
                continue
            seen[start_y][start_x] = True
            if not is_ink(pixels[start_x, start_y]):
                continue
            total += 1
            stack = [(start_x, start_y)]
            while stack:
                x, y = stack.pop()
                for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                    if not (0 <= nx < width and 0 <= ny < height) or seen[ny][nx]:
                        continue
                    seen[ny][nx] = True
                    if is_ink(pixels[nx, ny]):
                        stack.append((nx, ny))
    return total


def middle_block_widths(image: Image.Image) -> list:
    """逐行统计穿过图标中心的墨水连续宽度，用来判断中间那枚是否真的画歪了。

    正放的方块每行宽度应该恒定；倾斜的方块会呈现「窄 → 宽 → 窄」，且序列不对称。
    """
    frame = image.convert('RGBA')
    pixels = frame.load()
    middle = frame.width // 2
    runs = []
    for y in range(frame.height):
        if not is_ink(pixels[middle, y]):
            continue
        x0 = middle
        while x0 > 0 and is_ink(pixels[x0 - 1, y]):
            x0 -= 1
        x1 = middle
        while x1 + 1 < frame.width and is_ink(pixels[x1 + 1, y]):
            x1 += 1
        runs.append(x1 - x0 + 1)
    return runs


def block_centroids(image: Image.Image) -> list:
    """三块方块各自的平均色（按 x 三分区取墨水像素）。顺序 = 左→右。"""
    frame = image.convert('RGBA')
    pixels = frame.load()
    thirds = [[], [], []]
    for y in range(frame.height):
        for x in range(frame.width):
            if not is_ink(pixels[x, y]):
                continue
            thirds[min(2, x * 3 // frame.width)].append(pixels[x, y][:3])
    result = []
    for bucket in thirds:
        if not bucket:
            result.append(None)
            continue
        result.append(tuple(sum(pixel[index] for pixel in bucket) / len(bucket)
                            for index in range(3)))
    return result


def ascii_preview(image: Image.Image) -> str:
    """字符点阵：R/G/B 表示对应色块，· 表示底板，空格表示透明。"""
    frame = image.convert('RGBA')
    pixels = frame.load()
    rows = []
    for y in range(frame.height):
        row = []
        for x in range(frame.width):
            pixel = pixels[x, y]
            if pixel[3] < 128:
                row.append(' ')
            elif not is_ink(pixel):
                row.append('·')
            else:
                channel = max(range(3), key=lambda index: pixel[index])
                row.append('RGB'[channel])
        rows.append(''.join(row))
    return '\n'.join(rows)


def verify(size: int, frame: Image.Image) -> str:
    """对单帧做客观验收，返回一行摘要；硬伤直接抛 ``SystemExit``。"""
    count = components(frame)
    if count != EXPECTED_BLOCKS:
        raise SystemExit(
            f'{size}px 帧只有 {count} 个墨水连通域（应为 {EXPECTED_BLOCKS}），'
            f'三块方块粘在一起了；请调 OPTICS 里该档的间距。')

    centroids = block_centroids(frame)
    for index, colour in enumerate(centroids):
        if colour is None:
            raise SystemExit(f'{size}px 帧第 {index + 1} 块方块没有墨水像素')
        channel = CHANNEL_OF_BLOCK[index]
        others = [colour[i] for i in range(3) if i != channel]
        if colour[channel] <= max(others) + 10:
            raise SystemExit(
                f'{size}px 帧第 {index + 1} 块不是 {"RGB"[channel]} 色调：平均色 {colour}，'
                '换成 RGB 之后每块的主通道必须明显高于另两个通道。')

    widths = middle_block_widths(frame)
    if len(widths) < 3:
        raise SystemExit(f'{size}px 帧的中间方块只有 {len(widths)} 行，几何没画出来')
    tilted = len(set(widths)) > 1
    summary = (f'{size:>4}px  连通域={count}  三块均值='
               + ' '.join('(' + ','.join(f'{value:3.0f}' for value in colour) + ')'
                          for colour in centroids))
    if size >= TILT_VISIBLE_MIN_SIZE:
        if not tilted:
            raise SystemExit(
                f'{size}px 帧的中间方块每行宽度恒定（{widths}），倾斜丢失，'
                '图标退化成了三块整齐对齐')
        return f'{summary}  倾斜=可辨'
    return f'{summary}  倾斜={"可辨" if tilted else "量化丢失（像素预算下限，符合预期）"}'


def _ico_entries(data: bytes):
    """把一段 ICO 字节拆成 [(宽, 高, 载荷字节)]，用来做编码格式混搭。"""
    reserved, kind, count = struct.unpack('<HHH', data[:6])
    if reserved != 0 or kind != 1:
        raise SystemExit(f'不是合法的 ICO：reserved={reserved} type={kind}')
    entries = []
    for index in range(count):
        base = 6 + index * 16
        width, height, _colours, _res, _planes, _bits, size, offset = struct.unpack(
            '<BBBBHHII', data[base:base + 16])
        entries.append((width or 256, height or 256, data[offset:offset + size]))
    return entries


def write_ico(path: Path, frames):
    """写多尺寸 ICO：小尺寸用 BMP、256 用 PNG 的**混合编码**。

    为什么混搭：Pillow 的 ``bitmap_format='bmp'`` 会把 256×256 也写成裸 DIB，
    单这一条就 262 KB。256×256 用 PNG 是各家图标工具与 Windows 文档的通行做法。

    **不要写成「裸 DIB 会被系统拒绝」**：实测（``CreateIconFromResourceEx``，
    见 ``tests/test_icon.py::test_windows_icon_loader_accepts_every_frame``）
    两种编码 Windows 都接受、回读尺寸位深都对。选 PNG 是为了体积与惯例。
    真正的兼容风险在小尺寸反向：≤128 用 PNG 对老 shell 是不必要的风险，故坚持 BMP。

    实现上不手搓 DIB（AND 掩码容易写错），而是让 Pillow 分别产出两种编码，
    再把各自正确的载荷按尺寸挑出来重组目录。
    """
    buffers = []
    for format_name in ('bmp', 'png'):
        handle = io.BytesIO()
        frames[-1].save(
            handle, format='ICO',
            sizes=[(size, size) for size in ICO_SIZES],
            append_images=frames,
            bitmap_format=format_name,
        )
        buffers.append(_ico_entries(handle.getvalue()))

    # index 0 = all-BMP, index 1 = all-PNG；两张表尺寸顺序一致。
    chosen = []
    for (width, height, bmp), (_w, _h, png) in zip(buffers[0], buffers[1], strict=True):
        chosen.append((width, height, png if width >= PNG_MIN_SIZE else bmp))

    header = struct.pack('<HHH', 0, 1, len(chosen))
    offset = 6 + 16 * len(chosen)
    directory = []
    for width, height, payload in chosen:
        directory.append(struct.pack(
            '<BBBBHHII',
            0 if width >= 256 else width,   # 256 必须写 0
            0 if height >= 256 else height,
            0, 0, 1, 32, len(payload), offset,
        ))
        offset += len(payload)
    path.write_bytes(header + b''.join(directory) + b''.join(entry[2] for entry in chosen))


def describe_ico(path: Path) -> str:
    """读回产物做结构验收，返回每档的编码格式摘要。"""
    rows = []
    for index, (width, height, payload) in enumerate(_ico_entries(path.read_bytes())):
        if width != height or width not in ICO_SIZES:
            raise SystemExit(f'{path.name} 第 {index} 档尺寸异常：{width}×{height}')
        fmt = 'PNG' if payload[:4] == b'\x89PNG' else 'BMP'
        expected = 'PNG' if width >= PNG_MIN_SIZE else 'BMP'
        if fmt != expected:
            raise SystemExit(f'{path.name} {width}px 编码是 {fmt}，期望 {expected}')
        rows.append(f'{width}:{fmt}/{max(1, len(payload) // 1024)}KB')
    if len(rows) != len(ICO_SIZES):
        raise SystemExit(f'{path.name} 只有 {len(rows)} 档，期望 {len(ICO_SIZES)} 档')
    return ' '.join(rows)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    preview = '--preview' in argv

    master = render(PNG_SIZE)
    print(verify(PNG_SIZE, master))
    master.save(PNG_PATH)
    print(f'wrote {PNG_PATH.name} ({PNG_SIZE}×{PNG_SIZE}, {PNG_PATH.stat().st_size} B)')

    # 每个尺寸独立渲染，Pillow 对「尺寸正好匹配」的 append_images 不做重采样。
    frames = [render(size) for size in ICO_SIZES]
    for size, frame in zip(ICO_SIZES, frames, strict=True):
        print(verify(size, frame))
    write_ico(ICO_PATH, frames)
    print(f'wrote {ICO_PATH.name} ({", ".join(f"{s}×{s}" for s in ICO_SIZES)}, '
          f'{ICO_PATH.stat().st_size} B)')
    print(f'ico 编码：{describe_ico(ICO_PATH)}')

    # 顺手确认 Pillow 能把产物读回来（防止拼装出错）。
    with Image.open(ICO_PATH) as check:
        sizes = sorted(check.ico.sizes())
    missing = [size for size in ICO_SIZES if (size, size) not in sizes]
    if missing:
        raise SystemExit(f'{ICO_PATH.name} 读回后缺档：{missing}（实际 {sizes}）')

    if preview:
        for size in (16, 32):
            print(f'\n{size}×{size} 点阵（R/G/B=色块，·=底板，空格=透明）：')
            print(ascii_preview(render(size)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
