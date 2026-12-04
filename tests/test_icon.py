"""品牌图标的客观验收 + 「产物是否落后于脚本」检查。

为什么这些断言值得进 CI
------------------------
图标的验收标准是「缩到 16×16 三个方块的颜色仍分得出来、中间那块是歪的」，
这件事以前只有 ``tools/gen_icon.py --preview`` 里的人工判据。改比例、换 Pillow
版本、顺手把某个尺寸调一下 —— 都可能让三块在间隙处粘连成一个色团，或者让倾斜
消失；而这种退化**不会让任何代码报错**，只会在用户的任务栏里安静地难看下去。

所以这里把四件事锁进测试：

1. 产物结构与编码（7 档齐全、≤128 用 BMP、256 用 PNG）；
2. 每一档都满足「三个墨水连通域」+「左中右分别是 R/G/B」（粘连或串色立即失败）；
3. 底板是启动器那套墨绿渐变，不是旧的深藏青 —— 换配色不能只改脚本不改产物；
4. ``assets/desk-arcade.ico`` / ``.png`` 与 ``tools/gen_icon.py`` **当前逻辑渲染出的
   像素逐点一致** —— 这条挡的是「改了脚本忘了重新生成」，否则测试永远绿、图标永远旧。
"""
from __future__ import annotations

import ctypes
import importlib.util
import struct
import unittest
from ctypes import wintypes
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
ICO_PATH = ROOT / 'assets' / 'desk-arcade.ico'
PNG_PATH = ROOT / 'assets' / 'desk-arcade.png'

# RT_ICON 的 3.0 格式版本号，CreateIconFromResourceEx 的 dwVer 参数。
ICON_RESOURCE_VERSION = 0x00030000

# 旧图标的底板色（深藏青）。新规格是启动器的墨绿渐变，这个值不该再出现。
OLD_NAVY = (0x2B, 0x34, 0x40)


class ICONINFO(ctypes.Structure):
    _fields_ = [
        ('fIcon', wintypes.BOOL), ('xHotspot', wintypes.DWORD), ('yHotspot', wintypes.DWORD),
        ('hbmMask', wintypes.HANDLE), ('hbmColor', wintypes.HANDLE),
    ]


class BITMAP(ctypes.Structure):
    _fields_ = [
        ('bmType', wintypes.LONG), ('bmWidth', wintypes.LONG), ('bmHeight', wintypes.LONG),
        ('bmWidthBytes', wintypes.LONG), ('bmPlanes', wintypes.WORD),
        ('bmBitsPixel', wintypes.WORD), ('bmBits', ctypes.c_void_p),
    ]


def bind(user32, gdi32):
    """显式声明 argtypes：HANDLE 是 64 位，不声明会 OverflowError。"""
    user32.CreateIconFromResourceEx.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD,
        wintypes.LONG, wintypes.LONG, wintypes.UINT]
    user32.CreateIconFromResourceEx.restype = wintypes.HANDLE
    user32.GetIconInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(ICONINFO)]
    user32.GetIconInfo.restype = wintypes.BOOL
    user32.DestroyIcon.argtypes = [wintypes.HANDLE]
    user32.DestroyIcon.restype = wintypes.BOOL
    gdi32.GetObjectW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p]
    gdi32.GetObjectW.restype = ctypes.c_int


