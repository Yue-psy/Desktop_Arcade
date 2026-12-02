"""产品常量：窗口、单实例守卫与构建脚本共用。

合集化改造要点（详见 ``docs/COLLECTION_ARCHITECTURE.md``）：

* 产品身份从「桌面图标台球」升级为「桌面图标游戏厅」，台球成为 7 款玩法之一；
* 全球排名与自动更新的服务端地址、开关常量已全部摘除，程序不再发起任何网络请求；
* 上游作者 LXG 的版权与署名（``AUTHOR`` / ``CREDIT`` / ``UPSTREAM_*``）按 MIT 义务保留，
  ``overlay.py`` 桌面上的淡淡水印仍在使用它们。
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlencode

from . import __version__

# 版本号唯一来源。build.py / tools/gen_version_info.py 都读取这里。
VERSION: str = __version__
VERSION_PARTS = tuple(int(part) for part in VERSION.split('.'))
if len(VERSION_PARTS) != 3 or any(part < 0 for part in VERSION_PARTS):
    raise RuntimeError(f'Invalid version: {VERSION!r}')

# 产品身份。改名只需改这几行，构建产物名与单实例名会跟着变。
PRODUCT_NAME = '桌面图标游戏厅'
PRODUCT_NAME_EN = 'Desktop Icon Arcade'
INTERNAL_NAME = 'DesktopIconGames'

# ---- 上游署名（MIT 义务，不得删除）-----------------------------------------
AUTHOR = 'LXG'
# 展示在版本号旁、结算窗与桌面水印上，让截图与录屏保留来源。
CREDIT = 'GitHub@liuxiaogang-com'
CREDIT_URL = 'https://github.com/liuxiaogang-com'
UPSTREAM_URL = 'https://github.com/liuxiaogang-com/desktop-icon-billiards'
# overlay.py 桌面淡淡的署名水印仍在使用这个符号（保持与上游同名，减少改动）。
REPOSITORY_URL = UPSTREAM_URL
UPSTREAM_VERSION = '0.2.4'
DOUYIN_CREDIT = '作者抖音 @LLLLLLLLLL'
DOUYIN_URL = 'https://go.liuxiaogang.com/douyin?' + urlencode({'app': INTERNAL_NAME, 'version': VERSION})
# 结算/关于窗下方显示的署名行。
SITE_TEXT = DOUYIN_CREDIT
WINDOW_TITLE = f'{PRODUCT_NAME} {VERSION}'

BASE = Path(__file__).resolve().parent.parent
ASSETS = BASE / 'assets'
ICON_PATH = ASSETS / 'desktop-icon-billiards.ico'

# 单实例守卫。DESKTOP_GUARD 是与「桌面蹦迪」共享的互斥体，名字不能改，
# 否则两个程序会同时接管桌面图标层。
DESKTOP_GUARD = r'Local\MusicRhythmNativeV2'
MUTEX = r'Local\DesktopIconGames'
VERSION_PROPERTY = 'DesktopIconGames.Version'
EXE_PATTERN = r'DesktopIconGames-(\d+\.\d+\.\d+)-win-x64\.exe'

# Ctrl+Alt+X 停止当前玩法、还原桌面并退出。
HOTKEY_ID = 0x5A32
HOTKEY_MODIFIERS = 0x4000 | 0x2 | 0x1  # MOD_NOREPEAT | MOD_CONTROL | MOD_ALT
HOTKEY_VK = 0x58  # X

# Ctrl+Alt+H 隐藏并显示真实桌面（老板键）；再按一次继续。
HIDE_HOTKEY_ID = 0x5A33
HIDE_HOTKEY_VK = 0x48  # H
