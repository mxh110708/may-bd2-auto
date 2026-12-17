import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import cv2
import numpy as np
from ok.task.exceptions import FinishedException, TaskDisabledException

from src.tasks import problem_report
from src.tasks.BaseBD2Task import BaseBD2Task, PlayerSteppedIn
from src.utils import network_delay


def sample(name, width=1920):
    # 只保留实机加载圈附近 60×60 的像素，无账号和资源信息。
    with np.load(Path(__file__).parent / "fixtures/network_spinner.npz") as data:
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[390:450, 930:990] = data[name]
    return cv2.resize(frame, (width, width * 9 // 16))


class Probe(BaseBD2Task):
    def run(self):
        self.received.append(self.capture_frame())
        return True


class NetworkDelayTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("src.tasks.BaseBD2Task.game_size.keep_fixed", return_value=False))

    def probe(self, frames):
        task = object.__new__(Probe)
        task._executor = SimpleNamespace(device_manager=None, trigger_tasks=[])
        task.next_frame = Mock(side_effect=frames)
        task.sleep = Mock()
        task.info_set = Mock()
        task.log_info = Mock()
        task.log_warning = Mock()
        task.received = []
        return task

    def test_spinner_on_light_and_dark_backgrounds_and_scaled_frames(self):
        for name in ("home", "mail", "sale", "sale_rotated", "merchant", "clear"):
            for width in (1280, 1920, 2560, 3840):
                with self.subTest(name=name, width=width):
                    self.assertEqual(network_delay.visible(sample(name, width)), name != "clear")
        frame = sample("home")
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        self.assertTrue(network_delay.visible(gray))
        self.assertTrue(network_delay.visible(cv2.cvtColor(gray, cv2.COLOR_GRAY2BGRA)))

    def test_uniform_ring_and_missing_star_rejected(self):
        frame = sample("sale")
        frame[414:426, 954:966] = 0
        self.assertFalse(network_delay.visible(frame))
        frame.fill(0)
        cv2.circle(frame, (960, 420), 4, (230,) * 3, -1)
        cv2.circle(frame, (960, 420), 22, (230,) * 3, 5)
        self.assertFalse(network_delay.visible(frame))

    def test_fresh_frame_delivered_after_zero_one_or_two_waits(self):
        for waits in ([], [1], [1, 30], [1, 30, 30]):
            clear = sample("clear")
            task = self.probe([sample("home")] * len(waits) + [clear])
            self.assertTrue(task.run())
            self.assertIs(task.received[0], clear)
            self.assertEqual([call(seconds) for seconds in waits], task.sleep.call_args_list)
            self.assertEqual(len(waits) + 1, task.next_frame.call_count)

    def test_timeout_never_delivers_stale_frame_and_can_restart(self):
        task = self.probe(
            [
                sample("sale"),
                sample("sale_rotated"),
                sample("mail"),
                sample("home"),
                sample("clear"),
            ]
        )
        with patch.object(problem_report, "note_problem") as report:
            self.assertFalse(task.run())
        self.assertEqual([call(1), call(30), call(30)], task.sleep.call_args_list)
        self.assertEqual([], task.received)
        self.assertEqual(4, task.next_frame.call_count)
        self.assertIn("网络加载", task._why)
        self.assertIn("60 秒", task._why)
        report.assert_any_call(task, "network", task._why)
        task.log_warning.assert_called_once_with(task._why, notify=True)
        self.assertTrue(task.run())

    def test_unavailable_frame_cannot_resume_input(self):
        task = self.probe([sample("home"), None, None, None])
        self.assertFalse(task.run())
        self.assertEqual([call(1), call(30), call(30)], task.sleep.call_args_list)
        self.assertFalse(task.received)
        self.assertIn("无法获取游戏画面", task._why)

    def test_idle_trigger_does_not_block_executor(self):
        task = self.probe([sample("mail")])
        task._executor.trigger_tasks.append(task)
        self.assertTrue(task.run())
        task.sleep.assert_not_called()

    def test_event_page_guard_survives_two_delays(self):
        from src.tasks import EventBattleTask as event

        now = [0.0]
        task = object.__new__(event.EventBattleTask)
        task._executor = SimpleNamespace(device_manager=None, trigger_tasks=[])
        task.info_set = Mock()
        task.log_info = Mock()
        task.sleep = lambda seconds: now.__setitem__(0, now[0] + seconds)
        clear = sample("clear")
        task.next_frame = Mock(side_effect=[sample("home")] * 3 + [clear, clear])
        with (
            patch.object(event, "monotonic", side_effect=lambda: now[0]),
            problem_report.run_scope(task, False),
        ):
            task._resume_guard()
            self.assertIs(clear, task.capture_frame())
            self.assertEqual(61, now[0])
            self.assertIs(clear, task.capture_frame())

    def test_stop_and_exit_interrupt_either_wait(self):
        for error in (TaskDisabledException(), FinishedException(), PlayerSteppedIn()):
            for index in (0, 1, 2):
                task = self.probe([sample("mail")] * 3)
                task.sleep.side_effect = [None] * index + [error]
                with problem_report.run_scope(task, False), self.assertRaises(type(error)) as ctx:
                    task.capture_frame()
                self.assertIs(error, ctx.exception)
                self.assertEqual(index + 1, task.next_frame.call_count)
                task.log_warning.assert_not_called()
