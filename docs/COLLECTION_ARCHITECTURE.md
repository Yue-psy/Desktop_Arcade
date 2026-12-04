# 桌面游乐场 —— 合集化架构说明

> 本文是 `desktop-icon-games` 这一次改造的**唯一事实来源**。所有结论都在本机实测过；
> 未实测的部分统一收敛在最后一节「已验证 / 未验证」，请勿把未验证项当成已成立。

## 0. 结论先行

| 问题 | 结论 |
| --- | --- |
| 路线 | fork 上游 `desktop-icon-billiards` v0.2.4（MIT），**保留 LICENSE 与 LXG 署名**，改造成 7 款玩法合一个 exe |
| 启动器 | 新增 `dib/launcher.py`，普通 Tk 窗口卡片墙，**不碰任何图标**；点卡片拉起 `--game <id>` **子进程** |
| 玩法隔离 | 一款玩法 = 一个子进程。进程边界把「谁 `begin` 谁 `restore`」的责任切干净 |
| 首款新玩法 | 钓鱼。v0.1.0 是影子模式（零位移、只读）；**v2 起改成「图标进水池」**：全量搬动 + 退出逐字还原 + Tab 一键复位，安全模型见 7.6.2 |
| 排名 / 排行榜 / 自动更新 / 成绩卡 | 已**物理删除**（5 个模块 + 4 个测试 + 3 个数据文件），程序零网络 |
| 打包 | 上游 `build.ps1` 需要 `pwsh` 7，本机没有；已替换为纯 Python 的 `build.py`（+ `build.bat` 双击入口） |
| 环境 | 本机自带 Python **缺 tkinter**，必须用 uv 拉取的 3.13.18；三个依赖均已装好并验证 |
| 测试 | `python -m unittest discover -s tests -t .` → **210 tests**（底座 103 + 图标 7 + 钓鱼 72 + 冒烟闸门 28；`test_toolbar` 1 条为本机热键被占用，见 10.1） |

三条不可动摇的工程红线：

1. **启动器进程永不写桌面坐标**。它不创建 `LayoutSession`，只 `Popen` 一个玩法进程。
2. **谁 `begin()` 谁 `restore()`**，且 `restore()` 成功之前不得销毁窗口。
3. **上游署名不得删除**：`LICENSE` 原样保留；`dib/config.py` 的 `AUTHOR` /
   `UPSTREAM_URL` / `UPSTREAM_VERSION` 只承担「来源」语义，启动器页脚显示
   `上游 LXG（MIT）`。**面向用户的作者入口**（`CREDIT` / `CREDIT_URL` /
   `DOUYIN_*` / `REPOSITORY_URL`，出现在工具条、台面、结算卡与桌面水印上）
   指向本产品的作者，不得出现上游作者的个人账号或 `go.liuxiaogang.com` 跳转域名。

---

## 1. 目录结构（精确到文件）

改造后的仓库（`.venv/`、`build/`、`dist/`、`__pycache__` 为产物，不入库）：

```
desktop-icon-games/
├── app.pyw                     # 入口：三分支分发（启动器 / --game <id> / --watchdog ...）
├── build.py                    # ★新增 纯 Python 打包脚本，替代 build.ps1
├── build.bat                   # ★新增 双击入口（ASCII-only，cmd 代码页安全）
├── DeskArcade.spec       # ★改名 来自 DesktopIconBilliards.spec
├── requirements.txt            # 运行依赖（未改：Pillow / pywin32 / comtypes）
├── requirements-build.txt      # 构建依赖（= requirements.txt + pyinstaller 6.22.3）
├── pyproject.toml              # ★改 项目名 desktop-icon-games，packages 加 dib.games
├── run.cmd                     # ★改 直接用 .venv 的 pythonw 跑 app.pyw
├── LICENSE                     # 原样保留（MIT，LXG）—— 不可改
├── README.md                   # 上游说明（见首页「关于本仓库」）
├── RELEASE.md
├── .gitignore
│
├── assets/
│   ├── desk-arcade.ico   # ★新增 合集品牌图标（代码生成，7 种尺寸，spec 引用）
│   ├── desk-arcade.png   # ★新增 1024×1024 master 源图（tools/gen_icon.py 产出）
│   ├── desktop-icon-billiards.*     # 上游原图标，保留未删（回滚用）
│   ├── donation-wechat.jpg           # 微信赞赏码（产品作者，480×480）
│   └── donation-alipay.jpg           # 支付宝赞赏码（产品作者，480×480）
│
├── docs/
│   ├── COLLECTION_ARCHITECTURE.md   # ★本文
│   ├── ENVIRONMENT.md               # ★新增 可复现环境清单（pip freeze 原文 + 校验命令）
│   └── images/                      # 上游截图（result-card.png 已属已删功能，仅作历史）
│
├── dib/                        # 包本体
│   ├── __init__.py             # ★改 产品定位 + __version__ = '0.1.0'
│   ├── config.py               # ★改 产品身份 / 删排名与更新常量 / 保留上游署名
│   ├── paths.py                # ★改 运行时目录 → DeskArcade
│   ├── settings.py             # ★新增 纯本地 JSON 设置（原 rank.RankSettings 迁出）
│   ├── app.pyw → 见上
│   │
│   ├── launcher.py             # ★新增 卡片墙（唯一的主界面）
│   ├── games/
│   │   ├── __init__.py         # ★新增 玩法注册表 —— 新增玩法只改这一个文件
│   │   ├── base.py             # ★新增 GameSpec 数据契约 + 注册表自检
│   │   └── fishing/            # ★新增 钓鱼 v2：__init__ 宿主 / rules 规则 / layout 水带 /
│   │                           #        stage 图标状态机 / overlay 绘制 / runner 30fps 帧循环
│   │
│   │   ── 通用底座（与玩法无关，可复用）──────────────────
│   ├── shell.py                #   ShellDesktop + LayoutSession + atomic_json + PendingRecovery
│   ├── overlay.py              #   桌面分层窗口；通用件见第 7 节
│   ├── watchdog.py             #   独立进程守护：GUI 挂了按 journal 还原
│   ├── paths.py / diag.py / display.py / instance.py / hotkeys.py / wallpaper.py
│   ├── panel.py                # ★改 Tk 控件（工具条 + 结算面板）；已去成绩卡与更新窗
│   ├── body.py / art.py / balls.py / white_ball.py
│   │
│   │   ── 台球玩法本体（本批不改逻辑）──────────────────
│   ├── ui.py                   #   台球工具条 + 生命周期（= 台球这一款玩法的 main）
│   ├── runner.py               #   60fps 动画线程（与台球强耦合，本批不动）
│   └── table.py                #   台球物理
│
├── tests/                      # 单元测试
│   ├── __init__.py
│   ├── test_games_registry.py  # ★新增 注册表：7 款、唯一性、缺模块只置灰
│   ├── test_toolbar.py         # ★改 按钮集合已去 rank/leaderboard/update
│   ├── test_round_snapshot.py  # ★改 结算 view 去掉 rank 键
│   ├── test_errors.py          # ★改 不再依赖 dib.update
│   ├── test_art.py  test_balls.py  test_desktop_windows.py  test_display_input.py
│   ├── test_icon_loading.py  test_logging.py  test_overlay_cache.py  test_paths.py
│   ├── test_round_actions.py  test_shell_desktop.py  test_stealth_toolbar.py
│   ├── test_table.py  test_table_links.py  test_white_ball.py
│   └── (已删除) test_rank.py  test_update.py  test_card.py  test_release_notes.py
│
└── tools/
    ├── gen_version_info.py     # ★改 版本资源里的产品名/文件名
    ├── gen_icon.py            # ★新增 代码绘制品牌图标：master PNG + 7 档 ICO（含逐尺寸验收）
    └── verify_desktop.py       # 人工联调用的桌面校验脚本
```

**已删除的文件（不要尝试恢复）**

| 文件 | 行数 | 原因 |
| --- | --- | --- |
| `dib/rank.py` | 473 | 全球排名客户端（网络、设备指纹、签名） |
| `dib/leaderboard.py` | 205 | 排行榜窗口 |
| `dib/update.py` | 115 | 自动更新检查（网络） |
| `dib/card.py` | 281 | 分享成绩卡（Pillow 渲染 + 剪贴板） |
| `dib/release_notes.py` | 36 | 更新说明 Markdown 解析（只被更新窗用） |
| `update.json` / `update.example.json` | — | 更新源数据 |
| `docs/UPDATE.md` | — | 更新发布流程文档 |
| `build.ps1` | 176 | 硬依赖 `pwsh -Version 7.0`，本机不可用 |
| `tests/test_rank.py` 等 4 个 | 855 | 随被测模块删除 |

---

## 2. 启动器与玩法：调用关系、退出与还原时序

### 2.1 为什么是子进程，而不是同进程多 Tk root

| 方案 | 评价 |
| --- | --- |
| 同进程、多 `tk.Tk()` | ❌ 两个 Tk root 会抢事件循环与 DPI 上下文；台球 `ui.main()` 内部自建 root，改造它＝重写入口 |
| 同进程、Tk root + `Toplevel` | ⚠️ 台球要拆 `main()`，违反「本批不重写台球」；且崩溃会一起带走启动器 |
| **子进程（已采纳）** | ✅ 台球零改动；`sys.executable` 冻结后就是自身 exe，天然「一个 exe」；崩溃隔离；`restore()` 责任与进程边界一致 |

`app.pyw` 的分发（已在代码中实现）：

```python
--watchdog <journal> <session> <pid>   →  dib.watchdog.main()      # 最优先，import Tk 之前
--game <id>                            →  dib.games.run(id)        # 玩法子进程角色
(无参数)                                →  dib.launcher.main()      # 启动器
```

### 2.2 完整时序

```
[进程 0] 启动器 dib.launcher
    │  只读 dib.games.GAMES 渲染卡片；不创建 LayoutSession
    │
    ├─ 用户点「台球」
    │     Launcher.launch(spec)
    │        ├─ Popen([exe, '--game', 'billiards'])      ← [进程 A] 玩法
    │        └─ root.withdraw()                          启动器退到后台
    │
    ├─ [进程 A] app.main() → dib.games.run('billiards') → dib.ui.main()
    │     session = LayoutSession(ShellDesktop(), %TEMP%\DeskArcade\layout.json)
    │     session.restore()                    ← 先清掉上次崩溃留下的 active journal
    │     session = LayoutSession(...); session.begin(overlay_only=True)
    │     watchdog = Popen([exe, '--watchdog', journal, sid, pid])   ← [进程 B]
    │     游戏循环（Tk mainloop + 60fps 线程，坐标准确性由 session.apply 兜底）
    │     退出：Esc / Ctrl+Alt+X / 关窗
    │        → runner.stop() → session.restore()   ← 必须先成功
    │        → root.destroy()；进程 A 结束；进程 B 看到 active=False 后自然退出
    │
    └─ [进程 0] Launcher.poll() 发现 A 已退出
          → root.deiconify() / lift() / focus_force()
          → 若退出码 ≠ 0，弹提示：「异常退出，重新打开任意玩法会自动恢复原位置」
```

### 2.3 谁能创建 `LayoutSession`（责任矩阵）

