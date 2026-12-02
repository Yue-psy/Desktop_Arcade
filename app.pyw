"""桌面图标游戏厅入口。

一个可执行文件承担三种角色：

* **默认**：启动器（游戏厅卡片墙）；
* ``--game <id>``：由启动器拉起的**玩法子进程**，只运行一款玩法；
* ``--watchdog <journal> <session> <pid>``：由玩法进程拉起的独立守护进程，
  GUI 异常退出时还原桌面图标布局。

watchdog 分支在 import Tk 之前就分发掉，保证辅助进程永远不创建窗口。
玩法走子进程而不是同进程多 Tk root，是为了让「谁 begin 谁 restore」的
桌面快照责任边界与进程边界重合：启动器进程绝不可能写桌面图标坐标。
"""
import sys


def _selftest() -> int:
    """自检：确认冻结包里的关键模块都能导入（含 tkinter / Pillow / pywin32 / comtypes）。

    不创建任何窗口，只靠退出码表达结果：0 = 通过，1 = 有导入失败。
    用途：CI 与用户拿到 exe 后可用 ``DesktopIconGames-<ver>-win-x64.exe --selftest``
    判断「打包是否完整」，比双击后闪退更容易排查。
    """
    failures = []
    for name in ('tkinter', 'PIL.Image', 'PIL.ImageTk', 'win32api', 'win32con', 'win32gui',
                 'win32com.client', 'pythoncom', 'comtypes',
                 'dib.config', 'dib.games', 'dib.launcher', 'dib.settings', 'dib.ui'):
        try:
            __import__(name)
        except Exception as error:  # 记录后继续，一次性报全部问题
            failures.append(f'{name}: {error}')
    if failures:
        sys.stderr.write('selftest failed:\n  ' + '\n  '.join(failures) + '\n')
        return 1
    sys.stderr.write('selftest ok\n')
    return 0


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == '--selftest':
        raise SystemExit(_selftest())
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
