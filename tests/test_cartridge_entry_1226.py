"""卡带机标题截断与箱庭快速切换的离线回归。"""

import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from src.tasks import FishingTask as fishing
from src.tasks import home_cartridge_guard
from src.tasks.claim_page import ClaimPageMixin
from src.tasks.DoomBookTask import COLLECTION_TITLE_KEYWORDS
from src.tasks.map_trade import navigator_story
from src.tasks.map_trade.navigator import Navigator
from src.tasks.PVPTask import PVPTask
from src.utils.cartridge_collection import COLLECTION_TITLE_PATTERNS

SHELF_READS = (
    "游戏卡带收藏 1 活动任务",  # 繁中 1080p, all ~20 looks of a day
    "游戏卡带收藏 每日任务",
    "遊戲卡帶收藏 1 活動任務",
    "游戏卡珍藏 1 活动任务",
    "游戏卡珍藏集 1",
    "游戏卡珍藏集！活动任务",  # 简中
)
OTHER_READS = (
    "AngusHo 436K 达成装备收藏集",
    "Gmorph ×395K 活动任务",
    "战斗玩法游戏卡带6/6",
    "图鉴 收藏",
    "",
)


class ShelfTitleTest(unittest.TestCase):
    CHECKS = {
        "镜中之战": lambda text: PVPTask._matches_any(text, list(COLLECTION_TITLE_PATTERNS)),
        "末日之书、救赎之塔": lambda text: ClaimPageMixin._title_matches(
            text, COLLECTION_TITLE_KEYWORDS
        ),
        "自动钓鱼": lambda text: fishing.FishingTask._has(text, COLLECTION_TITLE_PATTERNS),
    }

    def test_the_title_without_its_last_word_is_the_page(self):
        for who, check in self.CHECKS.items():
            for text in SHELF_READS:
                with self.subTest(who=who, text=text):
                    self.assertTrue(check(text))
            for text in OTHER_READS:
                with self.subTest(who=who, text=text):
                    self.assertFalse(check(text))

    def test_the_way_to_the_square_reads_it_too(self):
        for reads, shown in ((SHELF_READS, True), (OTHER_READS, False)):
            for text in reads:
                task = SimpleNamespace(
                    capture_frame=lambda: np.zeros((1080, 1920, 3), np.uint8),
                    ocr=lambda **_k: [SimpleNamespace(name=text)],
                )
                with self.subTest(text=text):
                    self.assertEqual(shown, home_cartridge_guard._collection_shown(task))

    def test_the_page_classifier_reads_it_too(self):
        for title in SHELF_READS:
            self.assertTrue(Navigator._card_menu_text(title))
        self.assertTrue(Navigator._card_menu_text("游戏卡珍藏集"))
        for value in (*OTHER_READS, "剧情游戏卡1剧情游戏卡2"):
            self.assertFalse(Navigator._card_menu_text(value))


class FieldQuickSwitchTest(unittest.TestCase):
    def _open(self, page_at=None, field_until=None, key_works=True):
        """The page comes by itself at ``page_at``; the field shows until
        ``field_until``.  (opened, seconds, keys pressed)"""
        now, keys, key_at = [0.0], [], []

        def tick(seconds):
            now[0] += seconds

        def page():
            tick(0.3)
            return (page_at is not None and now[0] >= page_at) or bool(
                key_at and now[0] >= key_at[0] + 0.5
            )

        def tap_key(key, after_sleep=0.0):
            keys.append(key)
            if key_works:
                key_at.append(now[0])
            tick(after_sleep)
            return True

        task = SimpleNamespace(
            sleep=tick, tap_key=tap_key, log_warning=lambda *_a: None, info_set=lambda *_a: None
        )
        navigator = Navigator.__new__(Navigator)
        navigator.task = task
        navigator.vision = SimpleNamespace(capture=lambda: None)
        navigator._status = lambda *_a: None
        navigator._who = lambda: "跑图"
        navigator._field_keycaps_shown = lambda frame=None: (
            not key_at and (field_until is None or now[0] < field_until)
        )
        navigator._ocr_keywords_in_frame = lambda *_a, **_k: (page(), "")
        with mock.patch("src.tasks.map_trade.navigator.monotonic", lambda: now[0]):
            opened = navigator._quick_switch_page_from_field()
        return opened, now[0], keys

    def test_a_press_not_taken_gets_p_after_a_few_seconds(self):
        opened, seconds, keys = self._open()
        self.assertTrue(opened)
        self.assertEqual([navigator_story.FIELD_QUICK_SWITCH_KEY], keys)
        self.assertLess(seconds, 7.0)

    def test_a_page_coming_up_by_itself_gets_no_key(self):
        for page_at, field_until in ((1.0, 1.0), (6.0, 2.0), (9.0, 2.0), (5.0, 3.4)):
            with self.subTest(page_at=page_at):
                opened, _seconds, keys = self._open(page_at=page_at, field_until=field_until)
                self.assertTrue(opened)
                self.assertEqual([], keys)

    def test_p_is_still_pressed_twice_at_most(self):
        opened, seconds, keys = self._open(key_works=False)
        self.assertFalse(opened)
        self.assertEqual(navigator_story.FIELD_QUICK_SWITCH_KEY_PRESSES, len(keys))
        self.assertLess(seconds, 26.0)
