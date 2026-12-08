"""钓鱼 v0.3 规则层单测：鱼种分配、咬钩、方向判定、张力、懒鱼三连点、抛竿与回合。

这些测试**不需要桌面会话**：``rules`` 不导入 win32 / PIL，也不读写文件，
所以沙箱里能完整跑。覆盖的是所有者拍板的每一条规则 —— 改规则前先看这些断言。
"""
import random
import unittest
from collections import Counter

from dib.games.fishing import rules


def make_round(total=3, rng_seed=20261202):
    round_ = rules.Round(total, 700.0, (1700.0, 900.0), random.Random(rng_seed))
    round_.start(0.0)
    return round_


def reach_fight(round_, now=0.0, species=rules.COMMON, variety=None):
    """走完「甩杆 → 落水 → 咬钩」，返回咬钩时刻。"""
    round_.cast((900.0, 716.0), now, origin=(300.0, 520.0))
    round_.update(now + rules.CAST_FLY_SECONDS + 0.01)
    bite_at = round_.bite_at
    round_.update(bite_at + 0.01)
    round_.bite(species, 'fish-1', bite_at + 0.01, variety=variety)
    return bite_at + 0.01


class SpeciesTests(unittest.TestCase):
    def test_three_quarters_are_common(self):
        schedule = rules.species_schedule(40, random.Random(7))
        self.assertEqual(len(schedule), 40)
        self.assertEqual(schedule.count(rules.COMMON), 30)
        self.assertEqual(schedule.count(rules.LAZY), 10)

    def test_small_pools_still_have_both_kinds(self):
        for count in (4, 5, 6, 7, 8):
            schedule = rules.species_schedule(count, random.Random(count))
            self.assertGreaterEqual(schedule.count(rules.LAZY), 1)
            self.assertGreaterEqual(schedule.count(rules.COMMON), 1)

    def test_zero_count_is_allowed(self):
        self.assertEqual(rules.species_schedule(0), [])

    def test_kind_schedule_is_the_same_function(self):
        # species_schedule 只是 kind_schedule 的旧名（v0.3 前半程物种只有两类时的叫法）
        self.assertIs(rules.species_schedule, rules.kind_schedule)


class VarietyTests(unittest.TestCase):
    """物种（外皮）：按图标 id 确定性分配，权重是所有者拍的 30/30/20/12/8。"""

    def test_same_icon_always_gets_the_same_fish(self):
        for identity in ('C:/desktop/a.lnk', 'C:/desktop/b.lnk', 42, '桌面上的歌.lnk'):
            self.assertEqual(rules.variety_of(identity), rules.variety_of(identity))

    def test_weights_are_the_owner_numbers(self):
        self.assertEqual(dict(rules.VARIETY_WEIGHTS),
                         {rules.GRASS_CARP: 30, rules.CRUCIAN: 30, rules.CARP: 20,
                          rules.PUFFER: 12, rules.SHARK: 8})

    def test_distribution_matches_the_weights(self):
        total = 4000
        counts = Counter(rules.variety_of(f'C:/Users/x/Desktop/icon-{index}.lnk')
                         for index in range(total))
        for variety, weight in rules.VARIETY_WEIGHTS:
            share = counts[variety] / total
            self.assertAlmostEqual(share, weight / 100.0, delta=0.03,
                                   msg=f'{variety} 实际占比 {share:.3f}')

    def test_all_five_show_up(self):
        seen = {rules.variety_of(f'icon-{index}') for index in range(300)}
        self.assertEqual(seen, set(rules.VARIETIES))

    def test_schedule_is_per_item_and_stable(self):
        items = [{'id': f'icon-{index}'} for index in range(30)]
        schedule = rules.variety_schedule(items)
        self.assertEqual(len(schedule), 30)
        self.assertEqual(schedule, [rules.variety_of(item['id']) for item in items])
        # 换顺序不改单条鱼的物种：整局里同一个图标永远是同一种鱼
        self.assertEqual(list(reversed(schedule)),
                         rules.variety_schedule(list(reversed(items))))
        self.assertEqual(rules.variety_schedule([]), [])


class CrowdTests(unittest.TestCase):
    """拥挤度：鱼多的时候缩的是体长（占地），体高被白窗钉死不动。"""

    def test_thresholds_shrink_length_only(self):
        # 图标恒 48px 之后，拥挤度只能在**很挤**的时候才动（>60 ×0.85、>90 ×0.72）：
        # 再往下收，鱼身就包不住白窗了（见 rules.body_box 的体高下限）。
        self.assertAlmostEqual(rules.crowd_scale(0), 1.0)
        self.assertAlmostEqual(rules.crowd_scale(60), 1.0)
        self.assertAlmostEqual(rules.crowd_scale(61), 0.85)
        self.assertAlmostEqual(rules.crowd_scale(90), 0.85)
        self.assertAlmostEqual(rules.crowd_scale(91), 0.72)
        self.assertAlmostEqual(rules.crowd_scale(500), 0.72)

    def test_crowding_shrinks_length_but_not_height(self):
        plain = rules.body_box(rules.GRASS_CARP, 1.0)
        crowded = rules.body_box(rules.GRASS_CARP, 0.72)
        self.assertEqual(plain[2], crowded[2])      # 体高不动
        self.assertLess(crowded[1], plain[1])       # 体长缩
        self.assertLess(crowded[0], plain[0])       # 画布跟着缩


