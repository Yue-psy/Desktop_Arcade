"""品牌图标的客观验收 + 「产物是否落后于脚本」检查。

为什么这些断言值得进 CI
------------------------
图标的验收标准是「缩到很小仍能看出中间那枚方块是歪的」，这件事以前只有
``tools/make_icon.py --preview`` 里的人工判据。改比例、换 Pillow 版本、
顺手把某个尺寸调一下 —— 都可能让三枚白块在两枚之间粘连成一根横条，
而这种退化**不会让任何代码报错**，只会在用户的任务栏里安静地难看下去。

所以这里把三件事锁进测试：

1. 产物结构与编码（7 档齐全、≤128 用 BMP、256 用 PNG）；
2. 每一档都满足「恰好三种颜色」+「恰好三个白色 4-连通域」（粘连立即失败）；
3. ``assets/desk-arcade.ico`` 与 ``tools/make_icon.py`` **当前逻辑渲染出的像素逐点一致**
   —— 这条挡的是「改了脚本忘了重新生成」，否则测试永远绿、图标永远旧。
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
    """按路径加载 tools/make_icon.py（tools 不是包，pyproject 里也不打包它）。"""
    spec = importlib.util.spec_from_file_location('make_icon', ROOT / 'tools' / 'make_icon.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ico_entries(data: bytes):
    """拆 ICO 目录，返回 [(宽, 高, 载荷)]。"""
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


class IconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load_tool()

    def test_assets_exist(self):
        for path in (ICO_PATH, PNG_PATH):
            with self.subTest(path=path.name):
                self.assertTrue(path.is_file(), f'{path.name} 不存在，先跑 tools/make_icon.py')

    def test_master_png_is_1024_square(self):
        with Image.open(PNG_PATH) as image:
            self.assertEqual(image.size, (self.tool.MASTER_SIZE, self.tool.MASTER_SIZE))
            self.assertEqual(len(image.convert('RGBA').getcolors(maxcolors=16)), 3)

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

    def test_every_size_keeps_three_separate_white_blocks(self):
        """三色 + 三个白色连通域 —— 少了就说明两枚方块粘成一根横条。"""
        with Image.open(ICO_PATH) as ico:
            for size in self.tool.ICO_SIZES:
                with self.subTest(size=size):
                    ico.size = (size, size)
                    frame = ico.copy().convert('RGBA')
                    self.assertEqual(len(frame.getcolors(maxcolors=16)), 3)
                    self.assertEqual(self.tool.components(frame), self.tool.EXPECTED_WHITE_BLOCKS)

    def test_middle_block_is_tilted_where_the_pixel_budget_allows(self):
        """24px 起中间那枚必须看得出倾斜；16px 受像素预算限制，只要求不粘连。"""
        with Image.open(ICO_PATH) as ico:
            for size in self.tool.ICO_SIZES:
                if size < self.tool.TILT_VISIBLE_MIN_SIZE:
                    continue
                with self.subTest(size=size):
                    ico.size = (size, size)
                    widths = self.tool.middle_block_widths(ico.copy().convert('RGBA'))
                    self.assertGreater(
                        len(set(widths)), 1,
                        f'{size}px 的中间方块每行宽度恒定（{widths}），倾斜丢了，'
                        '图标退化成了三根等宽白条')

    def test_windows_icon_loader_accepts_every_frame(self):
        """让 Windows 自己的图标加载器逐档吃一遍，并回读尺寸/位深。

        这条挡的是「目录写得对、载荷系统却读不了」：某档载荷被改坏、位深不对、
        条目里的宽高与实际不符，Shell 就会在该尺寸下显示空白，而 Pillow 照样能
        读回来、测试照样绿。PyInstaller 嵌图标走的也是这条等价路径，
        所以这里通过就等于打包不会因图标失败。

        注意它**不**用来区分 BMP 与 PNG 编码 —— 实测两种编码加载器都接受
        （见 ``docs/COLLECTION_ARCHITECTURE.md`` 5.8：选 PNG 只是为了体积与通行做法，
        不是为了绕过某个系统限制）。不要把它当成编码策略的守卫。
        """
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        bind(user32, gdi32)

        for width, height, bits, payload in ico_entries(ICO_PATH.read_bytes()):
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
        """ico 必须与脚本当前逻辑逐点一致，挡住「改了比例忘了重新生成」。"""
        with Image.open(ICO_PATH) as ico:
            for size in self.tool.ICO_SIZES:
                with self.subTest(size=size):
                    ico.size = (size, size)
                    committed = ico.copy().convert('RGBA').tobytes()
                    fresh = self.tool.render(size).tobytes()
                    self.assertEqual(
                        committed, fresh,
                        f'{size}px 与 tools/make_icon.py 的当前输出不一致，'
                        '请重新跑 .venv\\Scripts\\python.exe tools\\make_icon.py 并提交产物')


if __name__ == '__main__':
    unittest.main()
