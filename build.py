"""无 PowerShell 依赖的 Windows 单文件打包脚本。

替代上游的 ``build.ps1``（该脚本硬性要求 PowerShell 7 / ``pwsh``，本机没有）。
本脚本只用 Python 标准库 + 已装好的 PyInstaller，等价于：

    python -m PyInstaller --noconfirm --distpath dist --workpath build/pyinstaller DeskArcade.spec

流程与上游保持一致，避免产物出现意外差异：

1. 准备 ``.venv``（缺就建，并**显式检查 tkinter**，见下）；
2. 安装 ``requirements-build.txt``；
3. 从 ``dib/__init__.py`` 读版本号（唯一来源）；
4. 调 ``tools/gen_version_info.py`` 生成 ``build/version_info.txt``；
5. 用 ``DIG_VERSION`` / ``DIG_VERSION_INFO_FILE`` 环境变量喂给 spec 跑 PyInstaller；
6. 校验产物存在，并把 EXE 的完整性级别设回 Medium；
7. **冒烟**：用子进程跑一次新产物，做一次真实 COM 调用（``exe --smoketest``），
   区分「这台机器没有桌面」与「包里缺模块」——后者让构建失败；
8. 打印大小与 SHA-256。

关于第 7 步（这道闸门是补出来的，别删）：``--selftest`` 只做 ``__import__``，
只能发现静态 import 图里的缺失。comtypes 的包装模块是**运行时现场生成**的
（``_generate._create_module`` → ``importlib`` → ``importlib.metadata``
→ ``import email``），静态分析天然看不见。历史事故：spec 的 ``excludes``
排掉了 ``email``，54 模块自检全绿，一进玩法就 ``ModuleNotFoundError``。
**结论：excludes 只能靠「真跑一遍」验证，不能靠 import 自检。**

关于 tkinter 的坑：本机自带的便携版 Python 3.13 **没有 tkinter**，
PyInstaller 会打出一个「双击闪退」的 exe。第 1 步会主动验证并给出可复制的修复命令，
而不是让问题延后到用户双击才暴露。

用法：

    python build.py                 # 完整构建
    python build.py --skip-deps     # 依赖已就绪，跳过 pip install
    python build.py --strict-smoke  # 冒烟「连不上桌面」也算失败（有交互桌面的 CI 用）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

# 赞赏码清单与运行时共用一份（``dib/config.py`` 的 ``DONATION_IMAGES``），
# 否则「代码读 A、包里带 B」这种事只能靠人眼核对。config 只依赖标准库。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from dib.config import DONATION_IMAGES  # noqa: E402 - 必须先加仓库根到 sys.path

REPO = Path(__file__).resolve().parent
VENV_DIR = REPO / '.venv'
VENV_PY = VENV_DIR / 'Scripts' / 'python.exe'
SPEC = REPO / 'DeskArcade.spec'
BUILD_DIR = REPO / 'build'
DIST_DIR = REPO / 'dist'
REQUIREMENTS = REPO / 'requirements-build.txt'
VERSION_INFO = BUILD_DIR / 'version_info.txt'
ASSETS = REPO / 'assets'

# 冒烟：新产物 + 报告文件 + 超时（onefile 首次解包要几秒，留足余量）。
SMOKE_REPORT = BUILD_DIR / 'smoketest.json'
SMOKE_TIMEOUT = 180

# 冒烟结论三分类。刻意不用 bool：要能区分「通过」「环境跳过」「包坏了」。
SMOKE_OK = 'ok'
SMOKE_NO_DESKTOP = 'no-desktop'
SMOKE_BROKEN = 'broken'

TKINTER_HELP = (
    '当前解释器没有 tkinter，打包出来的 exe 会双击闪退。\n'
    '用自带 Tcl/Tk 的 Python 重建虚拟环境（不需要管理员权限）：\n'
    '    python -m pip install uv\n'
    '    python -m uv python install 3.13\n'
    r'    "C:/Users/<你>/AppData/Roaming/uv/python/cpython-3.13-windows-x86_64-none/python.exe" -m venv .venv'
    '\n    .venv\\Scripts\\python.exe -m pip install -r requirements-build.txt\n'
    '然后重新运行: python build.py'
)


def step(message: str) -> None:
    print(f'\n==> {message}')


def fail(message: str) -> 'NoReturn':  # noqa: F821 - 仅为可读性
    print(f'\n[失败] {message}', file=sys.stderr)
    raise SystemExit(1)


def run(command, *, capture=False) -> subprocess.CompletedProcess:
    """回显并执行一条命令；失败时抛 ``CalledProcessError`` 交给调用方判断。

    注意 ``errors='replace'``：Windows 自带的 CLI（如 icacls）按控制台代码页输出
    （简体中文环境是 GBK），用 utf-8 严格解码会抛 ``UnicodeDecodeError``，
    把真正的失败原因盖掉。
    """
    print(f'    {" ".join(str(part) for part in command)}')
    return subprocess.run(
        [str(part) for part in command],
        cwd=str(REPO),
        check=True,
        text=True,
        errors='replace',
        capture_output=capture,
    )


def ensure_venv(skip_deps: bool) -> None:
    """确保 ``.venv`` 存在、可用，并且自带 tkinter。"""
    step('检查虚拟环境 (.venv)')
    if not VENV_PY.is_file():
        if skip_deps:
            fail('未找到 .venv，且已指定 --skip-deps。请先手动创建虚拟环境。')
        print('    未找到 .venv，用当前解释器创建…')
        run([sys.executable, '-m', 'venv', str(VENV_DIR)])
    if not VENV_PY.is_file():
        fail(f'未找到 {VENV_PY}。请用 64 位 Python 重建虚拟环境。')

    probe = subprocess.run([str(VENV_PY), '-c', 'import tkinter'], capture_output=True, text=True)
    if probe.returncode != 0:
        fail(TKINTER_HELP + f'\n\n原始错误：{probe.stderr.strip()}')
    print(f'    tkinter 可用: {VENV_PY}')


def install_dependencies(skip_deps: bool) -> None:
    step('安装构建依赖 (requirements-build.txt)')
    if skip_deps:
        print('    已指定 --skip-deps，跳过。')
        probe = subprocess.run([str(VENV_PY), '-c', 'import PyInstaller'], capture_output=True, text=True)
        if probe.returncode != 0:
            fail('当前 .venv 没装 PyInstaller，无法使用 --skip-deps。')
        return
    run([VENV_PY, '-m', 'pip', 'install', '-r', str(REQUIREMENTS)])


def read_version() -> str:
    """从 ``dib/__init__.py`` 读取版本号（唯一来源）。"""
    step('读取版本号（来源: dib/__init__.py 的 __version__）')
    result = subprocess.run(
        [str(VENV_PY), '-c', 'import dib; print(dib.__version__)'],
        cwd=str(REPO), capture_output=True, text=True,
    )
    if result.returncode != 0:
        fail(f'读取版本号失败：{result.stderr.strip()}')
    version = result.stdout.strip()
    parts = version.split('.')
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        fail(f'版本号格式无效: {version!r}。请把 dib/__init__.py 的 __version__ 改成 major.minor.patch。')
    print(f'    版本: {version}')
    return version


def generate_version_resource(version: str) -> None:
    step('生成 build/version_info.txt')
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    run([VENV_PY, '-X', 'utf8', REPO / 'tools' / 'gen_version_info.py',
         '--version', version, '--output', str(VERSION_INFO)])
    if not VERSION_INFO.is_file():
        fail(f'生成版本信息失败: 未找到 {VERSION_INFO}')


def run_pyinstaller(version: str) -> Path:
    step('运行 PyInstaller（单文件、窗口程序）')
    icon = ASSETS / 'desk-arcade.ico'
    if not icon.is_file():
        fail(f'图标资源缺失: {icon}')
    # 赞赏码在 spec 里是逐张列出的：少一张 PyInstaller 会报一句英文路径错，
    # 这里先给一句能直接执行的中文。
    for filename, caption in DONATION_IMAGES:
        if not (ASSETS / filename).is_file():
            fail(f'赞赏码资源缺失（{caption}）: {ASSETS / filename}')
    if not SPEC.is_file():
        fail(f'spec 文件缺失: {SPEC}')
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    work = BUILD_DIR / 'pyinstaller'
    environment = {
        **os.environ,
        'DIG_VERSION': version,
        'DIG_VERSION_INFO_FILE': str(VERSION_INFO),
    }
    print(f'    DIG_VERSION={version}')
    print(f'    DIG_VERSION_INFO_FILE={VERSION_INFO}')
    print(f'    {" ".join([str(VENV_PY), "-m", "PyInstaller", "--noconfirm", "--distpath", str(DIST_DIR),
                           "--workpath", str(work), str(SPEC)])}')
    result = subprocess.run(
        [str(VENV_PY), '-m', 'PyInstaller', '--noconfirm',
         '--distpath', str(DIST_DIR), '--workpath', str(work), str(SPEC)],
        cwd=str(REPO), env=environment, text=True,
    )
    if result.returncode != 0:
        fail(f'PyInstaller 打包失败（退出码 {result.returncode}）。')
    # 与 spec 里的 exe_name 必须一致：带版本后缀（下载分发时靠文件名区分版本）。
    exe = DIST_DIR / f'DeskArcade-{version}-win-x64.exe'
    if not exe.is_file():
        fail(f'打包完成但未找到预期产物: {exe}\n'
             '文件名必须含版本号（EXE_PATTERN 的版本段是可选的，丢了不会报错，'
             '所以这里必须硬校验）。')
    if version not in exe.name:
        fail(f'产物名缺少版本段: {exe.name}（期望包含 {version}）。')
    return exe


def normalize_integrity(exe: Path, *, strict: bool) -> bool:
    """把发布 EXE 的完整性级别设为 Medium。

    工作区可能继承 Low 完整性标签；带该标签的 exe 会以 Low 完整性启动，
    无法解包到用户正常的临时目录（表现为双击毫无反应或立刻退出）。
    只调整发布文件本身，不动工作区与系统 ACL。

    某些环境（受限账户、受策略管辖的工作区、CI 容器）没有改 ACL 的权限，
    ``icacls`` 会返回 5（拒绝访问）。这属于「发布环境问题」而不是「构建失败」：
    默认降级为**警告**并继续，用 ``--strict-integrity`` 可恢复成硬失败（CI 用）。
    """
    step('设置发布 EXE 为普通用户完整性级别 (Medium)')
    try:
        run(['icacls.exe', str(exe), '/setintegritylevel', 'M'], capture=True)
        print('    已设置为 Medium。')
        return True
    except (OSError, subprocess.CalledProcessError) as error:
        detail = getattr(error, 'stderr', '') or str(error)
        if strict:
            fail(f'无法设置完整性标签：{detail.strip()}')
        print('    [警告] 未能设置完整性标签（通常是当前账户/工作区策略不允许改 ACL）。')
        print(f'    原因: {detail.strip()}')
        print('    影响: 若该 exe 继承了 Low 完整性标签，双击可能毫无反应或立刻退出。')
        print('    处理: 在普通用户会话中手动执行一次：')
        print(f'          icacls "{exe}" /setintegritylevel M')
        print('    或查看当前标签：')
        print(f'          icacls "{exe}"')
        return False


def verify_frozen(exe: Path) -> None:
    """用 ``--selftest`` 验证冻结包完整性（比双击后闪退容易排查）。

    ``--selftest`` 只导入关键模块、不创建窗口，靠退出码表达结果。
    首次运行 onefile 需要解包，给 180 秒上限。
    """
    step('验证冻结包（exe --selftest）')
    try:
        result = subprocess.run([str(exe), '--selftest'], text=True, errors='replace',
                                capture_output=True, timeout=180)
    except (OSError, subprocess.TimeoutExpired) as error:
        fail(f'无法运行自检：{error}')
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or '').strip()
        fail('冻结包自检失败（通常是 tkinter / comtypes 没被收进去）：\n' + detail)
    print('    自检通过：tkinter / Pillow / pywin32 / comtypes / dib.* 全部可导入。')


def read_smoke_report(path: Path) -> dict:
    """读产物写的冒烟报告；读不到就给空字典（判定见 ``classify_smoke``）。"""
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def classify_smoke(returncode: int, payload: dict, output: str = '') -> str:
    """把冒烟结果分成三类。纯函数，单测直接打（见 ``tests/test_build_gate.py``）。

    * ``ok``：COM 全链路可用，产物「能玩」；
    * ``no-desktop``：这台机器连不上桌面（CI / 服务会话 / 桌面替代软件），
      既不证明能玩、也不证明包坏 —— 只警告，不判构建失败；
    * ``broken``：缺模块或代码出错，**必须让构建失败**。

    优先级刻意写成「缺模块证据最高」：哪怕退出码看起来像环境问题，只要产物输出
    或报告里出现 ``No module named``，一律按包坏了处理 —— 上一次的假绿灯就是
    这么来的，不能靠退出码自证清白。
    """
    blob = f'{output}\n{payload.get("detail", "")}'
    if payload.get('reason') == 'missing_module' or 'No module named' in blob:
        return SMOKE_BROKEN
    if returncode == 0:
        return SMOKE_OK
    if returncode == 2 and payload.get('reason') in (None, '', 'no_desktop'):
        return SMOKE_NO_DESKTOP
    return SMOKE_BROKEN


def _smoke_fail(exe: Path, reason: str, extra: str = '') -> 'NoReturn':  # noqa: F821
    """醒目地宣告「这个包不能交付」：不删产物，非 0 退出。"""
    line = '!' * 76
    print(f'\n{line}', file=sys.stderr)
    print('!! 冒烟失败：这个包不能交付（产物已保留，没有删除）', file=sys.stderr)
    print(line, file=sys.stderr)
    print(f'原因: {reason}', file=sys.stderr)
    if extra.strip():
        print('\n产物输出：', file=sys.stderr)
        print(extra.strip(), file=sys.stderr)
    print('\n产物: ' + str(exe), file=sys.stderr)
    print('复现（手动跑一次同一条探针）：', file=sys.stderr)
    print(f'    "{exe}" --smoketest "{SMOKE_REPORT}"', file=sys.stderr)
    print(f'报告: {SMOKE_REPORT}', file=sys.stderr)
    fail('冒烟未通过 —— 构建失败。')


def smoke_test(exe: Path, *, strict: bool) -> str:
    """用子进程跑一次新产物，做一次**真实 COM 调用**，证明「这包能玩」。

    与 ``--selftest`` 的区别是本质的：后者只 ``__import__``，而 comtypes 的包装
    模块是运行时现场生成的（``importlib`` → ``importlib.metadata`` → ``import email``），
    ``excludes`` 误伤它时自检完全看不见。这道闸门补的就是那个盲区。

    ``strict=True`` 时，「连不上桌面」也按失败处理（用于有交互桌面的 CI）。
    """
    step('冒烟：用新产物真跑一次桌面 COM 调用（exe --smoketest）')
    print('    验证的是「这包能不能玩」，不是「这包能不能 import」。')
    try:
        SMOKE_REPORT.unlink()
    except OSError:
        pass  # 旧报告删不掉不算错：判定前会核对返回码与报告内容
    try:
        result = subprocess.run(
            [str(exe), '--smoketest', str(SMOKE_REPORT)],
            text=True, errors='replace', capture_output=True, timeout=SMOKE_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        _smoke_fail(exe, f'冒烟超时（{SMOKE_TIMEOUT}s 未返回），产物可能卡在启动阶段。')
    except OSError as error:
        _smoke_fail(exe, f'无法运行冒烟：{error}')

    output = '\n'.join(part for part in (result.stdout, result.stderr) if part).strip()
    payload = read_smoke_report(SMOKE_REPORT)
    verdict = classify_smoke(result.returncode, payload, output)
    detail = str(payload.get('detail', '')).strip()

    if verdict == SMOKE_OK:
        if payload.get('ok'):
            print(f'    冒烟通过：{detail.splitlines()[0]}')
            print('    win32com 动态派发 / comtypes 现场生成包装 / IFolderView2 vtable 全部可用。')
        else:
            print('    [注意] 退出码为 0，但没读到冒烟报告；仅凭退出码判定通过。')
        return verdict

    if verdict == SMOKE_NO_DESKTOP:
        print('    [跳过] 当前会话连不上 Windows 桌面，冒烟未验证（不是通过）。')
        print('    这通常意味着：CI 服务会话、远程无桌面、或使用了桌面替代软件。')
        print('    影响: 本产物「能不能玩」**没有被验证**，交付前请在有桌面的机器上手动跑一次：')
        print(f'          "{exe}" --smoketest "{SMOKE_REPORT}"')
        if strict:
            _smoke_fail(exe, '冒烟连不上桌面，且已指定 --strict-smoke。', output)
        print('    想让这种情况直接失败，加 --strict-smoke。')
        return verdict

    _smoke_fail(exe, f'冒烟判定为「包坏了」（返回码 {result.returncode}，原因 '
                     f'{payload.get("reason", "未知")}）。', output or detail)


def report(exe: Path, version: str) -> None:
    digest = hashlib.sha256(exe.read_bytes()).hexdigest()
    size = exe.stat().st_size
    print('\n构建完成')
    print(f'  文件:    {exe}')
    print(f'  版本:    {version}')
    print(f'  大小:    {size / 1024 / 1024:.1f} MB ({size} 字节)')
    print(f'  SHA-256: {digest.upper()}')


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='打包桌面游乐场（Windows x64 单文件 exe）。')
    parser.add_argument('--skip-deps', action='store_true', help='跳过创建 .venv 与安装依赖')
    parser.add_argument('--strict-integrity', action='store_true',
                        help='完整性标签设置失败时按构建失败处理（CI 用）')
    parser.add_argument('--strict-smoke', action='store_true',
                        help='冒烟「连不上桌面」也按构建失败处理（有交互桌面的 CI 用）')
    args = parser.parse_args(argv)

    if os.name != 'nt':
        fail('桌面游乐场只支持 Windows x64，请在 Windows 10/11 上运行 build.py。')

    ensure_venv(args.skip_deps)
    install_dependencies(args.skip_deps)
    version = read_version()
    generate_version_resource(version)
    exe = run_pyinstaller(version)
    verify_frozen(exe)
    tagged = normalize_integrity(exe, strict=args.strict_integrity)
    # 冒烟放在最后一步：验的必须是**即将交付的那一个文件**（完整性标签已设好）。
    smoke = smoke_test(exe, strict=args.strict_smoke)
    report(exe, version)
    if not tagged:
        print('\n[注意] 产物已生成且冒烟完成，但完整性标签未确认 —— 见上方说明。')
    if smoke == SMOKE_NO_DESKTOP:
        print('\n[注意] 冒烟未能验证「能不能玩」（当前会话连不上桌面）。')
        print('       这不等于通过：交付前请在有桌面的机器上跑一次 '
              f'"{exe.name}" --smoketest。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
