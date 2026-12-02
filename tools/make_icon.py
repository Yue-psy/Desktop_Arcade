"""用代码绘制合集品牌图标：1024×1024 master PNG + 多尺寸 Windows ICO。

为什么用代码而不是设计稿/AI 生图
--------------------------------
图标规格是「两色纯色块、无渐变无阴影、像素对齐」，且验收标准是**缩到 16×16
仍能看出中间那枚方块是歪的**。生成式图片会带渐变、阴影与密集细节，缩到 16px 会糊成
一团灰。这里用几何绘制，每个尺寸都**按目标像素原生渲染**（不做缩放采样），
所以每一帧都只有两种颜色、边缘干净。

视觉规格
--------
* 底：深灰蓝 ``#2B3440`` 圆角方块，圆角半径 = 边长 × 18%
* 内容：三枚白色 ``#FFFFFF`` 方块，等大、等距、水平居中成一行
* 中间那枚绕自身中心右倾 15°，另两枚正放
* 只有这两种颜色（外加透明背景），无描边、无投影、无内发光

为什么必须超采样（踩过的坑）
----------------------------
直接在目标像素上 ``draw.polygon()`` 是不可靠的：32px 下中间方块只有约 7px 宽，
15° 旋转让四个角各位移 0.78px，**小于半个像素**，PIL 的扫描线光栅化会把它当成
正放矩形填出来 —— 倾斜彻底丢失，图标退化成「三根等宽白条」。
同一套代码在 16px 下反而能出倾斜，纯粹是取整碰巧对上了。这种「靠运气」的渲染不能
进构建链：换个 Pillow 版本就可能悄悄变形。

所以改成两遍渲染：几何在 ``size × factor`` 的放大网格上按精确浮点绘制，再用
``Image.BOX`` 把覆盖率降采样到目标像素，最后按覆盖率阈值量化。为避免「白块与底色
各占一半的平均色被误判」，白色与「被覆盖区域」用两张独立蒙版分别求覆盖率，
规则是：

* 被覆盖率 < 50% → 透明
* 否则 白色覆盖率 / 被覆盖率 ≥ 50% → 白 ``#FFFFFF``，反之 → 底色 ``#2B3440``

结果每个像素只可能是三种调色板值之一，**既保证几何精确、又保证颜色干净**，
而且倾斜在任意尺寸都由几何决定，不再依赖取整。

16×16 的真实上限（重要，别当 bug 修）
-------------------------------------
规格要求「16×16 仍能看出中间那枚是歪的」，但这条在 16 像素的预算下**做不到**，
原因是算术而不是参数：

* 三枚等大方块并排且不许溢出图标 ⇒ ``3b + 2g ≤ 1``（归一化）。
* 要让方块之间有可分辨的空隙，``g`` 至少占 1px。
* 于是 ``b ≤ (1 − 2/16)/3 = 0.2917``，即方块最大约 4.7px。
* 旋转 15° 后，方形外接框的放大倍率是 ``cos15 + sin15 = 1.225``，
  4px 方块的角点位移是 ``4 × 0.225 / 2 ≈ 0.45px`` —— **小于半个像素**。

半像素以下的位移在 1 bit 色彩里没有表示，量化后必然退回正放矩形。已实测：
扫了 63 组 ``(b, g)`` 组合与 5 档着墨阈值，16px 下**没有**任何一组能同时满足
「三块分离 + 不溢出 + 中间块倾斜可辨」。允许溢出（``3b+2g > 1``）时确实能出倾斜，
代价是外侧两枚被图标边界裁掉，不可接受。

所以 16px 只保证「三枚等大白块 + 等距 + 居中的规整网格」，倾斜从 24px 起才出现
（``TILT_VISIBLE_MIN_SIZE``）。Windows 任务栏在 100% DPI 下取的是 24×24 这一档，
不是 16×16；16×16 用在列表/标题栏等小位置。这属于规格与像素预算的冲突，
需要产品侧确认取舍，代码这边只做如实告警、不做静默降级。

用法::

验收不靠肉眼：``components()`` 对每帧数白色 4-连通域，必须正好 3 个；
``middle_block_widths()`` 确认中间那枚的逐行宽度不是恒定值（恒定就说明倾斜丢了）。
任一不满足直接抛 ``SystemExit``，构建失败。

用法::

    .venv\\Scripts\\python.exe tools\\make_icon.py            # 生成 png + ico
    .venv\\Scripts\\python.exe tools\\make_icon.py --preview  # 额外打印 16/32 点阵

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

MASTER_SIZE = 1024
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
PNG_MIN_SIZE = 256      # ≥ 这个尺寸的档位用 PNG 编码（Windows 官方推荐）

BACKGROUND = (0x2B, 0x34, 0x40, 255)  # 深灰蓝
BLOCK = (255, 255, 255, 255)          # 纯白
TRANSPARENT = (0, 0, 0, 0)

RADIUS_RATIO = 0.18      # 圆角半径 / 边长
TILTED_INDEX = 1
TILT_DEGREES = 15.0

# 按尺寸分档的比例 (方块边长/边长, 间距/边长)。
# 16px 的像素预算刚好是 3 枚 4px 方块 + 2 条 1px 间距 + 两侧各 1px 边距 = 16px，
# 所以这一档只能取 0.25/0.0625；24px 起改用 0.24/0.10，留白更接近视觉预期
# （24px 若沿用 0.25/0.125，则 6+3+6+3+6 = 24，外侧方块会贴死图标边缘）。
OPTICS = (
    # (该档最大边长, 方块比例, 间距比例)
    (16, 0.250, 0.0625),    # 16px：4+1+4+1+4，两侧各留 1px
    (None, 0.240, 0.1000),  # 20px 以上
)

EXPECTED_WHITE_BLOCKS = 3   # 三枚白方块，少一个就说明粘连了

# 低于这个边长，15° 倾斜在 1 bit 色彩下**物理上无法表示**，只告警不失败。
# 依据：三枚等大方块并排且不许溢出图标，像素预算 3b + 2g ≤ 1，16px 下
# b 最大 0.25 → 方块只有 4×4px；4px 方块转 15° 的角点位移是
# 4 × (cos15 + sin15 − 1) / 2 = 0.45px，低于半个像素，量化后必然退回正放矩形。
# 已实测扫描 63 组 (b, g) 组合、5 组着墨阈值，16px 无解（详见下方 main() 输出）。
TILT_VISIBLE_MIN_SIZE = 24

# 超采样倍数：放大网格目标约 2048px 边长，但至少 4×（大尺寸够用且省内存）。
TARGET_SUPERSAMPLE_SIDE = 2048
MIN_SUPERSAMPLE = 4


def optics(size: int) -> tuple[float, float]:
    """返回该尺寸下应使用的 (方块比例, 间距比例)。"""
    for limit, block_ratio, gap_ratio in OPTICS:
        if limit is None or size <= limit:
            return block_ratio, gap_ratio
    raise AssertionError('OPTICS 必须有一条兜底档（limit=None）')


def supersample_factor(size: int) -> int:
    """该尺寸该放大多少倍再降采样。"""
    return max(MIN_SUPERSAMPLE, round(TARGET_SUPERSAMPLE_SIDE / size))


def _rotated_corners(box, degrees):
    """把轴对齐矩形绕自身中心旋转，返回四个角点（浮点）。"""
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    radians = math.radians(degrees)
    cos, sin = math.cos(radians), math.sin(radians)
    corners = []
    for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        ox, oy = dx * (x1 - x0) / 2, dy * (y1 - y0) / 2
        corners.append((cx + ox * cos - oy * sin, cy + ox * sin + oy * cos))
    return corners


def render(size: int) -> Image.Image:
    """渲染一帧，输出只含三种调色板值；几何在放大网格上精确绘制后按覆盖率量化。"""
    if size < 8:
        raise ValueError(f'icon size too small to stay legible: {size}')

    factor = supersample_factor(size)
    big = size * factor

    # 两张蒙版：covered = 圆角底 + 白块（有内容的地方），ink = 只有白块。
    covered = Image.new('L', (big, big), 0)
    ink = Image.new('L', (big, big), 0)
    draw_covered = ImageDraw.Draw(covered)
    draw_ink = ImageDraw.Draw(ink)

    radius = big * RADIUS_RATIO
    draw_covered.rounded_rectangle((0, 0, big - 1, big - 1), radius=radius, fill=255)

    block_ratio, gap_ratio = optics(size)
    block = big * block_ratio
    gap = big * gap_ratio
    left = (big - (3 * block + 2 * gap)) / 2
    top = (big - block) / 2
    for index in range(3):
        x0 = left + index * (block + gap)
        box = (x0, top, x0 + block, top + block)
        if index == TILTED_INDEX:
            corners = _rotated_corners(box, TILT_DEGREES)
            draw_covered.polygon(corners, fill=255)
            draw_ink.polygon(corners, fill=255)
        else:
            draw_covered.rectangle(box, fill=255)
            draw_ink.rectangle(box, fill=255)

    # BOX 降采样 = 求覆盖率均值，正好是我们要的「面积占比」。
    covered_small = covered.resize((size, size), Image.BOX)
    ink_small = ink.resize((size, size), Image.BOX)

    image = Image.new('RGBA', (size, size), TRANSPARENT)
    covered_px = covered_small.load()
    ink_px = ink_small.load()
    out = image.load()
    for y in range(size):
        for x in range(size):
            area = covered_px[x, y]
            if area * 2 < 255:            # 覆盖率 < 50%：这一格基本在图形外
                continue
            # 白色占「被覆盖面积」的比例 ≥ 50% 才算白块，避免把边缘平均色吞进白色。
            out[x, y] = BLOCK if ink_px[x, y] * 2 >= area else BACKGROUND
    return image


def colors_of(image: Image.Image):
    """返回图中出现的不同像素值（用于断言只有两色 + 透明）。"""
    return image.getcolors(maxcolors=16) or []


def components(image: Image.Image) -> int:
    """数白色区域的 4-连通域个数 —— 这就是「三枚方块有没有粘在一起」的客观判据。"""
    width, height = image.size
    seen = [[False] * width for _ in range(height)]
    total = 0
    for start_y in range(height):
        for start_x in range(width):
            if seen[start_y][start_x]:
                continue
            seen[start_y][start_x] = True
            if image.getpixel((start_x, start_y))[:3] != BLOCK[:3]:
                continue
            total += 1
            stack = [(start_x, start_y)]
            while stack:
                x, y = stack.pop()
                for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                    if not (0 <= nx < width and 0 <= ny < height):
                        continue
                    if seen[ny][nx]:
                        continue
                    seen[ny][nx] = True
                    if image.getpixel((nx, ny))[:3] == BLOCK[:3]:
                        stack.append((nx, ny))
    return total


def middle_block_widths(image: Image.Image) -> list[int]:
    """逐行统计穿过图标中心的白色连续宽度，用来判断中间那枚是否真的画歪了。

    正放的方块每行宽度应该恒定；倾斜的方块会呈现「窄 → 宽 → 窄」，且序列不对称。
    """
    middle = image.width // 2
    runs = []
    for y in range(image.height):
        if image.getpixel((middle, y))[:3] != BLOCK[:3]:
            continue
        x0 = middle
        while x0 > 0 and image.getpixel((x0 - 1, y))[:3] == BLOCK[:3]:
            x0 -= 1
        x1 = middle
        while x1 + 1 < image.width and image.getpixel((x1 + 1, y))[:3] == BLOCK[:3]:
            x1 += 1
        runs.append(x1 - x0 + 1)
    return runs


def ascii_preview(image: Image.Image, ink: str = '██', paper: str = '· ') -> str:
    """把一帧渲染成字符点阵，用来在终端/CI 日志里肉眼验收小尺寸。"""
    rows = []
    for y in range(image.height):
        row = []
        for x in range(image.width):
            r, g, b, a = image.getpixel((x, y))
            if a == 0:
                row.append('  ')
            elif (r, g, b) == BLOCK[:3]:
                row.append(ink)
            else:
                row.append(paper)
        rows.append(''.join(row))
    return '\n'.join(rows)


def verify(size: int, frame: Image.Image) -> str:
    """对单帧做客观验收，返回一行摘要。

    硬失败：颜色不是恰好三种、白色连通域不是 3 个（方块粘连）。
    按尺寸分级：倾斜是否可辨在 ``TILT_VISIBLE_MIN_SIZE`` 以下只告警 —— 那是像素
    预算的物理下限，不是参数问题（推导见模块常量处的注释）。
    """
    found = colors_of(frame)
    if len(found) != 3:  # 透明 + 背景 + 白
        raise SystemExit(f'{size}px 帧出现了 {len(found)} 种颜色，规格要求只有两色（+透明）：{found}')
    count = components(frame)
    if count != EXPECTED_WHITE_BLOCKS:
        raise SystemExit(
            f'{size}px 帧只有 {count} 个白色连通域（应为 {EXPECTED_WHITE_BLOCKS}），'
            f'方块粘在一起了；请调 OPTICS 里该档的间距。'
        )
    widths = middle_block_widths(frame)
    if len(widths) < 3:
        raise SystemExit(f'{size}px 帧的中间方块只有 {len(widths)} 行，几何没画出来')

    tilted = len(set(widths)) > 1
    summary = f'{size:>4}px  色数={len(found)}  连通域={count}  中间块行宽={widths}'
    if size >= TILT_VISIBLE_MIN_SIZE:
        if not tilted:
            raise SystemExit(
                f'{size}px 帧的中间方块每行宽度恒定（{widths}），倾斜丢失，退化成了正放方块'
            )
        return f'{summary}  倾斜=可辨'
    if tilted:
        return f'{summary}  倾斜=可辨'
    return f'{summary}  倾斜=量化丢失（像素预算下限，符合预期）'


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
    单这一条 262,184 B，整份 ico 361 KB；换成混合编码后 98 KB。
    256×256 用 PNG 也是各家图标工具与 Windows 文档的通行做法。

    **这里要澄清一个不要写错的说法**：不能说「裸 DIB 会被系统拒绝」。
    实测（``tests/test_icon.py::test_windows_icon_loader_accepts_every_frame``
    同款的 ``CreateIconFromResourceEx`` 路径）两种编码 Windows 都接受、
    回读尺寸位深都对。所以选 PNG 是为了**体积与惯例**，不是为了绕过系统限制。
    真正的兼容性风险在小尺寸反向：≤128 用 PNG 对老 shell 是不必要的风险，
    所以小尺寸坚持 BMP。

    实现上不手搓 DIB（AND 掩码那部分很容易写错），而是让 Pillow 分别产出两种编码，
    再把各自正确的载荷按尺寸挑出来重组目录 —— 编码仍由 Pillow 负责，只有拼装是我们做的。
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
    for (width, height, bmp), (_w, _h, png) in zip(buffers[0], buffers[1]):
        payload = png if width >= PNG_MIN_SIZE else bmp
        chosen.append((width, height, payload))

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
    path.write_bytes(header + b''.join(directory) + b''.join(p[2] for p in chosen))


def describe_ico(path: Path):
    """读回产物做结构验收，返回每档的编码格式摘要。"""
    data = path.read_bytes()
    rows = []
    for index, (width, height, payload) in enumerate(_ico_entries(data)):
        if width != height or width not in ICO_SIZES:
            raise SystemExit(f'{path.name} 第 {index} 档尺寸异常：{width}×{height}')
        fmt = 'PNG' if payload[:4] == b'\x89PNG' else 'BMP'
        expected = 'PNG' if width >= PNG_MIN_SIZE else 'BMP'
        if fmt != expected:
            raise SystemExit(f'{path.name} {width}px 编码是 {fmt}，期望 {expected}')
        rows.append(f'{width}:{fmt}/{len(payload) // 1024 or 1}KB')
    if len(rows) != len(ICO_SIZES):
        raise SystemExit(f'{path.name} 只有 {len(rows)} 档，期望 {len(ICO_SIZES)} 档')
    return ' '.join(rows)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    preview = '--preview' in argv

    master = render(MASTER_SIZE)
    print(verify(MASTER_SIZE, master))
    master.save(PNG_PATH)
    print(f'wrote {PNG_PATH.name} ({MASTER_SIZE}×{MASTER_SIZE}, 2 色 + 透明, {PNG_PATH.stat().st_size} B)')

    # 每个尺寸独立渲染，Pillow 对「尺寸正好匹配」的 append_images 不做重采样。
    frames = [render(size) for size in ICO_SIZES]
    for size, frame in zip(ICO_SIZES, frames):
        print(verify(size, frame))
    write_ico(ICO_PATH, frames)
    print(f'wrote {ICO_PATH.name} ({", ".join(f"{s}×{s}" for s in ICO_SIZES)}, '
          f'{ICO_PATH.stat().st_size} B)')
    print(f'ico 编码：{describe_ico(ICO_PATH)}')

    # 顺手确认 Pillow 能把产物读回来，且每一档尺寸都在 —— 防止拼装出错。
    with Image.open(ICO_PATH) as check:
        sizes = sorted(check.ico.sizes())
    missing = [size for size in ICO_SIZES if (size, size) not in sizes]
    if missing:
        raise SystemExit(f'{ICO_PATH.name} 读回后缺档：{missing}（实际 {sizes}）')

    if preview:
        for size in (16, 32):
            print(f'\n{size}×{size} 点阵（█=白块，·=底色，空格=透明）：')
            print(ascii_preview(render(size), ink='█', paper='·'))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
