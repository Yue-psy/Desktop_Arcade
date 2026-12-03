# 桌面游乐场 · DeskArcade

**把 Windows 桌面图标当成小游戏棋子的合集。** 一个单文件 exe，一个卡片墙，几款玩法都由你的真实桌面图标来玩——退出的那一刻，所有图标逐字回到原位。

Windows 10 / 11 x64 · 单文件 EXE · 纯本地运行、零网络请求 · MIT

![台球：桌面图标排成球阵，白球瞄准，虚线显示反弹路线](docs/images/v0.2-billiards.jpg)

![钓鱼：图标沉入屏幕底部的水池，甩杆把它们一条条钓出来](docs/images/v0.2-fishing.jpg)

## 现在有什么

v0.2.0 收录两款玩法：

- **台球** — 桌面图标取 45 颗排成球阵。移动鼠标瞄准，按住左键蓄力，松手击球；图标会滚动、碰撞、入袋。
- **钓鱼** — 全部图标先沉进屏幕底部的水池排成网格，甩杆下钩、等鱼咬钩、拉上来。钓中的图标闪一下再飞回原位，中途还会脱杆。

计划中的还有保龄球、跷跷板、多米诺、贪吃蛇、河内塔，排在 v0.3。

## 下载与运行

到 [Releases](https://github.com/Yue-psy/Desktop_Arcade/releases) 下载 `DeskArcade-0.2.0-win-x64.exe`，双击即可，不需要安装 Python 或任何运行库。

| 操作 | 说明 |
|---|---|
| 选玩法 | 双击 exe 先出卡片墙，点卡片进入 |
| 退出当前玩法 | `Esc`，或工具栏上的「退出」 |
| 退出并还原桌面 | `Ctrl+Alt+X` |
| 老板键 | `Ctrl+Alt+H` 隐藏/显示，再按一次继续 |
| 钓鱼：临时还桌面 | `Tab` —— 图标瞬间回原位、计时暂停，再按一次回到水里 |

## 它到底动了桌面上的什么

这是这个项目最需要说清楚的一件事：

- **只挪图标位置，不碰文件内容。** 不读写你的文件、不改注册表、不联网。
- **开局前存快照。** 每次启动会把当前所有图标的坐标和视图设置（自动排列、网格对齐）写进 `%TEMP%\DeskArcade\layout.json`。
- **退出必还原。** 正常退出会按快照逐个搬回原坐标、恢复视图设置，然后逐项复核；万一没对上，它会拒绝退出并提示，不会把桌面留在半路。
- **被强杀也能救。** 每次启动同时拉起一个看门狗子进程，主进程被 `taskkill` 掉之后，它负责把图标搬回去。
- **台球不搬图标。** 它把桌面图标层临时藏起来、自己绘制台面和球，退出再显示回来——所以台球的「还原」是「从来没动过」。
- 多显示器、改分辨率会拒绝启动或拒绝退出，宁可不开也不会把你的桌面搞乱。

## 已知限制

- **钓鱼时图标的移动是约 2.5Hz 一跳一跳的**，不是 60fps 顺滑滑动。原因：Explorer 对桌面图标坐标的连写会延迟重绘，实测写到 250ms 一次以内屏幕就不跟手了，所以坐标写入被限到 0.4s 一次。水面、钩子、浮标和 HUD 仍是 30fps。
- **水池最多 3 行**（1920 宽下容量 75 个图标）。超出的图标留在原地不动、不参与钓鱼，退出照常还原。
- 图标格子间距优先从你当前桌面的实际坐标实测，其次问 Explorer 要 `LVM_GETITEMSPACING`，都读不到才退回 100% DPI 下的 `76×100`。
- 高 DPI 缩放、多显示器、第三方桌面整理工具都没有做过完整验收，遇到问题请开 issue 并附上 `%TEMP%\DeskArcade\diag.log`。

## 从源码跑

```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python app.pyw          # 卡片墙
.venv\Scripts\python app.pyw --game fishing
```

打包（PyInstaller onefile，产物在 `dist/`）：

```bash
.venv\Scripts\python build.py --skip-deps
```

自检与冒烟：

```bash
.venv\Scripts\python app.pyw --selftest          # 只验证 import 图
dist\DeskArcade-0.2.0-win-x64.exe --smoketest    # 真做一次桌面 COM 调用
```

架构、目录结构、玩法注册机制见 [docs/COLLECTION_ARCHITECTURE.md](docs/COLLECTION_ARCHITECTURE.md)；v0.2.0 的实测验收数据见 [docs/v0.2-acceptance.md](docs/v0.2-acceptance.md)。

## 来源与许可

MIT。底座来自 [liuxiaogang-com/desktop-icon-billiards](https://github.com/liuxiaogang-com/desktop-icon-billiards)（「桌面图标台球」v0.2.4，作者 **LXG**），本仓库把它扩展成「启动器 + 多玩法」的合集，并摘除了上游的全球排名、排行榜、自动更新与成绩分享卡——所以现在是纯本地、零网络请求。

上游版权声明保留在 [LICENSE](LICENSE) 与 exe 的版本信息里。

- 作者抖音：[@Soul_Yield](https://www.douyin.com/search/Soul_Yield)
- GitHub：[Yue-psy](https://github.com/Yue-psy)