class BodyBoxTests(unittest.TestCase):
    """鱼的几何：白窗（48px 图标 + 7px 白边 = 62px）必须整块落在鱼身里。"""

    def test_white_window_fits_every_variety(self):
        for variety in rules.VARIETIES:
            for crowd in (1.0, 0.85, 0.72):
                canvas, length, height = rules.body_box(variety, crowd)
                # 白窗 54 + 上下各 4px 描边 → 体高至少 62
                self.assertGreaterEqual(height, rules.WINDOW + 8, f'{variety}@{crowd}')
                self.assertGreaterEqual(length, rules.WINDOW + 16, f'{variety}@{crowd}')
                self.assertGreaterEqual(canvas, max(length, height), f'{variety}@{crowd}')

    def test_elongation_order_is_shark_grass_carp_crucian_puffer(self):
        # 所有者这次给的是 2.6 / 2.4 / 1.7 / 1.5 / 1.3：鲨鱼最细长，河豚最圆。
        order = (rules.SHARK, rules.GRASS_CARP, rules.CARP, rules.CRUCIAN, rules.PUFFER)
        ratios = []
        for variety in order:
            _, length, height = rules.body_box(variety, 1.0)
            ratios.append(length / height)
        self.assertEqual(ratios, sorted(ratios, reverse=True),
                         dict(zip(order, ratios)))
        self.assertGreater(ratios[0] / ratios[-1], 1.6)     # 草鱼明显比河豚长

    def test_scale_table_is_the_owner_numbers(self):
        self.assertAlmostEqual(rules.VARIETY_SCALE[rules.SHARK], 1.25)
        self.assertAlmostEqual(rules.VARIETY_SCALE[rules.GRASS_CARP], 1.10)
        self.assertAlmostEqual(rules.VARIETY_SCALE[rules.CRUCIAN], 1.00)
        self.assertAlmostEqual(rules.VARIETY_SCALE[rules.CARP], 1.00)
        self.assertAlmostEqual(rules.VARIETY_SCALE[rules.PUFFER], 0.90)


class ArrowSequenceTests(unittest.TestCase):
    def test_never_three_in_a_row(self):
        for seed in range(50):
            sequence = rules.arrow_sequence(40, random.Random(seed))
            for index in range(2, len(sequence)):
                trio = sequence[index - 2:index + 1]
                self.assertFalse(trio[0] == trio[1] == trio[2],
                                 f'seed={seed} 连续三次 {trio[0]}：{sequence}')

    def test_only_four_directions(self):
        sequence = rules.arrow_sequence(200, random.Random(3))
        self.assertTrue(set(sequence) <= set(rules.DIRECTIONS))
        self.assertEqual(len(sequence), 200)

    def test_all_four_directions_get_used(self):
        sequence = rules.arrow_sequence(400, random.Random(5))
        self.assertEqual(set(sequence), set(rules.DIRECTIONS))

    def test_two_in_a_row_is_allowed(self):
        # 只有三个相同才禁：只剩两个方向可选时必须能生成，不能为了躲连号卡死。
        sequence = rules.arrow_sequence(30, random.Random(9), directions=('up', 'down'))
        self.assertEqual(len(sequence), 30)
        self.assertIn('up', sequence)
        self.assertIn('down', sequence)


class DirectionTests(unittest.TestCase):
    def test_dominant_axis_wins(self):
        self.assertEqual(rules.direction_of(80, 10), 'right')
        self.assertEqual(rules.direction_of(-80, 10), 'left')
        self.assertEqual(rules.direction_of(10, 80), 'down')
        self.assertEqual(rules.direction_of(10, -80), 'up')

    def test_zero_vector_is_none(self):
        self.assertIsNone(rules.direction_of(0, 0))

    def test_required_drag_is_the_opposite(self):
        self.assertEqual(rules.required_drag('up'), 'down')
        self.assertEqual(rules.required_drag('down'), 'up')
        self.assertEqual(rules.required_drag('left'), 'right')
        self.assertEqual(rules.required_drag('right'), 'left')


class TensionTests(unittest.TestCase):
    def test_three_wrong_drags_escape(self):
        fight = rules.Fight(rules.COMMON, ('up', 'up', 'up'), 0.0)
        # 箭头是 up → 必须往下拖；这里每次都往上拖（错）
        for index in range(3):
            now = 0.05 + index * 0.05
            fight.press((500, 500), now)
            events = fight.drag((500, 400), now + 0.01)   # 往上拖 = 错
            self.assertIn('wrong', events)
        self.assertAlmostEqual(fight.tension, 1.0, places=6)
        self.assertTrue(fight.escaped)
        self.assertEqual(fight.segments, 0)

    def test_tension_is_added_in_thirds(self):
        fight = rules.Fight(rules.COMMON, ('up',), 0.0)
        fight.press((0, 0), 0.0)
        fight.drag((0, -100), 0.01)
        self.assertAlmostEqual(fight.tension, rules.WRONG_TENSION, places=6)
        fight.press((0, 0), 0.02)
        fight.drag((0, -100), 0.03)
        self.assertAlmostEqual(fight.tension, rules.WRONG_TENSION * 2, places=6)
        self.assertFalse(fight.escaped)

    def test_three_correct_drags_land(self):
        fight = rules.Fight(rules.COMMON, ('up', 'up', 'up'), 0.0)
        for index in range(3):
            now = 0.05 + index * 0.05
            fight.press((500, 500), now)
            events = fight.drag((500, 620), now + 0.01)   # 往下拖 = 对
            self.assertIn('segment', events)
        self.assertTrue(fight.landed)
        self.assertEqual(fight.segments, rules.SEGMENTS)
        self.assertEqual(fight.tension, 0.0)

    def test_short_drag_does_not_count(self):
        fight = rules.Fight(rules.COMMON, ('up',), 0.0)
        fight.press((500, 500), 0.0)
        self.assertEqual(fight.drag((510, 470), 0.01), ())
        self.assertEqual(fight.segments, 0)
        self.assertEqual(fight.tension, 0.0)
        # 同一个按住继续拖过阈值，仍然算一次
        self.assertIn('segment', fight.drag((500, 620), 0.02))


