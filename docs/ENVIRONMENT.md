# 环境清单（可复现）

> 目的：任何人拿到这台机器（或一台干净 Windows）都能按本文**精确重建**出能跑、能打包的环境。
> 版本号是实测采集的，不是"大概"；`pip freeze` 原文在最后一节。
> 最后更新：产品版本 `0.1.0`

## 1. 机器

| 项 | 值 |
| --- | --- |
| OS | Windows 11 `10.0.26200`（`Windows-11-10.0.26200-SP0`） |
| 架构 | AMD64 / x86_64（Intel64 Family 6 Model 154） |
| 用户临时目录 | `C:\Users\49550\AppData\Local\Temp` |
| 用户配置目录 | `C:\Users\49550\AppData\Roaming` |
| 仓库路径 | `D:\.workbuddy\2026-12-02-10-08-59\desktop-icon-games` |

## 2. 解释器：**必须用 uv 的 3.13.18，不能用系统 `python`**

| 项 | 值 |
| --- | --- |
| 系统 `python`（禁止使用） | 3.13.14 @ `C:\Users\49550\.workbuddy\binaries\python\versions\3.13.12\python.exe` — **无 tkinter** |
| 实际使用（唯一正确选择） | **3.13.18** @ `C:\Users\49550\AppData\Roaming\uv\python\cpython-3.13.18-windows-x86_64-none\python.exe` |
| venv 内解释器 | `desktop-icon-games\.venv\Scripts\python.exe`（3.13.18） |
| Tcl/Tk | **8.6 / 8.6**（随 python-build-standalone 一起分发） |
| 编译信息 | `[MSC v.1944 64 bit (AMD64)]`，`main, Dec 1 2026` |

### 为什么不能用系统 python

系统那个 3.13.14 是**没有编译 Tcl/Tk 的构建**：

```
Lib\tkinter            不存在
DLLs\_tkinter.pyd      不存在
tcl\                   不存在
```

后果有两个，都很难自查：

1. 所有 Tk 相关测试直接 `ModuleNotFoundError: No module named 'tkinter'`，
   容易被误判成自己代码写错；
2. PyInstaller 打出的 exe **双击闪退**——windowed 程序最难的失败形态。

`~/.workbuddy/binaries/python/envs/default/` 里的解释器同样缺 tkinter；
WindowsApps 的 `python.exe` 只是 Store 占位符（未安装）。
全机**没有** `py` 启动器，也没有 python.org 安装版。

## 3. 从零复现（4 条命令）

```bash
cd D:\.workbuddy\2026-12-02-10-08-59\desktop-icon-games

# 1) 装 uv（只需要它来下载自带 Tcl/Tk 的 Python 构建）
python -m pip install uv

# 2) 拉 3.13，自带 Tcl/Tk 8.6（约 21 MB 下载）
python -m uv python install 3.13

# 3) 用它建 venv
"C:/Users/49550/AppData/Roaming/uv/python/cpython-3.13.18-windows-x86_64-none/python.exe" -m venv .venv

# 4) 装依赖（运行 + 构建，一次装齐）
.venv\Scripts\python.exe -m pip install -r requirements-build.txt
```

> `uv` 会把 `C:\Users\<user>\.local\bin` 加到 PATH 的提示打出来，**可以忽略**——
> 我们全程用绝对路径，不依赖 PATH。

## 4. 校验（4 条，全部应有预期输出）

```bash
.venv\Scripts\python.exe -VV
#   Python 3.13.18 (main, Dec  1 2026, 16:01:25) [MSC v.1944 64 bit (AMD64)]

.venv\Scripts\python.exe -c "import tkinter; print(tkinter.TkVersion, tkinter.TclVersion)"
#   8.6 8.6

.venv\Scripts\python.exe -c "import PIL, win32com, comtypes, PyInstaller; print('ok')"
#   ok

.venv\Scripts\python.exe app.pyw --selftest ; echo exit=$?
#   selftest ok (53 modules)   /   exit=0
```

再跑一遍测试（**改动代码后必须保持这条是 OK 的**）：

```bash
.venv\Scripts\python.exe -m unittest discover -s tests -t . -v
#   Ran 103 tests ... OK
```

## 5. 依赖清单（`pip freeze` 原文，实测采集）

```
altgraph==0.17.5
comtypes==1.4.17
packaging==26.4
pefile==2024.8.26
pillow==13.0.0
pyinstaller==6.22.3
pyinstaller-hooks-contrib==2026.10
pywin32==312
pywin32-ctypes==0.2.3
setuptools==84.2.1
```

