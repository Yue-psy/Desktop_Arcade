"""钓鱼 v0.3 游动模拟单测：条数、鱼种、水线约束、回绕、咬钩/脱钩/上岸。

``stage`` 不导入 win32 / PIL（鱼皮在 skin 里），所以这些断言可以在沙箱里跑。
"""
import math
import random
import unittest

from dib.games.fishing import rules, stage

BOUNDS = (0.0, 500.0, 1600.0, 1000.0)       # 水下可游区域（左, 上, 右, 下）
SIZE = 132
HALF = 42.0


def make_stage(count=12, seed=20261202):
    items = [{'id': f'C:/desktop/icon-{index}.lnk'} for index in range(count)]
    return stage.build_stage(items, BOUNDS, SIZE, half_extent=HALF, rng=random.Random(seed))


class BuildTests(unittest.TestCase):
    def test_fish_count_equals_icon_count(self):
        pool = make_stage(37)
        self.assertEqual(len(pool), 37)

    def test_species_follow_the_schedule(self):
        pool = make_stage(20)
        species = [fish.species for fish in pool]
        self.assertEqual(species.count(rules.LAZY), 5)
        self.assertEqual(species.count(rules.COMMON), 15)

    def test_lazy_fish_are_slower(self):
        pool = make_stage(40)
        common = [fish.speed for fish in pool if fish.species == rules.COMMON]
        lazy = [fish.speed for fish in pool if fish.species == rules.LAZY]
        self.assertLess(max(lazy), min(common))

    def test_spawn_inside_the_water(self):
        pool = make_stage(50)
        for fish in pool:
            self.assertGreaterEqual(fish.y, BOUNDS[1] + HALF - 1e-6)
            self.assertLessEqual(fish.y, BOUNDS[3] - HALF + 1e-6)
            self.assertGreaterEqual(fish.x, BOUNDS[0])
            self.assertLessEqual(fish.x, BOUNDS[2])

    def test_empty_desktop_is_rejected(self):
        with self.assertRaises(RuntimeError):
            stage.build_stage([], BOUNDS, SIZE, half_extent=HALF)


class SwimTests(unittest.TestCase):
    def test_never_crosses_the_waterline(self):
        pool = make_stage(30)
        now = 0.0
        for _ in range(600):
            now += 1 / 60.0
            pool.update(now, 1 / 60.0, BOUNDS)
            for fish in pool:
                self.assertGreaterEqual(fish.y, BOUNDS[1] + HALF - 1e-6,
                                        f'{fish.identity} 游出水线：y={fish.y}')
                self.assertLessEqual(fish.y, BOUNDS[3] - HALF + 1e-6)

    def test_wraps_horizontally(self):
        fish = stage.Fish('a', rules.COMMON, 0.0, 700.0, math.pi, 900.0, SIZE,
                          random.Random(1), half_extent=HALF)     # 朝左，很快出界
        pool = stage.Stage([fish])
        pool.update(0.0, 1 / 60.0, BOUNDS)
        previous = fish.x
        wrapped = False
        for step in range(30):
            pool.update(step / 60.0, 1 / 60.0, BOUNDS)
            if fish.x - previous > BOUNDS[2] / 2:      # 一步之内向右跳回半屏以上 = 回绕
                wrapped = True
            previous = fish.x
        self.assertTrue(wrapped, '从左出界后没有从右边回绕')

    def test_heading_turns_towards_target(self):
        fish = stage.Fish('a', rules.COMMON, 800.0, 700.0, 0.0, 120.0, SIZE,
                          random.Random(2), half_extent=HALF)
        fish.target_heading = math.pi * 0.9
        before = fish.heading
        fish.swim(1.0, 1 / 60.0, BOUNDS)
        self.assertNotAlmostEqual(before, fish.heading)

    def test_tilt_stays_in_sprite_range(self):
        pool = make_stage(20)
        for _ in range(120):
            pool.update(0.5, 1 / 60.0, BOUNDS)
            for fish in pool:
                self.assertLessEqual(abs(fish.tilt), 26.0)