class VarietyDifficultyTests(unittest.TestCase):
    """难度**只**随物种变：鲨鱼箭头 0.9s / 拖错 +48%，河豚 1.5s / +25%，其余照原规格。

    三段（``SEGMENTS``）是所有者拍过「三次挺好的」，任何物种都不许改。
    """

    def test_arrow_window_comes_from_the_variety(self):
        self.assertAlmostEqual(rules.arrow_show(rules.SHARK), 0.9)
        self.assertAlmostEqual(rules.arrow_show(rules.PUFFER), 1.5)
        for variety in (rules.GRASS_CARP, rules.CRUCIAN, rules.CARP):
            self.assertAlmostEqual(rules.arrow_show(variety), rules.ARROW_SHOW, variety)
        self.assertAlmostEqual(rules.arrow_show('unknown'), rules.ARROW_SHOW)

    def test_wrong_tension_comes_from_the_variety(self):
        self.assertAlmostEqual(rules.wrong_tension(rules.SHARK), 0.48)
        self.assertAlmostEqual(rules.wrong_tension(rules.PUFFER), 0.25)
        for variety in (rules.GRASS_CARP, rules.CRUCIAN, rules.CARP):
            self.assertAlmostEqual(rules.wrong_tension(variety), rules.WRONG_TENSION, variety)
        self.assertAlmostEqual(rules.wrong_tension('unknown'), rules.WRONG_TENSION)

    def test_gap_stays_the_same_for_every_variety(self):
        for variety in rules.VARIETIES:
            fight = rules.Fight(rules.COMMON, ('up',), 0.0, variety=variety)
            self.assertAlmostEqual(fight.arrow_period, fight.arrow_show + rules.ARROW_GAP,
                                   msg=variety)

    def test_arrow_window_closes_at_the_species_pace(self):
        # (物种, 箭头还看得见的时刻, 已经进入空档的时刻)
        for variety, visible, hidden in ((rules.SHARK, 0.85, 0.95),
                                         (rules.PUFFER, 1.45, 1.55),
                                         (rules.CRUCIAN, 1.15, 1.25)):
            fight = rules.Fight(rules.COMMON, ('up',), 0.0, variety=variety)
            self.assertEqual(fight.arrow_at(visible), 'up', variety)
            self.assertIsNone(fight.arrow_at(hidden), variety)

    def test_shark_escapes_after_three_mistakes_puffer_after_four(self):
        for variety, mistakes in ((rules.SHARK, 3), (rules.PUFFER, 4), (rules.CRUCIAN, 3)):
            fight = rules.Fight(rules.COMMON, ('up', 'up', 'up'), 0.0, variety=variety)
            for index in range(mistakes):
                now = 0.01 + index * 0.005
                fight.press((500, 500), now)
                events = fight.drag((500, 400), now)      # 往上拖 = 错
                self.assertIn('wrong', events)
                if index < mistakes - 1:
                    self.assertNotIn('escape', events,
                                     f'{variety} 第 {index + 1} 次拖错就脱钩了')
                    self.assertFalse(fight.escaped)
                else:
                    self.assertIn('escape', events)
            self.assertTrue(fight.escaped, variety)
            self.assertAlmostEqual(fight.tension, 1.0, places=6)

    def test_three_segments_is_never_touched(self):
        self.assertEqual(rules.SEGMENTS, 3)
        for variety in rules.VARIETIES:
            fight = rules.Fight(rules.COMMON, ('up', 'up', 'up'), 0.0, variety=variety)
            for index in range(rules.SEGMENTS):
                now = 0.01 + index * 0.02
                fight.press((500, 500), now)
                self.assertIn('segment', fight.drag((500, 620), now), variety)  # 往下拖 = 对
            self.assertTrue(fight.landed, variety)
            self.assertEqual(fight.segments, 3, variety)
            self.assertAlmostEqual(fight.tension, 0.0, places=6)


