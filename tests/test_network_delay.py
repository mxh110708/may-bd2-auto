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
        self.enterContext(patch("src.utils.task_clock.monotonic", lambda: self.now))
        self.alert = self.enterContext(patch.object(network_delay.player_call, "call"))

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
        for name in ("home", "mail", "sale", "sale_rotated", "merchant", "dark", "clear"):
            for width in (1280, 1920, 2560, 3840):
                with self.subTest(name=name, width=width):
                    self.assertEqual(network_delay.visible(sample(name, width)), name != "clear")
        frame = sample("home")
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        self.assertTrue(network_delay.visible(gray))
        self.assertTrue(network_delay.visible(cv2.cvtColor(gray, cv2.COLOR_GRAY2BGRA)))

    def test_affinity_text_does_not_block_reading_the_panel(self):
        # 「巡逻战甲来访」和分隔线恰好落在预期弧线上，实际没有加载圈。
        for width in (1280, 1920, 2560, 3840):
            with self.subTest(width=width):
                panel = sample("affinity_text", width)
                task = self.probe([panel] * 40)
                self.assertTrue(task.run())
                task.sleep.assert_not_called()
                self.assertIs(task.received[0], panel)

    def test_dark_spinner_clears_to_affinity_text_after_two_fresh_frames(self):
        spinner, panel = sample("dark"), sample("affinity_text")
        task = self.probe([spinner, panel.copy(), spinner, panel.copy()] + [panel] * 40)
        self.assertTrue(task.run())
        self.assertIs(task.received[0], panel)
        self.assertEqual(5, task.next_frame.call_count)
        self.assertAlmostEqual(1.6, self.now)
        task.log_warning.assert_not_called()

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

    def _runner(self, task, *, daily=False):
        from src.tasks.DailyBatchTask import DailyBatchTask

        runner = object.__new__(DailyBatchTask) if daily else task
        runner._executor = executor = task.executor
        runner._paused = False
        executor.current_task = runner
        executor.is_executor_thread = lambda: False
        executor.pause = Mock()
        executor.start = Mock()
        self.enterContext(patch("ok.task.task.communicate"))
        return runner

    def _pause(self, runner, seconds):
        runner.pause()
        self.advance(seconds)
        runner.unpause()

    def test_clone_daily_pause_does_not_expire_the_child_or_inflate_statistics(self):
        from src.ui.shell import clone_flow

        logger = Mock()
        clear = sample("clear")
        task = self.probe([sample("home")] * 3 + [clear.copy(), clear])
        batch = self._runner(task, daily=True)

        def sleep(seconds):
            if task.sleep.call_count == 3:
                self.advance(0.387)
                clone_flow._apply_control()
                self.assertTrue(batch.paused)
                self.advance(92.013)
                clone_flow._apply_control()
                self.assertFalse(batch.paused)
            else:
                self.advance(seconds)

        task.sleep.side_effect = sleep
        with (
            patch.object(clone_flow, "_stop_cancelled_start"),
            patch.object(clone_flow, "_pending_pause", {"on": False}),
            patch.object(clone_flow.clone_desktop, "take_control", side_effect=["pause", "resume"]),
            patch.object(clone_flow.data, "current_task", return_value=batch),
            patch.object(clone_flow.data, "onetime_tasks", return_value=[batch]),
            patch.object(problem_report, "log_control"),
            network_delay.track_run(logger),
        ):
            self.assertTrue(task.run())
        self.assertIs(clear, task.received[0])
        task.log_warning.assert_not_called()
        summary = logger.info.call_args.args[0]
        self.assertIn("累计 1.7 秒", summary)
        self.assertIn("超时中止 0 次", summary)
        self.assertIn("已扣除暂停 92.0 秒", summary)

    def test_paused_runner_does_not_poll_and_stop_remains_immediate(self):
        task = self.probe([sample("home")])
        runner = self._runner(task, daily=True)
        logger = Mock()

        def sleep(seconds):
            if task.sleep.call_count == 1:
                self.advance(0.2)
                runner.pause()
                self.advance(120)
                return  # 即使执行器提前唤醒，仍不能取帧。
            task.executor.current_task = None
            raise TaskDisabledException()

        task.sleep.side_effect = sleep
        with network_delay.track_run(logger), self.assertRaises(TaskDisabledException):
            network_delay.wait_until_clear(task)
        task.next_frame.assert_not_called()
        task.log_warning.assert_not_called()
        self.assertIn("累计 0.2 秒", logger.info.call_args.args[0])
        self.assertIn("已扣除暂停 120.0 秒", logger.info.call_args.args[0])

    def test_settlement_title_can_still_appear_after_loading_and_pause(self):
        from src.tasks.QuickHuntTask import QuickHuntTask

        task = object.__new__(QuickHuntTask)
        task._executor = SimpleNamespace(device_manager=None, trigger_tasks=[])
        batch = self._runner(task, daily=True)
        clear = sample("clear")
        task._executor.next_frame = Mock(side_effect=[sample("home"), clear, clear, clear])
        task._page_title_text = Mock(side_effect=["", "每日结算"])
        task._match = Mock(return_value=SimpleNamespace(score=0.0))
        task.info_set = task.log_info = task.log_warning = Mock()

        def sleep(seconds):
            self.advance(seconds)
            if task.sleep.call_count == 1:
                self._pause(batch, 92)

        task.sleep = Mock(side_effect=sleep)
        with (
            patch("src.tasks.claim_page.monotonic", lambda: self.now),
            problem_report.run_scope(task, False),
        ):
            self.assertTrue(task._wait_for_title("每日结算", ("每日结算",), timeout=3, quiet=True))
        self.assertEqual(2, task._page_title_text.call_count)

    def test_rejected_pause_does_not_freeze_a_later_wait(self):
        spinner = sample("home")
        task = self.probe([spinner] * 40)
        runner = self._runner(task)
        runner.executor.pause.side_effect = RuntimeError("任务已切换")
        with self.assertRaises(RuntimeError):
            runner.pause()
        self.assertIsNone(runner._pauses.since)
        self.assertFalse(task.run())
        self.assertEqual(60, self.now)

    def test_scheduled_slow_frame_still_aborts_without_delivering_it(self):
        task = self.probe([sample("home")])
        self._runner(task, daily=True)._scheduled_run = True

        def late_frame(time_out):
            self.advance(92)
            return sample("clear")

        task.executor.next_frame = late_frame
        self.assertFalse(task.run())
        self.assertEqual(task._why, network_delay.TIMEOUT_MESSAGE)
        self.assertFalse(task.received)
        task.executor.pause.assert_not_called()
        self.alert.assert_not_called()

    def test_timeout_pauses_in_place_and_requires_two_new_frames_after_resume(self):
        spinner, clear = sample("sale"), sample("clear")
        # 超时前已有一帧看似加载完成，不得与继续后的第一帧合并。
        task = self.probe([spinner] * 38 + [clear.copy(), spinner, clear.copy(), clear])
        runner = self._runner(task)
        runner.executor.is_executor_thread = lambda: True
        logger = Mock()

        def sleep(seconds):
            if runner.paused:
                self.assertEqual(60, self.now)
                self.assertFalse(task.received)
                self.advance(150)
                runner.unpause()
            else:
                self.advance(seconds)

        task.sleep.side_effect = sleep
        with (
            network_delay.track_run(logger),
            patch.object(problem_report, "note_problem") as report,
        ):
            self.assertTrue(task.run())
        self.alert.assert_called_once_with(task, network_delay.PAUSE_MESSAGE)
        task.executor.pause.assert_called_once_with(runner)
        self.assertEqual(1, len(task.received))
        self.assertIs(clear, task.received[0])
        self.assertAlmostEqual(210.8, self.now)
        self.assertIn("超时暂停 1 次，超时中止 0 次", logger.info.call_args.args[0])
        self.assertIn("已扣除暂停 150.0 秒", logger.info.call_args.args[0])
        report.assert_not_called()

    def test_daily_pauses_again_after_another_full_window_without_restarting(self):
        task = self.probe([sample("home")])
        batch = self._runner(task, daily=True)
        resumes = []
        clear = sample("clear")

        def capture(time_out):
            self.assertFalse(batch.paused)
            return clear if len(resumes) == 2 else None

        def sleep(seconds):
            if batch.paused:
                resumes.append(self.now)
                self.advance(90)
                batch.unpause()
            else:
                self.advance(seconds)

        task.executor.next_frame = capture
        task.sleep.side_effect = sleep
        self.assertTrue(task.run())
        self.assertEqual([60, 210], resumes)
        self.assertEqual([batch, batch], [c.args[0] for c in task.executor.pause.call_args_list])
        self.assertEqual(2, self.alert.call_count)
        self.alert.assert_called_with(task, network_delay.NO_FRAME_MESSAGE)
        self.assertIs(clear, task.received[0])

    def test_stop_during_automatic_pause_prevents_any_further_capture(self):
        task = self.probe([sample("home")] * 39)
        runner = self._runner(task)

        def sleep(seconds):
            if runner.paused:
                raise TaskDisabledException()
            self.advance(seconds)

        task.sleep.side_effect = sleep
        with self.assertRaises(TaskDisabledException):
            network_delay.wait_until_clear(task)
        self.assertTrue(runner.paused)
        self.assertFalse(task.received)
        self.alert.assert_called_once()

    def test_takeover_after_submit_cannot_restart_a_claim(self):
        task = self.probe([sample("sale")] * 39)
        runner = self._runner(task)
        task._no_redo_why = "已点击免费礼包，请先核对领取结果"

        def sleep(seconds):
            if runner.paused:
                runner.unpause()
                raise PlayerSteppedIn()
            self.advance(seconds)

        task.sleep.side_effect = sleep
        with self.assertRaises(TaskDisabledException) as error:
            task.run()
        self.assertNotIsInstance(error.exception, PlayerSteppedIn)
        self.assertFalse(task.received)
        task.log_warning.assert_called_once_with(task._no_redo_why, notify=True)

    def test_clone_disconnect_while_paused_blocks_new_frames(self):
        task = self.probe([sample("home")] * 39)
        batch = self._runner(task, daily=True)

        def sleep(seconds):
            if batch.paused:
                batch.unpause()
            else:
                self.advance(seconds)

        task.sleep.side_effect = sleep
        with (
            patch.object(network_delay.clone_guard, "input_allowed", side_effect=[True, False]),
            self.assertRaises(TaskDisabledException),
        ):
            task.run()
        self.assertEqual(39, task.next_frame.call_count)
        self.assertFalse(task.received)

    def test_pause_between_confirmations_requires_two_new_frames(self):
        clear = sample("clear")
        task = self.probe([sample("home"), clear.copy(), clear.copy(), clear])
        runner = self._runner(task)

        def sleep(seconds):
            self.advance(seconds)
            if task.sleep.call_count == 2:
                self._pause(runner, 8)

        task.sleep.side_effect = sleep
        self.assertTrue(task.run())
        self.assertIs(task.received[0], clear)

    def test_frame_captured_across_pause_does_not_count_as_a_clear_frame(self):
        clear = sample("clear")
        task = self.probe([sample("sale")])
        runner = self._runner(task)
        frames = iter([clear.copy(), clear.copy(), clear])

        def capture(time_out):
            if task.executor.next_frame.call_count == 1:
                self._pause(runner, 120)
            return next(frames)

        task.executor.next_frame = Mock(side_effect=capture)
        self.assertTrue(task.run())
        self.assertIs(task.received[0], clear)

    def test_multiple_pauses_preserve_time_already_spent_loading(self):
        task = self.probe([sample("home")] * 80)
        runner = self._runner(task, daily=True)
        runner._scheduled_run = True
        logger = Mock()

        def sleep(seconds):
            self.advance(seconds)
            if task.sleep.call_count in (3, 12, 25):
                self._pause(runner, 90)

        task.sleep.side_effect = sleep
        with network_delay.track_run(logger):
            self.assertFalse(task.run())
        self.assertAlmostEqual(330, self.now)
        self.assertEqual(task._why, network_delay.TIMEOUT_MESSAGE)
        self.assertIn("累计 60.0 秒", logger.info.call_args.args[0])
        self.assertIn("超时中止 1 次", logger.info.call_args.args[0])
        self.assertEqual(1, sum("30 秒" in c.args[0] for c in task.log_info.call_args_list))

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
