"""钓鱼玩法的规则层单测：稀有度、窗口时长、计分、状态转移、钓场几何、零写入红线。

这些测试**不需要桌面会话**：``rules`` 与 ``pond`` 都不导入 win32 / PIL，
所以沙箱里也能完整跑。唯一碰 win32 的是最后那条源码扫描，
它只读文本、不调用任何 API。
"""
import ast
import pathlib
import random
import unittest

from dib.games.fishing import pond, rules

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


class PondTests(unittest.TestCase):
    def test_bottom_placement_prefers_the_work_area(self):
        band = pond.water_band((0, 0, 1920, 1040))     # 已排除任务栏的工作区
        self.assertEqual(band.placement, 'bottom')
        self.assertEqual(band.bottom, 1040 - pond.BAND_INSET)
        self.assertEqual(band.height, 120)

    def test_short_work_area_falls_back_to_a_side_band(self):
        band = pond.water_band((0, 0, 1920, 300))
        self.assertEqual(band.placement, 'right')
        # 侧带内缩，避开贴边悬浮球/贴边工具条
        self.assertEqual(band.right, 1920 - pond.FLOATING_BALL_GUARD)

    def test_tiny_work_area_falls_back_to_the_top(self):
        band = pond.water_band((0, 0, 200, 260))
        self.assertEqual(band.placement, 'top')
        self.assertLessEqual(band.bottom, 260)

    def test_impossible_work_area_is_rejected(self):
        with self.assertRaises(RuntimeError):
            pond.water_band((0, 0, 60, 60))

    def test_water_height_is_clamped_into_the_legal_range(self):
        self.assertEqual(pond.water_band((0, 0, 1920, 1040), height=500).height, 160)
        self.assertEqual(pond.water_band((0, 0, 1920, 1040), height=10).height, 80)

    def test_build_pond_skips_unreadable_and_renaming_items(self):
        band = pond.Band(0, 900, 1000, 1020)
        items = [
            {'id': 'a', 'name': '报告.zip'},
            {'id': 'b', 'name': ''},          # 正在改名：没有名字就跳过
            {'id': 'c', 'name': '微信.lnk'},
        ]
        rects = [(10, 10, 60, 90), (100, 10, 150, 90), None]   # 第三个读不到矩形
        result = pond.build_pond(items, rects, band, random.Random(1))
        self.assertEqual([fish.identity for fish in result.fishes], ['a'])

    def test_build_pond_needs_at_least_one_readable_icon(self):
        band = pond.Band(0, 900, 1000, 1020)
        with self.assertRaises(RuntimeError):
            pond.build_pond([{'id': 'a', 'name': ''}], [None], band, random.Random(1))

    def test_fish_use_the_snapshot_extension_for_rarity(self):
        band = pond.Band(0, 900, 1000, 1020)
        items = [{'id': 'a', 'name': '备份.ZIP'}]
        result = pond.build_pond(items, [(10, 10, 60, 90)], band, random.Random(1))
        fish = result.fishes[0]
        self.assertEqual(fish.extension, '.zip')
        self.assertEqual(fish.rarity, 0.2)
        self.assertEqual(fish.tier, rules.tier_of(0.2).name)

    def test_fish_stay_inside_the_band(self):
        band = pond.Band(0, 900, 1000, 1020)
        items = [{'id': str(index), 'name': f'f{index}.txt'} for index in range(30)]
        rects = [(index * 10, 10, index * 10 + 40, 90) for index in range(30)]
        result = pond.build_pond(items, rects, band, random.Random(3))
        self.assertLessEqual(len(result.fishes), pond.MAX_FISH)
        for now in (0.0, 0.7, 3.1):
            result.update(now)
            for fish in result.fishes:
                self.assertTrue(band.left <= fish.x <= band.right, fish)
                self.assertTrue(band.top <= fish.y <= band.bottom, fish)

    def test_fish_at_finds_and_take_removes(self):
        band = pond.Band(0, 900, 1000, 1020)
        items = [{'id': 'a', 'name': '报告.zip'}]
        result = pond.build_pond(items, [(10, 10, 60, 90)], band, random.Random(1))
        fish = result.fishes[0]
        self.assertIs(result.fish_at(fish.x, fish.y, pad=4), fish)
        self.assertIsNone(result.fish_at(fish.x + 500, fish.y, pad=4))
        result.take(fish.identity)
        self.assertEqual(result.fishes, [])

    def test_fish_motion_is_bounded_by_the_amplitude(self):
        band = pond.Band(0, 900, 1000, 1020)
        items = [{'id': 'a', 'name': '报告.zip'}]
        result = pond.build_pond(items, [(10, 10, 60, 90)], band, random.Random(1))
        fish = result.fishes[0]
        for now in (0.0, 1.0, 2.0, 3.0):
            result.update(now)
            self.assertLessEqual(abs(fish.y - fish.home_y), fish.amplitude + 1e-6)


class ZeroWriteRedLineTests(unittest.TestCase):
    """钓鱼是全集唯一零位移的玩法：代码里不许出现任何写坐标的调用。

    用 AST 找**真实的方法调用**（而不是字符串搜索），这样注释和文档里
    提到 ``ShellDesktop.move`` 不会被误判，而真的写调用一个都跑不掉。
    （正因如此，规则层把「拖动指针」那件事叫 ``drag`` 而不是 ``move``：
    这个名字留给桌面写坐标，谁想写就得先让这条测试变红。）
    """

    FORBIDDEN = frozenset({'move', 'set_flags', 'apply', 'SelectAndPositionItems'})

    def test_no_icon_writing_calls_anywhere_in_the_package(self):
        package = pathlib.Path(rules.__file__).parent
        files = sorted(package.glob('*.py'))
        self.assertGreaterEqual(len(files), 5)
        for path in files:
            tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
            called = {node.func.attr for node in ast.walk(tree)
                      if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
            with self.subTest(file=path.name):
                self.assertEqual(called & self.FORBIDDEN, set())


if __name__ == '__main__':
    unittest.main()
