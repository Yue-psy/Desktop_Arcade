"""写坐标限速闸门的回归测试。

为什么这几条断言值得进 CI
--------------------------
2026-12 的发布阻断缺陷：**钓鱼运行时图标在 Shell 里被搬进了水带，屏幕上却不动**
（桌面图标层整块停在开局前那一帧，水面还是空的）。真机实测把根因钉死在
「写坐标写得太勤」上：

* 一次性 ``ShellDesktop.move()`` 把 50 个图标搬进水带 → 屏幕立刻变（原位区
  126880 采样像素变化）；
* 不建任何窗口，只按 30fps 连续 ``move()`` 同一个位置序列 → 屏幕**一像素都不变**
  （原位区 0），停手后约 300ms 才补画最后一帧；
* 节拍降到 2~3.3Hz 时，屏幕在洪泛期间就能跟上。

也就是说 Explorer 会对连续的 ``SelectAndPositionItems`` 做重绘节流：只要下一次
写入来得比它的重绘间隔（实测约 250~300ms）更快，这次重绘就永远排不上号。
所以「写坐标」必须限速 —— 这不是性能优化，是**能不能看见**的问题。

这里的守卫分两层：
1. :class:`IconWriteGate` 的行为（节拍、不空转落闸、第一帧放行）；
2. 源码级守卫：``FishingApp.flush_positions`` 必须真的过这道闸 —— 否则有人
   「为了动画更顺」把限速去掉，图标又会静默地不上屏。
"""
from __future__ import annotations

import ast
import pathlib
import types
import unittest

from dib.games.fishing import ICON_WRITE_INTERVAL, IconWriteGate
from dib.games.fishing import stage as stage_module

PACKAGE = pathlib.Path(stage_module.__file__).parent


class IconWriteGateTests(unittest.TestCase):
    """闸门本身：节拍上限、第一次放行、空写不落闸。"""

    def test_first_frame_is_allowed_immediately(self):
        gate = IconWriteGate()
        self.assertTrue(gate.ready(0.0), '开局落位必须能立刻写下去')
        self.assertTrue(gate.ready(1e9))

    def test_writing_closes_the_gate_for_the_whole_interval(self):
        gate = IconWriteGate(interval=0.4)
        self.assertTrue(gate.wrote(10.0, 7))
        self.assertFalse(gate.ready(10.0))
        self.assertFalse(gate.ready(10.399))
        self.assertTrue(gate.ready(10.4))

    def test_a_write_that_changed_nothing_does_not_close_the_gate(self):
        """``place`` 返回 0 = 没有一条坐标真的变了，不该白白静默一个节拍。

        局末图标全部归位时每一帧都是这种「没有变化」，照样落闸会把下一次真正的
        移动推迟一个节拍，肉眼就是「按 Tab 之后桌面要等一下才回来」。
        """
        gate = IconWriteGate(interval=0.4)
        self.assertFalse(gate.wrote(10.0, 0))
        self.assertTrue(gate.ready(10.0))
        self.assertTrue(gate.ready(10.2))

    def test_thirty_hertz_animation_writes_at_most_three_times_a_second(self):
        """动画线程 30fps、主线程 62Hz 取坐标，真正写 Shell 的次数要压到 3Hz 以下。"""
        gate = IconWriteGate()
        now = 0.0
        writes = []
        for _ in range(int(3 / (1 / 62))):        # 模拟 3 秒的 62Hz 落盘循环
            if gate.ready(now):
                if gate.wrote(now, 5):            # 每一帧都有坐标真的变了
                    writes.append(now)
            now += 1 / 62
        self.assertLessEqual(len(writes), 3 * 3 + 1)
        self.assertGreaterEqual(len(writes), 3 * 2)
        for earlier, later in zip(writes, writes[1:]):
            self.assertGreaterEqual(later - earlier, ICON_WRITE_INTERVAL - 1e-9,
                                    '两次写 Shell 之间必须留够 Explorer 的重绘窗口')

    def test_interval_is_slow_enough_for_explorer_to_repaint(self):
        """红线：间隔不许低于 350ms。

        实测（本机 1920×1080 / 100% DPI，一次性搬 50 个图标、不建任何窗口）：
        30/20/15/10/5Hz 连写时洪泛期间屏幕一像素不动；250ms 仍冻、280ms 开始活、
        300ms 起稳定活。边界在 250~280ms 之间且随负载浮动，所以下限取 350ms。
        想「让图标动画更顺」而把这个值调小的改动，会直接把缺陷带回来。
        """
        self.assertGreaterEqual(ICON_WRITE_INTERVAL, 0.35)
        self.assertEqual(IconWriteGate().interval, ICON_WRITE_INTERVAL)


def _function_source(name):
    source = (PACKAGE / '__init__.py').read_text(encoding='utf-8')
    tree = ast.parse(source, filename='__init__.py')
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f'找不到函数 {name}')


def _calls(node):
    return {child.func.attr for child in ast.walk(node)
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)}


class FlushGoesThroughTheGateTests(unittest.TestCase):
    """源码级守卫：落盘循环必须过闸，不能退回「每帧都写」。"""

    def test_flush_positions_asks_the_gate_before_writing(self):
        calls = _calls(_function_source('flush_positions'))
        self.assertIn('ready', calls, 'flush_positions 没有问闸门，图标会重新不上屏')
        self.assertIn('wrote', calls, '写完必须登记，否则闸门永远不会合上')

    def test_toggle_restore_also_records_its_write(self):
        """按 Tab 是**立刻**写一次，这一次也要登记，不然紧接着的动画帧会把它盖掉。"""
        self.assertIn('wrote', _calls(_function_source('toggle_restore')))


class ReturnedPositionsTests(unittest.TestCase):
    """回到原位的图标要再报一次原位坐标（限速后最后一帧可能停在半路）。"""

    def build(self):
        band = types.SimpleNamespace(left=0, top=900, right=800, bottom=1020,
                                     rows=1, columns=8, cell_x=76, cell_y=100,
                                     width=800, height=120, capacity=8)
        items = [{'id': f'item{index}', 'name': f'f{index}.zip',
                  'x': index * 76, 'y': 0} for index in range(3)]
        return stage_module.build_stage(items, band)

    def test_gone_icons_report_their_original_position(self):
        from dib.games.fishing.overlay import FishingOverlay

        pool = self.build()
        pool.enter(0.0)
        fish = pool.fishes[0]
        pool.send_home(fish.identity, 0.0)
        pool.update(stage_module.HOME_SECONDS + 0.01)
        self.assertEqual(fish.state, stage_module.GONE)
        # Stage.positions() 刻意不报它（已经回去了），但落盘那一侧必须补一次。
        self.assertNotIn(fish.identity, pool.positions())
        returned = FishingOverlay.returned_positions(types.SimpleNamespace(stage=pool))
        self.assertEqual(returned[fish.identity], (fish.home_x, fish.home_y))


if __name__ == '__main__':
    unittest.main()