class ArrowWindowTests(unittest.TestCase):
    def test_arrow_shows_then_hides(self):
        fight = rules.Fight(rules.COMMON, ('up', 'down', 'left'), 0.0)
        self.assertEqual(fight.arrow_at(0.0), 'up')
        self.assertEqual(fight.arrow_at(rules.ARROW_SHOW - 0.01), 'up')
        self.assertIsNone(fight.arrow_at(rules.ARROW_SHOW + 0.01))
        self.assertIsNone(fight.arrow_at(rules.ARROW_PERIOD - 0.01))
        # 下一个周期换下一个方向
        self.assertEqual(fight.arrow_at(rules.ARROW_PERIOD + 0.01), 'down')

    def test_drag_during_gap_is_not_judged(self):
        fight = rules.Fight(rules.COMMON, ('up',), 0.0)
        fight.press((0, 0), 0.0)
        gap_at = rules.ARROW_SHOW + 0.05
        self.assertIsNone(fight.arrow_at(gap_at))
        self.assertEqual(fight.drag((0, -200), gap_at), ())
        self.assertEqual(fight.tension, 0.0)
        self.assertEqual(fight.segments, 0)

    def test_one_press_cannot_score_twice(self):
        fight = rules.Fight(rules.COMMON, ('up', 'up', 'up'), 0.0)
        fight.press((0, 0), 0.0)
        self.assertIn('segment', fight.drag((0, 80), 0.01))
        # 松手前继续拖：同一个按住只判一次
        self.assertEqual(fight.drag((0, 160), 0.02), ())
        self.assertEqual(fight.segments, 1)

    def test_arrows_keep_cycling(self):
        fight = rules.Fight(rules.COMMON, ('up', 'down'), 0.0)
        self.assertEqual(fight.arrow_at(rules.ARROW_PERIOD * 2 + 0.01), 'up')
        self.assertEqual(fight.arrow_at(rules.ARROW_PERIOD * 3 + 0.01), 'down')


class LazyFishTests(unittest.TestCase):
    def setUp(self):
        self.fight = rules.Fight(rules.LAZY, ('up', 'down', 'left'), 0.0)
        self.bobber = (400.0, 720.0)

    def test_no_arrows_ever(self):
        for moment in (0.0, 0.5, 2.0, 10.0):
            self.assertIsNone(self.fight.arrow_at(moment))

    def test_three_clicks_land_the_fish(self):
        events = ()
        for index in range(3):
            events = self.fight.press((410.0, 726.0), 0.1 + index * 0.2, self.bobber)
        self.assertIn('land', events)
        self.assertTrue(self.fight.landed)
        self.assertEqual(self.fight.clicks, 3)

    def test_each_click_sinks_the_bobber(self):
        self.fight.press(self.bobber, 0.1, self.bobber)
        self.assertAlmostEqual(self.fight.sink, rules.LAZY_SINK)
        self.fight.press(self.bobber, 0.3, self.bobber)
        self.assertAlmostEqual(self.fight.sink, rules.LAZY_SINK * 2)

    def test_click_outside_radius_is_ignored(self):
        far = (self.bobber[0] + rules.LAZY_RADIUS + 5, self.bobber[1])
        self.assertEqual(self.fight.press(far, 0.1, self.bobber), ())
        self.assertEqual(self.fight.clicks, 0)

    def test_pulse_flashes_then_stops(self):
        strengths = [self.fight.pulse(step * 0.05) for step in range(4)]
        self.assertGreater(strengths[0], strengths[1])
        self.assertEqual(self.fight.pulse(5.0), 0.0)


class CastGeometryTests(unittest.TestCase):
    def test_quadratic_point_endpoints(self):
        start, control, end = (0, 0), (50, -50), (100, 0)
        self.assertEqual(rules.quadratic_point(start, control, end, 0.0), (0.0, 0.0))
        self.assertEqual(rules.quadratic_point(start, control, end, 1.0), (100.0, 0.0))
        middle = rules.quadratic_point(start, control, end, 0.5)
        self.assertAlmostEqual(middle[0], 50.0)
        self.assertAlmostEqual(middle[1], -25.0)

    def test_arc_lifts_above_both_ends(self):
        start, end = (100.0, 700.0), (900.0, 900.0)
        middle = rules.arc_point(start, end, 0.5, lift=200.0)
        self.assertLess(middle[1], min(start[1], end[1]))

    def test_rod_angle_is_clamped(self):
        self.assertAlmostEqual(rules.waterfall_angle((100, 100), (100, 0)), 0.0)
        self.assertGreater(rules.waterfall_angle((100, 100), (200, 100)), 80)
        self.assertLessEqual(rules.waterfall_angle((100, 100), (0, 900)), -100.0)

    def test_spin_angle_reaches_target(self):
        self.assertAlmostEqual(rules.spin_angle(0.0, 90.0, rules.ROD_TURN_SECONDS), 90.0)
        middle = rules.spin_angle(0.0, 90.0, rules.ROD_TURN_SECONDS / 2)
        self.assertTrue(0.0 < middle < 90.0)


