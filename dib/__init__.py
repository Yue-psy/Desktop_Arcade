"""桌面图标游戏厅：把 Windows 桌面当场地，用真实桌面图标当棋子的解压小游戏合集。

底座来自上游开源项目「桌面图标台球」（MIT，作者 LXG）：
https://github.com/liuxiaogang-com/desktop-icon-billiards

本包在保留其桌面图层与布局快照/还原能力的基础上，把单一台球玩法扩展为
「启动器 + 多玩法」的合集结构：

* :mod:`dib.launcher` —— Tk 卡片墙主界面，点卡片进入某个玩法；
* :mod:`dib.games` —— 玩法注册表，新增玩法只改一处；
* :mod:`dib.shell` —— 与台球无关的通用底座（真实图标读取、快照、还原）；
* ``dib.table`` / ``dib.overlay`` / ``dib.ui`` —— 台球玩法本体，行为保持不变。

退出某个玩法后，桌面图标位置会被还原到进入前的状态。
"""

__version__ = '0.1.0'
