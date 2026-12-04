"""Development helper: grab the running launcher window by its title prefix.

Used for the visual acceptance check of ``python app.pyw``: it finds the real
window (so the screenshot includes the title bar) and saves a PNG.
Capture goes through ``PrintWindow`` with ``PW_RENDERFULLCONTENT`` so another
window being on top does not end up in the picture; if that yields a blank
frame it falls back to a plain screen grab of the window rect.

The title is matched by **prefix**, so ``Desktop_Arcade`` works whatever the
version in ``config.WINDOW_TITLE`` happens to be — no need to edit this script
when the release number changes.

Usage:
    .venv/Scripts/python.exe tools/grab_window.py Desktop_Arcade build/app-window.png
"""
import ctypes
import sys
import time
from ctypes import wintypes
from pathlib import Path

import win32con
import win32gui
from PIL import Image, ImageGrab, ImageStat

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [('biSize', wintypes.DWORD), ('biWidth', wintypes.LONG),
                ('biHeight', wintypes.LONG), ('biPlanes', wintypes.WORD),
                ('biBitCount', wintypes.WORD), ('biCompression', wintypes.DWORD),
                ('biSizeImage', wintypes.DWORD), ('biXPelsPerMeter', wintypes.LONG),
                ('biYPelsPerMeter', wintypes.LONG), ('biClrUsed', wintypes.DWORD),
                ('biClrImportant', wintypes.DWORD)]


def find(title_prefix):
    """第一个标题以 ``title_prefix`` 开头的可见窗口；找不到返回 ``None``。"""
    match = []

    def visit(handle, _):
        if win32gui.IsWindowVisible(handle) and win32gui.GetWindowText(handle).startswith(title_prefix):
            match.append(handle)
        return True

    win32gui.EnumWindows(visit, None)
    return match[0] if match else None


def print_window(handle, width, height):
    window_dc = user32.GetWindowDC(handle)
    memory_dc = gdi32.CreateCompatibleDC(window_dc)
    bitmap = gdi32.CreateCompatibleBitmap(window_dc, width, height)
    gdi32.SelectObject(memory_dc, bitmap)
    user32.PrintWindow(handle, memory_dc, 2)  # PW_RENDERFULLCONTENT
    header = BITMAPINFOHEADER()
    header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    header.biWidth = width
    header.biHeight = -height            # 负值 = 自上而下，省一次翻转
    header.biPlanes = 1
    header.biBitCount = 32
    header.biCompression = 0             # BI_RGB
    buffer = ctypes.create_string_buffer(width * height * 4)
    gdi32.GetDIBits(memory_dc, bitmap, 0, height, buffer, ctypes.byref(header), 0)
    gdi32.DeleteObject(bitmap)
    gdi32.DeleteDC(memory_dc)
    user32.ReleaseDC(handle, window_dc)
    return Image.frombuffer('RGB', (width, height), buffer, 'raw', 'BGRX', 0, 1)


def main():
    prefix = sys.argv[1]
    out = Path(sys.argv[2] if len(sys.argv) > 2 else 'build/app-window.png')
    handle = find(prefix)
    if handle is None:
        raise SystemExit(f'窗口没找到（标题前缀）：{prefix!r}')
    win32gui.ShowWindow(handle, win32con.SW_RESTORE)
    try:
        win32gui.SetForegroundWindow(handle)     # 前台失败不算错误，PrintWindow 不依赖它
    except Exception:
        pass
    time.sleep(0.5)
    left, top, right, bottom = win32gui.GetWindowRect(handle)
    image = print_window(handle, right - left, bottom - top)
    if min(ImageStat.Stat(image.convert('L')).stddev) < 1.0:
        print('PrintWindow 得到空白帧，退回屏幕截图')
        image = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out)
    print('hwnd    :', handle, 'rect:', (left, top, right, bottom))
    print('saved   :', out, image.size)


if __name__ == '__main__':
    main()