class RoundFlowTests(unittest.TestCase):
    def test_cast_only_from_ready_or_waiting(self):
        round_ = make_round()
        self.assertTrue(round_.can_cast())
        round_.cast((900.0, 716.0), 0.0)
        self.assertEqual(round_.state, rules.FLYING)
        self.assertFalse(round_.can_cast())
        self.assertEqual(round_.casts, 1)

    def test_landing_starts_the_bite_timer(self):
        round_ = make_round()
        round_.cast((900.0, 716.0), 0.0, origin=(300.0, 520.0))
        round_.update(rules.CAST_FLY_SECONDS + 0.01)
        self.assertEqual(round_.state, rules.WAITING)
        self.assertIsNotNone(round_.bite_at)
        delay = round_.bite_at - (rules.CAST_FLY_SECONDS + 0.01)
        self.assertGreaterEqual(delay, rules.BITE_MIN - 1e-6)
        self.assertLessEqual(delay, rules.BITE_MAX + 1e-6)

    def test_bite_due_fires_once(self):
        round_ = make_round()
        round_.cast((900.0, 716.0), 0.0)
        round_.update(rules.CAST_FLY_SECONDS + 0.01)
        moment = round_.bite_at + 0.01
        self.assertIn('nibble', round_.update(moment))
        self.assertEqual(round_.update(moment + 0.5), ())
        self.assertTrue(round_.bite_due)

    def test_full_cycle_catches_a_fish(self):
        round_ = make_round(total=3)
        now = reach_fight(round_)
        self.assertEqual(round_.state, rules.FIGHT)
        self.assertEqual(round_.hooked, 'fish-1')
        arrow = round_.fight.arrow_at(now)
        self.assertIsNotNone(arrow)
        drag = {'up': (0, 80), 'down': (0, -80), 'left': (80, 0), 'right': (-80, 0)}[arrow]
        for _ in range(rules.SEGMENTS):
            round_.press((600.0, 700.0), now)
            round_.drag((600.0 + drag[0], 700.0 + drag[1]), now)
            now += 0.01
        self.assertTrue(round_.fight.landed)
        round_.update(now)
        # 拉鱼结束不是「直接进鱼篓」，而是进入上鱼展示（拉上岸 → 战利品卡 → 进篓）
        self.assertEqual(round_.state, rules.SHOWCASE)
        self.assertIsNotNone(round_.landing_point(now))
        round_.update(now + rules.SHOW_TOTAL + 0.01)
        self.assertEqual(round_.state, rules.READY)
        self.assertEqual(len(round_.caught), 1)

    def test_bobber_follows_waterline_and_sinks_when_lazy(self):
        round_ = make_round(total=3)
        now = reach_fight(round_, species=rules.LAZY)
        bobber = round_.bobber
        self.assertAlmostEqual(bobber[1], round_.water_y + rules.BOB_DEPTH)
        round_.press(bobber, now)
        self.assertAlmostEqual(round_.bobber[1],
                               round_.water_y + rules.BOB_DEPTH + rules.LAZY_SINK)
        # 水线动了，浮漂跟着动
        round_.update(now + 0.01, water_y=730.0)
        self.assertAlmostEqual(round_.bobber[1],
                               730.0 + rules.BOB_DEPTH + rules.LAZY_SINK)

    def test_escape_resets_to_ready(self):
        round_ = make_round(total=3)
        now = reach_fight(round_)
        arrow = round_.fight.arrow_at(now)
        wrong = {'up': (0, -90), 'down': (0, 90), 'left': (-90, 0), 'right': (90, 0)}[arrow]
        for _ in range(3):
            round_.press((600.0, 700.0), now)
            round_.drag((600.0 + wrong[0], 700.0 + wrong[1]), now)
        events = round_.update(now + 0.01)
        self.assertIn('escape', events)
        self.assertEqual(round_.state, rules.READY)
        self.assertEqual(round_.misses, 1)
        self.assertEqual(round_.caught, [])

    def test_finishes_when_all_fish_are_caught(self):
        round_ = make_round(total=1)
        now = reach_fight(round_, species=rules.LAZY)
        for index in range(rules.LAZY_CLICKS):
            round_.press(round_.bobber, now + index * 0.1)
        round_.update(now + 0.4)
        self.assertEqual(round_.state, rules.SHOWCASE)
        events = round_.update(now + 0.4 + rules.SHOW_TOTAL + 0.01)
        self.assertIn('caught', events)
        self.assertEqual(round_.state, rules.FINISHED)
        view = round_.view(now + rules.SHOW_TOTAL + 0.5)
        self.assertTrue(view['finished'])
        self.assertTrue(view['settlement'])

    def test_shift_pauses_the_clock(self):
        round_ = make_round()
        round_.cast((900.0, 716.0), 0.0)
        round_.update(rules.CAST_FLY_SECONDS + 0.01)
        before = round_.bite_at
        round_.shift(30.0)
        self.assertAlmostEqual(round_.bite_at, before - 30.0)

    def test_clock_text(self):
        self.assertEqual(rules.clock_text(0), '00:00')
        self.assertEqual(rules.clock_text(154), '02:34')
        self.assertEqual(rules.clock_text(-5), '00:00')


class ViewTests(unittest.TestCase):
    def test_view_reports_tension_and_arrow(self):
        round_ = make_round()
        now = reach_fight(round_)
        view = round_.view(now)
        self.assertEqual(view['state'], rules.FIGHT)
        self.assertEqual(view['species'], rules.COMMON)
        self.assertIn(view['arrow'], rules.DIRECTIONS)
        self.assertEqual(view['tension'], 0.0)
        self.assertEqual(view['caught'], 0)

    def test_settlement_lines_have_time_and_count(self):
        lines = rules.settlement_lines(154, [{'species': rules.COMMON}], 3, 1)
        self.assertIn('02:34', lines[0])
        self.assertIn('1', lines[1])
        self.assertTrue(any('脱钩' in line for line in lines))


