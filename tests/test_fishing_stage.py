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
    """三条泳道 + 白窗排斥：图标不许被别的鱼压住。"""

    def test_three_lanes_get_the_weighted_quota(self):
        pool = make_stage(50)
        counts = [0, 0, 0]
        for fish in pool:
            counts[fish.lane] += 1
        self.assertEqual(sum(counts), 50)
        self.assertEqual(counts, [16, 18, 16])               # 权重 0.32/0.36/0.32 的配额

    def test_fish_stay_inside_their_lane(self):
        pool = make_stage(50)
        now = 0.0
        for _ in range(240):
            now += 1 / 60.0
            pool.update(now, 1 / 60.0, BOUNDS)
            for fish in pool:
                low, high = fish.lane_bounds
                self.assertGreaterEqual(fish.y, low + fish.half_extent - 1e-6)
                self.assertLessEqual(fish.y, high - fish.half_extent + 1e-6)

    def test_white_windows_do_not_overlap(self):
        pool = make_stage(50)
        now = 0.0
        for _ in range(300):                 # 5 秒，让排斥收敛
            now += 1 / 60.0
            pool.update(now, 1 / 60.0, BOUNDS)
            for fish in pool:
                fish.x = min(max(fish.x, 40.0), BOUNDS[2] - 40.0)
        limit = stage.WINDOW_RADIUS * 2.0 - 6.0    # 留 6px 收敛余量（鱼在往一起游）
        fishes = list(pool)
        for index, first in enumerate(fishes):
            for second in fishes[index + 1:]:
                if first.lane != second.lane:
                    continue
                distance = math.hypot(second.x - first.x, second.y - first.y)
                self.assertGreaterEqual(distance, limit,
                                        f'{first.identity} 与 {second.identity} 的白窗叠了')

    def test_lanes_split_the_water_into_thirds(self):
        pool = make_stage(9)
        lows = sorted({round(fish.lane_bounds[0], 3) for fish in pool})
        self.assertEqual(len(lows), 3)
        band = (BOUNDS[3] - BOUNDS[1]) / 3.0
        for index in range(1, 3):
            self.assertAlmostEqual(lows[index] - lows[index - 1], band, places=2)

    def test_every_fish_has_a_tail_phase(self):
        pool = make_stage(20)
        for fish in pool:
            self.assertIn(fish.tail_phase, range(rules.TAIL_PHASES))



if __name__ == '__main__':
    unittest.main()
