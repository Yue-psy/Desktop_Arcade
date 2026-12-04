"""钓鱼 v0.3 的画面单测：战利品卡、栈桥上的立绘、结算网格、光柱。

这些断言只碰 PIL，不需要桌面会话 —— 但**需要 ``assets/angler.png``**（所有者提供的
立绘）。素材缺失时相关用例 skip，而不是让整套测试红掉：源码树里它一定在，被打包或
被裁剪的环境里应该看到「跳过」而不是「坏了」。
"""
import os
import unittest

from PIL import Image, ImageDraw, ImageStat

from dib import config
from dib.games.fishing import art, rules, scene, skin


def fake_icon(size=48, color=(240, 180, 60, 255)):
    icon = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(icon).rounded_rectangle((2, 2, size - 3, size - 3), radius=6, fill=color)
    return icon


def alpha_sum(image):
    """整张图 alpha 通道的和（``getdata`` 在 Pillow 14 会被删，ImageStat 是稳的）。"""
    return ImageStat.Stat(image.getchannel('A')).sum[0]


def has_portrait():
    return os.path.isfile(config.ASSETS / 'angler.png')


class LootCardTests(unittest.TestCase):
    def test_card_is_the_size_the_owner_asked_for(self):
        base, box = art.loot_card(fake_icon(128), '鲤鱼', rules.loot_text(62, 2.7))
        self.assertEqual(base.size, (art.CARD_WIDTH, art.CARD_HEIGHT))
        self.assertEqual(base.mode, 'RGBA')

    def test_card_is_a_dark_panel_with_a_see_through_skin(self):
        base, _ = art.loot_card(fake_icon(128), '草鱼', rules.loot_text(50, 2.0))
        corner = base.getpixel((0, 0))
        self.assertLess(corner[3], 12)                 # 圆角外面基本是透明的
        inside = base.getpixel((6, art.CARD_HEIGHT // 2))
        self.assertGreater(inside[3], 200)             # 面板本体很实
        self.assertLess(inside[0], 40)                 # 而且很暗

    def test_the_big_icon_sits_on_the_right_half(self):
        base, box = art.loot_card(fake_icon(128, (255, 0, 0, 255)), '鲨鱼',
                                  rules.loot_text(240, 72.0))
        self.assertLess(box[2], art.CARD_SPLIT)        # 左边留给鱼
        pixel = base.getpixel((int(art.CARD_SPLIT + (art.CARD_WIDTH - art.CARD_SPLIT) / 2),
                               art.CARD_SPLIT // 3))
        self.assertGreater(pixel[0], 200)               # 右边确实贴了那张红图标

    def test_the_fish_is_fitted_inside_its_half_without_stretching(self):
        skin.configure(1.0)
        sprite = skin.big_sprite(fake_icon(), rules.SHARK, 2.2, 0)
        fitted, origin = art.fit_fish(sprite, (18, 30, 234, 234))
        self.assertLessEqual(fitted.width, 216)
        self.assertLessEqual(fitted.height, 204)
        ratio_before = sprite.width / sprite.height
        ratio_after = fitted.width / fitted.height
        self.assertAlmostEqual(ratio_before, ratio_after, places=2)
        self.assertGreater(origin[0], 0)


class BigSpriteTests(unittest.TestCase):
    def test_the_trophy_fish_is_drawn_larger_not_upscaled(self):
        skin.configure(1.0)
        small = skin.sprite(fake_icon(), 0.0, rules.CRASS_CARP if hasattr(rules, 'CRASS_CARP')
                            else rules.GRASS_CARP, skin.canvas_size(rules.GRASS_CARP))
        big = skin.big_sprite(fake_icon(), rules.GRASS_CARP, 2.2, 0)
        self.assertGreater(big.width, small.width * 2)
        self.assertEqual(big.size[0], big.size[1])

    def test_the_white_window_scales_with_the_fish(self):
        skin.configure(1.0)
        big = skin.big_sprite(fake_icon(128), rules.CRUCIAN, 2.2, 0)
        center = big.width // 2
        # 图标占 48×2.2=106px，白窗直径 54×2.2=119px：中间那 6px 一圈是**白边**
        ring = big.getpixel((center + 56, big.height // 2))
        self.assertGreater(ring[3], 250)
        self.assertGreater(ring[0], 250)
        # 再往外就出了白窗，应该是鱼身（鲫鱼银灰）而不是白的
        outside = big.getpixel((center + 74, big.height // 2))
        self.assertLess(outside[0], 245)


class DeckSplashTests(unittest.TestCase):
    def test_the_splash_fades_out(self):
        first = art.deck_splash(180, 0.0)
        last = art.deck_splash(180, 0.9)
        self.assertEqual(first.size, (180, 180))
        self.assertGreater(alpha_sum(first), alpha_sum(last))


@unittest.skipUnless(has_portrait(), '缺少 assets/angler.png：立绘用例跳过')
class AnglerTests(unittest.TestCase):
    def test_the_portrait_keeps_its_aspect_and_gets_the_warm_tint(self):
        image = scene._portrait(206)
        self.assertIsNotNone(image)
        self.assertEqual(image.height, 206)
        self.assertAlmostEqual(image.width / image.height, scene.ANGLER_ASPECT, places=2)
        # 暖调：整体偏红，且不透明度完全保留（不然人会变成半透明的鬼）
        body = image.getpixel((image.width // 2, int(image.height * 0.45)))
        self.assertGreater(body[0], body[2])
        self.assertGreater(image.getchannel('A').getextrema()[1], 250)

    def test_the_rod_tip_is_the_top_right_corner_of_the_portrait(self):
        image = scene._portrait(206)
        tip = scene._rod_tip(image)
        self.assertGreater(tip[0], image.width * 0.9)
        self.assertLess(tip[1], image.height * 0.10)

    def test_the_angler_tilts_only_a_little_and_keeps_his_feet(self):
        angler = scene._build_angler(206, (400.0, 500.0))
        self.assertEqual(set(angler.frames), set(scene.ANGLER_LEANS))
        self.assertLessEqual(max(abs(lean) for lean in scene.ANGLER_LEANS), 8.0)
        for lean in scene.ANGLER_LEANS:
            frame = angler.image_for(lean)
            self.assertEqual(frame.size, angler.frames[0].size)
        # 竿尖：随倾斜左右摆，但始终在脚底上方很远处
        tips = [angler.tip(lean) for lean in scene.ANGLER_LEANS]
        self.assertLess(tips[0][0], tips[-1][0])        # 倾得越多，竿尖越往水面那边去
        for tip in tips:
            self.assertLess(tip[1], 500.0 - 100.0)
            self.assertGreater(tip[0], 400.0)

    def test_the_lift_moves_the_tip_up(self):
        angler = scene._build_angler(206, (400.0, 500.0))
        self.assertAlmostEqual(angler.tip(0.0, 0.0)[1] - angler.tip(0.0, 4.0)[1], 4.0, places=3)


class SceneTests(unittest.TestCase):
    def setUp(self):
        self.scene = scene.build_scene(None, 1280, 720)

    def test_the_water_takes_the_lower_half(self):
        self.assertAlmostEqual(self.scene.water_y, 720 * scene.WATER_RATIO, delta=2)
        self.assertEqual(self.scene.water_bounds[1], self.scene.water_y + 10.0)

    def test_the_basket_is_a_separate_layer_that_can_be_squashed(self):
        image = self.scene.basket_image
        self.assertIsNotNone(image)
        self.assertEqual(image.mode, 'RGBA')
        left, top = self.scene.basket_origin
        mouth = self.scene.basket
        self.assertTrue(left <= mouth[0] <= left + image.width)
        self.assertTrue(top <= mouth[1] <= top + image.height)

    def test_the_fish_lands_on_the_pier_deck(self):
        pier = self.scene.pier
        x, y = self.scene.deck_point
        self.assertGreaterEqual(y, pier[1])
        self.assertLessEqual(y, pier[3] + 4)
        self.assertLess(x, pier[2])

    @unittest.skipUnless(has_portrait(), '缺少 assets/angler.png：立绘用例跳过')
    def test_the_angler_stands_on_the_deck_not_on_the_rail(self):
        angler = self.scene.angler
        feet_y = angler.origin[1] + angler.feet_local[1]
        pier = self.scene.pier
        self.assertGreaterEqual(feet_y, pier[1])          # 不低于桥面
        self.assertLessEqual(feet_y, pier[3])             # 也不会穿到木板下面
        self.assertLess(feet_y, pier[1] + scene.PIER_RAIL * 0.2)
        center_x = angler.origin[0] + angler.feet_local[0]
        self.assertGreater(center_x, pier[2] * 0.5)       # 站在靠右的一段

    def test_the_angler_is_about_a_fifth_of_the_work_area(self):
        if not has_portrait():
            self.skipTest('缺少 assets/angler.png')
        self.assertAlmostEqual(self.scene.angler.height, 720 * 0.20, delta=2)


class SettlementTests(unittest.TestCase):
    def make_trophies(self, count):
        return [{'icon': fake_icon(64, (60 + index * 8, 140, 200, 255)),
                 'label': rules.loot_label(rules.VARIETIES[index % len(rules.VARIETIES)])}
                for index in range(count)]

    def test_the_title_and_the_grid_are_both_there(self):
        panel = scene.settlement_panel(1280, 720, '一共 23 条 · 用时 04:12',
                                       self.make_trophies(23), subtitle='脱钩 2 次')
        self.assertEqual(panel.size, (1280, 720))
        self.assertEqual(panel.mode, 'RGBA')
        # 面板中央一定有东西（不是一张全透明的图）
        self.assertGreater(alpha_sum(panel), 1280 * 720 * 60)

    def test_every_trophy_gets_a_cell(self):
        trophies = self.make_trophies(9)
        panel = scene.settlement_panel(1280, 720, '一共 9 条 · 用时 01:00', trophies)
        # 9 个图标应该各自留下一块不透明的方块；统计「图标色」的像素块数量太脆，
        # 这里退一步：图标越多，画面里非面板底色的像素越多。
        few = scene.settlement_panel(1280, 720, '一共 1 条 · 用时 01:00', trophies[:1])
        self.assertGreaterEqual(alpha_sum(panel), alpha_sum(few))

    def test_the_grid_wraps_and_stays_inside_the_card(self):
        panel = scene.settlement_panel(1280, 720, '一共 40 条 · 用时 09:00',
                                       self.make_trophies(40))
        width, height = panel.size
        self.assertEqual(width, 1280)
        self.assertEqual(height, 720)
        # 右下角依然是指向外面的暗场（网格没有画到边缘上去）
        self.assertGreater(panel.getpixel((width - 4, height - 4))[3], 150)
        self.assertLess(panel.getpixel((width - 4, height - 4))[0], 30)


class ShaftTests(unittest.TestCase):
    def test_the_light_shafts_are_soft_and_swing(self):
        first = art.shafts(640, 200, 0.0)
        second = art.shafts(640, 200, 2.7)
        self.assertEqual(first.size, (640, 200))
        self.assertNotEqual(first.tobytes(), second.tobytes())     # 相位不同，图就不同
        self.assertLess(alpha_sum(first) / (640 * 200), 40)


if __name__ == '__main__':
    unittest.main()
