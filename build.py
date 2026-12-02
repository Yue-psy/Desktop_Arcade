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
7. 打印大小与 SHA-256。

关于 tkinter 的坑：本机自带的便携版 Python 3.13 **没有 tkinter**，
PyInstaller 会打出一个「双击闪退」的 exe。第 1 步会主动验证并给出可复制的修复命令，
而不是让问题延后到用户双击才暴露。

用法：

    python build.py                 # 完整构建
    python build.py --skip-deps     # 依赖已就绪，跳过 pip install
"""
from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent
VENV_DIR = REPO / '.venv'
VENV_PY = VENV_DIR / 'Scripts' / 'python.exe'
SPEC = REPO / 'DeskArcade.spec'
BUILD_DIR = REPO / 'build'
DIST_DIR = REPO / 'dist'
REQUIREMENTS = REPO / 'requirements-build.txt'
VERSION_INFO = BUILD_DIR / 'version_info.txt'
ASSETS = REPO / 'assets'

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
        fail(f'打包完成但未找到预期产物: {exe}')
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
    report(exe, version)
    if not tagged:
        print('\n[注意] 产物已生成且自检通过，但完整性标签未确认 —— 见上方说明。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
