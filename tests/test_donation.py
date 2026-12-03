"""打赏窗：并排两张赞赏码，单张缺图只跳过该张，两张都没有才提示。

为什么这些断言值得进 CI
------------------------
赞赏码从「一张（上游作者的）」换成「两张（产品作者的）」之后，最坏的失败方式
不是闪退，而是**静默少一张**：玩家只会看到一种支付方式，还以为作者只收这个。
所以这里同时钉住「两张都在」「文案不再只说微信」「坏图不炸窗口」。

窗口在测试里是 withdraw 的：只校验控件树，不在别人的桌面上弹窗。
"""
import tkinter as tk
import unittest
from unittest.mock import patch

from dib import config, ui


class DonationDialogTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:      # 沙箱/服务会话里没有图形会话
            raise unittest.SkipTest(f'没有可用的图形会话：{error}')
        self.root.withdraw()
        self.addCleanup(self._destroy_root)
        # Toplevel 建出来立刻隐藏：断言的是控件树，不是「窗口有没有弹出来」。
        self._real_toplevel = tk.Toplevel

        def hidden(master=None, **options):
            window = self._real_toplevel(master, **options)
            window.withdraw()
            return window

        patcher = patch.object(tk, 'Toplevel', hidden)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _destroy_root(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def donate(self):
        """跑一遍真实的 ``show_donation()``，返回它建出来的窗口（可能为 None）。"""
        app = object.__new__(ui.DesktopBilliardsApp)
        app.root = self.root
        app.donation = None
        app.show_donation()
        dialog = app.donation
        if dialog is not None:
            self.addCleanup(lambda: dialog.winfo_exists() and dialog.destroy())
        return dialog

    @staticmethod
    def walk(widget):
        yield widget
        for child in widget.winfo_children():
            yield from DonationDialogTests.walk(child)

    def texts(self, dialog):
        return [w.cget('text') for w in self.walk(dialog) if 'text' in w.keys() and w.cget('text')]

    def images(self, dialog):
        return [w for w in self.walk(dialog) if 'image' in w.keys() and w.cget('image')]

    def test_both_payment_codes_are_shown_side_by_side(self):
        dialog = self.donate()
        self.assertIsNotNone(dialog)
        images = self.images(dialog)
        self.assertEqual(len(images), 2)
        texts = self.texts(dialog)
        self.assertIn('微信', texts)
        self.assertIn('支付宝', texts)
        # 文案不再写死「微信扫码」——两种方式并排时那样写会把另一种排除在外。
        self.assertIn('扫码赞赏，感谢支持！', texts)
        self.assertNotIn('微信扫码赞赏，感谢支持！', texts)
        # 免责说明保留。
        self.assertTrue(any('不包含额外功能' in text for text in texts))
        self.assertNotIn('另一种赞赏码暂时无法显示。', texts)

    def test_a_missing_image_only_skips_that_one(self):
        broken = (('donation-missing.jpg', '微信'),) + config.DONATION_IMAGES[1:]
        with patch.object(config, 'DONATION_IMAGES', broken):
            dialog = self.donate()
        self.assertIsNotNone(dialog)
        self.assertEqual(len(self.images(dialog)), 1)
        texts = self.texts(dialog)
        self.assertIn('支付宝', texts)
        self.assertIn('另一种赞赏码暂时无法显示。', texts)

    def test_only_two_broken_images_raise_a_warning(self):
        broken = (('donation-missing-a.jpg', '微信'), ('donation-missing-b.jpg', '支付宝'))
        with patch.object(config, 'DONATION_IMAGES', broken), \
                patch('dib.ui.messagebox.showwarning') as warning:
            dialog = self.donate()
        self.assertIsNone(dialog)
        warning.assert_called_once()

    def test_a_removed_upstream_image_is_not_a_fallback(self):
        """上游作者那张 ``donation.jpg`` 已删除，不能偷偷回退到它。"""
        self.assertFalse((config.ASSETS / 'donation.jpg').exists())
        names = [filename for filename, _caption in config.DONATION_IMAGES]
        self.assertEqual(names, ['donation-wechat.jpg', 'donation-alipay.jpg'])
        for filename in names:
            self.assertTrue((config.ASSETS / filename).is_file(), filename)


if __name__ == '__main__':
    unittest.main()
