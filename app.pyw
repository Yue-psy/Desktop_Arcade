"""桌面游乐场入口。

一个可执行文件承担五种角色：

* **默认**：启动器（游戏厅卡片墙）；
* ``--game <id>``：由启动器拉起的**玩法子进程**，只运行一款玩法；
* ``--watchdog <journal> <session> <pid>``：由玩法进程拉起的独立守护进程，
  GUI 异常退出时还原桌面图标布局；
* ``--selftest``：只 ``__import__`` 关键模块，判断「包打全了没有」；
* ``--smoketest [报告路径]``：给 ``build.py`` 用的冒烟探针，真跑一次桌面 COM 调用，
  判断「这包能不能玩」。

selftest / smoketest / watchdog 三个分支都在 import Tk 之前就分发掉，
保证辅助进程永远不创建窗口。
玩法走子进程而不是同进程多 Tk root，是为了让「谁 begin 谁 restore」的
桌面快照责任边界与进程边界重合：启动器进程绝不可能写桌面图标坐标。
"""
import sys


def _selftest() -> int:
    """自检：确认冻结包里的关键模块都能导入（含 tkinter / Pillow / pywin32 / comtypes）。

    不创建任何窗口，只靠退出码表达结果：0 = 通过，1 = 有导入失败。
    用途：CI 与用户拿到 exe 后可用 ``DeskArcade-<ver>-win-x64.exe --selftest``
    判断「打包是否完整」，比双击后闪退更容易排查。

    这份清单刻意覆盖 **运行时真正用到的模块**（不只是顶层包），因为 spec 里加了
    ``excludes`` 瘦身项：一旦瘦身误伤（例如排掉了 ``email`` 导致 ``urllib`` 炸，
    或排掉 ``tkinter.ttk`` 让工具条起不来），自检必须能立刻抓到。
    """
    modules = (
        # 标准库：GUI 与进程/线程/序列化
        'tkinter', 'tkinter.ttk', 'tkinter.filedialog', 'tkinter.messagebox',
        'subprocess', 'queue', 'json', 'ctypes', 'ctypes.wintypes',
        'threading', 'pathlib', 'tempfile', 'uuid', 'webbrowser', 'traceback',
        # Pillow
        'PIL', 'PIL.Image', 'PIL.ImageDraw', 'PIL.ImageFont', 'PIL.ImageTk',
        # pywin32 / COM
        'win32api', 'win32con', 'win32gui', 'win32process',
        'win32com', 'win32com.client', 'win32com.shell', 'pythoncom',
        'comtypes', 'comtypes.client',
        # 本产品
        'dib', 'dib.config', 'dib.settings', 'dib.games', 'dib.games.base',
        # 玩法入口是 `--game <id>` 的惰性导入，`dib.games` 只按字符串持有它，
        # 静态分析看不到 —— spec 里补了 hiddenimports，这里也必须真导入一次，
        # 否则「冻结包里少打了某个玩法」要到用户点卡片才炸。
        # 子模块靠相对导入能带进来，但**仍然显式列出来**：真缺的时候报错会点名，
        # 而不是给一句「dib.games.fishing 导入失败」再去猜是哪个子模块。
        # （`pond` 已在 C 方案里删掉，别照旧清单往里加。）
        'dib.games.fishing', 'dib.games.fishing.scene', 'dib.games.fishing.art',
        'dib.games.fishing.skin', 'dib.games.fishing.stage',
        'dib.games.fishing.overlay', 'dib.games.fishing.rules', 'dib.games.fishing.runner',
        'dib.shell', 'dib.panel', 'dib.art', 'dib.display', 'dib.diag',
        'dib.hotkeys', 'dib.instance', 'dib.paths', 'dib.balls', 'dib.body',
        'dib.table', 'dib.wallpaper', 'dib.white_ball', 'dib.watchdog',
        'dib.overlay', 'dib.runner', 'dib.ui', 'dib.launcher',
    )
    failures = []
    for name in modules:
        try:
            __import__(name)
        except Exception as error:  # 记录后继续，一次性报全部问题
            failures.append(f'{name}: {error}')
    if failures:
        sys.stderr.write('selftest failed:\n  ' + '\n  '.join(failures) + '\n')
        return 1
    sys.stderr.write(f'selftest ok ({len(modules)} modules)\n')
    return 0


# --------------------------------------------------------------------------- #
# 冒烟探针（build.py 的强制闸门）
#
# 为什么单独一个 `--smoketest` 而不是把检查塞进 `--selftest`：
#   `--selftest` 只做 `__import__`，它只能发现**静态 import 图**里的缺失。
#   comtypes 的包装模块是**运行时现场生成**的（`_generate._create_module`
#   → `importlib` → `importlib.metadata` → `import email`），静态分析天然看不见。
#   历史事故：spec 的 `excludes` 排掉了 `email`，54 个模块的自检全绿，
#   用户一进玩法就 `ModuleNotFoundError: No module named 'email'`。
#   结论：**excludes 只能靠「真跑一遍」验证，不能靠 import 自检。**
# --------------------------------------------------------------------------- #