| 角色 | 创建 session | `begin()` | 写坐标 | `restore()` | 看门狗 |
| --- | --- | --- | --- | --- | --- |
| 启动器 `dib/launcher.py` | ❌ 永不 | ❌ | ❌ | ❌ | ❌ |
| 台球 `dib/ui.py` | ✅ | ✅ `overlay_only=True` | ✅ `apply()`（±4/±18 的小偏移） | ✅ 关窗路径 | ✅ |
| 钓鱼 v0.1.0（影子模式） | ✅ | ✅ `overlay_only=True` | ❌ 禁止 | ✅ 关窗路径 | ✅ |
| **钓鱼 v2（C 方案）** | ✅ | ✅ `overlay_only=False`（**关不掉排列**或主屏摆不下时才降级回 `True`，见 7.6.3） | ✅ **只经 `LayoutSession.place()`**，主线程每帧一次 | ✅ 关窗路径，失败**拒绝退出** | ✅ **生命线** |
| 看门狗 `dib/watchdog.py` | ✅ 只在父进程消失后 | ❌ | ❌（只走 `restore()`） | ✅ | — |

**为什么 v0.1.0 的影子模式也要 `begin()`**：它做三件事，代价却几乎为零。

1. 写 journal 并置 `active=True` → 与台球互斥：并发启动时第二次会拿到
   `PendingRecovery`，而不是两个进程同时接管桌面；
2. 崩溃后 journal 里留有 `owner_pid` 与 `session_id`，看门狗有东西可读、可落盘；
3. `overlay_only=True` 时 `begin()` **不改视图标志**、`restore()` 只把 `active` 置 False，
   不调用 `move()`，因此对桌面零副作用。

**v2 为什么必须是 `overlay_only=False`**：图标真的要离开原位，`restore()` 就必须真的
`move()` 回去；也正因为如此，v2 的 `restore()` 失败不再是「少一行日志」，而是
「桌面还泡在水里」，所以失败一律拒绝退出，并把看门狗升级成生命线（见 7.6.2）。

### 2.4 异常路径

| 场景 | 结果 |
| --- | --- |
| 正常退出 | `restore()` 成功 → journal `active=False`；图标一位不差 |
| `restore()` 抛 `PendingRecovery`（分辨率变了/位置没还原全） | `ui.close()` 直接 `messagebox.showwarning` 并**拒绝退出**，让用户重试；journal 保留 |
| 进程 A 被强杀 / 崩溃 | 进程 B（看门狗）检测到父进程句柄 signaled → `LayoutSession(...).restore()`，写 `*.watchdog-recovered.json` |
| 看门狗也挂了 | 下次启动任意玩法时，第一条 `session.restore()` 会把残留 journal 清掉 |
| 启动器崩了 | 与桌面无关；玩法进程继续，退出时照常 `restore()` |

---

## 3. 玩法注册机制（新增第 8 款只改一处）

**唯一注册点：`dib/games/__init__.py` 的 `GAMES` 元组。**

```python
GAMES = validate((
    GameSpec(id='billiards', title='台球', subtitle='…', accent='#69ddb3',
             entry='dib.ui:main', touches_icons=True),
    GameSpec(id='fishing',   title='钓鱼', subtitle='…', accent='#7cc6ff',
             entry='dib.games.fishing:main', touches_icons=False),
    # … 共 7 条
))
```

`GameSpec`（`dib/games/base.py`）字段：`id / title / subtitle / accent / entry / touches_icons`。

加第 8 款游戏的全部动作：

1. 新建 `dib/games/<id>.py`，写一个无参 `main()`；
2. 在 `GAMES` 里加一条 `GameSpec`；
3. 在 `DeskArcade.spec` 的 `hiddenimports` 补一行 `'dib.games.<id>'`
   （PyInstaller 静态分析看不到惰性导入，必须显式列出）；
4. 完。启动器自动多一张卡片，**不需要改 `launcher.py`**。

两个设计细节：

* **`available()` 用 `importlib.util.find_spec`，不 import 模块**。
  所以「注册表里列了 7 款，但只实现了 1 款」是合法状态：未实现的卡片自动置灰「开发中」，
  不会因为 `ModuleNotFoundError` 让启动器崩掉。这条有单测守着
  （`tests/test_games_registry.py::test_a_missing_entry_module_only_greys_out_its_card`）。
* **`validate()` 在导入时自检**：id 唯一且符合 `[a-z][a-z0-9_]*`、文案非空、
  颜色是 `#RRGGBB`、入口是 `模块:函数`。宁可启动就抛错，也不要渲染出一张点不动的空卡片。

当前状态（实测）：

```
可点玩法: billiards
未实现(置灰): fishing, bowling, seesaw, dominoes, snake, hanoi
```

---

## 4. `rank / leaderboard / update / card` 摘除清单

目标是「纯本地、零网络」。以下每一项都已**实际执行**，不是待办。

### 4.1 删除的文件

见第 1 节表格（5 个模块 + 4 个测试 + `update.json` / `update.example.json` / `docs/UPDATE.md` / `build.ps1`）。

### 4.2 断掉的 import（逐条）

| 文件 | 原 import | 处理 |
| --- | --- | --- |
| `dib/ui.py` | `from .leaderboard import LeaderboardDialog` | 删 |
| `dib/ui.py` | `from .rank import RankApi, RankController, RankSettings, average_seconds, data_directory` | 拆解：`JSONSettings`/`data_directory` → `from .settings import …`；`average_seconds` → 移到 `dib/panel.py` |
| `dib/ui.py` | `from .update import fetch_update, release_entries` | 删 |
| `dib/ui.py` | `from .panel import … show_update_dialog` | 删该符号 |
| `dib/ui.py` | `import threading` | 删（只被更新检查线程用） |
| `dib/panel.py` | `from . import card, diag` | → `from . import config, diag` |
| `dib/panel.py` | `from .release_notes import note_blocks` | 删（连同唯一的调用者 `show_update_dialog`） |
| `dib/panel.py` | `from PIL import Image, ImageTk`、`import os`、`import win32gui` | 删（只被成绩卡预览与窗口量算用） |
| `dib/leaderboard.py` | `from .rank import RankError` / `from . import card` | 整文件删 |
| `tests/test_errors.py` | `from dib.update import version_tuple` | 改用 `dib.panel.average_seconds` 造异常帧 |

### 4.3 新增的替代品

`dib/settings.py`：

* `JSONSettings` —— 就是原 `RankSettings` 的读写语义（读失败回落 `{}`、写失败静默降级、
  `.tmp` + `os.replace` 原子写），去掉排名相关的设备凭据语义。`ui.json` 的
  `bar_x / bar_y / felt` 三个键完全沿用，用户旧配置不会丢；
* `data_directory()` —— `%APPDATA%\DeskArcade`。

### 4.4 删除的 UI 按钮与配置项

**`dib/panel.py`**

| 位置 | 删除内容 |
| --- | --- |
| `MainPanel.DEFAULT_LOOK` | `'rank'`、`'update'` 两项 |
| `MainPanel.__init__` 按钮组 | 整组 `('rank','排名','toggle_rank') + ('leaderboard','排行榜','leaderboard')`；`('update','检查更新','check_updates')` |
| `ResultDialog` | `'查看排行榜 ›'`、`'开启全球排名'`、`'保存图片'`、`'复制图片'` 四个按钮 + `_fit_screen` / `save` / `copy` / `open_folder` / `_say` / `_layout_status` |
| `show_update_dialog()` | 整个函数（86 行） |

`ResultDialog` 现在是纯本地结算面板：`总用时 / 平均每球 / 图标数 / 击球次数` + 「再来一局 / 关闭」。
注意**保留了 `alive()` / `close()` / `update(view)` 三个方法**，因为 `dib/ui.py` 的
「渲染失败最多重试 2 次」「用户主动关闭后不重开」逻辑依赖它们（有单测守着）。

**`dib/ui.py` 删除的方法**

`make_rank` / `refresh_rank_button` / `offer_rank` / `toggle_rank` /
`check_updates` / `finish_update_check` / `show_update` /
`show_leaderboard` / `enable_rank_from_dialog` / `open_credit`（窗口按钮已删，仅保留配置里的
`DOUYIN_URL` 供启动器页脚使用）。

`__init__` 里同步删掉：`self.rank`、`self.rank_offered`、`self.leaderboard_dialog`、
`self.update_results`、`root.after(1500, self.check_updates)`、`self.rank.close()`；
`poll()` 里删掉「首次运行询问是否加入排名」的分支；
`observe_snapshots()` 不再按序重放整批快照（那是排名需要的有序事件流），只用 `snapshots[-1]`。

**`dib/config.py` 删除的常量**

`DEFAULT_UPDATE_URL`、`UPDATE_URL`、`DEFAULT_RANK_URL`、`RANK_URL`，以及随之失效的
环境变量 `DIB_UPDATE_URL` / `DIB_RANK_URL`。**全仓库已无 `urllib.request` 调用**
（`config.DOUYIN_URL` 只是打开浏览器的链接，不是程序发起请求）。

### 4.5 验证结果

```bash
cd D:\.workbuddy\2026-12-02-10-08-59\desktop-icon-games
.\.venv\Scripts\python.exe -m unittest discover -s tests -t . -v
```

```
Ran 103 tests in 3.586s
OK
```

对照：**摘除前**（上游原样 + 换了带 tkinter 的解释器）是 `150 tests / 10 errors / 1 failure`：

* 10 个 error 全部是 `ModuleNotFoundError: No module named 'tkinter'`（见第 6 节）；
* 1 个 failure 是 `test_toolbar` 的按钮集合断言 —— **这是上游自带的陈旧断言**
  （`white`（白球外观）按钮加了但测试没同步），我在 `_ref` 原始副本上复现过，
  与本次摘除无关。本次顺手把它改成断言真实布局（功能行 / 统计行分开）。

---

## 5. 构建方案：用 `build.py` 替代 `build.ps1`

### 5.1 为什么必须换

上游 `build.ps1` 第一行是 `#Requires -Version 7.0`，而本机只有 PowerShell 5.1
（`pwsh` 不存在），且它用 `uv venv --managed-python --python 3.12` 建环境 —— 这台机器
没有 uv（现在有，但是被我装来救 tkinter 的），默认 Python 也没有 tkinter。
**结论：`build.ps1` 在本机是死路，已删除。**

### 5.2 最终命令

```bash
cd D:\.workbuddy\2026-12-02-10-08-59\desktop-icon-games
.\.venv\Scripts\python.exe build.py                 # 完整构建（会自动补依赖）
.\.venv\Scripts\python.exe build.py --skip-deps     # 依赖已就绪
build.bat                                           # 双击入口，等价于上面并 pause
```

`build.py` 内部等价于这几步（与上游流程一一对应，产物无差异）：

```bash
# 1) 环境（缺就建，并强制检查 tkinter，缺则直接给出修复命令而不是产出一个闪退的 exe）
.venv\Scripts\python.exe -c "import tkinter"

# 2) 依赖
.venv\Scripts\python.exe -m pip install -r requirements-build.txt

# 3) 版本号唯一来源：dib/__init__.py 的 __version__
.venv\Scripts\python.exe -c "import dib; print(dib.__version__)"

# 4) 版本资源
.venv\Scripts\python.exe -X utf8 tools\gen_version_info.py --version 0.1.0 --output build\version_info.txt

# 5) PyInstaller（set DIG_VERSION / DIG_VERSION_INFO_FILE 后）
.venv\Scripts\python.exe -m PyInstaller --noconfirm --distpath dist --workpath build\pyinstaller DeskArcade.spec

# 6) 完整性级别（工作区可能继承 Low 标签，Low 的 exe 无法解包到用户临时目录）
icacls dist\DeskArcade-0.1.0-win-x64.exe /setintegritylevel M
```

### 5.3 产物与参数（都在 `DeskArcade.spec` 里）

