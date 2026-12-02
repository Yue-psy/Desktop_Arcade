"""玩法注册表：新增第 8 款玩法只改 ``dib/games/__init__.py`` 一处。

这些测试同时守住「入口模块还没写」这个中间状态：
注册表必须能列出全部玩法，而只是把未实现的卡片置灰，不能抛异常。
"""
import unittest

from dib.games import GAMES, available, by_id
from dib.games.base import GameSpec, validate


class RegistryTests(unittest.TestCase):
    def test_seven_games_with_unique_identifiers(self):
        self.assertEqual(len(GAMES), 7)
        self.assertEqual(len({game.id for game in GAMES}), 7)
        self.assertEqual(
            [game.id for game in GAMES],
            ['billiards', 'fishing', 'bowling', 'seesaw', 'dominoes', 'snake', 'hanoi'])

    def test_metadata_is_renderable(self):
        for game in GAMES:
            with self.subTest(game=game.id):
                self.assertRegex(game.id, r'^[a-z][a-z0-9_]*$')
                self.assertRegex(game.accent, r'^#[0-9a-f]{6}$')
                self.assertTrue(game.title.strip())
                self.assertTrue(game.subtitle.strip())
                self.assertIn(':', game.entry)
                self.assertIsInstance(game.touches_icons, bool)

    def test_billiards_is_available_because_its_entry_module_exists(self):
        self.assertIn('billiards', [game.id for game in available()])

    def test_a_missing_entry_module_only_greys_out_its_card(self):
        spec = GameSpec('ghost', '幽灵', '还没写', '#ffffff', 'dib.games.ghost:main')
        self.assertFalse(spec.available())

    def test_unknown_identifier_lists_the_valid_ones(self):
        with self.assertRaises(KeyError) as caught:
            by_id('no_such_game')
        self.assertIn('billiards', str(caught.exception))

    def test_duplicate_identifier_is_rejected(self):
        duplicate = (GameSpec('same', '甲', '说明', '#ffffff', 'dib.ui:main'),
                     GameSpec('same', '乙', '说明', '#ffffff', 'dib.ui:main'))
        with self.assertRaises(ValueError):
            validate(duplicate)

    def test_bad_accent_and_bad_entry_are_rejected(self):
        with self.assertRaises(ValueError):
            validate((GameSpec('ok', '甲', '说明', 'green', 'dib.ui:main'),))
        with self.assertRaises(ValueError):
            validate((GameSpec('ok', '甲', '说明', '#ffffff', 'dib.ui'),))
        with self.assertRaises(ValueError):
            validate((GameSpec('Bad-Id', '甲', '说明', '#ffffff', 'dib.ui:main'),))

    def test_read_only_games_are_declared(self):
        # 这条断言守的是「退出后桌面一位不差」，不是「运行中不碰图标」：
        # 钓鱼 v2 会把图标搬进水里，但 restore() 逐字还原，所以仍是 False。
        # 「写坐标只能走 LayoutSession.place」那条红线在
        # tests/test_fishing_rules.py::WriteChannelRedLineTests 里。
        self.assertFalse(by_id('fishing').touches_icons)
        self.assertTrue(by_id('billiards').touches_icons)


if __name__ == '__main__':
    unittest.main()
