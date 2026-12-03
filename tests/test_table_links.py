"""Table credit links share their drawing geometry and require a full click."""
import queue
import unittest

from dib import config
from dib.art import credit_layout
from dib.config import CREDIT, DOUYIN_CREDIT, DOUYIN_URL, REPOSITORY_URL
from dib.overlay import BilliardsOverlay
from dib.table import BilliardsMotion


class TableLinkTests(unittest.TestCase):
    def test_two_rows_fit_below_table_including_offset_screens(self):
        for area in ((0, 0, 640, 480), (-1920, -120, 0, 960), (0, 0, 2560, 1528)):
            game = BilliardsMotion(area, [(48, 48)] * 15)
            _, rows = credit_layout(game, CREDIT + '\n' + DOUYIN_CREDIT)
            self.assertEqual([row[0] for row in rows], [CREDIT, DOUYIN_CREDIT])
            self.assertLess(rows[0][3][3], rows[1][3][1])
            for _, _, _, (l, t, r, b) in rows:
                self.assertGreaterEqual(l, area[0])
                self.assertLessEqual(r, area[2])
                self.assertGreaterEqual(t, game.bounds[3])
                self.assertLessEqual(b, area[3])

    def test_only_same_visible_link_press_and_release_opens(self):
        overlay = object.__new__(BilliardsOverlay)
        overlay.credit_links = [((10, 10, 100, 25), REPOSITORY_URL),
                                ((10, 30, 100, 45), DOUYIN_URL)]
        overlay.credit_was_down = False
        overlay.credit_pressed = None
        overlay.felt_visible = True
        overlay.link_requests = queue.SimpleQueue()
        for y, url in ((15, REPOSITORY_URL), (35, DOUYIN_URL)):
            overlay.update_credit_pointer(20, y, True, True)
            overlay.update_credit_pointer(20, y, False, True)
            self.assertEqual(overlay.link_requests.get_nowait(), url)
        overlay.update_credit_pointer(20, 15, True, True)
        overlay.update_credit_pointer(20, 35, False, True)
        overlay.update_credit_pointer(20, 15, True, False)
        overlay.update_credit_pointer(20, 15, False, False)
        overlay.felt_visible = False
        overlay.update_credit_pointer(20, 15, True, True)
        overlay.update_credit_pointer(20, 15, False, True)
        self.assertTrue(overlay.link_requests.empty())


class CreditIdentityTests(unittest.TestCase):
    """面向用户的署名/链接必须指向本产品作者，不能残留上游作者的个人账号。

    上游的 MIT 义务只要求在 ``AUTHOR`` / ``UPSTREAM_URL`` / ``LICENSE`` 里保留
    版权与来源，**不包括**把他个人的抖音号、GitHub 账号或跳转域名印在界面上。
    """

    # 面向用户的那几个字符串：会出现在工具条、台面、结算卡、桌面水印或浏览器里。
    USER_FACING = ('CREDIT', 'CREDIT_URL', 'DOUYIN_CREDIT', 'DOUYIN_URL',
                   'SITE_TEXT', 'REPOSITORY_URL')
    FORBIDDEN = ('liuxiaogang', 'LLLLLLLLLL')

    def test_no_upstream_personal_handles_reach_the_user(self):
        for name in self.USER_FACING:
            value = getattr(config, name)
            self.assertIsInstance(value, str)
            for forbidden in self.FORBIDDEN:
                self.assertNotIn(forbidden, value, f'{name} 仍指向上游：{value!r}')

    def test_the_author_entry_points_at_the_product_author(self):
        self.assertEqual(config.CREATOR, 'Soul_Yield')
        self.assertEqual(config.CREDIT, 'GitHub@Yue-psy')
        self.assertEqual(config.CREDIT_URL, 'https://github.com/Yue-psy')
        self.assertEqual(config.REPOSITORY_URL, 'https://github.com/Yue-psy')
        self.assertEqual(config.DOUYIN_CREDIT, '作者抖音 @Soul_Yield')
        self.assertEqual(config.SITE_TEXT, config.DOUYIN_CREDIT)

    def test_the_douyin_entry_is_a_search_url_on_douyin_itself(self):
        # 抖音号没有稳定的公开主页地址；跳转域名是上游的统计入口，不能再用。
        self.assertEqual(config.DOUYIN_URL, 'https://www.douyin.com/search/Soul_Yield')
        self.assertTrue(config.DOUYIN_URL.startswith('https://www.douyin.com/'))

    def test_the_upstream_credit_is_still_kept_for_the_mit_licence(self):
        self.assertEqual(config.AUTHOR, 'LXG')
        self.assertIn('liuxiaogang-com/desktop-icon-billiards', config.UPSTREAM_URL)
