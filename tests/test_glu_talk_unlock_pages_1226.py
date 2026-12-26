"""格鲁Talk 相遇结束后，识别解锁提示并安全返回对话（YES-BD2 #187）。"""

import unittest

import cv2
import numpy as np

from src.tasks.glu_talk import screen
from src.tasks.GluTalkTask import GluTalkTask
from tests import test_glu_talk as base


def masked_page(*, button=True):
    picture = base.frame("cg_page_tw").copy()
    picture[960:1040, :600] = 20
    if not button:
        picture[960:1040, 1500:1810] = 20
    return picture


class UnlockPageTest(unittest.TestCase):
    def test_player_banners_and_settings_button(self):
        for banner in (
            "获得好感度特效！",
            "获得心契之约！ 可通过主界面心契之约按钮进行互动。",
            "获得好感度动画！",
        ):
            with self.subTest(banner=banner):
                self.assertEqual(screen.SCENE_CG, screen.dialog_scene([], banner))
        for button in ("主界面设置", "主画面设定"):
            self.assertEqual(screen.SCENE_CG, screen.dialog_scene([], "", button))
        for other in ("返回主界面", "返回战场", "主画面"):
            self.assertEqual("", screen.dialog_scene([], "商店", other))

    def test_event_takes_priority_over_the_background(self):
        event = base.words(
            ("是否进行相遇事件", 960, 500),
            ("可进行次数：2次", 960, 550),
            ("取消", 857, 682),
            ("确认", 1060, 683),
        )
        self.assertEqual(
            screen.SCENE_EVENT, screen.dialog_scene(event, "获得好感度动画", "主界面设置")
        )

    def test_back_arrow_needs_a_match_and_no_confirmation_or_cost(self):
        task = object.__new__(GluTalkTask)
        task.config = {}
        task._dialog_boxes = lambda frame: []
        page = masked_page(button=False)
        for size in ((1280, 720), (1920, 1080), (2560, 1440), (3840, 2160)):
            with self.subTest(size=size):
                self.assertTrue(task._back_arrow_shown(cv2.resize(page, size)))
        self.assertFalse(task._back_arrow_shown(np.zeros_like(page)))
        for text in ("取消", "确定", "钻石 30", "购买次数"):
            task._dialog_boxes = lambda frame, text=text: base.words((text, 960, 550))
            self.assertFalse(task._back_arrow_shown(page), text)


@unittest.skipIf(base.ONNXPaddleOcr is None, "onnxocr not installed")
class UnlockFlowTest(unittest.TestCase):
    def test_only_the_unlock_page_has_the_button(self):
        for path in sorted(base.FIXTURES.glob("*.jpg")):
            button = screen.joined(base.read(base.frame(path.stem), screen.CG_BUTTON_ROI))
            expected = screen.SCENE_CG if path.stem == "cg_page_tw" else ""
            self.assertEqual(expected, screen.dialog_scene([], "", button), path.stem)

    def play(self, page):
        flow = base.FlowTest()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        game = base.Game(flow.clock, left=3, episodes=9, cg_at=2)
        plain = game.picture
        game.picture = lambda: page if game.over == "cg" else plain()
        task, result = flow.run_task(game)
        self.assertTrue(result, task.logs)
        self.assertEqual((3, 0), (game.events, game.left))
        self.assertEqual([], task.saved)
        self.assertIn(screen.CG_BACK_POINT, game.clicks)
        return task.logs

    def test_button_alone_is_enough(self):
        logs = self.play(masked_page())
        self.assertTrue(any("已识别相遇解锁页" in line for line in logs))
        self.assertFalse(any("返回箭头" in line for line in logs))

    def test_unreadable_page_uses_only_the_back_arrow_after_retries(self):
        logs = self.play(masked_page(button=False))
        self.assertTrue(any("返回箭头" in line for line in logs))
