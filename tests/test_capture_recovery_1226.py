"""持续黑屏、窗口短暂断开和 WGC 无帧超时的离线回归。"""

import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np
from ok.task.exceptions import TaskDisabledException

from src.tasks import recovery
from src.tasks.BaseBD2Task import BaseBD2Task
from src.tasks.map_trade.models import ScreenState


class BlackPictureTest(unittest.TestCase):
    def _go_home(self, back_after_anew, state=ScreenState.UNKNOWN, level=0):
        """Every look is black; ``back_after_anew``: a new capture shows 主页."""
        black = np.full((90, 160, 3), level, np.uint8)
        home = np.full((90, 160, 3), 200, np.uint8)
        now, closed, lines = [0.0], [], []

        def shown():
            return home if closed and back_after_anew else black

        vision = SimpleNamespace(
            capture=shown,
            match=lambda *_a: None,
            passes=lambda *_a: False,
            click_client=lambda *_a, **_k: None,
        )

        class FakeNavigator:
            def __init__(self, _task, _vision):
                self.vision = vision

            def _home_confirmation_signals(self, frame):
                return (frame is home, 0, 0.0, "")

            def classify(self):
                return ScreenState.HOME if shown() is home else state

            def clear_home_announcement(self, _frame, _clicks=0):
                return False

        def tick(seconds=0.0):
            now[0] += max(0.05, float(seconds))

        capture = SimpleNamespace(frame_pool=object())

        def close():
            closed.append(now[0])
            capture.frame_pool = None

        capture.close = close
        capture.start_or_stop = lambda: setattr(capture, "frame_pool", object())
        task = SimpleNamespace(
            config={},
            executor=SimpleNamespace(device_manager=SimpleNamespace(capture_method=capture)),
            info_set=lambda *_a: None,
            log_info=lambda text, *_a, **_k: lines.append(text),
            log_warning=lambda text, *_a, **_k: lines.append(text),
            sleep=tick,
            operate_click=lambda *_a, **_k: self.fail("全黑时禁止点击"),
            tap_key=lambda *_a, **_k: self.fail("全黑时禁止按键"),
            tap_escape=lambda *_a, **_k: self.fail("全黑时禁止按键"),
            release_move_keys=lambda after_sleep=0.0: tick(after_sleep),
        )

        def clock():
            now[0] += 0.01
            return now[0]

        with (
            mock.patch.object(recovery, "Navigator", FakeNavigator),
            mock.patch.object(
                recovery, "Vision", lambda task: SimpleNamespace(ocr_boxes=lambda *a, **k: [])
            ),
            mock.patch.object(recovery, "_handle_dialog", lambda *_a: "none"),
            mock.patch.object(recovery, "_leave_story", lambda *_a: "none"),
            mock.patch.object(recovery, "_keep_failure_picture", lambda *_a: None),
            mock.patch.object(recovery, "monotonic", clock),
        ):
            reached = recovery.recover_to_home(task)
        return reached, now[0], closed, lines, task

    def test_a_new_capture_brings_the_picture_back(self):
        reached, seconds, closed, _lines, _task = self._go_home(back_after_anew=True)
        self.assertTrue(reached)
        self.assertEqual(1, len(closed))
        self.assertLess(seconds, 70)

    def test_dark_loading_frame_with_noise_does_not_enter_navigation(self):
        reached, _, closed, _, _ = self._go_home(True, state=ScreenState.LOADING, level=3)
        self.assertTrue(reached)
        self.assertEqual(1, len(closed))

    def test_black_for_good_stops_with_the_reason(self):
        reached, seconds, closed, lines, task = self._go_home(back_after_anew=False)
        self.assertFalse(reached)
        self.assertEqual(1, len(closed))
        self.assertLess(seconds, 200)  # was ~9 min
        self.assertIn("持续黑屏", task._recovery_why)
        self.assertTrue(any("重启游戏" in line for line in lines))


class ClosedCaptureStartsAgainTest(unittest.TestCase):
    """4K clone 2026-12-26: the capture was dropped to make a new one, and
    ok-script asks only a connected() capture for a picture: 54 s without
    one, until the next click started it."""

    class Capture:
        def __init__(self, pool="pool", starts=True):
            self.frame_pool, self.starts, self.log = pool, starts, []

        def close(self):
            self.log.append("close")
            self.frame_pool = None

        def start_or_stop(self):
            self.log.append("start")
            if self.starts:
                self.frame_pool = "new pool"
            return self.starts

    def _task(self, capture):
        task = BaseBD2Task.__new__(BaseBD2Task)
        task._executor = SimpleNamespace(device_manager=SimpleNamespace(capture_method=capture))
        task.log_info = lambda *_a, **_k: None
        return task

    def test_the_new_capture_runs_at_once(self):
        capture = self.Capture()
        recovery._capture_anew(self._task(capture))
        self.assertEqual(["close", "start"], capture.log)
        self.assertEqual("new pool", capture.frame_pool)

    def test_a_silent_capture_is_started_again_by_itself(self):
        from ok.device.capture_methods import windows_graphics as ok_wgc

        from src.compat import windows_graphics

        capture = self.Capture()
        capture.exit_event = SimpleNamespace(is_set=lambda: False)
        capture.last_frame_time = capture._ok_bd2_pull_started = 0.0
        stubs = {"ok.device.capture_methods.windows_graphics": ok_wgc}
        with (
            mock.patch.dict("sys.modules", stubs),
            mock.patch.object(windows_graphics, "pull_frame", lambda *_a: None),
        ):
            self.assertIsNone(windows_graphics.pull_do_get_frame(capture))
        self.assertEqual(["start", "close", "start"], capture.log)
        self.assertEqual("new pool", capture.frame_pool)

    def test_a_wait_for_a_picture_starts_a_closed_capture(self):
        capture = self.Capture(pool=None)
        task = self._task(capture)
        task._picture_can_come = lambda: True
        task.next_frame = lambda: "picture" if capture.frame_pool else None
        with mock.patch("src.utils.game_size.keep_fixed", lambda _task: False):
            self.assertEqual("picture", task._next_picture())
        self.assertEqual(["start"], capture.log)

    def test_a_running_capture_or_another_kind_is_left_alone(self):
        capture = self.Capture()
        self._task(capture)._start_closed_capture()
        self.assertEqual([], capture.log)
        for other in (None, SimpleNamespace(), SimpleNamespace(frame_pool=None)):
            self._task(other)._start_closed_capture()

    def test_other_capture_and_exiting_capture_are_never_closed(self):
        other = SimpleNamespace(close=mock.Mock())
        recovery._capture_anew(self._task(other))
        other.close.assert_not_called()
        capture = self.Capture()
        capture.exit_event = SimpleNamespace(is_set=lambda: True)
        recovery._capture_anew(self._task(capture))
        self.assertEqual([], capture.log)

    def test_stop_while_restarting_is_propagated(self):
        capture = self.Capture(pool=None)
        capture.start_or_stop = mock.Mock(side_effect=TaskDisabledException())
        task = self._task(capture)
        with self.assertRaises(TaskDisabledException):
            task._start_closed_capture()
        with self.assertRaises(TaskDisabledException):
            recovery._capture_anew(task)