def load_tool():
    """按路径加载 tools/gen_icon.py（tools 不是包，pyproject 里也不打包它）。"""
    spec = importlib.util.spec_from_file_location('gen_icon', ROOT / 'tools' / 'gen_icon.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ico_entries(data: bytes):
    """拆 ICO 目录，返回 [(宽, 高, 位深, 载荷)]。"""
    reserved, kind, count = struct.unpack('<HHH', data[:6])
    if (reserved, kind) != (0, 1):
        raise AssertionError(f'不是合法 ICO：reserved={reserved} type={kind}')
    entries = []
    for index in range(count):
        base = 6 + index * 16
        width, height, _c, _r, _p, bits, size, offset = struct.unpack(
            '<BBBBHHII', data[base:base + 16])
        entries.append((width or 256, height or 256, bits, data[offset:offset + size]))
    return entries


def frame_at(ico, size):
    """从 ICO 里取指定尺寸的一帧（RGBA）。"""
    ico.size = (size, size)
    return ico.copy().convert('RGBA')


class IconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load_tool()

    def test_assets_exist(self):
        for path in (ICO_PATH, PNG_PATH):
            with self.subTest(path=path.name):
                self.assertTrue(path.is_file(), f'{path.name} 不存在，先跑 tools/gen_icon.py')

    def test_master_png_is_512_square(self):
        with Image.open(PNG_PATH) as image:
            self.assertEqual(image.size, (self.tool.PNG_SIZE, self.tool.PNG_SIZE))
            self.assertEqual(image.mode, 'RGBA')

    def test_all_sizes_present_with_expected_encoding(self):
        entries = ico_entries(ICO_PATH.read_bytes())
        self.assertEqual([width for width, _h, _b, _p in entries], list(self.tool.ICO_SIZES))
        for width, _height, bits, payload in entries:
            with self.subTest(size=width):
                self.assertEqual(bits, 32)
                format_name = 'PNG' if payload[:4] == b'\x89PNG' else 'BMP'
                expected = 'PNG' if width >= self.tool.PNG_MIN_SIZE else 'BMP'
                self.assertEqual(
                    format_name, expected,
                    f'{width}px 编码是 {format_name}，期望 {expected}'
                    '（256 用裸 DIB 在部分环境会显示为空白）')

    def test_every_size_keeps_three_separate_blocks(self):
        """三个墨水连通域 —— 少了就说明两块在间隙处粘成了一片。"""
        with Image.open(ICO_PATH) as ico:
            for size in self.tool.ICO_SIZES:
                with self.subTest(size=size):
                    frame = frame_at(ico, size)
                    self.assertEqual(self.tool.components(frame), self.tool.EXPECTED_BLOCKS)

    def test_blocks_are_red_green_blue_in_reading_order(self):
        """左中右必须依次是 R/G/B —— 这是产品定的配色，别按心情换序。"""
        with Image.open(ICO_PATH) as ico:
            for size in self.tool.ICO_SIZES:
                with self.subTest(size=size):
                    centroids = self.tool.block_centroids(frame_at(ico, size))
                    for index, colour in enumerate(centroids):
                        channel = self.tool.CHANNEL_OF_BLOCK[index]
                        others = [colour[i] for i in range(3) if i != channel]
                        self.assertGreater(
                            colour[channel], max(others) + 10,
                            f'{size}px 第 {index + 1} 块平均色 '
                            f'{tuple(round(value) for value in colour)} '
                            f'不像 {"RGB"[channel]} 色调')

    def test_the_three_colours_stay_apart_at_16px(self):
        """16×16 是本轮最硬的一条验收：三块颜色必须还分得出来。"""
        with Image.open(ICO_PATH) as ico:
            centroids = self.tool.block_centroids(frame_at(ico, 16))
        for first in range(3):
            for second in range(first + 1, 3):
                distance = sum((centroids[first][i] - centroids[second][i]) ** 2
                               for i in range(3)) ** 0.5
                self.assertGreater(
                    distance, 80,
                    f'16px 下第 {first + 1} 块与第 {second + 1} 块的平均色只差 {distance:.0f}，'
                    '缩到任务栏尺寸就分不出来了')

    def test_base_is_the_launcher_green_gradient(self):
        """底板必须是启动器那套墨绿**竖向渐变**，不是旧的深藏青纯色。"""
        with Image.open(PNG_PATH) as image:
            frame = image.convert('RGBA')
        width, height = frame.size
        top = frame.getpixel((width // 2, 3))
        bottom = frame.getpixel((width // 2, height - 4))
        for name, pixel in (('顶部', top), ('底部', bottom)):
            self.assertEqual(pixel[3], 255, f'{name}底板必须不透明')
            self.assertGreaterEqual(pixel[1], pixel[0], f'{name}底板不是墨绿：{pixel[:3]}')
            self.assertGreaterEqual(pixel[1], pixel[2], f'{name}底板偏蓝，像旧的深藏青：{pixel[:3]}')
        self.assertGreater(
            bottom[1] - top[1], 5,
            f'底板没有竖向渐变：顶部 g={top[1]}，底部 g={bottom[1]}')
        self.assertNotEqual(tuple(top[:3]), OLD_NAVY)
        self.assertNotEqual(tuple(bottom[:3]), OLD_NAVY)

    def test_middle_block_is_tilted_where_the_pixel_budget_allows(self):
        """24px 起中间那枚必须看得出倾斜；16px 受像素预算限制，只要求三块分开。"""
        with Image.open(ICO_PATH) as ico:
            for size in self.tool.ICO_SIZES:
                if size < self.tool.TILT_VISIBLE_MIN_SIZE:
                    continue
                with self.subTest(size=size):
                    widths = self.tool.middle_block_widths(frame_at(ico, size))
                    self.assertGreater(
                        len(set(widths)), 1,
                        f'{size}px 的中间方块每行宽度恒定（{widths}），倾斜丢了，'
                        '图标退化成了三块整齐对齐')

    def test_windows_icon_loader_accepts_every_frame(self):
        """让 Windows 自己的图标加载器逐档吃一遍，并回读尺寸/位深。

        这条挡的是「目录写得对、载荷系统却读不了」：某档载荷被改坏、位深不对、
        条目里的宽高与实际不符，Shell 就会在该尺寸下显示空白，而 Pillow 照样能
        读回来、测试照样绿。PyInstaller 嵌图标走的也是这条等价路径，
        所以这里通过就等于打包不会因图标失败。

        注意它**不**用来区分 BMP 与 PNG 编码 —— 实测两种编码加载器都接受
        （见 ``docs/COLLECTION_ARCHITECTURE.md`` 5.8）。
        """
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        bind(user32, gdi32)

        for width, height, _bits, payload in ico_entries(ICO_PATH.read_bytes()):
            with self.subTest(size=width):
                buffer = ctypes.create_string_buffer(payload, len(payload))
                icon = user32.CreateIconFromResourceEx(
                    ctypes.cast(buffer, ctypes.c_void_p), len(payload),
                    True, ICON_RESOURCE_VERSION, width, height, 0)
                self.assertTrue(icon, f'{width}px 被 Windows 加载器拒绝')
                try:
                    info = ICONINFO()
                    self.assertTrue(user32.GetIconInfo(icon, ctypes.byref(info)))
                    bitmap = BITMAP()
                    gdi32.GetObjectW(info.hbmColor, ctypes.sizeof(bitmap), ctypes.byref(bitmap))
                    self.assertEqual((bitmap.bmWidth, bitmap.bmHeight), (width, height))
                    self.assertEqual(bitmap.bmBitsPixel, 32)
                finally:
                    user32.DestroyIcon(icon)

    def test_artifacts_are_not_stale(self):
        """ico 与 png 必须与脚本当前逻辑逐点一致，挡住「改了脚本忘了重新生成」。"""
        with Image.open(ICO_PATH) as ico:
            for size in self.tool.ICO_SIZES:
                with self.subTest(size=size):
                    committed = frame_at(ico, size).tobytes()
                    fresh = self.tool.render(size).tobytes()
                    self.assertEqual(
                        committed, fresh,
                        f'{size}px 与 tools/gen_icon.py 的当前输出不一致，'
                        '请重新跑 .venv\\Scripts\\python.exe tools/gen_icon.py 并提交产物')
        with Image.open(PNG_PATH) as image:
            committed_png = image.convert('RGBA').tobytes()
        self.assertEqual(
            committed_png, self.tool.render(self.tool.PNG_SIZE).tobytes(),
            'PNG 与 tools/gen_icon.py 的当前输出不一致，请重新生成并提交产物')


if __name__ == '__main__':
    unittest.main()
