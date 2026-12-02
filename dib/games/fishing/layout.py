"""水带布局：把桌面上**所有**图标排成一张网格（纯算术，无 win32、无 I/O）。

C 方案的前提换了：图标不再只是「倒影」，它们会被真的搬进底部水带里当鱼。
所以这个模块要回答三个问题，而且能被单测直接打：

1. 水带多高、几行 —— **行数由图标数量决定**（3 行约 200px，装不下就降到 2 行、1 行）；
2. 每个图标落在哪个格心 —— 水平居中、行优先，间距固定，不随图标名长短抖动；
3. 装不下怎么办 —— **只排能装下的，其余原地不动**。

第 3 条是刻意的降级方向：图标多的时候桌面不清空，玩家还能看到半个正常桌面，
比把上百个图标全塞进小水带叠成一坨好得多。装不下的图标保持原位、不参与浮动。
"""
from __future__ import annotations

from dataclasses import dataclass

CELL = 56          # 格距；图标 48px + 8px 间隙，肉眼不粘连
ICON = 48          # 图标视觉边长。**坐标用左上角**（Shell GetItemPosition 的语义），
                   # 所以格心要减掉一半才能让图标本体正好落在格子里。
BAND_PAD = 16      # 水带上下各留的空白，行数 × CELL + 2 × BAND_PAD = 高度
INSET = 8          # 水带距屏幕左右边缘的留白
MIN_ROWS = 1
MAX_ROWS = 3
MIN_PLAY_HEIGHT = 120   # 水带之上至少留这么高，否则钩子没有下坠空间
FALLBACK_HEIGHT = 96    # 工作区太小、连一行图标都排不下时，只保留一条能画水面的窄带


@dataclass(frozen=True)
class Band:
    """水带矩形（**屏幕坐标**）与网格规格。"""

    left: int
    top: int
    right: int
    bottom: int
    rows: int = 1
    columns: int = 1

    @property
    def width(self):
        return self.right - self.left

    @property
    def height(self):
        return self.bottom - self.top

    @property
    def capacity(self):
        return self.rows * self.columns

    def as_tuple(self):
        return (self.left, self.top, self.right, self.bottom)

    def contains(self, x, y):
        return self.left <= x < self.right and self.top <= y < self.bottom


def _columns(usable_width):
    return max(0, int(usable_width // CELL))


def plan_band(work, count, cell=CELL, pad=BAND_PAD, inset=INSET,
              max_rows=MAX_ROWS, min_play_height=MIN_PLAY_HEIGHT):
    """由主屏**工作区**算出水带；行数按能装下的最大容量挑。

    ``count`` 是图标总数，``None``/0 时按 1 行算（只为画一条空水带）。
    工作区实在放不下（宽度不足一格，或扣掉水带后没有下坠空间）时返回 ``None``，
    由调用方决定降级成「影子模式」。
    """
    left, top, right, bottom = (int(value) for value in work)
    usable_width = (right - left) - 2 * inset
    if usable_width < cell:
        return None
    columns = _columns(usable_width)
    if columns < 1:
        return None
    wanted = max(1, int(count or 1))
    for rows in range(max(1, min(max_rows, (wanted + columns - 1) // columns)), 0, -1):
        height = rows * cell + 2 * pad
        if bottom - top - height < min_play_height:
            continue
        if rows * columns < wanted and rows > 1:
            continue          # 这一行数装不下全部图标，试试少一行（格子更宽裕）
        return Band(left + inset, bottom - height, right - inset, bottom, rows, columns)
    # 一行都放不下（或用一行装不完还能接受）：退到最小行数
    height = cell + 2 * pad
    if bottom - top - height < min_play_height:
        return None
    return Band(left + inset, bottom - height, right - inset, bottom, 1, columns)


def slots(band, cell=CELL, pad=BAND_PAD):
    """格心坐标（屏幕坐标），行优先、每行水平居中。数量 = ``band.capacity``。"""
    centers = []
    for row in range(band.rows):
        y = band.top + pad + row * cell + cell / 2
        for column in range(band.columns):
            total = band.columns * cell
            start = band.left + (band.width - total) / 2
            centers.append((start + column * cell + cell / 2, y))
    return centers


def assign(items, band, cell=CELL, pad=BAND_PAD):
    """把图标按「原桌面从左到右、从上到下」的顺序装进格子。

    返回 ``(placed, overflow)``：``placed`` 是 ``{identity: (x, y)}``，
    ``x``/``y`` 是图标的**左上角**（Shell 的语义，也是 ``home`` 快照的语义），
    ``overflow`` 是装不下、保持原位的 identity 列表。

    这里必须自己把格心减掉半个图标：直接把格心当左上角写下去，图标会整体
    右/下偏 24px，最下一排还会露出水带底边 —— 那正是「图标没进水里」的观感。
    """
    ordered = sorted(items, key=lambda item: (int(item['x']), int(item['y'])))
    centers = slots(band, cell=cell, pad=pad)
    half = ICON / 2
    placed = {}
    overflow = []
    for index, item in enumerate(ordered):
        if index < len(centers):
            placed[item['id']] = (centers[index][0] - half, centers[index][1] - half)
        else:
            overflow.append(item['id'])
    return placed, overflow


def fallback_band(work, inset=INSET, height=FALLBACK_HEIGHT):
    """工作区小到一行图标都排不下时，退而求其次的「只能看、装不下」水带。

    存在的理由：``plan_band`` 返回 ``None`` 时游戏不该直接开不了张 —— 降级成
    影子模式（图标一个都不动）仍然可以玩，只是鱼就是原地不动的那些图标。
    这条窄带只负责给水面、钩子、HUD 一个落脚处。
    """
    left, top, right, bottom = (int(value) for value in work)
    height = max(40, min(int(height), (bottom - top) // 2))
    if (right - left) - 2 * inset < 80 or (bottom - top) - height < 40:
        return None
    columns = max(1, _columns((right - left) - 2 * inset))
    return Band(left + inset, bottom - height, right - inset, bottom, 1, columns)
