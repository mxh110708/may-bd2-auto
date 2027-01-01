"""每周跑图断线时，已点击的技能留待复核，停止发出地图操作。"""

import unittest
from types import SimpleNamespace
from unittest import mock

import cv2
import numpy as np
from ok.task.exceptions import FinishedException, TaskDisabledException

from src.tasks import recovery
from src.tasks.map_trade.collector import Collector
from src.tasks.map_trade.collector_constants import BATTLE_ACTIONS
from src.tasks.map_trade.models import CollectionResult
from src.tasks.MapCollectionTask import MapCollectionTask
from src.utils import title_screen
from tests import test_map_battle_pause_menu as battle_menu
from tests import test_page_lookalikes as pages
from tests.test_map_partial_skill_bar import BATTLE, CARD
from tests.test_server_error_popup import _box

NOTICE = "field/server_disconnect_6_over_town_issue219_1080.jpg"
WORDS = ("说明", "与服务器断开连接。重新开始游戏（-6）", "确认")


def _vision(names):
    frame = np.zeros((1080, 1920, 3), np.uint8)
    return SimpleNamespace(capture=lambda: frame, ocr_boxes=lambda *_: [_box(n) for n in names])


class ConnectionTest(unittest.TestCase):
    def test_only_disconnect_and_title_interrupt_the_map(self):
        frame = _vision([]).capture()
        self.assertIn("已断开（-6）", recovery.connection_lost(_vision(WORDS), frame))
        title = _vision(["TOUCH TO START"])
        self.assertEqual(recovery.TITLE_WHY, recovery.connection_lost(title, frame))
        for names in (
            ["炼金术", "确认"],
            [*WORDS, "取消"],
            [*WORDS, "购买"],
            ["error:100019", "确认"],
        ):
            self.assertEqual("", recovery.connection_lost(_vision(names), frame))
        for words in ("游戏启动中", "启动游戏中"):
            self.assertTrue(title_screen.still_starting([_box(words)]))

    def test_stop_during_recognition_is_propagated(self):
        for error in (TaskDisabledException, FinishedException):
            vision = _vision([])
            vision.ocr_boxes = mock.Mock(side_effect=error)
            with self.assertRaises(error):
                recovery.connection_lost(vision, vision.capture())

    def test_skill_press_does_not_escape_or_retry_or_discard_the_click(self):
        game, collector, escapes = (
            battle_menu.BarGoneAfterBlindPressTest()._collector_with_blind_press(False)
        )
        collector.vision.ocr_boxes = _vision(WORDS).ocr_boxes
        collector._run_collection = lambda: collector._use_actions(
            BATTLE_ACTIONS, card_id=CARD, map_role=BATTLE
        )
        collector._restore_on_last_field = mock.Mock()
        result = collector.run()
        self.assertFalse(result.success)
        self.assertTrue(result.disconnected)
        self.assertIn("已断开（-6）", result.message)
        self.assertEqual([], escapes)
        self.assertEqual(["压制"], game.presses)
        self.assertNotIn("压制", getattr(collector, "_bad_slots", set()))
        self.assertEqual(
            "clicked", collector.progress.get_action_record(CARD, BATTLE, "压制")["state"]
        )
        collector._restore_on_last_field.assert_not_called()

    def test_disconnect_precedes_skipping_a_card(self):
        collector = object.__new__(Collector)
        collector.task = mock.Mock()
        collector.vision = _vision(WORDS)
        collector._run_collection = lambda: collector._skip_card(None, "回主城失败", 0)
        result = collector.run()
        self.assertTrue(result.disconnected)
        self.assertEqual([], collector._skipped_cards)

    def test_disconnect_hands_recovery_to_task_without_map_navigation_or_catch_up(self):
        task = object.__new__(MapCollectionTask)
        task.info_set = task.log_info = task._save_diagnostic = task._note_phase_problem = (
            mock.Mock()
        )
        task._return_home_after_phases = mock.Mock()
        catch_up = mock.Mock()
        failure = CollectionResult(False, message="已断开", disconnected=True)
        phases = (("地图采集", None, lambda: failure), ("补偷", None, catch_up))
        self.assertFalse(task._run_phases(None, phases))
        task._return_home_after_phases.assert_not_called()
        catch_up.assert_not_called()

    @unittest.skipIf(pages.ONNXPaddleOcr is None, "onnxocr not installed")
    def test_server_notice_over_town(self):
        navigator = pages.navigator_with_real_ocr()
        frame = cv2.imread(str(pages.FIXTURES / NOTICE))
        self.assertEqual("server_error", pages.load_pages()[NOTICE])
        self.assertIn("已断开（-6）", recovery.connection_lost(navigator.vision, frame))
        for name, (check, allowed) in pages.CHECKS.items():
            with self.subTest(check=name):
                self.assertEqual("server_error" in allowed, bool(check(navigator, frame)))
