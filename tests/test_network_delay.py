import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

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

        self.now = 0.0
        self.enterContext(patch.object(network_delay, "monotonic", lambda: self.now))

    def advance(self, seconds):
        self.now += seconds

    def probe(self, frames):
        task = object.__new__(Probe)
        task._executor = SimpleNamespace(device_manager=None, trigger_tasks=[])
        task.next_frame = Mock(side_effect=frames)
        task._executor.next_frame = task.next_frame
        task.sleep = Mock(side_effect=self.advance)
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

    def test_poll_intervals_and_latest_frame(self):
        spinner, clear = sample("home"), sample("clear")
        for waits in ([], [0.5], [0.5] * 6 + [1] * 7 + [2] * 11):
            with self.subTest(waits=waits):
                frames = [spinner] * len(waits) + ([clear.copy()] if waits else []) + [clear]
                task = self.probe(frames)
                self.assertTrue(task.run())
                self.assertIs(task.received[0], clear)
                expected = waits + [0.3] if waits else []
                self.assertEqual(expected, [c.args[0] for c in task.sleep.call_args_list])
                self.assertEqual(len(frames), task.next_frame.call_count)
                self.assertEqual(3 if len(waits) > 1 else 0, task.log_info.call_count)

    def test_flash_and_missing_frame_reset_confirmation(self):
        spinner, clear = sample("mail"), sample("clear")
        for interruption in (spinner, None, np.empty((0, 0), np.uint8)):
            task = self.probe([spinner, clear.copy(), interruption, clear.copy(), clear])
            self.assertTrue(task.run())
            self.assertIs(clear, task.received[0])
            self.assertEqual([0.5, 0.3, 0.5, 0.3], [c.args[0] for c in task.sleep.call_args_list])

    def test_timeout_never_delivers_stale_frame_and_can_restart(self):
        spinner = sample("sale_rotated")
        task = self.probe([spinner] * 39 + [sample("clear")])
        with patch.object(problem_report, "note_problem") as report:
            self.assertFalse(task.run())
        self.assertEqual(60, self.now)
        self.assertEqual([], task.received)
        self.assertEqual(39, task.next_frame.call_count)
        self.assertIn("网络加载", task._why)
        self.assertIn("60 秒", task._why)
        report.assert_any_call(task, "network", task._why)
        task.log_warning.assert_called_once_with(task._why, notify=True)
        self.assertTrue(task.run())

    def test_last_poll_still_requires_confirmation_before_deadline(self):
        spinner, clear = sample("home"), sample("clear")
        task = self.probe([spinner] * 38 + [clear, clear])
        self.assertTrue(task.run())
        self.assertAlmostEqual(59.8, self.now)
        self.assertIs(task.received[0], clear)

        self.now = 0.0
        task = self.probe([spinner] * 38 + [clear, spinner])
        self.assertFalse(task.run())
        self.assertEqual(60, self.now)
        self.assertFalse(task.received)

    def test_unavailable_frame_cannot_resume_input(self):
        task = self.probe([sample("home")])

        def missing(time_out):
            self.advance(time_out)
            return None

        task._executor.next_frame = missing
        self.assertFalse(task.run())
        self.assertEqual(60, self.now)
        self.assertFalse(task.received)
        self.assertIn("无法获取游戏画面", task._why)

    def test_nested_run_summary_is_emitted_once_and_reset(self):
        logger = Mock()
        clear, spinner = sample("clear"), sample("home")
        with network_delay.track_run(logger):
            for count in (1, 3):
                self.assertTrue(self.probe([spinner] * count + [clear, clear]).run())
            logger.info.assert_not_called()
        logger.info.assert_called_once()
        line = logger.info.call_args.args[0]
        for text in ("触发 2 次", "累计 2.6 秒", "平均 1.3 秒", "最长 1.8 秒", "超时中止 0 次"):
            self.assertIn(text, line)
        with network_delay.track_run(logger):
            self.assertTrue(self.probe([clear]).run())
        logger.info.assert_called_once()

    def test_idle_trigger_does_not_block_executor(self):
        task = self.probe([sample("mail")])
        task._executor.trigger_tasks.append(task)
        self.assertTrue(task.run())
        task.sleep.assert_not_called()

    def test_event_page_guard_survives_two_delays(self):
        from src.tasks import EventBattleTask as event

        task = object.__new__(event.EventBattleTask)
        task._executor = SimpleNamespace(device_manager=None, trigger_tasks=[])
        task.info_set = Mock()
        task.log_info = Mock()
        task.sleep = self.advance
        clear = sample("clear")
        task._executor.next_frame = Mock(side_effect=[sample("home")] * 24 + [clear] * 3)
        with (
            patch.object(event, "monotonic", side_effect=lambda: self.now),
            problem_report.run_scope(task, False),
        ):
            task._resume_guard()
            self.assertIs(clear, task.capture_frame())
            self.assertAlmostEqual(32.3, self.now)
            self.assertIs(clear, task.capture_frame())

    def test_stop_and_exit_interrupt_each_stage_and_confirmation(self):
        spinner, clear = sample("mail"), sample("clear")
        for error in (TaskDisabledException(), FinishedException(), PlayerSteppedIn()):
            for index in (0, 1, 8, 25):
                task = self.probe([spinner] * index + [clear] if index else [spinner])

                def interrupt(seconds):
                    if task.sleep.call_count == index + 1:
                        raise error
                    self.advance(seconds)

                task.sleep.side_effect = interrupt
                with problem_report.run_scope(task, False), self.assertRaises(type(error)) as ctx:
                    task.capture_frame()
                self.assertIs(error, ctx.exception)
                self.assertEqual(index + 1, task.next_frame.call_count)
                task.log_warning.assert_not_called()