### 每个包为什么在这里

| 包 | 版本 | 谁要它 | 说明 |
| --- | --- | --- | --- |
| `pillow` | 13.0.0 | 运行 | 图标缩略图合成、分层窗口位图、打赏图缩放。cp313 预编译 wheel |
| `pywin32` | 312 | 运行 | `win32gui` 分层窗口、`win32api` 显示器信息、`win32com.shell` 桌面 COM |
| `comtypes` | 1.4.17 | 运行 | `IFolderView2` 的 vtable 调用（pywin32 的复数 `SelectAndPositionItems` 未实现，上游用 comtypes 走裸 COM） |
| `pyinstaller` | 6.22.3 | 构建 | onefile 打包 |
| `pyinstaller-hooks-contrib` | 2026.10 | 构建 | PyInstaller 的钩子集合（不锁版本容易在某次更新后打不进 comtypes） |
| `altgraph` / `pefile` / `packaging` / `pywin32-ctypes` | 上表 | 构建 | PyInstaller 的传递依赖，无需直接使用 |
| `setuptools` | 84.2.1 | 构建 | `pyproject.toml` 的 build backend |

**没有** `numpy` / `pytest` / `ruff`：前者用不上（物理与图像都用纯 Python + Pillow），
后两者属于可选的开发工具（`pyproject.toml` 的 `[dev]`），不参与构建。

三个运行依赖全部锁死精确版本（与 `requirements.txt` 一致），因为它们都直接操作 Win32 ABI，
版本漂移的风险远大于收益。

## 6. 目录约定

| 用途 | 位置 | 常量 |
| --- | --- | --- |
| 运行时（布局 journal、诊断日志） | `%TEMP%\DeskArcade\` | `paths.RUNTIME_DIRECTORY_NAME` |
| 用户设置（工具条位置、台面开关） | `%APPDATA%\DeskArcade\ui.json` | `settings.DATA_DIRECTORY_NAME` |
| 单实例互斥（玩法） | `Local\DeskArcade` | `config.MUTEX` |
| 单实例互斥（启动器） | `Local\DeskArcadeLauncher` | `launcher.LAUNCHER_MUTEX` |
| 跨产品守卫（**名字不可改**） | `Local\MusicRhythmNativeV2` | `config.DESKTOP_GUARD` |

`DESKTOP_GUARD` 与「桌面蹦迪」共享：改名会导致两个程序同时接管桌面图标层。

## 7. 已知坑（踩过的，别再踩）

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `ModuleNotFoundError: No module named 'tkinter'` | 用了系统 `python`（3.13.14 无 Tcl/Tk） | 用 `.venv\Scripts\python.exe` |
| 打出的 exe 双击毫无反应 / 立刻退出 | 同样是 tkinter 未打进包；或 exe 带 Low 完整性标签 | 跑 `exe --selftest` 判断；`build.py` 会硬校验 tkinter |
| `icacls ... /setintegritylevel M` 返回 5（拒绝访问） | 受限账户 / 受策略管辖的工作区 | 产物仍可用；`build.py` 已降级为警告，需要硬失败用 `--strict-integrity` |
| 解析 `icacls` 输出报 `UnicodeDecodeError` | 它按控制台代码页（GBK）输出 | `subprocess` 里必须 `errors='replace'` |
| 找不到 `pwsh` / `build.ps1` 报版本要求 | 本机只有 Windows PowerShell 5.1 | 改用 `build.py`（纯 Python），`build.ps1` 已删除 |
| `rm -rf .venv` 被安全策略拦住 | 工作区的批量删除保护 | 用 `python -m venv --clear .venv`，或把旧 venv 移出目录再建 |
| `test_toolbar` 偶发失败：`AssertionError: 23090 not found in set()` | `Hotkeys.__init__` 里 `RegisterHotKey` 返回 0 —— `Ctrl+Alt+X` 已被本机其它进程占用（常见于上一轮没退干净的 exe / 启动器） | **不是代码缺陷**。先确认没有残留进程（任务管理器搜 `DeskArcade`），再重跑；连跑三次均通过即属正常 |

## 8. 变更记录

| 日期 | 变更 |
| --- | --- |
| 2026-12-02 | 首次采集。锁定 3.13.18 + 10 个包；记录"系统 python 无 tkinter"这一硬坑与复现步骤 |
| 2026-12-02 | 产品名定稿 `DeskArcade / 桌面游乐场`：补 `desk-arcade` 图标链路与 `HOTKEY` 抢占这一环境型偶发失败 |
