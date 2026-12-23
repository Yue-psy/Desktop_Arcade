# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the one-file Windows release of 桌面游乐场.

build.py owns the release metadata and exports it to this spec:

    DIG_VERSION            release version, e.g. 0.1.0
    DIG_VERSION_INFO_FILE  absolute path to the generated build/version_info.txt

The version is read from ``dib/__init__.py`` by build.py and passed through the
environment so it is never hardcoded here. Building without them is refused.

Release build (pure Python, no PowerShell 7 required):
    python build.py
which runs:
    python -m PyInstaller --noconfirm --distpath dist --workpath build/pyinstaller DeskArcade.spec
"""
import os
import re

version = os.environ.get('DIG_VERSION', '').strip()
version_info_file = os.environ.get('DIG_VERSION_INFO_FILE', '').strip()

if not version:
    raise SystemExit(
        'DIG_VERSION is not set. Build through: python build.py'
    )
if not re.fullmatch(r'\d+\.\d+\.\d+', version):
    raise SystemExit(
        f'DIG_VERSION is not major.minor.patch: {version!r}. '
        'Build through: python build.py'
    )
if not version_info_file:
    raise SystemExit(
        'DIG_VERSION_INFO_FILE is not set. Build through: python build.py'
    )
if not os.path.isfile(version_info_file):
    raise SystemExit(f'DIG_VERSION_INFO_FILE does not exist: {version_info_file}')

# Anchor the project paths to the spec file so the build also works when
# PyInstaller is invoked from another working directory. SPECPATH is injected by
# PyInstaller when this file is executed.
base_dir = SPECPATH
entry_script = os.path.join(base_dir, 'app.pyw')
icon_path = os.path.join(base_dir, 'assets', 'desk-arcade.ico')

# 产物名带版本后缀：这个 exe 是下载分发出去的，用户目录里可能同时存在多个版本，
# 靠文件名区分比靠「属性 → 详细信息」可靠得多。上游也是这个约定
# （`DesktopIconBilliards-{version}-win-x64`），改名时别把后缀弄丢。
# `config.EXE_PATTERN` 把版本段写成可选，所以丢了后缀不会有任何东西报错 —— 只能靠这里守住。
exe_name = f'DeskArcade-{version}-win-x64'
if not os.path.isfile(icon_path):
    raise SystemExit(f'Icon asset is missing: {icon_path}')

print(f'[spec] building {exe_name} with version metadata {version_info_file}')

a = Analysis(
    [entry_script],
    pathex=[],
    binaries=[],
    # 素材是显式清单（不是整目录 add-data）：漏一张就是个死图。
    # 赞赏码与 ``dib/config.py`` 的 ``DONATION_IMAGES`` 必须一一对应；
    # ``angler.png`` 是钓鱼渔夫立绘（``fishing/scene.py`` 直接读 ``config.ASSETS / 'angler.png'``）。
    # 漏了它不会崩 —— ``_portrait()`` 捕获 OSError 后走 ``_silhouette()`` 兜底，
    # 画面里站的是一个纯深色剪影，源码运行正常所以截不出来。**别删这张。**
    # 这道清单由 ``tests/test_build_gate.py::AssetPackagingTests`` 对着代码引用交叉核对。
    datas=[(icon_path, 'assets'),
           (os.path.join(base_dir, 'assets', 'donation-wechat.jpg'), 'assets'),
           (os.path.join(base_dir, 'assets', 'donation-alipay.jpg'), 'assets'),
           (os.path.join(base_dir, 'assets', 'desk-arcade.png'), 'assets'),
           (os.path.join(base_dir, 'assets', 'angler.png'), 'assets')],
    hiddenimports=[
        # app.pyw 把 --watchdog 分发到这个模块，辅助进程绝不能从冻结包里掉出去。
        'dib.watchdog',
        # 默认角色：启动器（在 main() 里惰性导入）。
        'dib.launcher',
        # 玩法注册表与已知玩法入口；每新增一款玩法在这里补一行。
        'dib.games',
        'dib.games.base',
        # 钓鱼：入口是 `--game fishing` 的惰性导入，静态分析看不到这个包本身。
        # 包内 `from .overlay import ...` 是静态导入，子模块会被自动带上，不用逐个列。
        'dib.games.fishing',
        'dib.ui',
        # 排名摘除后拆分出来的纯本地设置模块。
        'dib.settings',
        # comtypes 在运行时动态创建子模块。
        'comtypes.stream',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # 排除清单。前半段是上游就有的；后半段是合集化新增的瘦身项：
    # 本产品不联网、不落数据库、不起线程池，也用不到打包器与测试框架。
    # 任何一项被误伤都会在 `exe --selftest` 里立刻暴露（见 app.pyw 的 _selftest）。
    excludes=[
        # pywin32 的可选 GUI 助手会拖进 MFC，游戏不用。
        'win32ui',
        # 测试与开发工具（tests/ 不参与打包）
        'test', 'unittest', 'doctest', 'pydoc', 'pdb', 'bdb', 'trace',
        'distutils', 'setuptools', 'pkg_resources', 'pip', 'wheel', 'ensurepip', 'venv',
        # 打包器自身
        'PyInstaller',
        # 运行时完全没碰的标准库大件
        'sqlite3', 'asyncio', 'concurrent', 'multiprocessing',
        # 不要排除 'email'：这是硬依赖，不是可选大件。
        #   comtypes 对 Shell.Application 没有预生成包装，每次都在运行时现场生成
        #   → 生成完调 importlib.invalidate_caches()
        #   → 冻结包里这条落到 PyInstaller 的 frozen importer，它 import importlib.metadata
        #   → importlib/metadata/__init__.py 第 8 行就是 `import email`
        #   → 排掉它 = 所有走 Shell COM 的玩法一进就 ModuleNotFoundError。
        # 源码运行不暴露，只有冻结包会炸，而且 --selftest 只 import 不调用，也是绿的。
        # 代价实测 +178,724 B（0.9%），换掉一次「用户一进游戏就崩」。
        'http', 'html', 'xml', 'xmlrpc',
        'imaplib', 'poplib', 'smtplib', 'ftplib', 'telnetlib', 'nntplib', 'socketserver',
        'curses', 'lib2to3', 'idlelib', 'turtle', 'turtledemo', 'tkinter.test',
        # 未安装 / 未使用的第三方
        'numpy', 'pytest', 'setuptools',
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

# One-file build: the bootloader unpacks to a temp directory at runtime, so
# there is intentionally no COLLECT step here.
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=exe_name,
    version=version_info_file,
    icon=icon_path,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
