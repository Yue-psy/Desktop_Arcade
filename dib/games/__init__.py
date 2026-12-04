"""玩法注册表 —— **新增第 8 款游戏只需要改这一个文件**。

加一款玩法：

1. 新建 ``dib/games/<id>.py``，写一个无参 ``main()``；
2. 在下面的 ``GAMES`` 元组里加一条 :class:`GameSpec`；
3. 想给卡片配个图形标记，就在 ``dib/launcher.py`` 的 ``GLYPHS`` 里加一个画法
   （**可选** —— 没配的玩法会退化成一颗主题色圆点，不会画成空白）；
4. 完。启动器会自动多出一张卡片（入口模块不存在时卡片自动置灰，无需改启动器）。

约定（详见 ``docs/COLLECTION_ARCHITECTURE.md``）：

* 玩法在**自己的子进程**里运行，启动器只负责拉起与等待；
* 谁 ``LayoutSession.begin()``，谁就必须在退出路径上 ``restore()``；
* ``touches_icons`` 声明的是「**退出后**桌面是否与进入前一位不差」，不是「运行中碰不碰图标」。
  钓鱼 v2 会在局中把图标搬走，但退出时逐字还原，所以仍是 ``False``。
"""
from __future__ import annotations

from .base import GameSpec, validate

GAMES = validate((
    GameSpec(
        id='billiards',
        title='桌面台球',
        subtitle='把图标当球打，一杆进袋',
        accent='#69ddb3',
        entry='dib.ui:main',
        touches_icons=True,
    ),
    GameSpec(
        id='fishing',
        title='桌面钓鱼',
        subtitle='甩杆入水，跟鱼较劲',
        accent='#7cc6ff',
        entry='dib.games.fishing:main',
        # 局中会搬走图标，但退出（含强杀时由看门狗兜底）后逐字还原 ——
        # 声明的是「退出后桌面一位不差」，不是「不碰图标」。
        touches_icons=False,
    ),
    GameSpec(
        id='bowling',
        title='桌面保龄球',
        subtitle='图标排成球瓶，一滚全倒',
        accent='#f2b880',
        entry='dib.games.bowling:main',
        touches_icons=True,
    ),
    GameSpec(
        id='seesaw',
        title='桌面跷跷板',
        subtitle='谁的图标更沉，谁被弹上天',
        accent='#c9a7ff',
        entry='dib.games.seesaw:main',
        touches_icons=True,
    ),
    GameSpec(
        id='dominoes',
        title='桌面多米诺',
        subtitle='推倒第一个，整片桌面连锁倒塌',
        accent='#ff9aa2',
        entry='dib.games.dominoes:main',
        touches_icons=True,
    ),
    GameSpec(
        id='snake',
        title='桌面贪吃蛇',
        subtitle='吃掉图标，越吃越长',
        accent='#ffd166',
        entry='dib.games.snake:main',
        touches_icons=True,
    ),
    GameSpec(
        id='hanoi',
        title='桌面河内塔',
        subtitle='图标当盘子，一根柱一根柱搬',
        accent='#8ce99a',
        entry='dib.games.hanoi:main',
        touches_icons=True,
    ),
))

_TABLE = {game.id: game for game in GAMES}


def by_id(identifier: str) -> GameSpec:
    """按 id 取玩法；未知 id 抛 ``KeyError``（附带可用 id 列表，便于排查）。"""
    try:
        return _TABLE[identifier]
    except KeyError:
        raise KeyError(f'未知玩法 {identifier!r}；可用：{", ".join(_TABLE)}') from None


def available(games=GAMES):
    """已实现（入口模块存在）的玩法子集，顺序与传入序列一致。

    注意两点，都是踩过才写的：

    * 启动器**不**用它 —— ``dib/launcher.py`` 要逐卡片画「即将上线」，所以自己调
      ``GameSpec.available()``，这里只是给工具与测试用的便捷函数；
    * 返回的是 ``GameSpec`` 元组，``GameSpec`` 是 frozen dataclass 且没开 ``order``，
      所以**不能直接 ``sorted(available())``**（会抛 ``TypeError``）。
      要排序请显式给键：``sorted(available(), key=lambda game: game.id)``。
    """
    return tuple(game for game in games if game.available())


def run(identifier: str) -> None:
    """运行一款玩法（``--game <id>`` 子进程的入口）。"""
    by_id(identifier).launch()
