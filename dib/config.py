"""产品常量：窗口、单实例守卫与构建脚本共用。

合集化改造要点（详见 ``docs/COLLECTION_ARCHITECTURE.md``）：

* 产品身份从「桌面图标台球」升级为「桌面游乐场」，台球成为 7 款玩法之一；
* 全球排名与自动更新的服务端地址、开关常量已全部摘除，程序不再发起任何网络请求；
* 上游作者 LXG 的版权与署名（``AUTHOR`` / ``UPSTREAM_*``）按 MIT 义务保留，
  只出现在 ``LICENSE`` 与 ``README.md`` 里 —— 启动器界面与 exe 属性页都不再显示；
* **面向用户的作者入口**（``CREDIT`` / ``DOUYIN_*`` / ``REPOSITORY_URL``）指向本产品
  的作者，不再出现上游作者的个人账号或跳转域名。
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from . import __version__

# 版本号唯一来源。build.py / tools/gen_version_info.py 都读取这里。
VERSION: str = __version__
VERSION_PARTS = tuple(int(part) for part in VERSION.split('.'))
if len(VERSION_PARTS) != 3 or any(part < 0 for part in VERSION_PARTS):
    raise RuntimeError(f'Invalid version: {VERSION!r}')

# 产品身份。改名只需改这几行，构建产物名与单实例名会跟着变。
PRODUCT_NAME = '桌面游乐场'
# 标题栏与页眉用的英文 slug，与 GitHub 仓库名（Yue-psy/Desktop_Arcade）一致：
# 中文产品名进不了任务栏搜索与 Alt+Tab 的英文输入法习惯，所以标题栏用 slug。
PRODUCT_SLUG = 'Desktop_Arcade'
PRODUCT_NAME_EN = 'DeskArcade'
INTERNAL_NAME = 'DeskArcade'

# ---- 上游署名（MIT 义务，不得删除）-----------------------------------------
# 只保留「来源」语义：LICENSE 与 README 的署名段用它。
# **不要再把它渲染到界面上**（启动器页脚与 exe 属性页均已摘除）。
AUTHOR = 'LXG'
UPSTREAM_URL = 'https://github.com/liuxiaogang-com/desktop-icon-billiards'
UPSTREAM_VERSION = '0.2.4'

# ---- 作者入口（本产品的作者，玩家看到的就是这几个）---------------------------
# 抖音号没有稳定的公开主页地址，用抖音站内搜索页当入口（不要再用上游的
# go.liuxiaogang.com 跳转域名 —— 那是别人的统计入口）。
CREATOR = 'Soul_Yield'
# 展示在版本号旁、结算窗与桌面水印上，让截图与录屏保留来源。
CREDIT = 'GitHub@Yue-psy'
CREDIT_URL = 'https://github.com/Yue-psy'
# 台面右下角的 GitHub 标记点它。仓库还没建，先指向作者主页。
REPOSITORY_URL = 'https://github.com/Yue-psy'
DOUYIN_CREDIT = '作者抖音 @Soul_Yield'
DOUYIN_URL = 'https://www.douyin.com/search/' + quote(CREATOR)
# 结算/关于窗下方显示的署名行。
SITE_TEXT = DOUYIN_CREDIT
WINDOW_TITLE = f'{PRODUCT_SLUG} {VERSION}'

BASE = Path(__file__).resolve().parent.parent
ASSETS = BASE / 'assets'
ICON_PATH = ASSETS / 'desk-arcade.ico'
# 赞赏码清单（文件名, 图片下方的小标题）。只有产品所有者本人的收款码，
# 上游作者的那张 ``donation.jpg`` 已删除，**不要**再往这里加别人的码。
DONATION_IMAGES = (
    ('donation-wechat.jpg', '微信'),
    ('donation-alipay.jpg', '支付宝'),
)

# 单实例守卫。DESKTOP_GUARD 是与「桌面蹦迪」共享的互斥体，名字不能改，
# 否则两个程序会同时接管桌面图标层。
DESKTOP_GUARD = r'Local\MusicRhythmNativeV2'
MUTEX = r'Local\DeskArcade'
VERSION_PROPERTY = 'DeskArcade.Version'
EXE_PATTERN = r'DeskArcade(?:-(\d+\.\d+\.\d+)-win-x64)?\.exe'

# Ctrl+Alt+X 停止当前玩法、还原桌面并退出。
HOTKEY_ID = 0x5A32
HOTKEY_MODIFIERS = 0x4000 | 0x2 | 0x1  # MOD_NOREPEAT | MOD_CONTROL | MOD_ALT
HOTKEY_VK = 0x58  # X

# Ctrl+Alt+H 隐藏并显示真实桌面（老板键）；再按一次继续。
HIDE_HOTKEY_ID = 0x5A33
HIDE_HOTKEY_VK = 0x48  # H