class VarietyStageTests(unittest.TestCase):
    """物种落到鱼身上：确定性分配、类别正交、每条鱼自己的画布与半高。"""

    def test_every_fish_gets_its_own_skin(self):
        pool = make_stage(30)
        for fish in pool:
            self.assertEqual(fish.variety, rules.variety_of(fish.identity))
            self.assertIn(fish.variety, rules.VARIETIES)

    def test_lazy_fish_wear_varieties_too(self):
        pool = make_stage(40)
        lazy = [fish for fish in pool if fish.species == rules.LAZY]
        self.assertTrue(lazy)
        for fish in lazy:
            self.assertIn(fish.variety, rules.VARIETIES)

    def test_canvas_and_half_come_from_the_body_box(self):
        items = [{'id': f'icon-{index}'} for index in range(10)]
        varieties = rules.variety_schedule(items)
        boxes = [rules.body_box(variety, 1.0) for variety in varieties]
        sizes = [canvas for canvas, _, _ in boxes]
        halves = [height / 2.0 for _, _, height in boxes]
        pool = stage.build_stage(items, BOUNDS, SIZE, rng=random.Random(11),
                                 varieties=varieties, sizes=sizes, halves=halves)
        for fish, canvas, half in zip(pool, sizes, halves):
            self.assertEqual(fish.size, canvas)
            self.assertAlmostEqual(fish.half_extent, half)
            self.assertGreater(canvas, 0)

    def test_shark_cruises_and_puffer_almost_drifts(self):
        self.assertGreater(stage.VARIETY_SPEED[rules.SHARK], 1.0)
        self.assertLess(stage.VARIETY_SPEED[rules.PUFFER], 0.8)
        self.assertEqual(max(stage.VARIETY_SPEED, key=stage.VARIETY_SPEED.get), rules.SHARK)
        self.assertEqual(min(stage.VARIETY_SPEED, key=stage.VARIETY_SPEED.get), rules.PUFFER)


class HookTests(unittest.TestCase):
    def test_hook_pulls_the_fish_to_the_bobber(self):
        pool = make_stage(6)
        fish = next(iter(pool))
        bobber = (900.0, 620.0)
        self.assertTrue(pool.hook(fish.identity, 1.0))
        self.assertEqual(fish.state, stage.HOOKED)
        pool.update(1.0 + stage.HOOK_SECONDS + 1e-3, 1 / 60.0, BOUNDS, bobber)
        self.assertEqual(fish.state, stage.HOLD)
        self.assertAlmostEqual(fish.x, bobber[0], places=4)
        self.assertAlmostEqual(fish.y, bobber[1], places=4)

    def test_escape_then_back_to_swimming(self):
        pool = make_stage(4)
        fish = next(iter(pool))
        pool.hook(fish.identity, 0.0)
        pool.update(stage.HOOK_SECONDS + 1e-3, 1 / 60.0, BOUNDS, (800.0, 600.0))
        pool.escape(fish.identity, 2.0)
        self.assertEqual(fish.state, stage.ESCAPING)
        pool.update(2.0 + stage.ESCAPE_SECONDS + 1e-3, 1 / 60.0, BOUNDS)
        self.assertEqual(fish.state, stage.SWIM)

    def test_take_removes_the_fish(self):
        pool = make_stage(3)
        fish = next(iter(pool))
        taken = pool.take(fish.identity)
        self.assertIs(taken, fish)
        self.assertEqual(len(pool), 2)
        self.assertIsNone(pool.take(fish.identity))

    def test_nearest_picks_the_closest(self):
        items = [{'id': 'near'}, {'id': 'far'}]
        near = stage.Fish('near', rules.COMMON, 500.0, 600.0, 0.0, 10.0, SIZE,
                          random.Random(3), half_extent=HALF)
        far = stage.Fish('far', rules.COMMON, 1500.0, 900.0, 0.0, 10.0, SIZE,
                         random.Random(4), half_extent=HALF)
        pool = stage.Stage([near, far])
        self.assertIs(pool.nearest((520.0, 610.0)), near)
        self.assertIs(pool.nearest((1400.0, 880.0)), far)