| 项目 | 取值 |
| --- | --- |
| 产物 | `dist\DeskArcade-<version>-win-x64.exe` |
| 单文件 | `EXE(pyz, a.scripts, a.binaries, a.datas, …)`，**没有 `COLLECT`**，`runtime_tmpdir=None` |
| 窗口程序 | `console=False`（无控制台窗口） |
| 图标 | `assets/desk-arcade.ico`（代码生成，见 5.7「品牌图标」） |
| 版本资源 | `build/version_info.txt`，由 `tools/gen_version_info.py` 从 `__version__` 生成，spec 与源码都不写死版本 |
| 压缩 | `upx=True` |
| 排除 | `excludes=['win32ui']`（pywin32 的 MFC 助手，游戏不用） |
| 隐藏导入 | `dib.watchdog`、`dib.launcher`、`dib.games`、`dib.games.base`、`dib.ui`、`dib.settings`、`comtypes.stream` |
| 数据 | `assets/*.ico`、`assets/*.png`、`assets/donation-wechat.jpg`、`assets/donation-alipay.jpg`（逐张列出，与 `config.DONATION_IMAGES` 一一对应） |
| 构建元数据 | 环境变量 `DIG_VERSION`（`major.minor.patch`）、`DIG_VERSION_INFO_FILE`（绝对路径）；缺失即拒绝构建 |

> 冻结后 `--game`、`--watchdog` 复用的是同一个 exe（`sys.executable`），所以
> 「7 款游戏合一个 exe」在进程模型上也成立，不需要额外分发文件。

版本号改一处即可：`dib/__init__.py` 的 `__version__`。`config.VERSION`、EXE 名、
版本资源、启动器页脚全部跟着变。

### 5.4 本机实测产物（v0.1.0 正式版，2026-12-02）

```
构建完成
  文件:    dist\DeskArcade-0.1.0-win-x64.exe
  版本:    0.1.0
  大小:    18.8 MB (19685710 字节)
  SHA-256: 4F6E08878A81B954073F64815E0F45C10EA375B61113722017E5AA84A9BB51FE
```

> **这一版替换掉了 15:0x 之前所有产物，包括 `19,503,979` / `19,504,121` 那两个。**
> 它们全都**不能玩**：`excludes` 里排掉了 `email`，一进任何 Shell COM 玩法就
> `ModuleNotFoundError`（因果链见 10.1 第 2 行）。体积小恰恰是因为缺了整个 `email` 包。

该产物由**干净工作区**构建，对应提交 **`8239647`**。已完成五项验证：

| 验证 | 方法 | 结果 |
| --- | --- | --- |
| 冻结包完整性 | `exe --selftest` | **54 模块全通过**（含 `dib.games.fishing`） |
| **能不能玩（新增）** | `exe --smoketest`：真建 `ShellDesktop()` + `items()` + `get_flags()` | **通过**，`items=48 flags=0x40200224`（构建时自动执行，见 5.5.1） |
| 钓鱼真玩 | `--game fishing` + 合成鼠标抛竿 12 次 | **钓到 3 条**（`basket=3/8 score=12`）；Esc 退出码 0；journal `active=False`；**全程图标位移 0**（v0.1.0 是影子模式；v2 起改为「全量搬进水带 + 退出逐字还原」，见 7.6.2 与 9 节的 v2 实测记录） |
| 台球真玩 | `--game billiards` + 按住 1.2s 松手 | 球台起、**击球生效**（按住时「力度 77%」，松手后「本局用时 00:03 / 图标入袋 1/45」）；退出码 0；journal `active=False`；图标位移 0、丢失 0 |
| 图标是不是我们的 | 用 `ExtractIconExW` 取出 32×32 图标，与 `gen_icon.render(32)` 逐像素比对 | **0 / 1024 像素不同**，恰好 3 色 |
| 版本资源 | `GetFileVersionInfo` | `桌面游乐场` / `DeskArcade` / `DeskArcade-0.1.0-win-x64.exe` / 0.1.0 |
| 测试 | `unittest discover` | **189 tests**（161 + 冒烟闸门 28；`test_toolbar` 1 条受本机热键占用影响，见 10.1） |


> **注意：这个 SHA-256 标识的是「这一个文件」，不是可复现构建。**
> 同一份源码连续构建两次，体积会差几百字节（PyInstaller one-file 的归档头含构建时间），
> SHA 随之变化。所以发布时应当登记**实际发布文件**的哈希，不要指望 CI 能复算出固定值。

`build.py` 第 5.5 步的冻结包自检（`exe --selftest`）实测输出：

```
自检通过：tkinter / Pillow / pywin32 / comtypes / dib.* 全部可导入。
```

这条自检很关键：它证明 **Tcl/Tk 真的被收进 onefile 了**。否则产物会在双击时闪退，
而闪退是 windowed 程序最难排查的失败形态。

#### v0.2.0（钓鱼 v2 / C 方案，2026-12-02）

```
构建完成
  文件:    dist\DeskArcade-0.2.0-win-x64.exe
  版本:    0.2.0
  大小:    18.8 MB (19701210 字节)
  SHA-256: 2384D6454BE7E1AD620D54B1D678A2A9A3494E550BE536C5A05666E00F611668
```

构建来源：**干净工作区**，HEAD = `4e210d94a8b4a2439e55b702205bb8db81e1dfca`（`4e210d9`）。
按 5.4.1 十条逐项实测（`tech-engineer-2`，2026-12-02）：

| # | 检查 | 实测 |
| --- | --- | --- |
| 1 | 产物名含版本段 | `DeskArcade-0.2.0-win-x64.exe` ✓ |
| 2 | `--selftest` | **59 模块全通过**（54 + 钓鱼包 5 个子模块显式列出；`pond` 已删除） |
| 3 | `--smoketest` | **通过**，`items=48 flags=0x40200224`，报告 `version="0.2.0"`（构建时自动跑） |
| 4 | 台球在冻结包里真玩 | 起球台、`overlay_only=True`、48 项、窗口出现且存活；**退出码 0**；journal `active=False`；**图标位移 0、丢失 0**；**flags 0x40200224 未变**（球台不碰视图标志——`ArrangeLocked` 的改动没有波及它） |
| 5 | 钓鱼在冻结包里真玩 | 见下「v0.2 钓鱼实测」，8 项全 PASS |
| 6 | 图标 | `ExtractIconExW` 取出 32×32（32bpp）与 `gen_icon.render(32)` 逐像素比对：**0 / 1024 不同**，恰好 3 色 |
| 7 | 版本资源 | `桌面游乐场` / `DeskArcade` / `DeskArcade-0.2.0-win-x64.exe` / `0.2.0` |
| 8 | 完整性标签 | `icacls` 无 `Mandatory Label\Low` 行 → 继承 Medium，可用（`/setintegritylevel` 仍返回"拒绝访问"，属发布环境限制，见 5.6） |
| 9 | 产物对应提交 | `git status` 干净，HEAD 即上面那个哈希；构建期间无第二人打包 |
| 10 | 测试 | **213 条**，1 红 = `test_toolbar`（`RegisterHotKey` → **1409**，环境态，见 10.1）；钓鱼单文件 75 条全 OK |

**v0.2 钓鱼实测（冻结包，`--game fishing`，本机 `0x40200224` 默认设置）**

```
[1] Tab 热键注册            registered=True                      PASS
[2] 进水带                  48/48，band=(8,888,1912,1032)         PASS
[3] 游戏自己关排列位        运行中 0x40200224 → 0x40200220         PASS
[4] 按 Tab 一键还桌面       仍在水里的 = 0/48，进程仍存活          PASS
[5] 再按 Tab 回水里         回到水里 = 48/48                      PASS
[6] 退出码                  0                                     PASS
[7] 退出后图标              位移 0 / 丢失 0                       PASS
[8] journal                 active=False                          PASS
[9] 退出后视图标志          0x40200224（与进入前逐位相同）          PASS
```

> 第 [4] 条是 v0.2 唯一无法用「源码跑一遍」替代的验证：它走
> `win32gui.RegisterClass` → `CreateWindow` → `RegisterHotKey(VK_TAB)` 这条
> **冻结包里的 Win32 路径**，`--selftest` 与 `--smoketest` 都碰不到（见 5.5.1 的盲区说明）。
> 第 [3] 与 [9] 合起来才是「先乐观关排列」这个决定能成立的全部理由。

### 5.4.1 发布前验收清单（少一条都不算「包好了」）

这张表是**唯一**判定「这个包能不能交付」的清单。前四轮事故全部出在「做了前三条就宣布完成」：

