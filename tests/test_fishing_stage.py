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

    def test_fish_stay_inside_their_lane_slack(self):
        """鱼在自己泳道中线附近上下游动，不超过 ``lane_slack`` 也不穿水线。"""
        pool = make_stage(50)
        now = 0.0
        for _ in range(240):
            now += 1 / 60.0
            pool.update(now, 1 / 60.0, BOUNDS)
            for fish in pool:
                home = (fish.lane_bounds[0] + fish.lane_bounds[1]) * 0.5
                self.assertLessEqual(abs(fish.y - home), fish.lane_slack + 1e-6,
                                     f'{fish.identity} 跑出了泳道抖动区间')
                self.assertGreaterEqual(fish.y, BOUNDS[1] + HALF - 1e-6)
                self.assertLessEqual(fish.y, BOUNDS[3] - HALF + 1e-6)

    def test_lane_slack_leaves_room_for_the_white_window(self):
        """抖动幅度不能让相邻两道的鱼在竖直方向就够到 MIN_GAP 以内。"""
        for band in (60.0, 79.8, 100.0, 160.0, 400.0):
            slack = stage.lane_slack(band)
            self.assertGreaterEqual(slack, 0.0)
            self.assertLessEqual(2 * slack, max(0.0, band - stage.MIN_GAP) + 1e-9,
                                 f'band={band} 的抖动 {slack} 会把相邻两道推到一起')
        self.assertEqual(stage.lane_slack(stage.MIN_GAP * 0.5), 0.0)   # 泳道比白窗还窄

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

    def test_spawn_is_spread_not_clumped(self):
        """开局第一条就这么摊开：同一条泳道里相邻两条的中心距不许小于 MIN_GAP。

        纯随机会聚成几坨（v0.2 的老毛病），靠排斥硬推开头两秒肉眼可见。
        """
        pool = make_stage(51)
        by_lane = {}
        for fish in pool:
            by_lane.setdefault(fish.lane, []).append(fish)
        for lane, members in by_lane.items():
            members.sort(key=lambda fish: fish.x)
            for first, second in zip(members, members[1:]):
                self.assertGreaterEqual(
                    second.x - first.x, stage.MIN_GAP,
                    f'泳道 {lane} 里 {first.identity} 和 {second.identity} 出生时就挤在一起')



if __name__ == '__main__':
    unittest.main()