class VarietyRoundTests(unittest.TestCase):
    """物种在一局里的流转：咬钩记下来、结算留着、脱钩时定格。"""

    def test_view_reports_the_variety_and_its_pace(self):
        round_ = make_round()
        now = reach_fight(round_, variety=rules.SHARK)
        view = round_.view(now)
        self.assertEqual(view['species'], rules.COMMON)
        self.assertEqual(view['variety'], rules.SHARK)
        self.assertEqual(view['variety_label'], '鲨鱼')
        self.assertAlmostEqual(round_.fight.arrow_show, 0.9)
        self.assertAlmostEqual(round_.fight.wrong_tension, 0.48)

    def test_unknown_variety_falls_back_to_the_default(self):
        round_ = make_round()
        now = reach_fight(round_, variety='not-a-fish')
        self.assertEqual(round_.view(now)['variety'], rules.DEFAULT_VARIETY)

    def test_lazy_fish_keeps_its_species_skin(self):
        # 懒鱼与物种正交：不出箭头，但外皮照样是某种鱼
        round_ = make_round(total=3)
        now = reach_fight(round_, species=rules.LAZY, variety=rules.PUFFER)
        view = round_.view(now)
        self.assertEqual(view['variety'], rules.PUFFER)
        self.assertIsNone(view['arrow'])
        self.assertEqual(round_.fight.arrow_show, 1.5)

    def test_catch_remembers_the_variety(self):
        round_ = make_round(total=3)
        now = reach_fight(round_, species=rules.LAZY, variety=rules.PUFFER)
        for index in range(rules.LAZY_CLICKS):
            round_.press(round_.bobber, now + index * 0.1)
        round_.update(now + 0.4)
        round_.update(now + 0.4 + rules.SHOW_TOTAL + 0.01)
        self.assertEqual(len(round_.caught), 1)
        self.assertEqual(round_.caught[0]['species'], rules.LAZY)
        self.assertEqual(round_.caught[0]['variety'], rules.PUFFER)
        self.assertEqual(round_.caught[0]['identity'], 'fish-1')

    def test_escape_freezes_the_tension_and_variety(self):
        # 脱钩的下一帧 fight 就被清掉了，张力/物种必须先定格，否则日志里永远是 0
        round_ = make_round(total=3)
        now = reach_fight(round_, variety=rules.SHARK)
        arrow = round_.fight.arrow_at(now)
        wrong = {'up': (0, -90), 'down': (0, 90), 'left': (-90, 0), 'right': (90, 0)}[arrow]
        for _ in range(3):
            round_.press((600.0, 700.0), now)
            round_.drag((600.0 + wrong[0], 700.0 + wrong[1]), now)
        events = round_.update(now + 0.01)
        self.assertIn('escape', events)
        self.assertAlmostEqual(round_.escape_tension, 1.0, places=6)
        self.assertEqual(round_.escape_variety, rules.SHARK)
        self.assertIsNone(round_.fight)
        self.assertEqual(round_.state, rules.READY)


class ArrowIsAlwaysVisibleTests(unittest.TestCase):
    """箭头必须整轮都在：上一版实机截图里玩家找不到箭头，不知道往哪拖。"""

    def test_arrow_shows_through_the_gap(self):
        fight = rules.Fight(rules.COMMON, ('up', 'down', 'left'), 0.0)
        gap_at = rules.ARROW_SHOW + rules.ARROW_GAP / 2.0
        self.assertIsNone(fight.arrow_at(gap_at))            # 空档里不判定
        state = fight.arrow_state(gap_at)
        self.assertIsNotNone(state)                          # 但画面上仍然有箭头
        self.assertFalse(state['hot'])
        self.assertEqual(state['direction'], 'up')

    def test_arrow_switches_at_the_period_boundary(self):
        fight = rules.Fight(rules.COMMON, ('up', 'down'), 0.0)
        state = fight.arrow_state(rules.ARROW_PERIOD + 0.02)
        self.assertEqual(state['direction'], 'down')
        self.assertTrue(state['hot'])
        self.assertEqual(state['next'], 'up')

    def test_last_300ms_turns_warning(self):
        fight = rules.Fight(rules.COMMON, ('up',), 0.0)
        self.assertFalse(fight.arrow_state(0.2)['leaving'])
        self.assertTrue(fight.arrow_state(rules.ARROW_PERIOD - 0.1)['leaving'])

    def test_progress_only_inside_the_judged_window(self):
        fight = rules.Fight(rules.COMMON, ('up',), 0.0)
        self.assertAlmostEqual(fight.arrow_state(0.0)['progress'], 1.0)
        self.assertLess(fight.arrow_state(rules.ARROW_SHOW * 0.5)['progress'], 0.6)
        self.assertEqual(fight.arrow_state(rules.ARROW_SHOW + 0.1)['progress'], 0.0)

    def test_lazy_fish_never_gets_an_arrow(self):
        fight = rules.Fight(rules.LAZY, ('up', 'down', 'left'), 0.0, variety=rules.SHARK)
        self.assertIsNone(fight.arrow_state(0.1))
        self.assertIsNone(fight.arrow_state(3.0))

    def test_angle_table_covers_all_directions(self):
        self.assertEqual(set(rules.ARROW_ANGLE), set(rules.DIRECTIONS))
        self.assertAlmostEqual(rules.ARROW_ANGLE['up'], 0.0)
        self.assertAlmostEqual(rules.ARROW_ANGLE['right'], 90.0)


