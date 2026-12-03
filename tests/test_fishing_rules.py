"""钓鱼玩法的规则层单测：稀有度、窗口时长、计分、状态转移、水带几何、还原保证、写入红线。

这些测试**不需要桌面会话**：``rules`` / ``layout`` / ``stage`` 都不导入 win32 / PIL，
``LayoutSession`` 也只在方法内部才 import COM，所以沙箱里能完整跑。
唯一碰文件系统的是还原保证那两条，用的是 ``tempfile`` 里的假 journal + 纯内存假桌面。
"""
import ast
import json
import pathlib
import random
import tempfile
import unittest
import warnings

from dib.games.fishing import layout, rules, stage
from dib.shell import ARRANGE_MASK, ArrangeLocked, LayoutSession, PendingRecovery

ARENA = (0, 900, 1000, 1020)   # (left, top, right, bottom)


def make_round(now=0.0, **overrides):
    settings = rules.Settings(**overrides) if overrides else rules.SETTINGS
    round_ = rules.FishingRound(ARENA, settings, random.Random(20261202))
    round_.start(now)
    return round_


def cast(round_, now=0.0, hold=None, origin=(500, 1000), pointer=(600, 1000)):
    """按下 → 蓄满 → 松手，把状态推到 sinking。"""
    hold = rules.SETTINGS.charge_max if hold is None else hold
    round_.press(origin[0], origin[1], now)
    round_.update(now + hold)
    return round_.release(pointer[0], pointer[1], now + hold)


class RarityTests(unittest.TestCase):
    def test_extension_is_case_insensitive(self):
        self.assertEqual(rules.extension_of('报告.TXT'), '.txt')
        self.assertEqual(rules.rarity_of('报告.TXT'), 0.0)
        self.assertEqual(rules.rarity_of('备份.ZiP'), 0.2)
        self.assertEqual(rules.rarity_of('快捷方式.LnK'), 0.6)

    def test_documents_are_the_cheapest(self):
        for name in ('笔记.txt', '说明.md', '稿.rtf', '输出.log'):
            with self.subTest(name=name):
                self.assertEqual(rules.rarity_of(name), 0.0)

    def test_archives_and_installers_are_mid(self):
        for name in ('包.zip', '包.rar', '包.7z', '包.tar', '包.gz', '安装.exe', '安装.msi'):
            with self.subTest(name=name):
                self.assertEqual(rules.rarity_of(name), 0.2)

    def test_shortcuts_are_the_jumpiest(self):
        self.assertEqual(rules.rarity_of('微信.lnk'), 0.6)

    def test_directories_and_unknown_extensions_use_the_default(self):
        for name in ('我的文档', 'no_extension', '数据.xyz', '.gitignore', ''):
            with self.subTest(name=name):
                self.assertEqual(rules.rarity_of(name), rules.DEFAULT_RARITY)

    def test_a_name_containing_a_path_separator_is_not_an_extension(self):
        self.assertEqual(rules.extension_of(r'C:\Users\x\report'), '')
        self.assertEqual(rules.extension_of('归档.2024/25'), '')


class WeightTests(unittest.TestCase):
    def test_weights_are_positive_and_monotonic(self):
        values = [rules.weight_of(rarity) for rarity in (0.0, 0.2, 0.3, 0.6)]
        self.assertTrue(all(value > 0 for value in values))
        self.assertEqual(values, sorted(values))
        self.assertLess(values[0], values[-1])

    def test_zero_rarity_still_gets_a_share_of_the_draw(self):
        # 直接把 rarity 当权重会让 .txt 永远抽不到，这条守着换算公式。
        self.assertGreater(rules.weight_of(0.0), 0.0)

    def test_pick_index_is_deterministic(self):
        weights = [1.0, 1.0, 2.0]
        self.assertEqual(rules.pick_index(weights, 0.0), 0)
        self.assertEqual(rules.pick_index(weights, 0.9), 2)
        self.assertEqual(rules.pick_index([0.0, 0.0], 0.5), 0)  # 除零保护

    def test_link_shortcuts_are_drawn_more_often_than_archives(self):
        pool = [{'rarity': 0.6}, {'rarity': 0.6}, {'rarity': 0.2}, {'rarity': 0.0}]
        generator = random.Random(7)
        picks = [rules.pick_fish(pool, generator) for _ in range(2000)]
        links = sum(1 for pick in picks if pick['rarity'] == 0.6)
        docs = sum(1 for pick in picks if pick['rarity'] == 0.0)
        self.assertGreater(links, docs)

    def test_empty_pool_returns_none(self):
        self.assertIsNone(rules.pick_fish([]))


class WindowTests(unittest.TestCase):
    def test_window_follows_the_specification_numbers(self):
        self.assertEqual(rules.window_ms(0.0), 600)
        self.assertEqual(rules.window_ms(0.2), 520)
        self.assertEqual(rules.window_ms(0.6), 360)

    def test_window_never_leaves_the_legal_range(self):
        self.assertEqual(rules.window_ms(1.0), 200)
        self.assertEqual(rules.window_ms(5.0), 200)
        self.assertGreaterEqual(rules.window_ms(0.0, base_ms=250), 200)
        self.assertLessEqual(rules.window_ms(0.0, base_ms=999), 600)

    def test_rarer_fish_have_shorter_windows(self):
        self.assertLess(rules.window_ms(0.6), rules.window_ms(0.2))
        self.assertLess(rules.window_ms(0.2), rules.window_ms(0.0))


class ScoreTests(unittest.TestCase):
    def test_harder_fish_score_more(self):
        self.assertEqual(rules.score_of(0.0), 1)
        self.assertEqual(rules.score_of(0.2), 3)
        self.assertEqual(rules.score_of(0.6), 7)
        self.assertLess(rules.score_of(0.0), rules.score_of(0.6))

    def test_clock_text_is_two_digit_minutes(self):
        self.assertEqual(rules.clock_text(0), '00:00')
        self.assertEqual(rules.clock_text(180), '03:00')
        self.assertEqual(rules.clock_text(65), '01:05')