class LaneTests(unittest.TestCase):
    """泳道 + 白窗排斥：图标不许被别的鱼压住。"""

    def test_six_lanes_get_the_weighted_quota(self):
        pool = make_stage(50)
        counts = [0] * rules.LANES
        for fish in pool:
            counts[fish.lane] += 1
        self.assertEqual(sum(counts), 50)
        # 权重 0.13/0.17/0.20/0.20/0.17/0.13 的配额（中间两道最厚）
        self.assertEqual(counts, [6, 9, 10, 10, 8, 7])
        self.assertGreater(counts[len(counts) // 2], counts[0])

    def test_fish_never_leave_the_water(self):
        """泳道不再是硬夹子之后，水线和底边就是唯一的 y 边界。"""
        pool = make_stage(50)
        now = 0.0
        for _ in range(240):
            now += 1 / 60.0
            pool.update(now, 1 / 60.0, BOUNDS)
            for fish in pool:
                self.assertGreaterEqual(fish.y, BOUNDS[1] + HALF - 1e-6)
                self.assertLessEqual(fish.y, BOUNDS[3] - HALF + 1e-6)

    def test_lane_slack_is_a_soft_zone_not_a_clamp(self):
        """泳道只在「离得太远」时给一点回位漂移，不是硬夹子。

        上一版这里保证「2×slack ≤ band − MIN_GAP」，也就是自由区不许碰到隔壁道 ——
        那正是把 51 条鱼压成六条横带的约束。现在硬保证只有一条（白窗不重叠），
        泳道自由区取 band 的一半多一点：够鱼上下游动，又比整条带子窄一截。
        """
        for band in (60.0, 79.8, 100.0, 160.0, 400.0):
            slack = stage.lane_slack(band)
            self.assertGreater(slack, 0.0)
            self.assertLess(slack, band * 0.6, f'band={band} 的自由区比泳道还大')
        self.assertGreater(stage.lane_slack(200.0), stage.lane_slack(100.0))

    def test_lane_pull_drifts_a_stray_fish_back_without_turning_it(self):
        """跑到远处的那条鱼会慢慢往回飘，但**不改朝向**（改了就像被线牵着走）。"""
        bounds = (0.0, 500.0, 1600.0, 1000.0)
        fish = stage.Fish('stray', rules.COMMON, 800.0, 980.0, 0.0, 0.0, SIZE,
                          random.Random(7), half_extent=HALF, lane=0,
                          lane_bounds=(500.0, 580.0), lane_slack_px=44.0)
        fish.heading = 0.0
        fish.turn_at = 1e9                     # 别让转向噪声混进来
        start = fish.y
        for step in range(30):                 # 半秒
            fish.swim(step / 60.0, 1 / 60.0, bounds)
        self.assertLess(fish.y, start - 5.0, '离泳道那么远却没有回位漂移')
        self.assertAlmostEqual(fish.heading, 0.0, places=6)

    def test_lanes_split_the_water_evenly(self):
        pool = make_stage(9)
        lows = sorted({round(fish.lane_bounds[0], 3) for fish in pool})
        self.assertEqual(len(lows), rules.LANES)
        band = (BOUNDS[3] - BOUNDS[1]) / rules.LANES
        for index in range(1, len(lows)):
            self.assertAlmostEqual(lows[index] - lows[index - 1], band, places=2)

    def test_big_fish_take_the_middle_lanes(self):
        """最上面/最下面两条泳道被水线和底边吃掉一块垂直空间，留给小鱼。

        鲨鱼连背鳍有 166px 高，落到第一条道上会被水面顶下去，和第二条道的鱼只剩
        三十来像素的竖直距离 —— 横向怎么推都补不回来（实测最近的一对卡在 57px，
        而目标是 COMFORT_GAP 66px）。
        """
        items = [{'id': f'icon-{index}'} for index in range(20)]
        halves = [40.0, 55.0, 83.0, 70.0] * 5
        pool = stage.build_stage(items, BOUNDS, SIZE, half_extent=HALF,
                                 rng=random.Random(3), halves=halves)
        edges = [fish.half_extent for fish in pool if fish.lane in (0, rules.LANES - 1)]
        middle = [fish.half_extent for fish in pool if fish.lane == rules.LANES // 2]
        self.assertTrue(edges and middle)
        self.assertLessEqual(max(edges), min(middle), '大鱼没有被安排到中间的泳道')

    def test_every_fish_has_a_tail_phase(self):
        pool = make_stage(20)
        for fish in pool:
            self.assertIn(fish.tail_phase, range(rules.TAIL_PHASES))


def white_window_overlap(distance):
    """两个白窗（半径 ``rules.WINDOW/2``）在中心距 ``distance`` 时的重叠面积。"""
    radius = rules.WINDOW / 2.0
    if distance >= 2 * radius:
        return 0.0
    return (2 * radius * radius * math.acos(distance / (2 * radius))
            - distance / 2.0 * math.sqrt(max(0.0, 4 * radius * radius - distance * distance)))


def worst_pair(pool):
    """整池鱼里白窗叠得最狠的那一对：``(重叠面积, 中心距, 两条鱼)``。"""
    fishes = list(pool)
    area, gap, pair = 0.0, float('inf'), (fishes[0], fishes[1]) if len(fishes) > 1 else None
    for index, first in enumerate(fishes):
        for second in fishes[index + 1:]:
            distance = math.hypot(second.x - first.x, second.y - first.y)
            if distance < gap:
                gap = distance
                pair = (first, second)
            area = max(area, white_window_overlap(distance))
    return area, gap, pair


class WhiteWindowTests(unittest.TestCase):
    """**51 条同屏，白窗重叠面积必须为 0** —— 这条是硬验收，不靠看截图。

    51 × 54px 白窗在 1920×620 的水面里只占 11.6% 的面积，几何上完全放得下；
    会咬边是「分布集中」的问题（三条泳道把鱼压成三条横带、同带内又排在同一水平线上），
    不是面积不够。所以这里直接驱动 ``build_stage`` + ``update``（不建窗口），跑 300 帧
    逐帧核对**整片水**里的每一对鱼。
    """

    def test_51_fish_on_one_screen_never_overlap(self):
        pool = make_stage(51)
        now = 0.0
        for frame in range(300):
            now += 1 / 60.0
            pool.update(now, 1 / 60.0, BOUNDS)
            area, gap, pair = worst_pair(pool)
            self.assertEqual(area, 0.0,
                             f'第 {frame} 帧 {pair[0].identity} 与 {pair[1].identity} '
                             f'的白窗叠了：中心距 {gap:.2f} < {rules.WINDOW}')
        area, gap, pair = worst_pair(pool)
        self.assertEqual(area, 0.0)
        self.assertGreaterEqual(gap, rules.WINDOW - 1.0, '容差只有 1px')

    def test_zero_overlap_at_full_desktop_geometry(self):
        """真实桌面尺寸（1920 宽的水面、五种鱼各自的体形/半高）也要零重叠。"""
        items = [{'id': f'C:/Users/someone/Desktop/图标 {index}.lnk'} for index in range(51)]
        varieties = rules.variety_schedule(items)
        sizes = [rules.body_box(variety, 1.0)[0] for variety in varieties]
        halves = [rules.body_box(variety, 1.0)[2] / 2.0 for variety in varieties]
        bounds = (0.0, 547.0, 1920.0, 1026.0)          # 1920×1032 工作区的水下部分
        pool = stage.build_stage(items, bounds, 132, rng=random.Random(5),
                                 varieties=varieties, sizes=sizes, halves=halves)
        now = 0.0
        for _ in range(300):
            now += 1 / 60.0
            pool.update(now, 1 / 60.0, bounds)
            area, gap, pair = worst_pair(pool)
            self.assertEqual(area, 0.0, f'{pair[0].identity}/{pair[1].identity} 中心距 {gap:.2f}')

    def test_separation_keeps_up_with_the_frame_budget(self):
        """排斥是每帧 60 次的事，必须在 0.5ms 以内（含三轮）。"""
        import time
        pool = make_stage(51)
        for step in range(60):                          # 先跑一秒，进入稳态
            pool.update(step / 60.0, 1 / 60.0, BOUNDS)
        samples = []
        for step in range(200):
            started = time.perf_counter()
            pool.separate()
            samples.append((time.perf_counter() - started) * 1000.0)
        samples.sort()
        average = sum(samples) / len(samples)
        p95 = samples[int(len(samples) * 0.95)]
        self.assertLess(average, 0.5, f'separate 平均 {average:.3f}ms，超了 0.5ms 预算')
        self.assertLess(p95, 0.5, f'separate p95 {p95:.3f}ms，超了 0.5ms 预算')

    def test_spawn_covers_the_whole_water_column(self):
        """出生点铺满整个水下矩形，**上/中/下三段每段至少 20% 的鱼**。

        上一版按泳道撒点，鱼集中在 0.0~0.65 这个高度区间、下面三分之一基本是空的 ——
        「鱼全挤在上半屏」就是白窗刚开局会咬边的真正原因。
        """
        for count, bounds in ((51, BOUNDS), (51, (0.0, 547.0, 1920.0, 1026.0)),
                              (20, BOUNDS)):
            pool = make_stage(count) if bounds is BOUNDS else stage.build_stage(
                [{'id': f'icon-{index}'} for index in range(count)], bounds, SIZE,
                half_extent=HALF, rng=random.Random(9))
            low, high = bounds[1], bounds[3]
            span = high - low
            thirds = [0, 0, 0]
            for fish in pool:
                index = min(2, int((fish.y - low) / span * 3))
                thirds[index] += 1
            for index, hits in enumerate(thirds):
                self.assertGreaterEqual(hits, count * 0.2,
                                        f'{bounds} 下第 {index} 段只有 {hits}/{count} 条鱼')

    def test_spawn_is_not_scattered_by_lane(self):
        """同一条泳道的鱼在纵向上也要铺开 —— 落位和泳道彻底解耦。"""
        pool = make_stage(51)
        by_lane = {}
        for fish in pool:
            by_lane.setdefault(fish.lane, []).append(fish)
        span = BOUNDS[3] - BOUNDS[1]
        for lane, members in by_lane.items():
            spread = max(fish.y for fish in members) - min(fish.y for fish in members)
            self.assertGreater(spread, span * 0.45,
                               f'泳道 {lane} 的鱼只落在 {spread:.0f}px 的高度里')

    def test_spawn_has_no_white_window_overlap(self):
        """开局第一帧就不许咬边（``build_stage`` 结尾自己 settle 过）。"""
        pool = make_stage(51)
        area, gap, pair = worst_pair(pool)
        self.assertEqual(area, 0.0, f'{pair[0].identity}/{pair[1].identity} 中心距 {gap:.2f}')
        self.assertGreaterEqual(gap, stage.MIN_GAP)

    def test_every_fish_gets_a_depth(self):
        """纵深出生就有，而且三档都有人。"""
        from dib.games.fishing import skin
        pool = make_stage(51)
        levels = set()
        for fish in pool:
            self.assertGreaterEqual(fish.depth, 0.0)
            self.assertLessEqual(fish.depth, 1.0)
            levels.add(skin.depth_level(fish.depth))
        self.assertEqual(levels, {0, 1, 2})



if __name__ == '__main__':
    unittest.main()
