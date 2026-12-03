"""水带布局：把桌面上的图标排成一张网格（纯算术，无 win32、无 I/O）。

C 方案的前提是图标会被真的搬进底部水带里当鱼，所以这个模块要回答四个问题，
而且每个都能被单测直接打：

1. **格子多大** —— 必须装得下「图标框 + 名字」。Explorer 给 48px 图标的整格是
   ``76 × 100``（实测，见下）；图标框实际高 52px，名字与图标框间隔 1px，两行名字高
   36px，所以内容需要 ``52 + 1 + 36 = 89px``。``CELL=56`` 会让名字直接压进下一行；
2. 水带多高、几行 —— 行数由图标数量决定（最多 3 行），高度 = ``rows × cell_y + 2 × pad``；
3. 每个图标落在哪儿 —— 格子里水平居中、行优先，不随名字长短抖动；
4. 装不下怎么办 —— **只排能装下的，其余原地不动**（见 ``assign``）。

**格子尺寸是从真实桌面实测的，不是写死的常量**：``measure()`` 拿快照里所有图标的
x/y 去重、取相邻差的众数，就是 Explorer 当前的列距/行距。这样 125%/150%/200%
缩放、用户用 Ctrl+滚轮改过图标大小，都不需要维护 DPI 表。**量不出来时**的
``fallback`` 由调用方传 Explorer 实测的 ``LVM_GETITEMSPACING``（见
``ShellDesktop.icon_spacing()``）；默认值 ``76 × 100`` 只是本机实测的兜底。
实测依据（本机 1920×1080 / 100% DPI / 48px「中等图标」）：
``items()`` 的 x 取值相邻差全是 76、y 相邻差全是 100；``LVM_GETITEMSPACING``
也返回 ``76 × 100``，两者一致，所以默认回退值就用这两个数。
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

# 图标**图像**边长（像素），用于水平居中和命中判定。它不是条目的垂直占高：
# Explorer 的图标框（LVIR_ICON）在 48px 图像上下各多 2px，实际高度为 52px。
ICON = 48
ICON_BOX_H = 52

# 回退值：只有在快照里凑不出间距时才用（桌面只有一列/一行图标，或只有 1-2 个图标）。
# 来源：本机实测 48px 图标下 Explorer 的整格间距 = 76 × 100。
CELL_X = 76
CELL_Y = 100

BAND_PAD = 16      # 水带上下各留的空白，行数 × cell_y + 2 × BAND_PAD = 高度
INSET = 8          # 水带距屏幕左右边缘的留白
MIN_ROWS = 1
MAX_ROWS = 3
MIN_PLAY_HEIGHT = 120   # 水带之上至少留这么高，否则钩子没有下坠空间
FALLBACK_HEIGHT = 96    # 工作区太小、连一行图标都排不下时，只保留一条能画水面的窄带

# Explorer 在图标框与名字之间留 1px；文件名实测单行 19px、最多两行 36px。
# 名字不是固定 52px：52 是图标框高度，不是标签高度。条目真实垂直占高为
# ICON_BOX_H + LABEL_GAP + LABEL_TWO_LINE_HEIGHT = 89px，100px 行距只余 11px。
LABEL_GAP = 1
LABEL_SINGLE_HEIGHT = 19
LABEL_TWO_LINE_HEIGHT = 36
REQUIRED_CELL_Y = ICON_BOX_H + LABEL_GAP + LABEL_TWO_LINE_HEIGHT


def reserved_row_gap(cell_y):
    """相邻两行相向浮动前的净空；振幅必须在这个数的一半以内。"""
    return int(cell_y) - REQUIRED_CELL_Y


@dataclass(frozen=True)
class Band:
    """水带矩形（**屏幕坐标**）与网格规格。"""

    left: int
    top: int
    right: int
    bottom: int
    rows: int = 1
    columns: int = 1
    cell_x: int = CELL_X
    cell_y: int = CELL_Y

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


def _pitch(values):
    """一组坐标的**相邻差众数**：Explorer 的列距/行距就是这么体现出来的。

    去重值少于 3 个时返回 ``None``：只有一列（或一行）图标时，相邻差只有一个、
    甚至没有，拿它当间距会把整张桌面压扁。
    """
    unique = sorted({int(value) for value in values})
    if len(unique) < 3:
        return None
    diffs = [later - earlier for earlier, later in zip(unique, unique[1:]) if later > earlier]
    if not diffs:
        return None
    return Counter(diffs).most_common(1)[0][0]


def measure(items, fallback=(CELL_X, CELL_Y)):
    """从图标快照实测 Explorer 当前的格子间距，返回 ``(cell_x, cell_y)``。

    为什么要实测而不是写死：图标尺寸/DPI 都会变（Ctrl+滚轮、125%/150% 缩放），
    写死的常量在那些机器上不是压字就是浪费空间。实测成本几乎为零 —— 数据
    本来就在 ``begin()`` 的快照里。

    ``fallback`` 只在快照量不出来时用（桌面只有一列/一行图标，或只有 1-2 个图标，
    见 :func:`_pitch`）。**调用方应该把 Explorer 实测的间距传进来**
    （``ShellDesktop.icon_spacing()``，见 ``fishing/overlay.fallback_spacing``），
    默认的 ``76 × 100`` 只是本机 100% DPI 的实测值：150% 缩放的桌面上格子约
    ``114 × 150``，100px 的行距连「图标 + 两行名字」（89px）都装不下。
    """
    cell_x = _pitch([item['x'] for item in items or ()])
    cell_y = _pitch([item['y'] for item in items or ()])
    return (cell_x or fallback[0], cell_y or fallback[1])


def _columns(usable_width, cell_x):
    return max(0, int(usable_width // cell_x))


def plan_band(work, count, cell_x=CELL_X, cell_y=CELL_Y, pad=BAND_PAD, inset=INSET,
              max_rows=MAX_ROWS, min_play_height=MIN_PLAY_HEIGHT):
    """由主屏**工作区**算出水带；行数按能装下的最小行数挑（最多 ``max_rows``）。

    ``count`` 是图标总数，``None``/0 时按 1 行算（只为画一条空水带）。
    工作区实在放不下（宽度不足一格，或扣掉水带后没有下坠空间）时返回 ``None``，
    由调用方决定降级成「影子模式」。
    """
    left, top, right, bottom = (int(value) for value in work)
    usable_width = (right - left) - 2 * inset
    columns = _columns(usable_width, int(cell_x))
    if columns < 1:
        return None
    wanted = max(1, int(count or 1))
    rows = min(max_rows, max(1, -(-wanted // columns)))       # 向上取整
    height = rows * int(cell_y) + 2 * pad
    while rows > 1 and (bottom - top - height) < min_play_height:
        rows -= 1                                             # 太挤：先减行，别减格子
        height = rows * int(cell_y) + 2 * pad
    if (bottom - top - height) < min_play_height:
        return None
    return Band(left + inset, bottom - height, right - inset, bottom,
                rows, columns, int(cell_x), int(cell_y))


def slots(band):
    """格心坐标（屏幕坐标），行优先、整体水平居中。数量 = ``band.capacity``。"""
    centers = []
    total = band.columns * band.cell_x
    start = band.left + (band.width - total) / 2
    for row in range(band.rows):
        y = band.top + BAND_PAD + row * band.cell_y + band.cell_y / 2
        for column in range(band.columns):
            centers.append((start + column * band.cell_x + band.cell_x / 2, y))
    return centers


def assign(items, band):
    """把图标按「原桌面从左到右、从上到下」的顺序装进格子。

    返回 ``(placed, overflow)``：``placed`` 是 ``{identity: (x, y)}``，
    ``x``/``y`` 是图标的**左上角**（Shell 的语义，也是 ``home`` 快照的语义），
    ``overflow`` 是装不下、保持原位的 identity 列表。

    两个刻意的处理：

    * 必须自己把格心减掉半个图标 —— 直接把格心当左上角写下去，图标会整体
      右/下偏 24px，最下一排还会露出水带底边；
    * 水平方向在整格里居中；垂直方向**不是在整格里居中**，而是让 52px 图标框贴在
      格子上沿，图像在框内居中。真机首列 x=14=(76−48)/2、首行 y=2=(52−48)/2，
      这两个内缩值不同。若按 ``cell_y / 2`` 居中，两行名字会越过格底 13px。
    """
    ordered = sorted(items, key=lambda item: (int(item['x']), int(item['y'])))
    centers = slots(band)
    placed = {}
    overflow = []
    for index, item in enumerate(ordered):
        if index < len(centers):
            center_x, center_y = centers[index]
            cell_top = center_y - band.cell_y / 2
            placed[item['id']] = (
                center_x - ICON / 2,
                cell_top + (ICON_BOX_H - ICON) / 2,
            )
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
    columns = max(1, _columns((right - left) - 2 * inset, CELL_X))
    return Band(left + inset, bottom - height, right - inset, bottom, 1, columns)