class MessageKindTests(unittest.TestCase):
    """提示条的「说的事」与「颜色」：正确＝good、拖错＝bad、脱钩＝escape、上鱼＝catch。"""

    def test_wrong_drag_says_so_with_bad_kind(self):
        round_ = make_round()
        now = reach_fight(round_)
        arrow = round_.fight.arrow_at(now)
        wrong = {'up': (0, -90), 'down': (0, 90), 'left': (-90, 0), 'right': (90, 0)}[arrow]
        round_.press((600.0, 700.0), now)
        round_.drag((600.0 + wrong[0], 700.0 + wrong[1]), now)
        view = round_.view(now)
        self.assertEqual(view['message_kind'], 'bad')
        self.assertIn('方向反了', view['message'])
        self.assertAlmostEqual(view['tension'], rules.WRONG_TENSION, places=6)

    def test_correct_drag_counts_up(self):
        round_ = make_round()
        now = reach_fight(round_)
        arrow = round_.fight.arrow_at(now)
        right = {'up': (0, 80), 'down': (0, -80), 'left': (80, 0), 'right': (-80, 0)}[arrow]
        round_.press((600.0, 700.0), now)
        round_.drag((600.0 + right[0], 700.0 + right[1]), now)
        view = round_.view(now)
        self.assertEqual(view['message_kind'], 'good')
        self.assertIn('1/3', view['message'])

    def test_bite_escape_and_catch_have_their_own_kinds(self):
        round_ = make_round(total=3)
        now = reach_fight(round_, species=rules.LAZY)
        self.assertEqual(round_.view(now)['message_kind'], 'bite')
        for index in range(rules.LAZY_CLICKS):
            round_.press(round_.bobber, now + index * 0.1)
        round_.update(now + 0.4)
        round_.update(now + 0.4 + rules.LAND_SECONDS + 0.01)
        self.assertEqual(round_.view(now + 1.0)['message_kind'], 'catch')

    def test_message_age_is_exposed_for_the_rise_in(self):
        round_ = make_round()
        round_.cast((900.0, 716.0), 0.0)
        self.assertAlmostEqual(round_.view(0.1)['message_age'], 0.1, places=6)



class LootStatsTests(unittest.TestCase):
    """战利品卡上的「体长 / 重量」：同一条鱼每次一致，且落在物种区间里。"""

    def test_same_identity_always_gives_the_same_numbers(self):
        first = rules.loot_stats('C:/Users/x/Desktop/报告.docx', rules.CARP)
        second = rules.loot_stats('C:/Users/x/Desktop/报告.docx', rules.CARP)
        self.assertEqual(first, second)

    def test_different_identities_spread_out(self):
        seen = {rules.loot_stats(f'C:/desktop/图标-{index}.lnk', rules.CRUCIAN)[0]
                for index in range(40)}
        self.assertGreater(len(seen), 4)

    def test_every_variety_stays_inside_its_range(self):
        for variety in rules.VARIETIES:
            (low_length, high_length), (low_weight, high_weight) = rules.LOOT_RANGE[variety]
            for index in range(30):
                length, weight = rules.loot_stats(f'id-{variety}-{index}', variety)
                self.assertGreaterEqual(length, low_length)
                self.assertLessEqual(length, high_length)
                self.assertGreaterEqual(weight, low_weight)
                self.assertLessEqual(weight, high_weight + 0.05)

    def test_text_reads_like_a_card(self):
        self.assertEqual(rules.loot_text(62, 2.7), '体长 62 cm · 重量 2.7 kg')
        self.assertEqual(rules.loot_label(rules.SHARK), '鲨鱼')


