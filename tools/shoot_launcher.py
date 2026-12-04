"""Development helper: open the launcher window and grab PNG screenshots.

Not shipped, not imported by the app. Lives under ``tools/`` (tracked, unlike
``build/``) so the visual check survives a re-pack and anyone reviewing the
launcher can reproduce the same four shots: the wall, a hovered card, a greyed
card zoom, the donation footer hover and the donation dialog.

Screenshots land in ``build/`` by default — that directory is gitignored, so the
figures are throwaway and never bloat the repo.

Usage:
    .venv/Scripts/python.exe tools/shoot_launcher.py build/launcher.png
"""
import ctypes
import sys
import time
import tkinter as tk
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import ImageGrab  # noqa: E402

from dib.launcher import Launcher  # noqa: E402


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else 'build/launcher.png')
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    root = tk.Tk()
    app = Launcher(root)
    # 截图必须保证窗口在最前面：别的窗口盖上来，截到的就是别人的界面。
    root.attributes('-topmost', True)
    root.lift()
    root.focus_force()
    root.update()
    time.sleep(0.6)
    root.update()
    width = root.winfo_width()
    height = root.winfo_height()
    x = root.winfo_rootx()
    y = root.winfo_rooty()
    print('title   :', repr(root.title()))
    print('geometry:', f'{width}x{height}+{x}+{y}')
    image = ImageGrab.grab(bbox=(x, y, x + width, y + height), all_screens=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out)
    print('saved   :', out)

    # 悬停态另存一张：把鼠标位置直接喂给命中的那张卡，方便对比描边变化。
    app._set_hover(0)
    root.update()
    time.sleep(0.2)
    root.update()
    hovered = out.with_name(out.stem + '-hover' + out.suffix)
    ImageGrab.grab(bbox=(x, y, x + width, y + height), all_screens=True).save(hovered)
    print('saved   :', hovered)

    # 置灰卡（未实现的玩法）局部放大，确认 42% 合成与文字同层。
    card = app.cards[2]   # bowling：入口模块还没写，是置灰态
    box = (x + card['left'] - 8, y + card['top'] - 8,
           x + card['left'] + 236, y + card['top'] + 224)
    zoom = out.with_name(out.stem + '-disabled' + out.suffix)
    ImageGrab.grab(bbox=box, all_screens=True).resize((488, 464)).save(zoom)
    print('saved   :', zoom)

    # 页脚「打赏」悬停态：ACCENT + 下划线。
    app._donate_hover(True)
    root.update()
    time.sleep(0.2)
    footer = (x + 2, y + height - 60, x + width - 2, y + height - 8)
    donate = out.with_name(out.stem + '-donate-hover' + out.suffix)
    ImageGrab.grab(bbox=footer, all_screens=True).resize(((width - 4) * 2, 104)).save(donate)
    print('saved   :', donate)
    app._donate_hover(False)

    # 打赏弹窗：单独截它自己，确认两张码、caption 与文案都在。
    app.show_donation()
    root.update()
    time.sleep(0.5)
    root.update()
    dialog = app.donation
    # 用窗口管理器外框而不是客户区：这样标题栏里的「打赏」也在截图里。
    import win32gui
    frame = int(dialog.wm_frame(), 16)
    dx, dy, right, bottom = win32gui.GetWindowRect(frame)
    print('dialog  :', (right - dx, bottom - dy, dx, dy))
    popup = out.with_name(out.stem + '-donation' + out.suffix)
    ImageGrab.grab(bbox=(dx, dy, right, bottom), all_screens=True).save(popup)
    print('saved   :', popup)
    app._close_donation()
    root.destroy()


if __name__ == '__main__':
    main()
