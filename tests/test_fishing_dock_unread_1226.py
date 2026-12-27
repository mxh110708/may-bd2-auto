"""YES-BD2 #188：雪景和白帆导致码头标题无法识别，右下角两个按钮仍可读。"""

import unittest
from pathlib import Path
from unittest import mock

import cv2

from src.tasks import FishingTask as task_file
from src.tasks import recovery
from src.tasks.fishing import scene
from tests.test_fishing_task import Clock, FakeGame, fake_task
from tests.test_page_lookalikes import ONNXPaddleOcr, navigator_with_real_ocr

FIXTURES = Path(__file__).parent / "fixtures"
SNOW = FIXTURES / "fishing" / "small_window" / "dock_snow_1302_issue188.jpg"
NIGHT_TW = FIXTURES / "home_repeat" / "fishing_dock_tw_2k.jpg"


def title_unread(also=()):
    """保留原始 OCR 框的位置，仅移除标题和指定按钮。"""
    lines = FakeGame.lines

    def misread(game):
        out = lines(game)
        if game.state == "dock":
            x, y, w, h = scene.TITLE_ROI
            out = [
                line
                for line in out
                if not (x <= line[0] <= x + w and y <= line[1] <= y + h) and line[2] not in also
            ]
        return out

    return mock.patch.object(FakeGame, "lines", misread)


class DockWithoutTitleTest(unittest.TestCase):
    def test_home_fish_trap_link_is_pressed_only_once(self):
        clock = Clock()
        game = FakeGame(clock, traditional=False, start="home")
        task = fake_task(game, clock)
        with title_unread(), mock.patch.object(task_file, "monotonic", clock):
            self.assertTrue(task.open_dock_from_home())
        self.assertEqual((1, "dock"), (game.trap_link_clicks, game.state))

    def test_a_run_from_the_dock_and_back_home(self):
        for traditional in (False, True):
            with self.subTest(traditional=traditional):
                clock = Clock()
                game = FakeGame(clock, traditional=traditional, start="dock")
                task = fake_task(game, clock, count=2)
                with title_unread(), mock.patch.object(task_file, "monotonic", clock):
                    self.assertTrue(task.run(), task.info.get("状态"))
                self.assertEqual((2, "home"), (game.landed, game.state))
                self.assertEqual(0, game.trap_link_clicks)

    def test_the_way_home_from_the_boat_does_not_wait(self):
        for traditional in (False, True):
            with self.subTest(traditional=traditional):
                clock = Clock()
                game = FakeGame(clock, traditional=traditional)
                task = fake_task(game, clock)
                with title_unread(), mock.patch.object(task_file, "monotonic", clock):
                    before = clock()
                    self.assertTrue(task.leave_to_home())
                    self.assertLess(clock() - before, 20.0)
                self.assertEqual("home", game.state)

    def test_one_button_alone_is_not_the_dock(self):
        for word in ("多人游戏", "开始钓鱼"):
            with self.subTest(missing=word):
                clock = Clock()
                game = FakeGame(clock, traditional=False, start="dock")
                task = fake_task(game, clock)
                with title_unread(also=(word,)):
                    self.assertFalse(task._at_dock())

    def test_map_title_takes_priority_over_dock_buttons(self):
        clock = Clock()
        game = FakeGame(clock, traditional=False, start="dock")
        task = fake_task(game, clock)
        self.assertFalse(task._at_dock(title=scene.MAP_TITLE[0]))


@unittest.skipIf(ONNXPaddleOcr is None, "onnxocr not installed")
class RealPictureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.navigator = navigator_with_real_ocr()

    def task(self, frame):
        read = self.navigator.task.ocr

        class Task(task_file.FishingTask):
            config = {}

            def info_set(self, *_a, **_k):
                pass

            log_info = log_warning = info_set

            def ocr(self, *_a, frame=None, threshold=0.2, **_k):
                return read(frame=frame, threshold=threshold)

            def next_frame(self):
                return frame

        return object.__new__(Task)

    def test_the_players_snowy_dock(self):
        frame = cv2.imread(str(SNOW))
        self.assertEqual((732, 1302), frame.shape[:2])
        task = self.task(frame)
        self.assertFalse(task._has(task._title(frame), scene.DOCK_TITLE))  # why it failed
        self.assertTrue(task._at_dock())
        self.assertEqual("dock", recovery.fishing_screen(self.navigator.vision, frame))

    def test_buttons_are_read_on_both_historical_fixtures(self):
        for path in (SNOW, NIGHT_TW):
            with self.subTest(picture=path.name):
                task = self.task(cv2.imread(str(path)))
                self.assertTrue(
                    task._at_dock(title="-"),
                    task._words(task.next_frame(), scene.DOCK_BUTTONS_ROI, "码头按钮"),
                )


if __name__ == "__main__":
    unittest.main()