| # | 检查 | 命令 / 方法 | 不通过的表现 |
| --- | --- | --- | --- |
| 1 | **产物文件名含版本段** | 看 `dist\` 下文件名是不是 `DeskArcade-<version>-win-x64.exe` | `config.EXE_PATTERN` 的版本段是**可选**的，丢了不报错、不抛异常，只会安静地变成 `DeskArcade.exe`（历史事故 `1535e45`）。`build.py` 已加硬校验，但人工仍要扫一眼 |
| 2 | 冻结包完整性 | `exe --selftest` → 0，**54 模块** | 少了某个包（tkinter / comtypes / 玩法） |
| 3 | **能不能玩** | `exe --smoketest` → 0；本会话无桌面时必须明确记下「跳过」，**不许当通过** | `excludes` 误伤运行时动态导入（`email` 事故） |
| 4 | **台球真玩一次** | `--game billiards`：球台起、能击球、退出码 0、journal `active=False` | 存量功能崩，比新玩法崩严重得多 |
| 5 | 钓鱼真玩一次 | `--game fishing`：水带出现、抛竿、退出码 0、journal `active=False` | 新玩法崩 |
| 6 | 图标真在包里 | `ExtractIconExW` 取出与 `gen_icon.render(32)` 逐像素比对 | 换图标没生效 |
| 7 | 版本资源四字段 | `GetFileVersionInfo`：产品名 / 内部名 / 原始文件名 / 版本 | 文件名与原始文件名打架 |
| 8 | 完整性标签 | `icacls <exe>` 无 `Mandatory Label\Low` 行，或明确记录降级原因 | 双击毫无反应 |
| 9 | 产物对应哪个提交 | `git status` 干净 + 记下 HEAD；确认构建期间没有别人同时打包 | 产物与 HEAD 不匹配（上一轮的同类问题） |
| 10 | 测试 | `unittest discover` = **210 条**（v0.1.0 时为 189，钓鱼 v2 增到 210）；若 `test_toolbar` 那一条失败，必须附上 `RegisterHotKey` 返回 1409 的独立证据（见 10.1），**不能默认「是偶发」** | 代码回归被环境噪音掩盖 |

> 这张表里 3、4、5 三条是「真跑」，不是「真 import」。第 3 条已经自动化进 `build.py`；
> 4、5 两条暂时只能人工 —— 把它们写进清单而不是写进脚本，是因为真跑玩法要抢占鼠标与
> 前台焦点，自动化那套合成输入的可靠性本身就不足以当闸门（本轮台球第一次就 Esc 没落地）。


### 5.5 `--selftest`：给打包产物一个可判定的健康检查

`app.pyw` 新增了第四种角色（不影响产品行为）：

```bash
DeskArcade-0.1.0-win-x64.exe --selftest    # 0 = 通过，1 = 有导入失败
```

它只导入关键模块、**不创建窗口**，失败明细写到 stderr。用途：
CI 里判定「这次打包是否可用」；用户拿到 exe 后也能一条命令判断是「包坏了」还是「环境问题」。

**但它只证明「能 import」，不证明「能玩」** —— 这一条是用两个坏包换来的，见下。

### 5.5.1 `--smoketest`：证明「这包能玩」的强制闸门

`app.pyw` 的第四种角色是 `--selftest`，**第五种**就是它（两者都不影响产品行为）：

```bash
DeskArcade-0.2.0-win-x64.exe --smoketest [报告.json]
# 0 = 能玩；1 = 包坏了（缺模块 / 代码错）；2 = 这台机器连不上桌面（CI 正常）
```

它真的建一次 `ShellDesktop()`、读 `items()`、读 `get_flags()`，走的就是玩法打开桌面
的那条路（win32com 动态派发 → comtypes 现场生成包装 → IFolderView 枚举 → IFolderView2
vtable 调用）。`build.py` 打包完**自动**用子进程跑它，判定挂在 `classify_smoke()`（纯函数，
`tests/test_build_gate.py` 锁住 28 条）：

| 场景 | 判定 | 构建 |
| --- | --- | --- |
| 退出码 0 + 报告 `ok` | `ok` | 通过 |
| 任何证据里有 `No module named` | `broken`（**优先级最高**） | 失败 |
| 退出码 2 且报告 `no_desktop` | `no-desktop` | 只警告，不失败（`--strict-smoke` 可改硬失败） |
| 其余 | `broken` | 失败 |

失败时不删产物，打 banner、打印手动复现命令、非 0 退出。

> **闸门的盲区（v0.2 必须知道，别以为它管住了一切）**
>
> `--smoketest` 只做**读**：`items()` / `get_flags()`。它**不覆盖**下面两类，因为
> 它们要么会改桌面、要么需要窗口：
>
> 1. **写坐标**（`LayoutSession.place()` / `begin(overlay_only=False)` / `restore()`）——
>    v0.2 钓鱼会真的搬图标，这条路只能靠「真玩一局 + journal 归零 + 坐标逐项比对」验；
> 2. **Tab 全局热键**（`win32gui.RegisterClass` / `CreateWindow` / `RegisterHotKey`）——
>    冻结包里的窗口类注册是 v0.2 新引入的 Win32 路径，`--selftest` 与 `--smoketest`
>    都碰不到它。
>
> 结论：**冒烟通过 ≠ 能发布**。发布仍须走 5.4.1 的第 4、5 条（两个玩法在冻结包里真玩）。
> 这一条写在这里，是为了防止下一轮又把「闸门绿了」当成「这包没问题」。

### 5.6 关于 `icacls /setintegritylevel M`

上游把它当硬失败。本机实测：沙箱/受策略管辖的工作区会返回 `5（拒绝访问）`，
但该 exe 本身没有显式 Low 标签（`icacls <exe>` 无 `Mandatory Label\Low` 行），
继承的是 Medium，因此产物可用。据此 `build.py` 改成**默认降级为警告 + 打印手动命令**，
并保留 `--strict-integrity` 供 CI 恢复成硬失败。

> 另外：`icacls` 按控制台代码页输出（简体中文是 GBK），用 utf-8 严格解码会抛
> `UnicodeDecodeError` 把真实原因盖掉 —— `build.py` 里已用 `errors='replace'` 处理。

### 5.7 体积：实测、瘦身与预估

**结论先说**：本产品最终 exe **比上游还小 1.2 MB**，Tcl/Tk 的成本被「删掉的模块 + excludes 瘦身 + 换掉上游的两张大图」抵消了。

| 阶段 | 字节 | MiB | 十进制 MB |
| --- | --- | --- | --- |
| 只排除 `win32ui`（= 上游的排除策略） | 21,115,972 | 20.14 | 21.12 |
| 加瘦身 excludes（无钓鱼，仍用上游大图 + BMP 版 ico） | 20,026,395 | 19.10 | 20.03 |
| 换新图标（ico 361 KB→98 KB，png 195 KB→9 KB），无钓鱼 | 19,502,742 | 18.60 | 19.50 |
| 含钓鱼、**但 `email` 被误排**（提交 `0f38ab6`，不能玩） | 19,504,121 | 18.60 | 19.50 |
| **v0.1.0 最终版（`email` 修好 + 引导面板 + 冒烟探针，提交 `8239647`）** | **19,685,710** | **18.77** | **19.69** |
| **v0.2.0（钓鱼 v2：图标搬进水带 + 视图标志还原，提交 `4e210d9`）** | **19,701,210** | **18.79** | **19.70** |

三条可核查的对照结论：
1. **钓鱼这一款玩法的净成本约 1.4 KB**（19,504,121 − 19,502,742）。
   这是同一天、同一套 PyInstaller、只多一个玩法包的**受控对比**，不是估的。
2. **换图标省下约 447 KB**：旧 spec 把上游的 `desktop-icon-billiards.ico`(361,102)
   ＋ `desktop-icon-billiards.png`(195,491) 当 data 打进包，现在换成
   `desk-arcade.ico`(100,407) ＋ `desk-arcade.png`(8,924)。该项算术差 447,262 B，
   与实测 523,653 B 的差额里约有 76 KB 是压缩率差异，未逐字节归因。
3. **把 `email` 加回来要 +178,724 B（+0.9%）**：受控对比是同一份 spec 只改这一行，
   19,503,636 → 19,682,360。这 0.9% 买的不是功能，是「程序能启动」。
   当前版本比它又多 3,350 B，来自「怎么玩」引导面板与冒烟探针的代码。
4. **钓鱼 v2 净增 +15,500 B（+0.08%）**：19,685,710 → 19,701,210，对应
   `654565b..4e210d9` 的 +1,783 / −592 行（`stage.py` 355 行 + `layout.py` 139 行，
   删掉 `pond.py` 218 行）、`ArrangeLocked` 与 `abandon()`、以及 `FlagsRestoreTests`。
   同一天、同一套 PyInstaller、只多这一批改动 —— 也是受控对比，不是估的。
   结论：**这款玩法从「不搬图标」升级到「全量搬图标 + 逐字还原」，体积代价可以忽略。**

对照上游发布版 v0.2.4 的 20.7 MB（十进制）：**我们比它小 1.2 MB**，
尽管我们多打了整套 Tcl/Tk 和一整款新玩法。原因有三条：

1. 删掉 `rank.py`(473) + `card.py`(281) + `leaderboard.py`(205) + `update.py`(115) +
   `release_notes.py`(36) 后，它们的依赖（`urllib`、`hmac`、`hashlib` 之外的网络/签名栈、
   Pillow 的字体/渐变渲染路径）不再被分析进包；
2. 新增的 excludes 排掉了 39 个从未触达的 stdlib 大件；
3. 不再打包上游那两张 361 KB / 195 KB 的位图。

**Tcl/Tk 的真实成本（直接量解释器文件得到，不是估的）**：

| 文件 / 目录 | 未压缩 |
| --- | --- |
| `tcl86t.dll` | 1.75 MiB |
| `tk86t.dll` | 1.52 MiB |
| `tcl8.6/` 库目录（encodings、msgs、tzdata…） | 3.02 MiB |
| `tk8.6/` 库目录 | 1.54 MiB |
| `_tkinter.pyd` | 0.05 MiB |
| **合计** | **7.88 MiB** |

onefile 会做 zlib 压缩（`upx=True`，但 UPX 对 DLL 的收益有限），
**进包后实测影响约 3.5–4.5 MiB**。也就是说：**如果能接受无界面，去掉 Tk 可以把 exe 压到 15 MB 左右 —— 但这不是可选项**，产品本体就是桌面图层 GUI。

参考：`python313.dll` 单独就 5.87 MiB，stdlib（`Lib/`）未压缩 28.75 MiB（被 `base_library.zip` + `PYZ` 压到约 4 MiB）。所以 19 MiB 对「Python + Tk + Pillow + pywin32 + comtypes」这个组合已经接近下限。

**当前 excludes 全部清单**（`DeskArcade.spec`，40 条 / 去重后 39 个模块名）：

```python
excludes=[
    'win32ui',                                                    # 上游原有：pywin32 的 MFC 助手
    'test', 'unittest', 'doctest', 'pydoc', 'pdb', 'bdb', 'trace',  # 测试与调试
    'distutils', 'setuptools', 'pkg_resources', 'pip', 'wheel',     # 构建工具链
    'ensurepip', 'venv', 'PyInstaller',
    'sqlite3', 'asyncio', 'concurrent', 'multiprocessing',          # 本产品不起线程池、不用数据库
    # 'email' 不在这里 —— 它是硬依赖，不是可选大件。删掉它，两个坏包才算修掉（见 10.1.1）。
    'http', 'html', 'xml', 'xmlrpc',                                # 零网络
    'imaplib', 'poplib', 'smtplib', 'ftplib', 'telnetlib',
    'nntplib', 'socketserver',                                      # 零网络
    'curses', 'lib2to3', 'idlelib', 'turtle', 'turtledemo', 'tkinter.test',
    'numpy', 'pytest',
]
```

**瘦身必须可验证，否则就是埋雷 —— 而「可验证」的定义，这一轮被证伪过一次**：

- `app.pyw --selftest` 的清单已从 14 个模块扩到 **54 个**，覆盖运行时真正调用的路径
  （`tkinter.ttk` / `tkinter.filedialog`、`PIL.ImageDraw/ImageFont/ImageTk`、
  `win32com.shell`、`win32process`、`webbrowser`、`dib.overlay` / `dib.ui` /
  `dib.watchdog`、`dib.games.fishing` …）。它能证明**这些模块没漏打**。
- **但它证明不了 excludes 没误伤。** 这是本轮最贵的一课：`--selftest` 只做
  `__import__`，只能看见**静态 import 图**；而 comtypes 对 `Shell.Application`
  的包装是**运行时现场生成**的（`_generate._create_module` → `importlib` →
  `importlib.metadata` → `import email`），静态图里根本没有这条边。
  所以「54 模块全绿」的时候，冻结包一进玩法就 `ModuleNotFoundError`。
- 因此 excludes 只能靠**真跑一遍**验证：`--smoketest` 真建 `ShellDesktop()`，
  `build.py` 末尾强制它，不通过就不许宣告构建成功（见 5.5.1）。
- **凡是涉及 COM、`importlib.metadata`、`pkgutil` 反射的模块，一律不能排。**
  这条比多列几个 excludes 重要得多 —— 排掉它们省不到 1 MB，代价是程序能不能启动。

**自我检讨（写在文档里，免得下一轮又用同样的推理再犯一次）**：`excludes` 瘦身和
「模块清单自检」（当时 53 个，现在是 54 个）是这一批改动里我提的，方向没错（实测省了
1.04 MiB，且删功能带来的连带收益是真的）。但它防不住**真正危险的那一类**：静态 import
能覆盖的它都能查，运行时动态生成的它一点都看不见。把「`--selftest` 全绿」当成发布条件，
等于把「能不能启动」当成「能不能玩」。连出两个坏包，根因不在谁手快，而在**流程里缺一道
「打完必须真跑一次」的关卡** —— 补的是那道关卡（`--smoketest`），不是再多列几条 excludes。


> 想再往下压的候选（本批未做，收益 < 1 MB，风险不低）：过滤 `tk8.6/demos`、
> PIL 未使用的编解码插件、`comtypes.gen`。不值得为几百 KB 增加打包脆弱性。

环境与确切版本的完整清单见 [`docs/ENVIRONMENT.md`](ENVIRONMENT.md)。

### 5.8 品牌图标：为什么用代码画，以及 16×16 的硬限制

图标**不是**设计稿也不是 AI 生图，是 `tools/gen_icon.py` 用 PIL 画出来的
（2026-12 按产品定版换成「三个方框依次 RGB」）：
墨绿渐变底板 `#0E1A18` → `#162926`（半径 = 边长 × 18%，与启动器同一套配色）
+ 三枚等大等距的圆角方块（半径 = 方块边长 × 22%），按阅读方向左→右依次为
红 `#E5484D`、绿 `#3DDC84`、蓝 `#4C8DFF`；中间那枚绕自身中心顺时针 15°，
每块右下角压一点点更深的同色投影（有厚度感，但不是拟物按钮）。
跑一次产出 `assets/desk-arcade.png`（512×512 master）与
`assets/desk-arcade.ico`（16/24/32/48/64/128/256 共 7 档）。

