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

    def test_thresholds_are_30_and_60(self):
        self.assertAlmostEqual(rules.crowd_scale(0), 1.0)
        self.assertAlmostEqual(rules.crowd_scale(30), 1.0)
        self.assertAlmostEqual(rules.crowd_scale(31), 0.75)
        self.assertAlmostEqual(rules.crowd_scale(60), 0.75)
        self.assertAlmostEqual(rules.crowd_scale(61), 0.60)
        self.assertAlmostEqual(rules.crowd_scale(500), 0.60)

    def test_crowding_shrinks_length_but_not_height(self):
        plain = rules.body_box(rules.GRASS_CARP, 1.0)
        crowded = rules.body_box(rules.GRASS_CARP, 0.6)
        self.assertEqual(plain[2], crowded[2])      # 体高不动
        self.assertLess(crowded[1], plain[1])       # 体长缩
        self.assertLess(crowded[0], plain[0])       # 画布跟着缩


class BodyBoxTests(unittest.TestCase):
    """鱼的几何：白窗（48px 图标 + 7px 白边 = 62px）必须整块落在鱼身里。"""

    def test_white_window_fits_every_variety(self):
        for variety in rules.VARIETIES:
            for crowd in (1.0, 0.75, 0.6):
                canvas, length, height = rules.body_box(variety, crowd)
                # WINDOW(62) + 两侧各 4–6px 描边 → 体高至少 70，这里留到 70 + 8
                self.assertGreaterEqual(height, rules.WINDOW + 8, f'{variety}@{crowd}')
                self.assertGreaterEqual(length, rules.WINDOW + 8, f'{variety}@{crowd}')
                self.assertGreaterEqual(canvas, max(length, height), f'{variety}@{crowd}')

    def test_elongation_order_is_grass_shark_carp_crucian_puffer(self):
        order = (rules.GRASS_CARP, rules.SHARK, rules.CARP, rules.CRUCIAN, rules.PUFFER)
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
        self.assertEqual(round_.state, rules.LANDING)
        self.assertIsNotNone(round_.landing_point(now))
        round_.update(now + rules.LAND_SECONDS + 0.01)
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
        self.assertEqual(round_.state, rules.LANDING)
        events = round_.update(now + 0.4 + rules.LAND_SECONDS + 0.01)
        self.assertIn('caught', events)
        self.assertEqual(round_.state, rules.FINISHED)
        view = round_.view(now + rules.LAND_SECONDS + 0.5)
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
        round_.update(now + 0.4 + rules.LAND_SECONDS + 0.01)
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


if __name__ == '__main__':
    unittest.main()