SMOKE_OK = 0
SMOKE_BROKEN = 1
SMOKE_NO_DESKTOP = 2

# `dib.shell._find_desktop` 与 `ShellDesktop.__init__` 自己抛的「连不上桌面」文案。
# 只认这三句 + COM 错误 + HRESULT 失败，其余异常一律按「包坏了」处理：
# 宁可把环境问题当包坏了（人会被叫来看一眼），也不能把包坏了当环境问题放过。
_NO_DESKTOP_MARKERS = (
    '暂时无法连接 Windows 桌面',
    'Windows 未返回可用的桌面视图',
    'Windows 桌面在连接过程中发生变化',
)


def _smoke_emit(text):
    """窗口程序没有控制台，``sys.stderr`` 可能是 ``None``；冒烟输出必须尽力而为。"""
    stream = sys.stderr
    if stream is None:
        return
    try:
        stream.write(text + '\n')
        stream.flush()
    except Exception:  # 输出失败绝不影响判定结果，判定结果还会写进报告文件
        pass


def _missing_modules(error):
    """沿异常链收集「缺模块」证据；返回空列表表示与打包缺模块无关。"""
    found = []
    seen = set()
    current = error
    for _ in range(10):
        if current is None or id(current) in seen:
            break
        seen.add(id(current))
        text = str(current)
        if isinstance(current, ImportError) or 'No module named' in text:
            found.append(f'{type(current).__name__}: {text}')
        current = current.__cause__ or current.__context__
    return found


def _looks_like_no_desktop(error):
    """这台机器连不上桌面？（而不是包被排坏了）"""
    text = str(error)
    if any(marker in text for marker in _NO_DESKTOP_MARKERS):
        return True
    # 没有 shell 的会话里，win32com / comtypes 抛的是 COM 错误（不 import 也能判类型名）。
    if type(error).__name__ in ('COMError', 'com_error'):
        return True
    return isinstance(error, OSError) and 'Shell COM HRESULT' in text


def _smoketest(out_path=None):
    """真跑一次桌面 COM 调用，用退出码区分「包坏了」和「这台机器没有桌面」。

    0 = 通过（COM 全链路可用）；
    1 = 包有问题（缺模块 / 代码错），**必须让构建失败**；
    2 = 这台机器连不上桌面（CI、服务会话、桌面替代软件），不算构建失败。

    探针只读：不移动图标、不写快照、不创建窗口。
    """
    import json
    import traceback

    payload = {'mode': 'smoketest', 'ok': False, 'reason': 'unknown', 'detail': '', 'version': ''}
    try:
        import dib

        payload['version'] = str(getattr(dib, '__version__', ''))
        from dib.shell import ShellDesktop

        # 下面三行就是玩法真正打开桌面时会走的那条路，缺一个模块都会在这里炸。
        desktop = ShellDesktop()      # win32com 动态派发 + comtypes 现场生成包装
        items = desktop.items()       # IFolderView 枚举
        flags = desktop.get_flags()   # IFolderView2 原始 vtable 调用
    except BaseException as error:    # noqa: BLE001 - 冒烟要吞掉一切再分类，不能让异常逃逸
        trace = traceback.format_exc()
        missing = _missing_modules(error)
        if not missing and 'No module named' in trace:
            # 兜底：异常链断了（或被 COM 包了一层），但栈里明确说了缺模块。
            missing = ['traceback: No module named']
        if missing:
            payload.update(reason='missing_module', detail='\n'.join(missing) + '\n' + trace)
            code = SMOKE_BROKEN
        elif _looks_like_no_desktop(error):
            payload.update(reason='no_desktop',
                           detail=f'{type(error).__name__}: {error}\n' + trace)
            code = SMOKE_NO_DESKTOP
        else:
            payload.update(reason='error', detail=f'{type(error).__name__}: {error}\n' + trace)
            code = SMOKE_BROKEN
    else:
        payload.update(ok=True, reason='ok',
                       detail=f'items={len(items)} flags=0x{flags:08X}')
        code = SMOKE_OK

    # 报告文件是判定的**唯一可靠来源**：窗口程序被父进程管道捕获时 stdout 未必可用。
    if out_path:
        try:
            with open(out_path, 'w', encoding='utf-8') as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
        except Exception as error:
            _smoke_emit(f'smoketest: 无法写入报告 {out_path}: {error}')

    head = payload['detail'].strip().splitlines()
    _smoke_emit(f'smoketest {payload["reason"]}: {head[0] if head else "(no detail)"}')
    return code


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == '--selftest':
        raise SystemExit(_selftest())
    if len(sys.argv) > 1 and sys.argv[1] == '--smoketest':
        raise SystemExit(_smoketest(sys.argv[2] if len(sys.argv) > 2 else None))
    if len(sys.argv) > 1 and sys.argv[1] == '--watchdog':
        from dib.watchdog import main as watchdog_main

        watchdog_main(sys.argv[2:])
        return
    if len(sys.argv) > 2 and sys.argv[1] == '--game':
        from dib.games import run

        run(sys.argv[2])
        return
    from dib.launcher import main as launcher_main

    launcher_main()


if __name__ == '__main__':
    main()