FIXTURES = Path(__file__).parent / "fixtures"
# The report keeps its 2560x1440 pictures 1920 wide.
DIALOGS = [
    f"server_wait/ring_redraw_dialog_issue182_b{index}_2k_as_1080.jpg" for index in (2, 4, 5)
]
FIELD_CROP = "server_wait/ring_field_issue152_2k_as_1080_crop100.png"  # around (960, 450)
FROM_4K = "home_recent/other_territory_cn_1920.jpg"


def _read(name, size=None):
    frame = cv2.imread(str(FIXTURES / name))
    assert frame is not None, name
    return frame if size is None else cv2.resize(frame, size, interpolation=cv2.INTER_CUBIC)


class RingOnBigScreensTest(unittest.TestCase):
    def test_ring_over_bright_rewards(self):
        for stem, count in (("banner_issue175", 4), ("card_issue171", 5)):
            for index in range(1, count + 1):
                name = f"server_wait/ring_light_{stem}_b{index}_1080_crop100.png"
                with self.subTest(name=name):
                    frame = np.zeros((1080, 1920, 3), np.uint8)
                    frame[370:470, 910:1010] = _read(name)
                    self.assertTrue(network_delay.visible(frame))
        self.assertFalse(network_delay.visible(np.full_like(frame, 245)))

    def test_2k_pictures_of_two_players(self):
        for name in DIALOGS:
            with self.subTest(name):
                self.assertTrue(network_delay.visible(_read(name, (2560, 1440))))
        field = np.zeros((1080, 1920, 3), np.uint8)
        field[400:500, 910:1010] = _read(FIELD_CROP)
        self.assertTrue(
            network_delay.visible(cv2.resize(field, (2560, 1440), interpolation=cv2.INTER_CUBIC))
        )

    def test_4k_picture(self):
        self.assertTrue(network_delay.visible(_read(FROM_4K, (3840, 2160))))

    def test_the_dialog_without_the_ring_is_not_it(self):
        for name in (
            "infinite_gacha/redraw_dialog_tw_1080.jpg",
            "infinite_gacha/redraw_dialog_tw_1440.jpg",
        ):
            for size in ((1920, 1080), (2560, 1440), (3840, 2160)):
                with self.subTest(name=name, size=size):
                    self.assertFalse(network_delay.visible(_read(name, size)))
