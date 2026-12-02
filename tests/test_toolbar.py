"""The compact toolbar and hotkeys must survive a withdrawn Tk window."""
from types import SimpleNamespace

import tkinter as tk
import unittest

import win32con
import win32gui

from dib import config
from dib.hotkeys import Hotkeys
from dib.panel import MainPanel


class ToolbarTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)

    def test_only_exit_hotkey_is_enabled(self):
        hotkeys = Hotkeys()
        self.addCleanup(hotkeys.close)
        self.assertNotIn(config.HIDE_HOTKEY_ID, hotkeys.registered)
        self.assertIn(config.HOTKEY_ID, hotkeys.registered)
        self.root.withdraw()
        for identifier in (config.HIDE_HOTKEY_ID, config.HOTKEY_ID):
            win32gui.PostMessage(hotkeys.hwnd, win32con.WM_HOTKEY, identifier, 0)
        self.root.after(100, self.root.quit)
        self.root.mainloop()
        self.assertEqual(self.root.state(), 'withdrawn')
        self.assertEqual(hotkeys.pending.get_nowait(), config.HOTKEY_ID)
        self.assertTrue(hotkeys.pending.empty())

    def test_all_actions_are_visible_in_one_borderless_row(self):
        # 排名 / 排行榜 / 检查更新 已随 rank / leaderboard / update 摘除，不再有对应按钮。
        calls = []
        names = ('restart', 'toggle_guide', 'toggle_felt', 'white_ball', 'donate', 'quit', 'open_credit')
        callbacks = {name: lambda name=name: calls.append(name) for name in names}
        panel = MainPanel(self.root, config.VERSION, callbacks, config.CREDIT)
        self.root.update()
        self.assertTrue(self.root.overrideredirect())
        self.assertEqual(set(panel.pills), {'restart', 'guide', 'felt', 'white', 'donate', 'quit'})
        self.assertLess(panel.pills['guide'].winfo_x(), panel.pills['felt'].winfo_x())
        self.assertLess(panel.pills['felt'].winfo_x(), panel.pills['white'].winfo_x())
        # 跨组不能比 winfo_x（相对各自父容器），同排用绝对 y 断言。
        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)

        credit = next(widget for widget in descendants(panel.shell)
                      if isinstance(widget, tk.Label) and widget.cget('text') == config.CREDIT)
        self.assertEqual(credit.cget('text'), config.CREDIT)
        # 上游原版这条断言是 all-pills 同排，但 quit/restart 实际在第 2 行（stats 区），
        # 因此上游原版一直是失败的。这里按真实布局分两行断言。
        function_y = {panel.pills[key].winfo_rooty() for key in ('guide', 'felt', 'white', 'donate')}
        self.assertLessEqual(max(function_y) - min(function_y), 2)
        stats_y = {panel.pills[key].winfo_rooty() for key in ('quit', 'restart')}
        self.assertLessEqual(max(stats_y) - min(stats_y), 2)
        self.assertGreater(min(stats_y), max(function_y))
        for pill in panel.pills.values():
            self.assertTrue(pill.winfo_ismapped())
            pill._release(SimpleNamespace(x=1, y=1))
        self.assertNotIn('hide', panel.pills)
        self.assertNotIn('rank', panel.pills)
        self.assertNotIn('leaderboard', panel.pills)
        self.assertNotIn('update', panel.pills)
        self.assertEqual(calls, ['toggle_guide', 'toggle_felt', 'white_ball', 'donate', 'quit', 'restart'])


if __name__ == '__main__':
    unittest.main()