为什么不用 AI 生图：生成式图片必然带渐变和阴影，缩到 16–24px 会糊成一团灰，
而本图标的设计意图恰恰是「缩到很小也要轮廓干净」。

**两条踩过的坑，已写进脚本注释，避免后人重犯**：

1. **不能直接在目标像素上 `draw.polygon()`**。32px 下中间方块只有约 7px，
   15° 旋转让角点各只位移 0.78px，PIL 扫面线光栅化会把它当成正放矩形填出来，
   倾斜彻底丢失。现在改成**超采样**：几何在 `size × factor`（目标边长约 2048px、
   至少 4×）的放大网格上按浮点精确绘制，再用 `Image.BOX` 把覆盖率降到目标像素，
   按阈值量化。白色与「被覆盖区域」用两张独立蒙版分别求覆盖率，避免边缘平均色被
   误判成白色。**结果每像素仍只可能是三种调色板值之一，但几何是精确的**。

2. **16×16 下「中间那枚看着是歪的」在数学上做不到**，这是像素预算问题，不是参数没调好：

   | 推导 | 结论 |
   | --- | --- |
   | 三枚等大方块并排、不许溢出图标 | `3b + 2g ≤ 1`（归一化） |
   | 间距至少要有 1px 才可分辨 | `g ≥ 1/16` |
   | 代入 | `b ≤ (1 − 2/16)/3 ≈ 0.2917` → 方块最大约 **4.7px** |
   | 方形转 15° 的外接框倍率 | `cos15° + sin15° = 1.225` |
   | 4px 方块的角点位移 | `4 × 0.225 / 2 ≈ **0.45px**` |

   半个像素以下的位移在 1 bit 色彩里**没有表示**，量化后必然退回正放矩形。
   已实测：扫了 63 组 `(b, g)` 组合 × 5 档着墨阈值，16px 下没有任何一组能同时满足
   「三块分离 + 不溢出 + 中间块倾斜可辨」。允许溢出时确实能出倾斜，代价是外侧两枚
   被图标边界裁掉，不可接受。

   **因此当前的取舍是**：16px 保证「三块分离 + R/G/B 颜色可分辨」，**中间那块不倾斜**
   （倾斜从 24px 起才出现，`TILT_VISIBLE_MIN_SIZE`）。16px 硬画 15° 的后果是
   方块外接框从 4px 涨到 4.9px、挤进 1px 的间隙，三块当场粘成一个色团 ——
   与其画一个必然糊掉的角度，不如让三块干净分开。
   `verify()` 对每个尺寸做客观断言：**墨水 4-连通域必须为 3**（少一个说明方块粘连）、
   **左中右的主色通道必须依次是 R/G/B**；倾斜在 ≥24px 时必须可辨（否则失败），
   16px 只打印说明、不做静默降级。

   > 补充一个事实：Windows 任务栏在 100% DPI 下取的是 **24×24** 这一档，不是 16×16；
   > 16×16 出现在列表视图、标题栏等小位置。也就是说**真正需要「一眼看出歪」的那一档
   > 是满足的**。如果产品侧坚持 16px 必须看出歪，可选的替代方案是让小尺寸把中间那枚
   > 整体偏移 1px（「错位」而非「倾斜」），这需要产品确认后再改。

验收命令（每档都会打印色数、连通域、中间块逐行宽度）：

```bash
.venv\Scripts\python.exe tools\gen_icon.py --preview
```

**第三个坑：ICO 的编码策略要分清「体积」和「兼容性」，别把后者编出来。**
Pillow 的 `bitmap_format='bmp'` 会把 256×256 也写成裸 DIB，单这一条 262,184 B，
整份 ico 361 KB。现在做混合编码：**≤128 用 BMP、256 用 PNG**，ico 从 361 KB 降到 98 KB。

这里有一条我差点写错的结论，记录下来免得后人再错：**不能说「256 用裸 DIB 会被系统拒绝」**。
实测用 `CreateIconFromResourceEx`（就是 `tests/test_icon.py` 里那条测试走的路径）
把两种编码都喂给 Windows 图标加载器，**都被接受、回读尺寸与位深都对**。
所以 256 选 PNG 的理由是**体积与各家图标工具的通行惯例**，不是绕过某个系统限制。
真正的风险方向在小尺寸反向——≤128 用 PNG 对老 shell 是不必要的风险，所以小尺寸坚持 BMP。

编码本身仍交给 Pillow（手搓 DIB 容易把 AND 掩码写错），只有目录拼装是自己做的；
`describe_ico()` 逐档校验尺寸与编码格式，测试里再用 Windows 加载器逐档验证一遍，
并读回确认 7 档齐全。


---

## 6. 环境准备（含本机那个 tkinter 坑）

### 6.1 本机实测结论

```
python --version        → Python 3.13.14
python -c "import tkinter"
    → ModuleNotFoundError: No module named 'tkinter'
```

不是「没配好」，是**这个解释器根本没编译 Tcl/Tk**：没有 `Lib\tkinter`、
没有 `DLLs\_tkinter.pyd`、没有 `tcl\` 目录。同目录的 `envs/default` 也一样，
WindowsApps 的 `python.exe` 只是 Store 占位符。

后果：所有 Tk 测试报 `tkinter` 缺失，且 PyInstaller 会打出一个**双击闪退**的 exe。

### 6.2 修复步骤（已验证可用，不需要管理员权限）

```bash
# 1) 装 uv（只用来下载自带 Tcl/Tk 的构建版 Python）
python -m pip install uv

# 2) 拉一份 python-build-standalone（自带 Tcl/Tk 8.6）
python -m uv python install 3.13
# → C:\Users\<你>\AppData\Roaming\uv\python\cpython-3.13.18-windows-x86_64-none\python.exe

# 3) 用它的解释器建 venv，并确认 tkinter 在
"C:/Users/<你>/AppData/Roaming/uv/python/cpython-3.13.18-windows-x86_64-none/python.exe" -m venv .venv
.venv\Scripts\python.exe -c "import tkinter; print(tkinter.TkVersion)"   # → 8.6

# 4) 装运行 + 构建依赖
.venv\Scripts\python.exe -m pip install -r requirements-build.txt
```

实测结果：

```
Python 3.13.18 (main, Dec  1 2026, 16:01:25) [MSC v.1944 64 bit (AMD64)]
tkinter OK, TkVersion 8.6, TclVersion 8.6
PIL 13.0.0 / comtypes 1.4.17 / PyInstaller 6.22.3
import PIL, win32com, comtypes, pythoncom, win32gui, win32api, win32con  → 全部通过
```

安装到的 wheel（全部是 cp313 预编译，无需本地编译）：

```
pillow-13.0.0-cp313-cp313-win_amd64.whl
pywin32-312-cp313-cp313-win_amd64.whl
comtypes-1.4.17-py3-none-any.whl
pyinstaller-6.22.3-py3-none-win_amd64.whl
(+ altgraph, packaging, pefile, pyinstaller-hooks-contrib, pywin32-ctypes, setuptools)
```

> **给全队的硬约定**：所有命令都用 `desktop-icon-games\.venv\Scripts\python.exe`，
> 不要用裸 `python`。裸 `python` 一碰 Tk 就报 tkinter 缺失，会被误判成自己代码写错。
>
> 确切版本号、`pip freeze` 原文、4 条校验命令、`%TEMP%`/`%APPDATA%` 目录约定、
> 以及踩过的 6 个坑，都在 [`docs/ENVIRONMENT.md`](ENVIRONMENT.md)。

### 6.3 Python 3.13 与上游 3.12 的兼容风险点

| 风险 | 评估 | 处置 |
| --- | --- | --- |
| `tkinter` 缺失 | **已发生**（本机默认解释器） | 按 6.2 用 uv 解释器；`build.py` 里加了硬检查 |
| `pywin32` 手写 vtable 调用（`shell.py` 的 `_invoke`、`overlay.artwork`） | 依赖 `ctypes.WINFUNCTYPE` 与裸指针，3.13 未改动这部分 ABI；pywin32 312 有 cp313 wheel | 已装并用 `tools/verify_desktop.py` 做人工联调（需真实桌面会话） |
| `comtypes` 动态生成 COM 包装 | 纯 Python，1.4.17 支持 3.13；`hiddenimports` 必须保留 `comtypes.stream` | spec 已显式列出 |
| `Pillow 13` API | `Image.Resampling`、`convert('RGBa')`、`ImageTk.PhotoImage(master=)` 均仍可用 | 现有 `overlay.py` / `panel.py` 代码未改这些调用 |
| 3.13 移除 `imp` / `cgi` / `distutils` 等 | 本仓库未使用 | 无 |
| `pyproject` 的 `requires-python` | 保持 `>=3.11`；`dib.games` 用了 `dataclass(frozen=True)` 与 `X | None` 注解，3.11+ 均可 | 无 |
| Tcl/Tk 版本 | uv 构建版是 8.6，与 python.org 安装器一致；若改用 python.org 3.13 安装器，**务必勾选 "tcl/tk and IDLE"** | 写进本节 |

---

## 7. 钓鱼玩法接入规格（首款新玩法）

> **v2（C 方案）已经改了口径，读 7.1–7.5 之前先看这一条。**
> 下面 7.1–7.5 写的是 v0.1.0「影子模式」的接入规格（**零位移、只读**）。分支
> `feat/fishing-desktop-v2` 起，钓鱼改成「**图标进水池**」：真实图标会被搬进底部水带当鱼。
> 安全前提因此从「一个坐标都不写」换成「**写了必须百分之百还原**」——
> 写入通道只剩 `LayoutSession.place()` 一个，安全保证只剩「`restore()` 逐字还原 + 看门狗兜底」
> 两条。差异清单、守卫改法与实测结论见 **7.6**。
> 没有变的部分：稀有度表、挣扎窗口 `600 − rarity × 400`、三段收线、权重 `1 + 9 × rarity`、
> 退出时序（restore 先于 destroy）、优雅降级与中文提示 —— 这些仍然按 7.1–7.5 执行。

### 7.1 允许 / 禁止调用的底座接口（v2 已更新）

| 接口 | 用途 | 允许 |
| --- | --- | --- |
| `shell.ShellDesktop()` | 连接桌面 `IFolderView` | ✅ |
| `ShellDesktop.items()` → `[{'id','x','y'}]` | 拿到图标身份与**当前位置**（决定鱼群/咬钩点） | ✅ 只读 |
| `ShellDesktop.display_name(id)` | 拿显示名，用扩展名判稀有度 | ✅ |
| `ShellDesktop.get_geometry()` / `get_flags()` | 虚拟屏尺寸、显示器数量、排列标志 | ✅ 只读 |
| `overlay.desktop_listview()` / `listview_count()` / `map_rect()` / `LayerSurface` | 水带层窗口与坐标换算 | ✅ |
| **`LayoutSession.place(positions)`** | 把图标写到**绝对坐标** | ✅ **v2 唯一合法写坐标通道**，且只许在 `__init__.py` 的主线程 flush 循环里调 |
| **`ShellDesktop.move()`** | 写坐标 | ❌ **禁止**（绕过 journal，写坏了没人还原得回来） |
| **`ShellDesktop.set_flags()`** | 改自动排列/网格对齐 | ❌ **禁止**（只由 `LayoutSession.begin()/restore()` 内部调） |
| **`LayoutSession.apply()`** | 施加 `-4 ≤ dx ≤ 4` 的小偏移 | ⛔ v2 不用：几百像素的搬动套不进这个安全区，硬用会 `ValueError` |

> v2 下 `GameSpec.touches_icons` 仍是 `False` —— 它声明的是「**退出后**不改变桌面」，
> 也就是还原语义，而不是「运行中不碰图标」。守卫见 7.6 与
> `tests/test_fishing_rules.py::WriteChannelRedLineTests`。

### 7.2 快照与还原

```python
session = LayoutSession(ShellDesktop(), runtime_directory() / 'layout.json')
session.restore()                                # 先清残留
session.begin(overlay_only=False)                # v2：本进程真的拥有图标处置权
watchdog = spawn_watchdog(session.snapshot['session_id'])   # v2 起这条是生命线，不是保险
...
session.place(positions)                         # v2：主线程每帧一次，绝对坐标
...
session.restore()                                # 退出前必须成功；失败就拒绝退出
```

**降级顺序（v2 定稿）**：`begin(overlay_only=False)` 内部会 `set_flags(ARRANGE_MASK, 0)`
再复查，**能关就正常玩**（Windows 默认的「将图标与网格对齐」也是这么被关掉的）；
只有两种情形才降级成影子模式 —— ① 关不掉，抛 `ArrangeLocked`；② 主屏工作区装不下一行图标。
早先「读到 arrange 就降级」的写法是错的：台球一直靠这条路正常跑，钓鱼没有理由放弃它，
否则这个玩法在默认配置下对绝大多数用户压根不会出现。

崩溃时看门狗同样会跑 `restore()`：v2 下它会**真的把图标搬回去**（`overlay_only=False`），
这也是「`taskkill /F` 之后桌面一位不差」唯一的实现方式。

### 7.3 建议的模块划分（v2 实际落地）

```
dib/games/fishing/
├── __init__.py      # main()：唯一对外入口；**唯一写坐标的地方**（主线程 flush 循环）
├── rules.py         # 纯函数：稀有度表、鱼种抽取、计分、结算文案、暂停/恢复（无 I/O，好测）
├── layout.py        # 水带规划：行数/列数/格心/装不下时的降级（纯算术）
├── stage.py         # 图标状态机：浮动、咬钩、脱杆、回原位、Tab 复位（纯算术）
├── overlay.py       # FishingOverlay：水面、钩子、力度、挣扎圈、HUD（只画，不写坐标）
└── runner.py        # FishingRunner：30fps 线程，只算不写（COM 有 STA 亲和性）
```

对应注册表条目（已在 `dib/games/__init__.py` 里，等模块落地即自动点亮）：

```python
GameSpec(id='fishing', title='钓鱼', subtitle='图标沉进水里当鱼，钓上来再放回原位',
         accent='#7cc6ff', entry='dib.games.fishing:main', touches_icons=False)
