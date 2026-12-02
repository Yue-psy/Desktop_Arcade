"""玩法注册表的数据契约。

这里只放纯数据与惰性入口解析，**不 import tkinter / win32 / PIL**，
所以单元测试与 ``--game`` 子进程都能安全导入它。

一款玩法要做的事只有三件：

1. 在 :mod:`dib.games` 里登记一条 :class:`GameSpec`；
2. 提供一个无参入口函数（例如 ``dib.games.fishing:main``），由子进程调用；
3. 自己负责该玩法的窗口、动画线程，以及**自己那份** ``LayoutSession`` 的
   ``begin()`` / ``restore()``。启动器永远不碰桌面图标。
"""
from __future__ import annotations

import importlib
import importlib.util
import re
from dataclasses import dataclass

_ID_PATTERN = re.compile(r'^[a-z][a-z0-9_]*$')
_ENTRY_PATTERN = re.compile(r'^[A-Za-z_][\w.]*:[A-Za-z_]\w*$')
_ACCENT_PATTERN = re.compile(r'^#[0-9a-fA-F]{6}$')


@dataclass(frozen=True)
class GameSpec:
    """一款玩法的元数据。

    字段全部是不可变的：注册表在导入时构造一次，之后只读。

    ``id``
        稳定标识，同时是 ``--game <id>`` 的命令行参数与设置文件键。发布后不要改。
    ``title`` / ``subtitle``
        启动器卡片上的标题与一句话说明。
    ``accent``
        卡片主题色 ``#RRGGBB``，用于区分玩法。
    ``entry``
        子进程入口，形如 ``'dib.ui:main'``（模块:函数）。
    ``touches_icons``
        该玩法是否会写桌面图标坐标。``False`` 表示纯只读，退出时不需要还原，
        但仍会用 ``LayoutSession.begin(overlay_only=True)`` 留下崩溃标记。
    """

    id: str
    title: str
    subtitle: str
    accent: str
    entry: str
    touches_icons: bool = True

    @property
    def module(self) -> str:
        return self.entry.partition(':')[0]

    def available(self) -> bool:
        """入口模块是否已经存在。

        用 ``find_spec`` 而不是 ``import_module``：只查存在性，不执行模块，
        因此启动器可以放心地列出全部 7 款玩法，未实现的那几张卡片自动置灰。
        """
        try:
            return importlib.util.find_spec(self.module) is not None
        except (ImportError, ValueError):
            return False

    def launch(self) -> None:
        """在当前进程里运行该玩法（由 ``--game`` 子进程调用）。"""
        module_name, _, attribute = self.entry.partition(':')
        module = importlib.import_module(module_name)
        getattr(module, attribute)()


def validate(games) -> tuple:
    """注册表自检：id 唯一、文案非空、颜色与入口格式合法。

    宁可启动时直接抛错，也不要让启动器渲染出一张点不动的空卡片。
    """
    seen = set()
    for game in games:
        if not _ID_PATTERN.match(game.id):
            raise ValueError(f'玩法 id 不合法：{game.id!r}（要求小写字母开头的小写/数字/下划线）')
        if game.id in seen:
            raise ValueError(f'玩法 id 重复：{game.id!r}')
        seen.add(game.id)
        if not game.title.strip() or not game.subtitle.strip():
            raise ValueError(f'玩法 {game.id!r} 缺少标题或副标题')
        if not _ACCENT_PATTERN.match(game.accent):
            raise ValueError(f'玩法 {game.id!r} 的主题色不是 #RRGGBB：{game.accent!r}')
        if not _ENTRY_PATTERN.match(game.entry):
            raise ValueError(f'玩法 {game.id!r} 的入口不是 模块:函数：{game.entry!r}')
    return tuple(games)