class ShowcaseTests(unittest.TestCase):
    """上鱼展示的三段时间轴：拉上岸 → 战利品卡 → 收进鱼篓。"""

    def make(self, now=100.0):
        catch = {'species': rules.COMMON, 'variety': rules.CARP, 'identity': 'fish-7'}
        return rules.Showcase(catch, now, (600.0, 740.0), (520.0, 486.0), (1811.0, 951.0))

    def test_three_phases_in_order(self):
        show = self.make()
        self.assertEqual(show.phase(100.0), 'land')
        self.assertEqual(show.phase(100.0 + rules.SHOW_LAND + 0.01), 'card')
        self.assertEqual(show.phase(100.0 + rules.SHOW_LAND + rules.SHOW_CARD + 0.01), 'pack')
        self.assertEqual(show.phase(100.0 + rules.SHOW_TOTAL + 0.01), 'done')
        self.assertTrue(show.done(100.0 + rules.SHOW_TOTAL + 0.01))

    def test_the_fish_leaves_the_water_and_ends_on_the_deck(self):
        show = self.make()
        start = show.point(100.0)
        self.assertAlmostEqual(start[0], 600.0, delta=24.0)
        self.assertAlmostEqual(start[1], 740.0, delta=2.0)
        # 空中是抛物线：中点明显高过两端
        middle = show.land_point(100.0 + rules.SHOW_LAND * 0.5)
        self.assertLess(middle[1], 700.0)
        landed = show.point(100.0 + rules.SHOW_LAND + 0.01)
        self.assertAlmostEqual(landed[0], 520.0, delta=0.5)
        self.assertAlmostEqual(landed[1], 486.0, delta=0.5)

    def test_tail_sways_from_side_to_side_on_the_way_up(self):
        show = self.make()
        sides = {show.land_mirror(100.0 + rules.SHOW_LAND * step / 12.0) for step in range(12)}
        self.assertEqual(sides, {True, False})
        xs = [show.land_point(100.0 + rules.SHOW_LAND * step / 12.0)[0] for step in range(12)]
        self.assertGreater(max(xs) - min(xs), 8.0)

    def test_card_appears_fast_and_fades_out_before_the_basket(self):
        show = self.make()
        start = 100.0 + rules.SHOW_LAND
        self.assertAlmostEqual(show.card_scale(start), 0.94, places=3)
        self.assertAlmostEqual(show.card_scale(start + 0.2), 1.0, places=2)
        self.assertAlmostEqual(show.card_rise(start), 24.0, places=3)
        self.assertAlmostEqual(show.card_rise(start + 0.3), 0.0, places=3)
        self.assertEqual(show.card_alpha(start + 0.5), 1.0)
        self.assertAlmostEqual(show.card_alpha(start + rules.SHOW_CARD + rules.SHOW_FADE / 2.0),
                               0.5, places=2)

    def test_skip_is_blocked_right_after_the_button_that_landed_the_fish(self):
        show = self.make()
        start = 100.0 + rules.SHOW_LAND
        self.assertFalse(show.skippable(start + 0.05))
        self.assertFalse(show.skip(start + 0.05))
        self.assertTrue(show.skippable(start + rules.SHOW_SKIP_AFTER + 0.01))
        self.assertTrue(show.skip(start + rules.SHOW_SKIP_AFTER + 0.05))
        # 跳过之后立刻进入进篓段，但淡出仍然有 160ms
        moment = start + rules.SHOW_SKIP_AFTER + 0.05
        self.assertEqual(show.phase(moment), 'pack')
        self.assertAlmostEqual(show.card_alpha(moment), 1.0, places=3)
        self.assertLess(show.card_alpha(moment + rules.SHOW_FADE), 0.01)

    def test_the_fish_flies_into_the_basket_at_the_end(self):
        show = self.make()
        middle = show.pack_point(100.0 + rules.SHOW_TOTAL - rules.SHOW_PACK * 0.5)
        self.assertGreater(middle[0], 520.0)          # 已经离开栈桥
        self.assertLess(middle[0], 1811.0)
        end = show.pack_point(100.0 + rules.SHOW_TOTAL)
        self.assertAlmostEqual(end[0], 1811.0, places=3)
        self.assertAlmostEqual(end[1], 951.0, places=3)

    def test_shift_moves_the_whole_timeline(self):
        show = self.make()
        show.shift(30.0)
        # 暂停 30 秒：恢复后「才走到拉上岸段」，不会因为暂停就直接跳到收尾
        self.assertEqual(show.phase(100.0 + 30.0 + rules.SHOW_LAND * 0.5), 'land')
        self.assertEqual(show.phase(100.0 + 30.0 + rules.SHOW_LAND + 0.01), 'card')


class ShowcaseRoundTests(unittest.TestCase):
    def test_catch_only_counts_after_the_showcase_finishes(self):
        round_ = make_round(total=3)
        now = reach_fight(round_, species=rules.LAZY, variety=rules.SHARK)
        for index in range(rules.LAZY_CLICKS):
            round_.press(round_.bobber, now + index * 0.1)
        landed_at = now + 0.4
        round_.update(landed_at)
        self.assertEqual(round_.state, rules.SHOWCASE)
        self.assertEqual(len(round_.caught), 0)          # 卡片还在放，不计入
        view = round_.view(landed_at + 0.1)
        self.assertEqual(view['showcase'], 'land')
        self.assertEqual(view['showcase_variety'], rules.SHARK)
        round_.update(landed_at + rules.SHOW_TOTAL + 0.01)
        self.assertEqual(len(round_.caught), 1)
        self.assertEqual(round_.state, rules.READY)

    def test_showcase_blocks_casting_and_freezes_the_arrow(self):
        round_ = make_round(total=3)
        now = reach_fight(round_)
        arrow = round_.fight.arrow_at(now)
        drag = {'up': (0, 80), 'down': (0, -80), 'left': (80, 0), 'right': (-80, 0)}[arrow]
        for _ in range(rules.SEGMENTS):
            round_.press((600.0, 700.0), now)
            round_.drag((600.0 + drag[0], 700.0 + drag[1]), now)
            now += 0.01
        round_.update(now)
        self.assertEqual(round_.state, rules.SHOWCASE)
        self.assertFalse(round_.can_cast())               # 展示期间不能再甩杆
        self.assertIsNone(round_.view(now + 0.05)['arrow'])

    def test_skip_showcase_shortens_the_card(self):
        round_ = make_round(total=3)
        now = reach_fight(round_, species=rules.LAZY)
        for index in range(rules.LAZY_CLICKS):
            round_.press(round_.bobber, now + index * 0.1)
        landed_at = now + 0.4
        round_.update(landed_at)
        self.assertFalse(round_.skip_showcase(landed_at))          # 拉上岸段不给跳
        card_at = landed_at + rules.SHOW_LAND + rules.SHOW_SKIP_AFTER + 0.02
        round_.update(card_at)
        self.assertTrue(round_.skip_showcase(card_at))
        round_.update(card_at + rules.SHOW_PACK + 0.02)
        self.assertEqual(len(round_.caught), 1)


if __name__ == '__main__':
    unittest.main()