```

> 副标题已随 v2 更新（原「只读图标，零位移」是影子模式的说法）。
> `touches_icons=False` 保持不动：它的语义是「**退出后**桌面一位不差」，
> 与 v2 的还原承诺一致 —— 局中搬走图标不算「碰」，退出没还原才算。

### 7.4 稀有度规则（按显示名扩展名，**大小写不敏感**）

```python
RARITY = {
    # 文档类：随处可见，最不值钱
    '.txt': 0.0, '.md': 0.0, '.rtf': 0.0, '.log': 0.0,
    # 压缩包 / 可执行：中等
    '.zip': 0.2, '.rar': 0.2, '.7z': 0.2, '.tar': 0.2, '.gz': 0.2,
    '.exe': 0.2, '.msi': 0.2,
    # 快捷方式：最常见也最容易钓到的「塑料垃圾」，按需求给 0.6
    '.lnk': 0.6,
}
DEFAULT_RARITY = 0.3      # 目录、无扩展名、其它后缀
```

用法建议：`rarity` 当**权重**而不是概率 —— 权重越高越容易被抽中（`.lnk` 满地都是，
`.zip` 少见，正好对应「钓到稀有鱼要等」）。具体手感由玩法设计定，`rules.py` 里集中配置，
不要散落在 UI 代码里。

### 7.5 交互与退出

* Esc / 关窗 / `Ctrl+Alt+X` → `session.restore()` 成功后 `root.destroy()`，进程退出；
* 启动器侧无感：子进程退出即 `deiconify()`，不需要钓鱼回调任何东西；
* **v2**：钓中一个图标 → 它先飞到钩子上（250ms 缓出）→ 高亮 1 秒 → 飞回**快照里的原始坐标**
  （350ms 缓入），回到原位后就不再参与浮动；脱杆则原地抖 200ms 再回水带格子。
  也就是「钓得越多，桌面越接近正常」；
* **v2**：`Tab` 是硬功能 —— 全部图标瞬间回原位、计时暂停，再按一次回到水里。
  它比任何视觉效果都重要（同事走过来要发文件时，玩家得能一秒切回正常桌面）。

### 7.6 v0.1.0 审计结论与 v2 的差异（C 方案）

#### 7.6.1 v0.1.0（影子模式）审计结论 —— 历史记录，P1–P5 已全部修掉

交付形态：5 个模块 1740 行 + `tests/test_fishing_rules.py` 51 条用例。以下为逐条审计。

| 检查项 | 结论 | 依据 |
| --- | --- | --- |
| 调 `move()` / `set_flags()` / `apply()` | **无** | 包内自带 AST 守卫 `ZeroWriteRedLineTests`：遍历 5 个模块收集真实方法调用，与 `{move, set_flags, apply, SelectAndPositionItems}` 求交必须为空。用 AST 而非字符串搜索，注释里提到这些名字不会误判 |
| 绕开 `begin(overlay_only=True)` | **无** | `__init__.py` 走「restore 清旧账 → 新建 session → `begin(overlay_only=True)`」；`shell.py` 在该参数下直接 `return items`，不执行 `set_flags(ARRANGE_MASK, 0)` |
| `restore()` 在 `root.destroy()` 之前且失败拒绝退出 | **是** | `close()` 顺序 restore → 成功才 `closing=True` → 关热键 → `CloseHandle` → `destroy()`；失败弹 warning 后 `return` |
| `ShellDesktop()` 无桌面会话时优雅降级 | **是** | `start()` 整体捕获 → `describe_error()` 追加「远程桌面/服务会话/沙箱」解释并附出错位置 → 中文弹窗；另硬校验「无主显示器」「桌面图标被隐藏」两种情况 |
| 隐藏图标列表 | **从不** | 明确不 `ShowWindow(listview, SW_HIDE)`，所以 `close()` 也不需要 `SW_SHOWNA` 兜底 |

**审计发现（均已修，不阻塞合并）**

| 编号 | 问题 | 性质 |
| --- | --- | --- |
| P1 | 启动清旧账失败时连 Esc 都退不出去：残留 journal 若是台球的（`overlay_only=False`）且改过分辨率，`restore()` 抛 `PendingRecovery` → `fail()` 里再抛 → `close()` 又抛 → 每次重试必然失败，只能杀进程 | **底座问题，台球同样存在**（`ui.py` 与 `fishing/__init__.py` 是逐字重复的同一段）。修法：引入 `owned` 语义 —— 只有本次会话真正 `begin()` 成功才强制 restore |
| P2 | `FishingRunner.stop()` 的 `join(5)` 超时抛异常，冒泡进 `close()` → 同样的退不出死锁 | 钓鱼引入。原则：**只有做过位移的会话才值得为 restore 卡住退出** |
| P3 | `fail()` 里 `_report()` 新建了第二个 `tk.Tk()`，会替换 `tk._default_root` | 钓鱼引入。改为复用 `self.root` |
| P4 | `LAYER_CLASS` / 线程名仍写 `DesktopIconGames*` | 纯命名，已跟产品名同步 |
| P5 | `spawn_watchdog()` 抛异常时 overlay 的分层子窗口不会被 close | 进程随即退出，无实害 |

#### 7.6.2 v2 的新红线（这条比 7.6.1 所有条目都重要）

v0.1.0 的安全模型是「**不写坐标**」。v2 推翻了它 —— 图标必须被搬进水里，写坐标不可避免。
所以安全模型换成两条，缺一条都不许发版：

1. **写坐标只有一条通道**：`LayoutSession.place()`，且只在主线程（`flush_positions`）
   调用一次/帧。`ShellDesktop.move()` / `set_flags()` 在钓鱼包内**一次都不许出现**；
2. **`restore()` 必须逐字还原**：它只依据 journal 的 `snapshot['items']`，
   不看 `last`，所以搬过多少次都不影响结果；`owned` 为 True 时 restore 失败就**拒绝退出**。

配套的三处改动（缺一件这轮不算完成）：

| 改动 | 内容 |
| --- | --- |
| 守卫重写 | `WriteChannelRedLineTests`：`move` / `set_flags` / `SelectAndPositionItems` 全包禁名；`place` / `apply` 只许出现在 `__init__.py` 且接收者必须是 session。**新增正控测试** `test_the_guard_actually_catches_a_bypass`：把 7 种绕过写法逐个喂给守卫，必须全部报错 —— 否则「加完新入口、守卫还绿着」的漏洞会原样保留 |
| 还原保证测试 | `RestoreGuaranteeTests`：纯内存假桌面 + 45 个图标 → `place()` 搬到 y+600 的水带 → `restore()` → 坐标与顺序**逐项相同**、`missing=0`、flags 复原；另加「搬到一半分辨率变化 → `PendingRecovery` 且快照仍在、`active` 仍为 True」 |
| 文档同步 | 本节 + 7.1/7.2/7.3/7.5 + 5.4 备注 + 9 节验收记录 |

#### 7.6.3 降级判据修正：**先关排列，关不掉才降级**

第一版把「`get_flags() & ARRANGE_MASK` 为真」直接当成「降级」，后果是这个玩法在
**Windows 默认设置**（「将图标与网格对齐」开着）下永远只是影子模式 —— 玩家看不到图标进水。
而台球一直靠 `LayoutSession.begin()` 里的 `set_flags(ARRANGE_MASK, 0)` + 复查正常跑，
退出时 `restore()` 把 `snapshot['flags']` 原样写回。钓鱼没有理由放弃这条已验证的路。

现在：

| 情形 | 行为 |
| --- | --- |
| 排列位能被清掉 | `begin(overlay_only=False)`，正常玩；退出时 `restore()` 写回原 flags |
| 排列位清不掉（第三方桌面工具锁了视图标志） | `begin()` 抛 `ArrangeLocked`（`RuntimeError` 子类，台球侧行为不变）→ 就地重开 `overlay_only=True`，降级成影子模式，面板提示一行 |
| 主屏工作区装不下一行图标 | 直接 `overlay_only=True` + `fallback_band()` 窄水带 |

配套修掉一个连带 bug：`begin()` 半途失败时原来调 `self.restore()`，而 restore 会**真的全量
`move()` 一次**（那时坐标一个都还没动）。在「排列锁住」的机器上这些写入会被 Shell 吸回，
restore 的复核随即失败、抛 `PendingRecovery`，把真正的原因（关不掉排列）盖成一句更吓人的
「桌面位置未完全恢复」，而且降级分支再也接不住。现在改成 `abandon()`：**没写过坐标就只收尾、
不 move**；已经写过坐标还调用 `abandon()` 直接 `RuntimeError` 拒绝（那种情况必须 restore）。
`LayoutSession.wrote` 是这条互锁的开关，`apply()` / `place()` 真正写成功才置 True。

`place()` 为什么能和 `apply()` 并存（而不是把 `apply()` 的边界放宽）：
`apply()` 的 `-4 ≤ dx ≤ 4 / -4 ≤ dy ≤ 18` 是台球验证过的**位移安全区**，
钓鱼要搬几百像素，硬套这个区间只会 `ValueError`。两者**共用同一份 journal、
同一条 restore 路径**，所以多一个入口并没有削弱还原保证 —— 削弱的是「位移很小」
这个前提，而那个前提本来就不是安全保证，只是一个经验值。它被替换成了 7.6.2 的第 2 条，
并由 `RestoreGuaranteeTests` 覆盖。

---

## 8. 其他已落地的改动（顺手做掉，避免后续踩）

| 项 | 内容 |
| --- | --- |
| 产品身份 | `PRODUCT_NAME='桌面游乐场'`、`INTERNAL_NAME='DeskArcade'`、`WINDOW_TITLE` |
| 版本号 | `dib/__init__.py` → `0.1.0`（新产品的版本线；上游 0.2.4 记在 `config.UPSTREAM_VERSION` 与 README） |
| 运行时目录 | `%TEMP%\DeskArcade\`（`paths.RUNTIME_DIRECTORY_NAME`） |
| 设置目录 | `%APPDATA%\DeskArcade\`（`settings.DATA_DIRECTORY_NAME`） |
| 互斥体 | `Local\DeskArcade`（玩法）；`Local\DeskArcadeLauncher`（启动器，与玩法互不抢占） |
| 共享守卫 | `Local\MusicRhythmNativeV2` **名字刻意不改** —— 与「桌面蹦迪」互斥，改了两者会同时接管图标层 |
| 品牌图标 | `tools/gen_icon.py` 代码绘制（墨绿渐变圆角底 + R/G/B 三块、中间右倾 15°、带同色投影），产出 `assets/desk-arcade.{png,ico}`；16×16 的倾斜限制见 5.8 |
| 上游署名 | `LICENSE` 原样；`config.AUTHOR/UPSTREAM_URL/UPSTREAM_VERSION` 保留；启动器页脚显示「作者 Soul_Yield · 上游 LXG（MIT）」 |
| 版本资源作者位 | `tools/gen_version_info.py`：`CompanyName=Soul_Yield`，`LegalCopyright`/`Comments` 以产品作者起头并在结尾保留 `upstream (c) LXG (MIT)`；`FileDescription`/`ProductName`/`InternalName`/`OriginalFilename` 逐字不动，由 `tests/test_build_gate.py::VersionResourceIdentityTests` 钉死 |
| 图标 | 用 `assets/desk-arcade.ico`（墨绿底 + R/G/B 三块，中性、不含台球元素）；改配色或几何后跑 `python tools/gen_icon.py` 重新生成并提交产物 |

---

## 9. 已验证 / 未验证

### 已验证（本机实测）

- [x] fork 落地：`desktop-icon-games` 69 个文件入库，`git log` 有初始 commit（`1e98b6b`）
- [x] venv 建立，`PIL 13.0.0 / pywin32 312 / comtypes 1.4.17 / PyInstaller 6.22.3` 全部导入成功
- [x] `tkinter 8.6` 可用（uv 的 3.13.18）
- [x] 排名/排行榜/更新/成绩卡/**release_notes** 摘除完毕，全仓库无 `urllib.request` 调用
- [x] `python -m unittest discover -s tests -t .` → **189 条**
      （底座 103 + 图标 7 + 钓鱼 51 + 冒烟闸门 28）。
      其中 `test_toolbar` 的 1 条在本机**稳定失败**：独立用 `ctypes` 调
      `RegisterHotKey(Ctrl+Alt+X)` 同样得到 `0 / GetLastError=1409`，
      证明是 `Ctrl+Alt+X` 已被本机别的程序永久占用，与本项目代码无关（见 10.1）
- [x] 启动器冒烟：窗口 1060x420、7 张卡片标题全部渲染、仅 `billiards` 可点、
      子进程命令行为 `[…python.exe, …app.pyw, --game, billiards]`
- [x] **`build.py` 全流程实跑成功**：产出 `dist\DeskArcade-0.1.0-win-x64.exe`，
      19.10 MiB（20,026,395 B，加瘦身 excludes 后；瘦身前 20.14 MiB），
      `exe --selftest` 在冻结包内通过（当时 53 个模块；加钓鱼后为 54，tkinter 确实被打进去了）
- [x] 瘦身收益实测 −1.04 MiB（−4.9%），且自检仍全绿；体积与 Tcl/Tk 成本核算见 5.7
- [x] `app.pyw --selftest` 源码侧通过（exit 0，当时 53 模块 / 现 54）
- [x] 环境确切版本落盘：`docs/ENVIRONMENT.md`（`pip freeze` 原文 + 4 条校验命令）
- [x] **v0.1.0 正式版打包并从干净工作区复验**（`dist\DeskArcade-0.1.0-win-x64.exe`，
      18.77 MiB，提交 `8239647`）：`exe --selftest` **54 模块全通过**；
      **`exe --smoketest` 真跑 Shell COM 通过**（`items=48 flags=0x40200224`）；
      **两个玩法都在冻结包里真玩过**：钓鱼钓到 3 条（`basket=3/8`）、台球击球生效
      （按住「力度 77%」→ 松手「用时 00:03 / 入袋 1/45」），两者退出码 0、
      journal `active=False`、图标位移与丢失均为 0；从 exe 里用 `ExtractIconExW`
      取出的 32×32 图标与 `gen_icon.render(32)` **逐像素一致（0/1024）**；
      版本资源四字段正确。详见 5.4
- [x] **复审独立复跑（`tech-engineer-2`，全程不重新打包）**：产物
      19,685,710 B / `4F6E0887…` 三处一致（实测、5.4、构建者报数）；
      `--smoketest` 独立复跑 exit 0（`items=48 flags=0x40200224`）；
      **`--game billiards` 亲自起了一次**：journal `active=True`
      （`overlay_only=true`、48 项、`owner_pid` 为本进程）→ `WM_CLOSE` → 退出码 **0**
      → journal `active=False`（带 `restored_at`）；跑前跑后 48 个图标**逐个坐标相同、
      位移 0、丢失 0**；运行中 `get_flags()=0x40200224`，自动排列/网格对齐位一次都没被动过。
      边界：这一轮没有用合成鼠标**击球**（台球要求光标下最上层是 Progman/WorkerW，
      瞄准偏差会真的拖到桌面图标，风险不对称），「击球生效」这一条依据的是构建者那次
      `round observed: serial=1` 的日志与工具条读数，见 5.4 与下方「未验证」第 7 条
- [x] 钓鱼接入后 `--selftest` 从 53 扩到 **54** 模块（补 `dib.games.fishing`；
      玩法入口是惰性导入，不显式导入的话「冻结包里少打了个玩法」要到点卡片才炸）
- [x] **发现并修掉「自检假绿灯」**：`--selftest` 只 import，看不见 comtypes 运行时
      现场生成包装这条路径；补 `--smoketest` + `build.py` 强制闸门（见 5.5.1、10.1.1）

**v2（C 方案：图标进水池）已实测 —— 2026-12-02，48 图标真实桌面**

> 这一轮的验收口径只有三条硬指标，外加一条看门狗。本机桌面默认带「对齐到网格」
> （`0x40200224`，`ARRANGE_MASK` 命中），游戏会正确降级成影子模式，所以下面第一组
> 是**临时清掉 ARRANGE 位**跑出来的；跑完已把玩家原来的 `0x40200224` 写回去并核对。

- [x] **指标 1：整体搬进去** —— `fishing: band=(8, 888, 1912, 1032) rows=2 columns=34
      capacity=68 fish=48 overflow=0 degraded=False`；进游戏后 48 个图标 **48/48 落在水带内**，
      且按「图标本体 48×48 不露边」判定 **水带外 0 个**（不是只看左上角）
- [x] **指标 2：整体搬回来** —— Esc/关窗退出码 **0**；与进入前的稳定基线逐项比对
      **位移 0、丢失 0**；`flags` 复原
- [x] **指标 3：journal** —— 退出后 `active=False`
- [x] **`taskkill /F` → 看门狗还原**（原来挂在「未验证」第 4 条，现已实测）：
      杀掉前进水带 48/48 → 强杀后进程内的 `restore()` 必然没机会跑 → 看门狗把 48 个图标
      全部搬回原位，**位移 0、丢失 0**，journal `active=False`
- [x] **默认配置（对齐到网格开着，`0x40200224`）下自己关排列，正常玩** ——
      这是 7.6.3 修正后的口径，**不再降级**：日志无 `degraded to shadow mode`、
      `degraded=False`、`band=(8,888,1912,1032) rows=2 columns=34 capacity=68`；
      **48/48 进水带、水带外 0**；运行中 `flags=0x40200220`（游戏自己把排列位关掉了）；
      退出后位移 0、丢失 0、退出码 0、**flags 精确写回 `0x40200224`**、`active=False`。
      验收脚本**全程没有替游戏改 flags**（早先那版是脚本先清位再跑，等于替被测对象作弊）
- [x] **降级路径仍然正确**（`ArrangeLocked` / 工作区太小）：真机上用「锁住排列」无法模拟，
      由 `ArrangeLockedTests` 4 条单测覆盖：能清就正常玩且退出写回 flags、锁住则抛
      `ArrangeLocked`、锁住时**一个坐标都不写**（连「搬回原位」那次 move 也不发生）、
      失败的 begin 不留 active journal（降级能就地重开）
- [x] **单测**：`tests/test_fishing_rules.py` **75 条**全绿（v0.1.0 是 51 条）；
      新增重点：`RestoreGuaranteeTests`（45 图标搬 600px 后逐字还原、
      分辨率变化时保留快照）、`ArrangeLockedTests`、`FlagsRestoreTests`
      （**视图标志必须原样还原**：正常退出 / 看门狗接管 / `set_flags` 直接抛 `OSError`
      三种情况，外加「启动失败不留 active journal」）、`WriteChannelRedLineTests`
      （含**正控**，证明守卫真的会抓 `place`/`move`/`_invoke` 绕过）

- [x] **v0.2.0 打包并从干净工作区复验**（`dist\DeskArcade-0.2.0-win-x64.exe`，
      19,701,210 B / `2384D645…`，HEAD `4e210d9`）：`--selftest` **59 模块**、
      `--smoketest` 通过（`items=48 flags=0x40200224`）、版本资源 0.2.0、
      图标 0/1024 像素差；**两个玩法都在冻结包里真玩过**（台球：退出码 0、
      图标与标志零变化；钓鱼：48/48 进水带 → Tab 一键还桌面 → 再 Tab 回水里 →
      退出码 0、图标逐项还原、flags 精确写回）。逐项见 5.4「v0.2.0」

- [x] 品牌图标代码生成并通过逐尺寸客观验收：7 档 ICO 每档均满足
      「色数 = 3（透明/底色/白）+ 白色连通域 = 3（三块不粘连）」；
      倾斜在 24/32/48/64/128/256 六档均判定可辨，16px 因像素预算不足只告警（见 5.8）
- [x] 产品身份改名后 `unittest discover` 仍全绿（除钓鱼新增的 51 条外，
      底座部分仍是 103 条）；`test_paths.py` 的目录断言无需改动

### 未验证（需要真人 + 真实桌面会话，请勿假定成立）

1. **exe 双击后的真实运行**：启动器渲染、卡片点击进入玩法、人工手感 ——
   玩法进程本身已经在真实桌面会话里用合成输入跑通（见 9 节、5.4），
   但「双击 → 卡片 → 玩法」这条带 GUI 的路径仍需真人点一次。
2. **`dib/shell.py` 的 COM 路径在 3.13 + pywin32 312 下**：已在真实桌面验证
   （`--smoketest` 与两个玩法都走这条路）；仍需在**多显示器/高 DPI** 下复核。
3. **多显示器 / 高 DPI**（125% / 150% / 双屏负坐标）：`LayerSurface` 与
   `session.apply()` 的位移边界（`-4 ≤ dx ≤ 4`、`-4 ≤ dy ≤ 18`）需要实机复核。
4. **看门狗在任务管理器强杀下的还原**：~~需要人工 `taskkill /F` 验证一次~~ →
   **v2 已实测通过**（48 图标搬进水带后 `taskkill /F`，看门狗搬回原位、位移 0、丢失 0），见上。
   仍待复核的是「**玩法进程 + 看门狗同时被杀**」这种极端情况（例如整机蓝屏前的强制关机），
   那种场景只能靠 journal 残留 + 下次启动的 `cleaner.restore()` 兜底。
4b. **v2 多显示器 / 高 DPI**：水带只铺主屏底部、格距 56px 是**物理像素**，
   DPI 150% 下图标视觉尺寸会变、格子可能偏挤；`place()` 走的绝对坐标也需要在负坐标
   （副屏在左）场景下复核。本轮只在本机 1920×1080 / 96 DPI 验过。
4c. **v2 的观感**（浮动幅度、30fps 是否够顺、钓中飞行是否跟手）：只做了数值单测与
   截图核对，人手感必须真人确认。
5. **第三方桌面替代软件**（如 StartAllBack 之类）下的图标读取 —— 上游本就明确不支持。
6. **游戏内「怎么玩」面板的人工可读性**：截图核对过无截断、无方块，但字号/对比度
   在不同 DPI 下的实际观感要真人看。
7. **台球「击球生效」这一步没有第二个人独立复现过**：球台能起、能退出、journal 归零、
   图标零位移这四条已由复审独立跑出来（见上）；但「按住 → 松手 → 入袋计数从 0 变 1」
   目前只有构建者的一次记录（`round observed: serial=1` + 工具条「用时 00:03 / 入袋 1/45」）。
   复审**刻意没有**用合成鼠标复打：台球要求光标下最上层窗口是 Progman/WorkerW，
   瞄偏一点就会真的拖动桌面图标 —— 用一个可能破坏被测不变量的手段去验证那个不变量，
   风险不对称。建议真人上手打一杆确认。


---

## 10. 风险、权衡与回滚

| 风险 | 影响 | 缓解 / 回滚 |
| --- | --- | --- |
| 子进程多一层，启动慢几十毫秒 | 无感 | 可接受；换来崩溃隔离与台球零改动 |
| 冻结后子进程仍复用同一 exe | 无 | `sys.executable` 即自身，`--game` / `--watchdog` 同一套机制 |
| `ResultDialog` 重写后与旧测试断言不一致 | 已处理 | `test_round_snapshot` 已同步；`alive/close/update` 签名未变 |
| 产品改名导致用户旧设置目录失效 | 仅丢「工具条位置」 | `ui.json` 键名未变；如需迁移可在 `settings` 加一次读取旧目录的回退 |
| 台球行为被误改 | 高 | 本批**未改** `table.py` / `runner.py` / `overlay.py` 的任何逻辑；只改了 `ui.py` 的排名与更新相关分支 |
| 需要回到上游原样 | — | `git log` 第 1 个 commit 就是未修改的上游快照：`git checkout 1e98b6b -- .` 即可对照；完整原始副本还在 `_ref/desktop-icon-billiards` |

**分支策略建议**：`main` 只放已验证可运行的提交；玩法开发在 `feat/<game-id>` 分支，
合入前必须过 `unittest discover` + 一次人工桌面联调。

### 10.1 已知问题（本轮不修，但必须记住）

这张表是**有意识的不修**，不是漏项。写下来的目的是：下次有人碰到时先看这里，
不要当新 bug 重新诊断一遍，也不要顺手在错误的层级打补丁。

| 问题 | 现状 | 为什么不现在修 | 计划 |
| --- | --- | --- | --- |
| **`excludes` 排掉 `email` → 冻结包一进玩法就崩**（本轮最严重的一次，连出两个坏包） | **已修**：`email` 从 `excludes` 删除（`8239647`），并补了 `--smoketest` 强制闸门 | 已修 | 因果链见下方「§10.1.1」，**任何新增 excludes 都必须先过这道链** |
| 启动清旧账失败会让退出也失败（`PendingRecovery` → 连 Esc 都退不出去，只能杀进程） | 钓鱼侧已做最小修复：引入 `owned` 语义，只有本次会话真正 `begin()` 成功过才拒绝退出 | **上游继承，台球存在**（`dib/ui.py` 与钓鱼的启动段逐字相同）。台球是能跑的存量代码，为一个低概率场景改它的退出路径，风险大于收益 | **待底座重构统一修**：抽 `dib/session.py::open_session()` 时把 `owned` 语义提上去，一处修好所有玩法 |
| `spawn_watchdog()` 抛异常时 overlay 的分层子窗口不会被 close | 未修，仅记录 | 进程随即退出，内核回收窗口，无实害 | 随 `open_session` 重构一起处理 |
| 16×16 下「中间那枚方块是歪的」看不出来 | 有意识的设计取舍，16px 保证「三块等大等距居中」，倾斜从 24px 起 | 受像素预算的数学限制，不是参数问题（推导见 5.8） | 需产品决策：接受现状，或小尺寸改「错位 1px」方案 |
| `test_toolbar` 失败 `23090 not found in set()` | 非代码缺陷：`Ctrl+Alt+X` 被**本机其它程序**占用。2026-12-02 复测：独立用 `ctypes` 调 `RegisterHotKey(Ctrl+Alt+X)` 返回 `0`、`GetLastError=1409`（已被注册），且当时**已确认没有残留的 `DeskArcade` / `python` 进程** —— 占用方不是本项目。同一时刻单独跑该测试 3/3 失败、之前曾 8/8 通过，属纯环境态 | 上游设计如此（测试断言全局热键注册成功），而热键是**全机器唯一资源**，测试天然受环境干扰 | 跑全量测试前先关掉占用 `Ctrl+Alt+X` 的程序；**不要**把这条当「偶发」放过，必须附上 1409 的独立证据 |
| **无修饰键的全局 Tab 会劫持整个系统的 Tab** | v0.2 保留（产品决定）。游戏活着时 `RegisterHotKey(hwnd, 23091, 0, VK_TAB)` 生效，**不只是游戏窗口**：玩家 Alt-Tab 到别的程序后 Tab 也失效 | 换方案要么牺牲「一秒还桌面」，要么写低级键盘钩子（更重、更容易被杀软误报）。v0.2 不值得为它拖版本 | **v0.3 考虑改成「只在钓鱼窗口前台时生效」**（低级键盘钩子或前台判定）。v0.2 已保证：**注册失败不静默**——界面直接告诉玩家「Tab 被其它程序占用，请用 Esc 退出」 |

#### 10.1.1 `email` 事故的完整因果链（少一环都会再踩）

字节数变小是**症状**，不是优化成果。上一次发布包 19,504,121 B 比修好后小 178 KB，
小掉的正是整个 `email` 包 —— 也就是程序能不能启动。

```
comtypes 对 Shell.Application 没有预生成的 typelib 包装
  → 每次 CreateObject 都走 comtypes/client/_generate.py 现场生成模块
  → 生成完必须 importlib.invalidate_caches()（新模块要能被 import 到）
  → 冻结包里这条落到 PyInstaller 的 frozen importer（pyimod02_importers.py）
  → 它 import importlib.metadata
  → importlib/metadata/__init__.py 第 8 行就是 `import email`（解析邮件头形式的元数据）
  → spec 的 excludes 里有 'email'
  → ModuleNotFoundError: No module named 'email'