class SettingsTests(unittest.TestCase):
    def test_defaults_match_the_product_table(self):
        settings = rules.Settings()
        self.assertEqual(settings.water_height, 120)
        self.assertEqual(settings.charge_min, 0.5)
        self.assertEqual(settings.charge_max, 3.0)
        self.assertEqual(settings.struggle_segments, 3)
        self.assertEqual(settings.window_base_ms, 600)
        self.assertEqual(settings.round_seconds, 180)
        self.assertEqual(settings.basket_limit, 8)

    def test_legal_ranges_match_the_product_table(self):
        self.assertEqual(rules.LIMITS['water_height'], (80, 160))
        self.assertEqual(rules.LIMITS['struggle_segments'], (2, 5))
        self.assertEqual(rules.LIMITS['window_base_ms'], (200, 600))
        self.assertEqual(rules.LIMITS['round_seconds'], (120, 300))
        self.assertEqual(rules.LIMITS['basket_limit'], (5, 12))
        self.assertEqual(rules.LIMITS['charge_min'][0], 0.3)
        self.assertEqual(rules.LIMITS['charge_max'][1], 4.0)

    def test_out_of_range_values_are_rejected(self):
        for values in ({'water_height': 300}, {'struggle_segments': 9},
                       {'round_seconds': 60}, {'basket_limit': 99},
                       {'window_base_ms': 30}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                rules.Settings(**values)

    def test_charge_min_must_be_below_charge_max(self):
        with self.assertRaises(ValueError):
            rules.Settings(charge_min=2.0, charge_max=2.0)


class StateMachineTests(unittest.TestCase):
    def test_press_starts_charging_and_release_casts(self):
        round_ = make_round()
        self.assertEqual(round_.state, rules.READY)
        round_.press(500, 1000, 0.0)
        self.assertEqual(round_.state, rules.CHARGING)
        round_.update(1.5)
        self.assertAlmostEqual(round_.power, 0.5, places=3)
        round_.release(600, 1000, 1.5)
        self.assertEqual(round_.state, rules.SINKING)
        self.assertEqual(round_.casts, 1)
        self.assertIsNotNone(round_.hook)
        self.assertEqual(round_.hook[1], ARENA[1])  # 钩子从水面开始

    def test_release_within_cancel_radius_cancels_without_cost(self):
        round_ = make_round()
        round_.press(500, 1000, 0.0)
        round_.release(508, 1006, 2.0)      # 距离 < 20px
        self.assertEqual(round_.state, rules.READY)
        self.assertEqual(round_.casts, 0)

    def test_moving_back_into_the_origin_cancels(self):
        round_ = make_round()
        round_.press(500, 1000, 0.0)
        round_.drag(700, 1000, 0.4)         # 先离开，armed
        self.assertTrue(round_.charge_armed)
        self.assertEqual(round_.state, rules.CHARGING)
        events = round_.drag(505, 1002, 0.8)  # 再退回 20px 内
        self.assertIn('cancel', events)
        self.assertEqual(round_.state, rules.READY)
        self.assertEqual(round_.casts, 0)

    def test_a_fresh_press_does_not_instantly_cancel(self):
        # 刚按下时指针就在起点上；没有「离开过」这层判断会被自己取消掉。
        round_ = make_round()
        round_.press(500, 1000, 0.0)
        round_.drag(501, 1000, 0.01)
        self.assertEqual(round_.state, rules.CHARGING)

    def test_too_short_a_charge_is_refused(self):
        round_ = make_round()
        round_.press(500, 1000, 0.0)
        events = round_.release(800, 1000, 0.2)   # 少于 charge_min
        self.assertIn('weak', events)
        self.assertEqual(round_.state, rules.READY)
        self.assertEqual(round_.casts, 0)

    def test_cast_target_scales_with_power(self):
        weak = rules.cast_target((500, 1000), (900, 1000), 0.0, ARENA)
        strong = rules.cast_target((500, 1000), (900, 1000), 1.0, ARENA)
        self.assertLess(weak[0], strong[0])
        self.assertEqual(weak[1], ARENA[1])

    def test_cast_target_respects_direction_and_the_arena(self):
        left = rules.cast_target((500, 1000), (10, 1000), 1.0, ARENA)
        right = rules.cast_target((500, 1000), (990, 1000), 1.0, ARENA)
        self.assertLess(left[0], 500)
        self.assertGreater(right[0], 500)
        far = rules.cast_target((10, 1000), (990, 1000), 1.0, ARENA)
        self.assertLessEqual(far[0], ARENA[2])
        self.assertGreaterEqual(far[0], ARENA[0])

    def test_hook_sinks_to_the_bottom_then_waits_three_seconds(self):
        round_ = make_round()
        cast(round_, 0.0, hold=3.0)
        round_.update(3.0 + rules.SINK_SECONDS + 0.1)
        self.assertEqual(round_.state, rules.SINKING)
        self.assertAlmostEqual(round_.hook[1], ARENA[3], delta=1.0)
        # 到底之后 3 秒内还在等
        round_.update(3.0 + rules.SINK_SECONDS + 2.9)
        self.assertEqual(round_.state, rules.SINKING)
        events = round_.update(3.0 + rules.SINK_SECONDS + 3.2)
        self.assertIn('empty', events)
        self.assertEqual(round_.state, rules.READY)
        self.assertEqual(len(round_.basket), 0)

    def test_bite_schedules_one_window_per_segment(self):
        round_ = make_round()
        round_ = self.through_to_struggle(round_, rarity=0.2, now=0.0)
        self.assertEqual(len(round_.windows), 3)
        durations = [close - opened for opened, close in round_.windows]
        for duration in durations:
            self.assertAlmostEqual(duration, 0.52, places=3)
        # 窗口互不重叠，并且第一段从咬钩那一刻开始
        self.assertAlmostEqual(round_.windows[0][0], 0.0, places=6)
        for first, second in zip(round_.windows, round_.windows[1:]):
            self.assertLessEqual(first[1], second[0] + 1e-9)

    def test_rarer_fish_get_shorter_windows(self):
        fast = self.through_to_struggle(make_round(), rarity=0.6)
        slow = self.through_to_struggle(make_round(), rarity=0.0)
        self.assertLess(fast.windows[0][1] - fast.windows[0][0],
                        slow.windows[0][1] - slow.windows[0][0])

    def test_three_passes_catch_the_fish(self):
        round_ = make_round()
        round_ = self.through_to_struggle(round_, rarity=0.2, now=0.0)
        window = round_.windows[0][1] - round_.windows[0][0]
        round_.press(300, 950, 0.05)                       # 第 1 段
        round_.press(300, 950, window + 0.05)              # 第 2 段
        events = round_.press(300, 950, window * 2 + 0.05)  # 第 3 段
        self.assertIn('catch', events)
        self.assertEqual(round_.state, rules.READY)
        self.assertEqual(len(round_.basket), 1)
        self.assertEqual(round_.score, rules.score_of(0.2))
        self.assertEqual(round_.catches, 1)
        self.assertIsNotNone(round_.highlight)
        self.assertAlmostEqual(round_.highlight['until'] - (window * 2 + 0.05),
                               rules.HIGHLIGHT_SECONDS, places=6)

    def test_missing_a_window_loses_the_fish_and_keeps_the_basket(self):
        # F-02：第二段窗口没点 → 脱钩、鱼篓不变、回到待抛竿。
        round_ = make_round()
        round_ = self.through_to_struggle(round_, rarity=0.2, now=0.0)
        window = round_.windows[0][1] - round_.windows[0][0]
        round_.press(300, 950, 0.05)                       # 第 1 段过
        self.assertEqual(round_.segment, 1)
        events = round_.update(window * 2 + 0.01)          # 第 2 段窗口过期
        self.assertIn('miss', events)
        self.assertEqual(round_.state, rules.READY)
        self.assertEqual(len(round_.basket), 0)
        self.assertEqual(round_.misses, 1)
        self.assertIsNone(round_.hook)

    def test_mashing_one_window_settles_it_only_once(self):
        # F-04：同一段内连点 10 次，只结算一次，段数不因连点跳过。
        round_ = make_round()
        round_ = self.through_to_struggle(round_, rarity=0.0, now=0.0)  # 600ms 窗口
        for _ in range(10):
            round_.press(300, 950, 0.02)     # 全部落在第 1 段窗口内
        self.assertEqual(round_.segment, 1)
        self.assertEqual(len(round_.basket), 0)
        self.assertEqual(round_.state, rules.STRUGGLE)

    def test_a_click_before_the_window_opens_is_ignored(self):
        round_ = make_round()
        round_ = self.through_to_struggle(round_, rarity=0.0, now=0.0)
        round_.press(300, 950, -0.01)        # 咬钩之前：没有窗口，忽略
        self.assertEqual(round_.segment, 0)
        round_.press(300, 950, 0.05)         # 第 1 段窗口内：通过
        self.assertEqual(round_.segment, 1)

    def test_basket_limit_closes_the_round(self):
        round_ = make_round(basket_limit=5)
        window = 0.6                     # rarity 0.0 → 600ms
        base = 0.0
        for index in range(5):
            self.through_to_struggle(round_, rarity=0.0, now=base)
            for segment in range(3):
                round_.press(300, 950, base + segment * window + 0.05)
            if index < 4:
                self.assertEqual(round_.state, rules.READY)
            base += 2.0
        self.assertTrue(round_.finished)
        self.assertEqual(round_.state, rules.CLOSED)
        self.assertEqual(len(round_.basket), 5)

    def test_round_ends_on_time(self):
        round_ = make_round()
        round_.update(rules.SETTINGS.round_seconds + 1)
        self.assertTrue(round_.finished)
        self.assertEqual(round_.state, rules.CLOSED)
        self.assertEqual(round_.press(10, 10, rules.SETTINGS.round_seconds + 2), ())

    def test_view_reports_the_clock_and_the_basket(self):
        round_ = make_round()
        view = round_.view(60.0)
        self.assertEqual(view['clock'], '02:00')
        self.assertEqual(view['basket'], 0)
        self.assertEqual(view['limit'], rules.SETTINGS.basket_limit)
        self.assertFalse(view['finished'])

    def test_settlement_text_covers_both_outcomes(self):
        empty = rules.settlement_lines([], 0, 4, 0)
        self.assertTrue(empty and all(line for line in empty))
        caught = rules.settlement_lines([{'rarity': 0.2, 'tier': '银鳞鱼', 'extension': '.zip'}], 3, 4, 1)
        self.assertTrue(caught and all(line for line in caught))
        self.assertIn('1', caught[0])

    def test_esc_cancels_charging_and_drops_the_fish(self):
        # F-03 前半段：蓄力中按 Esc 属于「取消」，不消耗、不抛竿。
        round_ = make_round()
        round_.press(500, 1000, 0.0)
        events = round_.cancel(1.0)
        self.assertIn('cancel', events)
        self.assertEqual(round_.state, rules.READY)
        self.assertEqual(round_.casts, 0)
        self.assertIsNone(round_.hook)

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def through_to_struggle(round_, rarity=0.2, now=0.0):
        """把状态推到挣扎，并让钩子咬上一条指定稀有度的鱼（窗口从 ``now`` 起算）。"""
        round_.press(500, 1000, now)
        round_.update(now + 1.0)
        round_.release(600, 1000, now + 1.0)   # 1 秒蓄力 → sinking
        round_.hook = (400.0, 960.0)
        round_.bite({'identity': 'C:/demo.zip', 'name': 'demo.zip', 'extension': '.zip',
                     'rarity': rarity, 'tier': '银鳞鱼', 'rect': (380, 900, 420, 990)}, now)
        return round_


def make_band(rows=2, columns=25, cell_x=layout.CELL_X, cell_y=layout.CELL_Y):
    """测试用的水带：1920 宽主屏底部，格子用 Explorer 的 76×100。"""
    height = rows * cell_y + 2 * layout.BAND_PAD
    return layout.Band(0, 1044 - height, 1920, 1044, rows, columns, cell_x, cell_y)


def make_items(count, base='f', cell_x=76, cell_y=100, columns=8):
    return [{'id': f'{base}{index}', 'name': f'{base}{index}.txt',
             'x': (index % columns) * cell_x, 'y': (index // columns) * cell_y}
            for index in range(count)]


class LayoutTests(unittest.TestCase):
    """水带行数、格心位置、装不下时的降级方向。"""

    def test_rows_follow_the_icon_count(self):
        # 1920 宽、两侧各留 8 → 可用 1904，按 76 一格能放 25 列；48 个图标 → 2 行。
        band = layout.plan_band((0, 0, 1920, 1044), 48)
        self.assertEqual((band.rows, band.columns), (2, 25))
        self.assertEqual((band.cell_x, band.cell_y), (layout.CELL_X, layout.CELL_Y))
        self.assertEqual(band.height, 2 * layout.CELL_Y + 2 * layout.BAND_PAD)

    def test_three_rows_are_used_when_two_are_not_enough(self):
        band = layout.plan_band((0, 0, 1920, 1044), 100)
        self.assertEqual(band.rows, 3)
        self.assertEqual(band.height, 3 * layout.CELL_Y + 2 * layout.BAND_PAD)

    def test_slots_are_centred_and_row_major(self):
        band = make_band(rows=1, columns=4)
        centers = layout.slots(band)
        self.assertEqual(len(centers), 4)
        first_row = [round(center[0]) for center in centers]
        self.assertEqual(first_row[1] - first_row[0], layout.CELL_X)
        # 整行居中：左右留白相等
        self.assertAlmostEqual(first_row[0] - band.left, band.right - first_row[-1], delta=1)
        self.assertTrue(all(band.top < center[1] < band.bottom for center in centers))

    def test_capacity_overflow_keeps_the_rest_on_the_desktop(self):
        band = make_band(rows=1, columns=3)
        placed, overflow = layout.assign(make_items(5), band)
        self.assertEqual(len(placed), 3)
        self.assertEqual(len(overflow), 2)

    def test_assign_follows_the_desktop_reading_order(self):
        band = make_band(rows=1, columns=3)
        items = [{'id': 'right', 'name': 'a', 'x': 500, 'y': 0},
                 {'id': 'left', 'name': 'b', 'x': 10, 'y': 0},
                 {'id': 'middle', 'name': 'c', 'x': 200, 'y': 0}]
        placed, overflow = layout.assign(items, band)
        self.assertEqual(overflow, [])
        self.assertLess(placed['left'][0], placed['middle'][0])
        self.assertLess(placed['middle'][0], placed['right'][0])

    def test_too_small_work_area_is_rejected(self):
        self.assertIsNone(layout.plan_band((0, 0, 40, 1044), 10))
        # 高度不够：水带之外没有下坠空间
        self.assertIsNone(layout.plan_band((0, 0, 1920, 120), 10))

    def test_assigned_icons_sit_inside_the_band_body(self):
        # assign 输出的是**左上角**，所以整块 48×48 的图标本体都要在水带里：
        # 直接写格心的话最下一排会露出水带底边 4px，看起来就是「没进水里」。
        band = make_band(rows=2, columns=25)
        placed, overflow = layout.assign(make_items(48), band)
        self.assertEqual(overflow, [])
        for x, y in placed.values():
            self.assertTrue(band.contains(x, y))
            self.assertLessEqual(x + layout.ICON, band.right)
            self.assertLessEqual(y + layout.ICON, band.bottom)

    def test_fallback_band_only_exists_for_a_tiny_work_area(self):
        # 正常工作区不劳 fallback 出手；远程会话那种极窄工作区才用得上。
        self.assertIsNone(layout.fallback_band((0, 0, 60, 400)))
        band = layout.fallback_band((0, 0, 800, 400))
        self.assertIsNotNone(band)
        self.assertEqual((band.rows, band.height), (1, layout.FALLBACK_HEIGHT))
        self.assertTrue(band.contains(band.left + 1, band.top + 1))


class GridSpacingRedLineTests(unittest.TestCase):
    """格子、标签占位与浮动振幅必须一起满足几何约束。

    真机实测（96 DPI / 48px 图标）：格子 76×100，图标框 76×52，标签单行 19px、
    最多两行 36px，图标框与标签间隔 1px。因此真实占高是 52+1+36=89px，净空 11px。
    这条同时钉住格子不能缩、垂直不能按整格居中、振幅不能放大。
    """

    MIN_ROW_GAP = 10        # 100 − 89；两行各浮 5px 后仍剩 1px
    MIN_COLUMN_GAP = 20     # 76 − 48；标签按整格宽换行，因此横向抖动必须为 0

    @staticmethod
    def label_bottom(icon_top):
        # GetItemPosition 报的是 48px 图像左上角；图标框比图像上下各多 2px。
        return icon_top - 2 + layout.ICON_BOX_H + layout.LABEL_GAP + layout.LABEL_TWO_LINE_HEIGHT

    def test_the_default_cell_reserves_room_for_the_label(self):
        self.assertEqual(layout.REQUIRED_CELL_Y, 89)
        self.assertGreaterEqual(layout.reserved_row_gap(layout.CELL_Y), self.MIN_ROW_GAP)
        self.assertGreaterEqual(layout.CELL_X - layout.ICON, self.MIN_COLUMN_GAP)

    def test_assign_puts_each_label_inside_its_own_cell(self):
        band = layout.plan_band((0, 0, 1920, 1032), 48)
        placed, overflow = layout.assign(make_items(48), band)
        self.assertEqual(overflow, [])
        rows = sorted({y for _x, y in placed.values()})
        self.assertEqual(rows, [818, 918])
        for row, y in enumerate(rows):
            cell_top = band.top + layout.BAND_PAD + row * band.cell_y
            self.assertLessEqual(self.label_bottom(y), cell_top + band.cell_y,
                                 '名字越过本格，会压到下一行图标')

    def test_centering_in_the_whole_cell_is_rejected(self):
        """正控：旧实现按整格居中，首行 y=842、标签底=929，越过格底 916 共 13px。"""
        band = layout.plan_band((0, 0, 1920, 1032), 48)
        wrong_y = band.top + layout.BAND_PAD + band.cell_y / 2 - layout.ICON / 2
        self.assertEqual(wrong_y, 842)
        cell_bottom = band.top + layout.BAND_PAD + band.cell_y
        self.assertEqual(self.label_bottom(wrong_y) - cell_bottom, 13)
        placed, _overflow = layout.assign(make_items(48), band)
        first_y = min(y for _x, y in placed.values())
        self.assertLessEqual(self.label_bottom(first_y),
                             band.top + layout.BAND_PAD + band.cell_y)

    def test_a_planned_band_keeps_the_gaps(self):
        band = layout.plan_band((0, 0, 1920, 1032), 48)
        placed, overflow = layout.assign(make_items(48), band)
        self.assertEqual(overflow, [])
        rows = sorted({y for _x, y in placed.values()})
        columns = sorted({x for x, _y in placed.values()})
        for earlier, later in zip(rows, rows[1:]):
            self.assertGreaterEqual(later - earlier, layout.CELL_Y)
        for earlier, later in zip(columns, columns[1:]):
            self.assertGreaterEqual((later - earlier) - layout.ICON, self.MIN_COLUMN_GAP)

    def test_a_smaller_cell_is_refused_by_this_red_line(self):
        """正控：56 行距的净空为负，几何约束必须判失败。"""
        self.assertLess(layout.reserved_row_gap(56), self.MIN_ROW_GAP)
        self.assertLess(56 - layout.ICON_BOX_H - layout.LABEL_GAP - layout.LABEL_TWO_LINE_HEIGHT, 0)
        self.assertLess(56 - layout.ICON, self.MIN_COLUMN_GAP)

    def test_measure_reads_the_desktop_pitch(self):
        self.assertEqual(layout.measure(make_items(48, columns=25)), (76, 100))
        scaled = [{'id': str(index), 'x': (index % 20) * 95, 'y': (index // 20) * 125}
                  for index in range(60)]
        self.assertEqual(layout.measure(scaled), (95, 125))

    def test_measure_falls_back_when_there_is_not_enough_to_measure(self):
        column = [{'id': str(index), 'x': 14, 'y': index * 137} for index in range(10)]
        self.assertEqual(layout.measure(column), (layout.CELL_X, 137))
        self.assertEqual(layout.measure([]), (layout.CELL_X, layout.CELL_Y))
        two_icons = [{'id': 'a', 'x': 10, 'y': 10}, {'id': 'b', 'x': 90, 'y': 110}]
        self.assertEqual(layout.measure(two_icons), (layout.CELL_X, layout.CELL_Y))

    def test_the_fallback_is_the_explorer_spacing_not_the_hardcoded_100(self):
        """150% DPI：Explorer 的格子约 114×150，回退不能退回 76×100。

        只有 1 列 4 个图标时 x 一个差都算不出来（``_pitch`` 要求 3 个不同取值），
        过去的实现在这里拿到 100px 的行距 —— 而「图标 + 两行名字」要 89px，
        在 150% 桌面上两行标签就会叠在一起。
        """
        column = [{'id': f'f{index}', 'x': 14, 'y': index * 150} for index in range(4)]
        self.assertEqual(layout.measure(column, fallback=(114, 150)), (114, 150))
        self.assertNotIn(layout.CELL_Y, layout.measure(column, fallback=(114, 150)))
        # 1-2 个图标时 x/y 都量不出来，两个维度都必须用传进来的回退值。
        two_icons = [{'id': 'a', 'x': 10, 'y': 10}, {'id': 'b', 'x': 124, 'y': 160}]
        self.assertEqual(layout.measure(two_icons, fallback=(114, 150)), (114, 150))
        # 量得出来的时候仍然以实测为准，回退不参与。
        self.assertEqual(layout.measure(make_items(48), fallback=(114, 150)), (76, 100))

    def test_a_150_percent_desktop_keeps_two_line_labels_clear_of_the_next_row(self):
        """150% DPI 的净空：150 的行距里给 89px 的内容留出 61px。"""
        self.assertEqual(layout.reserved_row_gap(150), 150 - 89)
        self.assertGreater(layout.reserved_row_gap(150), layout.reserved_row_gap(layout.CELL_Y))
        band = layout.plan_band((0, 0, 1920, 1044), 48, cell_x=114, cell_y=150)
        self.assertEqual((band.cell_x, band.cell_y), (114, 150))
        placed, overflow = layout.assign(make_items(48), band)
        self.assertEqual(overflow, [])
        rows = sorted({y for _x, y in placed.values()})
        self.assertGreaterEqual(len(rows), 2)
        for upper, lower in zip(rows, rows[1:]):
            self.assertLess(self.label_bottom(upper), lower,
                            '上一行的名字压进了下一行的图标')

    def test_a_scaled_desktop_also_gets_a_big_enough_band(self):
        cell_x, cell_y = 95, 125
        band = layout.plan_band((0, 0, 1920, 1032), 48, cell_x=cell_x, cell_y=cell_y)
        self.assertEqual((band.cell_x, band.cell_y), (cell_x, cell_y))
        self.assertGreaterEqual(band.columns, 1)
        self.assertGreaterEqual(layout.reserved_row_gap(band.cell_y), self.MIN_ROW_GAP)

    def test_a_real_desktop_has_enough_room_left_for_the_hook(self):
        work = (0, 0, 1920, 1032)
        band = layout.plan_band(work, 48)
        self.assertLessEqual(band.rows, layout.MAX_ROWS)
        self.assertGreaterEqual(band.capacity, 48)
        play_height = band.top - work[1]
        self.assertGreater(play_height, 500, f'钩子只剩 {play_height}px 下坠空间')

    def test_the_float_fits_inside_the_reserved_space(self):
        reserved = layout.reserved_row_gap(layout.CELL_Y)
        self.assertEqual(reserved, 11)
        self.assertLessEqual(2 * max(stage.FLOAT_AMPLITUDE), reserved,
                             '振幅太大，相向浮动时会压住下一行的图标')

    def test_the_side_jitter_leaves_room_for_the_label_width(self):
        self.assertEqual(stage.SIDE_JITTER, 0.0)
        self.assertLessEqual(2 * stage.SIDE_JITTER, layout.CELL_X - 76)


class StageTests(unittest.TestCase):
    """图标动画状态机：能不能进水、能不能回原位、Tab 能不能一秒复位。"""

    def build(self, count=3, degraded=False):
        band = make_band(rows=1, columns=8)
        return stage.build_stage(make_items(count), band, degraded=degraded,
                                 rng=random.Random(7))

    def test_nameless_icons_are_skipped(self):
        band = make_band(rows=1, columns=8)
        items = [{'id': 'a', 'name': 'x.zip', 'x': 0, 'y': 0},
                 {'id': 'b', 'name': '', 'x': 100, 'y': 0}]
        result = stage.build_stage(items, band, rng=random.Random(1))
        self.assertEqual([fish.identity for fish in result.fishes], ['a'])
        with self.assertRaises(RuntimeError):
            stage.build_stage([{'id': 'b', 'name': '', 'x': 0, 'y': 0}], band)

    def test_enter_puts_every_icon_on_its_slot(self):
        pool = self.build()
        pool.enter(0.0)
        positions = pool.positions()
        for fish in pool.fishes:
            self.assertAlmostEqual(positions[fish.identity][0], fish.slot_x, delta=0.001)
            self.assertAlmostEqual(positions[fish.identity][1], fish.slot_y, delta=0.001)

    def test_float_stays_close_to_the_slot(self):
        pool = self.build()
        pool.enter(0.0)
        for now in (0.0, 0.4, 1.3, 2.7):
            pool.update(now)
            for fish in pool.fishes:
                self.assertLessEqual(abs(fish.y - fish.slot_y), fish.amplitude + 1e-6)
                self.assertLessEqual(abs(fish.x - fish.slot_x), stage.SIDE_JITTER + 1e-6)

    def test_catch_drags_the_icon_to_the_hook(self):
        pool = self.build()
        pool.enter(0.0)
        fish = pool.fishes[0]
        hook = (700.0, 980.0)
        pool.catch(fish.identity, 0.0)
        pool.update(stage.HOOK_SECONDS, hook)
        self.assertAlmostEqual(fish.x, hook[0], delta=0.5)
        self.assertAlmostEqual(fish.y, hook[1], delta=0.5)

    def test_landed_icon_goes_back_to_its_snapshot_position(self):
        pool = self.build()
        pool.enter(0.0)
        fish = pool.fishes[0]
        home = (fish.home_x, fish.home_y)
        pool.catch(fish.identity, 0.0)
        pool.update(stage.HOOK_SECONDS, (700.0, 980.0))
        pool.land(fish.identity, 0.4, (700.0, 980.0))
        pool.send_home(fish.identity, 1.4)
        pool.update(1.4 + stage.HOME_SECONDS + 0.01)
        self.assertEqual(fish.state, stage.GONE)
        self.assertAlmostEqual(fish.x, home[0], delta=0.001)
        self.assertAlmostEqual(fish.y, home[1], delta=0.001)
        self.assertNotIn(fish.identity, pool.positions())

    def test_released_icon_shakes_then_returns_to_its_slot(self):
        pool = self.build()
        pool.enter(0.0)
        fish = pool.fishes[0]
        pool.catch(fish.identity, 0.0)
        pool.update(stage.HOOK_SECONDS, (700.0, 980.0))
        pool.release(fish.identity, 0.5)
        self.assertEqual(fish.state, stage.SHAKE)
        # 取抖动波形的 1/12 周期：sin(3π) 恰好过零，选那个点测不出抖动
        pool.update(0.5 + stage.SHAKE_SECONDS * 0.0833)
        self.assertGreater(abs(fish.x - fish.slot_x), 1.0)
        pool.update(0.5 + stage.SHAKE_SECONDS + 0.01)
        self.assertEqual(fish.state, stage.FLOAT)

    def test_suspend_snaps_every_icon_home(self):
        pool = self.build()
        pool.enter(0.0)
        pool.update(1.0)
        pool.suspended = True
        positions = pool.update(1.1)
        for fish in pool.fishes:
            self.assertAlmostEqual(positions[fish.identity][0], fish.home_x, delta=0.001)
            self.assertAlmostEqual(positions[fish.identity][1], fish.home_y, delta=0.001)
        pool.suspended = False
        pool.update(1.2)
        # 恢复后重新回到「格心附近浮动」，而不是留在原位
        fish = pool.fishes[0]
        self.assertLessEqual(abs(fish.y - fish.slot_y), fish.amplitude + 1e-6)

    def test_suspend_never_moves_an_icon_that_already_went_home(self):
        pool = self.build()
        pool.enter(0.0)
        fish = pool.fishes[0]
        pool.send_home(fish.identity, 0.0)
        pool.update(stage.HOME_SECONDS + 0.01)
        self.assertEqual(fish.state, stage.GONE)
        pool.suspended = True
        pool.update(2.0)
        self.assertEqual(fish.state, stage.GONE)

    def test_end_of_round_sends_everything_home(self):
        pool = self.build(4)
        pool.enter(0.0)
        pool.send_home_all(0.0)
        positions = pool.update(stage.EXIT_SECONDS + 0.01)
        self.assertEqual(positions, {})
        self.assertTrue(pool.settled)
        for fish in pool.fishes:
            self.assertEqual(fish.state, stage.GONE)

    def test_degraded_stage_never_asks_to_write(self):
        pool = self.build(count=3, degraded=True)
        pool.enter(0.0)
        self.assertEqual(pool.update(0.0), {})
        self.assertEqual(pool.positions(), {})
        pool.catch(pool.fishes[0].identity, 0.0)
        self.assertEqual(pool.update(0.2, (10.0, 10.0)), {})

    def test_fish_at_uses_the_current_position(self):
        pool = self.build()
        pool.enter(0.0)
        fish = pool.fishes[0]
        pool.update(0.0)
        # 命中判定以图标**本体中心**为准（x/y 是左上角）：玩家瞄准看到的那块图标。
        center = (fish.x + fish.size / 2, fish.y + fish.size / 2)
        self.assertIs(pool.fish_at(center[0], center[1], pad=4), fish)
        self.assertIsNone(pool.fish_at(center[0] + 400, center[1], pad=4))
        pool.catch(fish.identity, 0.0)
        pool.update(0.2)
        # 已经飞到钩子上的那条不再算「水里的鱼」
        self.assertIsNone(pool.fish_at(fish.slot_x, fish.slot_y, pad=4))


class FakeDesktop:
    """纯内存桌面：只实现 ``LayoutSession`` 用到的那几个接口，一个 COM 都不碰。

    它的价值在于能把「搬走 → 还原」两次真实写坐标都记下来（``calls``），
    于是可以断言「确实搬出去几百像素」而不是「什么都没发生也照样通过」。

    ``arrange_locked=True`` 用来模拟被第三方桌面工具锁住视图标志的机器：
    ``set_flags()`` 收不到效果，``get_flags()`` 永远返回 ARRANGE 位。
    ``flags_error=True`` 模拟「写标志直接报错」（组策略/安全软件拦 COM 调用）：
    ``set_flags()`` 抛 ``OSError``，并且**一个位都不改**。
    """

    def __init__(self, count=45, flags=0x00200000, geometry=(0, 0, 1920, 1080, 1),
                 arrange_locked=False, flags_error=False):
        self.flags = flags
        self.arrange_locked = arrange_locked
        self.flags_error = flags_error
        self.geometry = tuple(geometry)
        self.order = [f'C:/演示/图标{index:02d}.txt' for index in range(count)]
        # 模仿真实桌面：10 列网格，左上角起，行距 96。
        self.positions = {identity: (100 + (index % 10) * 96, 40 + (index // 10) * 96)
                          for index, identity in enumerate(self.order)}
        self.calls = []

    def items(self):
        return [{'id': identity, 'x': self.positions[identity][0], 'y': self.positions[identity][1]}
                for identity in self.order]

    def get_flags(self):
        return self.flags | (ARRANGE_MASK if self.arrange_locked else 0)

    def set_flags(self, mask, value):
        if self.flags_error:
            raise OSError('IFolderView2::SetCurrentFolderFlags 被拒绝')
        if self.arrange_locked:
            return                      # 锁住了：写不进去
        self.flags = (self.flags & ~mask) | (value & mask)

    def get_geometry(self):
        return self.geometry

    def move(self, positions):
        self.calls.append(dict(positions))
        for identity, point in positions.items():
            self.positions[identity] = (int(point[0]), int(point[1]))


class RestoreGuaranteeTests(unittest.TestCase):
    """C 方案的**唯一**安全保证：搬得再远，``restore()`` 也要逐字还原。

    ``place()`` 取消了 ``apply()`` 那道 ``-4 ≤ dx ≤ 4`` 的位移安全区，所以
    「位移不会太大」这个前提已经不存在了，剩下的只有这一条：还原一定成功、
    一定精确。这里用纯内存假桌面把这条保证钉死 —— 它不依赖有没有真实桌面。
    """

    COUNT = 45

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.journal = pathlib.Path(directory.name) / 'layout.json'

    def move_into_the_band(self):
        """开局：快照 45 个图标 → 一次 place 全部搬进底部水带。"""
        self.desktop = FakeDesktop(self.COUNT)
        self.before = self.desktop.items()
        session = LayoutSession(self.desktop, self.journal)
        items = session.begin(overlay_only=False)
        band = layout.plan_band((0, 0, 1920, 1080), self.COUNT)
        placed, overflow = layout.assign(
            [dict(item, name=f'图标{index}.txt') for index, item in enumerate(items)], band)
        self.assertEqual(overflow, [])
        session.place(placed)
        return session, band

    def test_a_full_band_of_icons_restores_byte_for_byte(self):
        session, band = self.move_into_the_band()
        # 前提：真的搬进去几百像素、而且整块图标都落在水带里。
        for item in self.before:
            x, y = self.desktop.positions[item['id']]
            self.assertTrue(band.contains(x, y), f'{item["id"]} 没进水带')
            self.assertGreater(abs(y - item['y']), 100, '位移太小，这条测试就没意义了')
            self.assertLessEqual(y + layout.ICON, band.bottom)

        result = session.restore()

        self.assertEqual(result, {'success': True, 'restored': self.COUNT, 'missing': 0})
        self.assertEqual(self.desktop.items(), self.before)   # 坐标与顺序逐项相同
        self.assertEqual(self.desktop.flags, 0x00200000)      # 排列设置也还回去了
        journal = json.loads(self.journal.read_text(encoding='utf-8'))
        self.assertFalse(journal['active'])

    def test_the_restore_call_really_carried_every_icon_home(self):
        session, _band = self.move_into_the_band()
        session.restore()
        last = self.desktop.calls[-1]
        self.assertEqual(set(last), {item['id'] for item in self.before})
        self.assertEqual(last, {item['id']: (item['x'], item['y']) for item in self.before})

    def test_a_second_restore_is_a_no_op(self):
        session, _band = self.move_into_the_band()
        session.restore()
        writes = len(self.desktop.calls)
        self.assertEqual(session.restore(), {'success': True, 'restored': 0, 'missing': 0})
        self.assertEqual(len(self.desktop.calls), writes)

    def test_a_resolution_change_mid_round_keeps_the_snapshot(self):
        """搬到一半分辨率变了：既不误标「已还原」，也不丢快照。"""
        session, band = self.move_into_the_band()
        desktop = self.desktop
        desktop.geometry = (0, 0, 1280, 720, 1)      # 玩家把显示器拔了 / 改了缩放
        nudged = {identity: (x, y - 24) for identity, (x, y) in desktop.positions.items()}

        with self.assertRaises(PendingRecovery):
            session.place(nudged)
        with self.assertRaises(PendingRecovery):
            session.restore()

        journal = json.loads(self.journal.read_text(encoding='utf-8'))
        self.assertTrue(journal['active'], '快照被误标成已还原，玩家就再也回不去了')
        self.assertNotIn('restored_at', journal)
        self.assertEqual(journal['items'], self.before)
        self.assertTrue(session.snapshot['active'])
        self.assertEqual(len(session.last), self.COUNT)

    def test_unknown_identities_are_ignored(self):
        """桌面上新出现的东西（新建文件、插U盘）不在快照里，绝不能被写坐标。"""
        session, _band = self.move_into_the_band()
        writes = len(self.desktop.calls)
        self.assertEqual(session.place({'C:/后来才有的东西.txt': (10, 10)}), 0)
        self.assertEqual(len(self.desktop.calls), writes)


class ArrangeLockedTests(unittest.TestCase):
    """「关得掉排列就正常玩，关不掉才降级」—— 钓鱼宿主的降级判断全靠这条语义。

    背景：**Windows 默认开着「将图标与网格对齐」**。早先的写法是「读到 arrange
    就降级」，结果这个玩法对绝大多数用户压根不会出现；而台球一直靠
    `begin()` 里的 `set_flags(ARRANGE_MASK, 0)` 正常跑。所以：
    能关 → ``overlay_only=False`` 正常玩；关不掉 → 抛 ``ArrangeLocked`` 才降级。
    """

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.journal = pathlib.Path(directory.name) / 'layout.json'

    def test_flags_that_can_be_cleared_do_not_degrade(self):
        desktop = FakeDesktop(6, flags=ARRANGE_MASK)      # 桌面开着对齐到网格
        session = LayoutSession(desktop, self.journal)
        items = session.begin(overlay_only=False)         # 不该抛

        self.assertEqual(len(items), 6)
        self.assertFalse(desktop.get_flags() & ARRANGE_MASK, '排列位应该被临时关掉')
        self.assertEqual(session.place({'C:/演示/图标00.txt': (10, 900)}), 1)

        session.restore()
        self.assertTrue(desktop.get_flags() & ARRANGE_MASK, '退出后排列位必须原样写回')
        self.assertEqual(desktop.flags, ARRANGE_MASK)

    def test_locked_flags_raise_a_specific_error(self):
        """锁住的机器必须抛 ``ArrangeLocked``，宿主才能精确地降级而不是一律失败。"""
        desktop = FakeDesktop(6, flags=ARRANGE_MASK, arrange_locked=True)
        session = LayoutSession(desktop, self.journal)
        with self.assertRaises(ArrangeLocked):
            session.begin(overlay_only=False)
        # 台球（dib/ui.py）只捕 RuntimeError：新类型必须是它的子类，否则会改变台球行为。
        self.assertTrue(issubclass(ArrangeLocked, RuntimeError))

    def test_a_locked_desktop_never_writes_coordinates(self):
        desktop = FakeDesktop(6, flags=ARRANGE_MASK, arrange_locked=True)
        session = LayoutSession(desktop, self.journal)
        with self.assertRaises(ArrangeLocked):
            session.begin(overlay_only=False)
        # 半途失败时坐标一个都没动过，所以连「搬回原位」的那次 move 都不该发生：
        # 真机上那种写入会被 Shell 吸回，反而让 restore() 误报「桌面未恢复」。
        self.assertEqual(desktop.calls, [], '关不掉排列时一个坐标都不许写')

    def test_abandon_is_refused_once_coordinates_were_written(self):
        """写过坐标就不许「放弃」—— 那等于把桌面留在水里。"""
        desktop = FakeDesktop(6, flags=0)
        session = LayoutSession(desktop, self.journal)
        session.begin(overlay_only=False)
        session.place({'C:/演示/图标00.txt': (10, 900)})
        with self.assertRaises(RuntimeError):
            session.abandon()
        self.assertTrue(json.loads(self.journal.read_text(encoding='utf-8'))['active'])
        session.restore()
        self.assertFalse(json.loads(self.journal.read_text(encoding='utf-8'))['active'])

    def test_a_failed_begin_leaves_no_active_journal(self):
        """降级要能就地重开 overlay_only 会话，所以失败的 begin 不能留 active journal。"""
        desktop = FakeDesktop(6, flags=ARRANGE_MASK, arrange_locked=True)
        session = LayoutSession(desktop, self.journal)
        with self.assertRaises(ArrangeLocked):
            session.begin(overlay_only=False)
        self.assertFalse(json.loads(self.journal.read_text(encoding='utf-8'))['active'])

        session = LayoutSession(desktop, self.journal)
        items = session.begin(overlay_only=True)          # 就地降级：不该被残留卡住
        self.assertEqual(len(items), 6)
        self.assertEqual(session.restore(), {'success': True, 'restored': 0, 'missing': 0})


class FlagsRestoreTests(unittest.TestCase):
    """**视图标志必须原样还原** —— 这是「先乐观关排列」这个决定的全部前提。

    改动之后，每个用户的「对齐到网格」都会在游戏期间被关一次。它可接受的唯一
    理由是「正常退出、进程被杀（看门狗）、标志写失败这三种情况下都能原样写回」。
    人工实测能证明「现在是对的」，证明不了「以后不会坏」，所以这里用假桌面钉死。
    """

    # 本机真实值：0x20=FWF_DESKTOP、0x2000/0x400000/0x40000000 是 Explorer 自己的位，
    # 0x4=SNAPTOGRID（Windows 默认开着），0x1=AUTOARRANGE（默认关着）。
    REAL_FLAGS = 0x40200224

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.journal = pathlib.Path(directory.name) / 'layout.json'

    def test_restore_writes_the_exact_original_flags_back(self):
        desktop = FakeDesktop(6, flags=self.REAL_FLAGS)
        session = LayoutSession(desktop, self.journal)
        session.begin(overlay_only=False)
        self.assertEqual(desktop.get_flags(), self.REAL_FLAGS & ~ARRANGE_MASK,
                         '玩的时候排列位应该是关的')

        session.restore()

        self.assertEqual(desktop.get_flags(), self.REAL_FLAGS,
                         '关掉的位必须一位不差地写回去')
        journal = json.loads(self.journal.read_text(encoding='utf-8'))
        self.assertEqual(journal['flags'], self.REAL_FLAGS)
        self.assertFalse(journal['active'])

    def test_the_watchdog_restores_flags_too(self):
        """``taskkill /F`` 场景：进程内的 restore 没机会跑，只剩看门狗读 journal 还原。

        看门狗做的就是「新建一个 LayoutSession，对着同一份 journal 调 restore()」，
        所以这里用假桌面如实模拟，不需要真去杀进程。
        """
        desktop = FakeDesktop(6, flags=self.REAL_FLAGS)
        before = desktop.items()
        parent = LayoutSession(desktop, self.journal)
        parent.begin(overlay_only=False)
        parent.place({item['id']: (item['x'], item['y'] + 600) for item in before})
        self.assertEqual(desktop.get_flags(), self.REAL_FLAGS & ~ARRANGE_MASK)
        self.assertNotEqual(desktop.items(), before, '前置条件：真搬过')

        # 父进程「被杀」：不调 parent.restore()，直接由新实例按 journal 还原。
        watchdog = LayoutSession(desktop, self.journal)
        result = watchdog.restore()

        self.assertEqual(result, {'success': True, 'restored': 6, 'missing': 0})
        self.assertEqual(desktop.items(), before, '坐标与顺序都要逐项还原')
        self.assertEqual(desktop.get_flags(), self.REAL_FLAGS, '看门狗也必须写回视图标志')
        self.assertFalse(json.loads(self.journal.read_text(encoding='utf-8'))['active'])

    def test_a_flags_write_failure_rolls_back_completely(self):
        """``set_flags`` 直接报错时：抛错、标志一位不动、不写坐标、journal 不留 active。"""
        desktop = FakeDesktop(6, flags=self.REAL_FLAGS, flags_error=True)
        session = LayoutSession(desktop, self.journal)

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            with self.assertRaises(OSError):
                session.begin(overlay_only=False)

        self.assertEqual(desktop.get_flags(), self.REAL_FLAGS, '不能留下半开的标志')
        self.assertEqual(desktop.calls, [], '失败前一个坐标都不许写')
        self.assertFalse(json.loads(self.journal.read_text(encoding='utf-8'))['active'])
        self.assertFalse(session.wrote)
        # 收尾时写回标志也会失败，但必须留一条可诊断的警告，不能静默吞掉。
        self.assertTrue(any('视图标志' in str(item.message) for item in caught))


WRITER_FILE = '__init__.py'
# 绕过 journal 直接写桌面的入口。名字写在这里就等于宣告：写坏了没人还原得回来。
# ``_invoke`` 是 ``ShellDesktop`` 的裸 vtable 逃生门（``SelectAndPositionItems`` 就是
# 从 16 号槽打进去的），绕过它等于自己发明一套写坐标的路径，必须和 ``move`` 同罪。
# 现在整包没有任何地方调它，所以进黑名单是零成本的。
JOURNAL_BREAKERS = frozenset({'move', 'set_flags', 'SelectAndPositionItems', '_invoke'})
# 唯一合法的写坐标通道，且只许出现在主线程那个落盘文件里。
WRITE_METHODS = frozenset({'place', 'apply'})


def _dotted(node):
    """把 ``self.session.place`` 这种链还原成字符串 ``'self.session'``。"""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        inner = _dotted(node.value)
        return f'{inner}.{node.attr}' if inner else node.attr
    return ''


def called_methods(source, filename='<memory>'):
    """源码里**真实发生**的 ``(方法名, 接收者)``；注释和字符串里提到名字不算。"""
    tree = ast.parse(source, filename=filename)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            found.append((node.func.attr, _dotted(node.func.value)))
    return found


def violations(source, filename):
    """返回违反「写坐标只能走 LayoutSession」的调用清单。

    规则只有两条，但要一起守：

    1. ``move`` / ``set_flags`` / ``SelectAndPositionItems`` **一次都不许出现** ——
       它们绕过 journal，写坏了没人还原得回来（``ShellDesktop`` 和
       ``session.backend`` 都是这条路，所以按方法名封，不按接收者封）；
    2. ``place`` / ``apply`` 只许在 ``__init__.py`` 里、且接收者必须是 session
       （``self.session.place(...)``）—— 绘制层、动画层、runner 都不许自己动手。

    加 ``place`` 进白名单的同时必须让守卫认识它，否则「零写坐标」时代的漏网
    会原封不动地活到 C 方案里。
    """
    found = []
    for name, receiver in called_methods(source, filename):
        if name in JOURNAL_BREAKERS:
            found.append((name, receiver))
        elif name in WRITE_METHODS and (filename != WRITER_FILE
                                        or not receiver.endswith('session')):
            found.append((name, receiver))
    return found


class WriteChannelRedLineTests(unittest.TestCase):
    """C 方案的红线：搬图标可以，但写坐标只能走 ``LayoutSession`` 这一条路。"""

    def package(self):
        return pathlib.Path(rules.__file__).parent

    def test_nothing_talks_to_the_desktop_behind_the_journal(self):
        files = sorted(self.package().glob('*.py'))
        self.assertGreaterEqual(len(files), 5)
        for path in files:
            with self.subTest(file=path.name):
                self.assertEqual(violations(path.read_text(encoding='utf-8'), path.name), [])

    def test_only_the_host_module_writes_positions(self):
        writer = self.package() / WRITER_FILE
        self.assertTrue(writer.exists())
        writers = [path.name for path in sorted(self.package().glob('*.py'))
                   if any(name in WRITE_METHODS
                          for name, _receiver in called_methods(
                              path.read_text(encoding='utf-8'), path.name))]
        self.assertEqual(writers, [WRITER_FILE],
                         '写坐标的落盘点只能有一个，多一个就多一份「谁在写」的账')

    def test_the_guard_actually_catches_a_bypass(self):
        """正控：守卫必须在**该报错的时候报错**，否则它只是一段装饰。

        这条测试是程远指出来的洞的补丁 —— 新入口叫 ``place``，旧的 AST 守卫
        只认识 ``move``，所以加完 ``place`` 之后必须先证明它真的会被抓到。
        """
        must_fail = {
            'shell.move 直连': ('desktop.move(positions)', 'stage.py'),
            'backend.move 绕过 journal': ('self.session.backend.move(positions)', 'overlay.py'),
            '裸 vtable 逃生门': ('self.desktop._invoke(self.ct_view, 16, [], 1)', 'overlay.py'),
            'set_flags 改排列': ('self.desktop.set_flags(0x5, 0)', 'runner.py'),
            '绘制层自己写坐标': ('self.session.place(positions)', 'overlay.py'),
            'runner 自己写坐标': ('session.place(positions)', 'runner.py'),
            '落盘点写到了别的对象上': ('self.overlay.place(positions)', WRITER_FILE),
            'apply 跑到包外': ('session.apply(offsets)', 'stage.py'),
        }
        for label, (source, filename) in must_fail.items():
            with self.subTest(case=label):
                self.assertNotEqual(violations(source, filename), [],
                                    f'{label} 应该被守卫抓到')

    def test_the_guard_leaves_the_legal_path_alone(self):
        allowed = {
            '主线程落盘': ('self.session.place(positions)', WRITER_FILE),
            '主线程小位移': ('self.session.apply(offsets)', WRITER_FILE),
            '只读接口': ('desktop.items()', 'overlay.py'),
            '注释里提到名字不算': ('# 这里绝对不能 deskto' + 'p.move(...)', 'stage.py'),
            '字符串里提到名字不算': ('MESSAGE = "不要调用 move()"', 'rules.py'),
        }
        for label, (source, filename) in allowed.items():
            with self.subTest(case=label):
                self.assertEqual(violations(source, filename), [],
                                 f'{label} 被误判成违规')


if __name__ == '__main__':
    unittest.main()