```

**为什么两轮都没被抓到**：

1. **源码运行不暴露** —— 只有冻结包缺模块；
2. **`--selftest` 假绿灯** —— 它只 `__import__`，而 comtypes 的包装是**运行时现场生成**的，
   静态 import 图里根本没有 `importlib.metadata` 这条边；
3. **只验了「包能启动」没验「玩法能进」** —— `--selftest` 通过、图标对、版本资源对，
   但没人跑过 `--game <id>`。

**三条遗留规则**：

- `excludes` 只能靠**真跑一遍**验证，不能靠 import 自检（这就是 `--smoketest` 的由来）；
- 判定优先级必须写成「缺模块证据最高」，否则环境错误会再次把坏包洗成绿灯；
- 发布前 `--game billiards` 与 `--game fishing` 各跑一次。台球是存量功能，
  它崩了比新玩法崩了严重得多。

**同类风险排查结论（2026-12-02，实测非推断）**：按「真跑一次」的口径核对全部 39 项
excludes（`win32ui` + 37 个标准库/工具包 + `numpy`/`pytest`）—— 在 `tkinter` +
`dib.launcher` + `dib.ui` + `dib.games.fishing` + 真建 `ShellDesktop()` 并读
`items()`/`get_flags()` 之后，`sys.modules` 里**没有任何一项**落在 excludes 里
（命中数 0）。另外把真凶所在的链单独查了一遍：
`importlib.metadata` 新拉进的顶层模块里，落在 excludes 的只有 `email` 一个。
其余被排除项（`sqlite3`/`asyncio`/`http`/`xml`/`multiprocessing`/`setuptools` 等）
目前都没有活路径，**但没有一项是「不可能被反射加载」的**，所以闸门不能撤。


---

## 11. 后续待办（按优先级）

1. ~~**钓鱼玩法实现**~~ 已交付（`feat/fishing`，5 模块 1872 行 + 51 条用例），
   审计结论见 7.6；
2. **真机联调**（最高优先级）：exe 双击 → 启动器 → 台球 → Esc → 断言图标还原
   （含 `taskkill /F` 场景）；钓鱼同理。**这一步没做过之前，不要动 `runner.py`**——
   否则出问题分不清是钓鱼的锅还是解耦的锅；
3. **`runner.py` 解耦**（排期在保龄球之前）：抽 `dib/sim.py` 的 `Simulator` / `Surface`
   两个协议，`show()` 归一成无参、`snapshot_key()` 取代硬编码字段名，
   迁移分三步各自可回滚。当前保持原样是**故意**的。同时抽
   `dib/session.py::open_session()`，把 10.1 里 `owned` 的语义提到底座；
4. **保龄球**（硬约束，写进规格第一句）：**禁止 `import Table`**。要复用的是
   `dib/body.py` 的刚体 + 碰撞，不是 `table.py` 的玩法层（球袋/瞄准/结算）。
   按「复用 Table」走会把保龄球写成台球的变体，那是真正不可回滚的方向；
5. **启动器卡片图标**：合集主图标已就位（`tools/gen_icon.py` 生成）；7 款玩法各自的
   小图标仍走 `GameSpec.accent`（纯色点），若要换成图形需给 `GameSpec` 加字段并重跑打包；
6. **16×16 倾斜取舍待产品确认**：见 5.8，若要 16px 也能看出「中间那枚不对劲」，
   需改成「错位 1px」方案；
7. **README 重写**（内容专家）：面向玩家的安装/玩法说明，同时保留上游署名段。
   现有 README 仍是上游原文，仍然写着排名/排行榜/自动更新/`build.ps1`，全部已失效。
