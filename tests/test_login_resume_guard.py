"""账号、停止和断帧场景使用真实的任务入口及离线执行器。"""

import importlib
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.tasks import SoulWagerTask as soul
from src.tasks import login_resume
from src.tasks.DailyBatchTask import DailyBatchTask
from src.tasks.FishingTask import FishingTask
from src.tasks.run_history import NOT_STARTED_KEY
from src.tasks.TalosTask import TalosTask
from src.tasks.trigger.AutoLoginTask import AutoLoginTask
from src.ui.shell import actions, autorun, clone_flow, data
from src.utils import accounts, login_waiters
from src.utils.wait_limits import LOADING_MAX_SECONDS

engine = importlib.import_module("ok.task.TaskExecutor")


class LoginGuardTest(unittest.TestCase):
    def setUp(self):
        self.account = "1"
        for context in (
            patch.object(accounts, "current_id", lambda: self.account),
            patch.object(accounts, "unreadable", return_value=""),
        ):
            context.start()
            self.addCleanup(context.stop)

    def task(self, cls):
        task = object.__new__(cls)
        login = object.__new__(AutoLoginTask)
        login._enabled, login._finished = True, False
        task._enabled = True
        task._recovery_saw_title = True
        task.name, task.info, task.config = cls.__name__, {}, {}
        task.info_set = task.info.__setitem__
        task.log_info = task.log_warning = login.log_info = login.log_warning = Mock()
        task.disable = lambda: setattr(task, "_enabled", False)
        task._executor = login._executor = SimpleNamespace(
            onetime_tasks=[task],
            current_task=task,
            get_task_by_class={cls: task, AutoLoginTask: login}.get,
            enqueue_onetime_task=Mock(return_value=True),
            remove_onetime_task=Mock(),
        )
        return task, login

    def wait(self, task):
        if isinstance(task, FishingTask):
            return task._wait_for_login(keep_counts=False)
        if isinstance(task, soul.SoulWagerTask):
            return task._wait_for_login()
        if isinstance(task, DailyBatchTask):
            task._settle_login_in_game = lambda: False
            return task.run()
        return task.wait_for_login()

    def test_stopped_during_title_detection_never_requeues(self):
        for cls in (FishingTask, soul.SoulWagerTask, TalosTask, DailyBatchTask):
            with self.subTest(cls=cls):
                task, login = self.task(cls)
                task._enabled = False
                self.assertFalse(self.wait(task))
                self.assertIn(NOT_STARTED_KEY, task.info)
                login._release_login_gated_batch()
                login.executor.enqueue_onetime_task.assert_not_called()
                self.assertFalse(getattr(task, "_start_after_login", False))

    def test_switch_while_waiting_refuses_all_kinds(self):
        for cls in (FishingTask, soul.SoulWagerTask, TalosTask, DailyBatchTask):
            with self.subTest(cls=cls):
                self.account = "1"
                task, login = self.task(cls)
                self.assertTrue(self.wait(task))
                self.account = "2"
                login._release_login_gated_batch()
                self.assertFalse(task._enabled)
                self.assertFalse(task._start_after_login)
                login.executor.enqueue_onetime_task.assert_not_called()

    def test_enqueue_failure_removes_resume_and_disables_task(self):
        for cls in (FishingTask, soul.SoulWagerTask, TalosTask, DailyBatchTask):
            with self.subTest(cls=cls):
                task, login = self.task(cls)
                self.assertTrue(self.wait(task))
                login.executor.enqueue_onetime_task.return_value = False
                login._release_login_gated_batch()
                self.assertFalse(task._enabled)
                self.assertFalse(task._start_after_login)
                self.assertIn("未能", task.info["状态"])
                self.assertIn(NOT_STARTED_KEY, task.info)

    def test_raised_enqueue_error_cleans_up_the_queue_and_history(self):
        task, login = self.task(FishingTask)
        self.assertTrue(self.wait(task))
        login.executor.enqueue_onetime_task.side_effect = RuntimeError("模拟拒绝入队")
        login._release_login_gated_batch()
        self.assertFalse(task._enabled)
        self.assertFalse(task._start_after_login)
        self.assertIsNone(task._login_queued)
        self.assertIn(NOT_STARTED_KEY, task.info)
        login.executor.remove_onetime_task.assert_called_once_with(task)

    def test_stop_after_enqueue_clears_ticket_for_manual_restart(self):
        task, login = self.task(FishingTask)
        self.assertTrue(self.wait(task))
        login._release_login_gated_batch()
        previous = task._login_queued
        with (
            patch.object(data, "onetime_tasks", return_value=[task]),
            patch.object(actions, "_login_task", return_value=None),
            patch.object(clone_flow, "drop_waiting_job", return_value=False),
        ):
            actions.stop(None)
        self.assertTrue(previous.cancelled)
        self.assertIsNone(task._login_queued)
        self.assertFalse(task._enabled)
        login.executor.remove_onetime_task.assert_called_with(task)
        self.account = "2"
        task._enabled = True
        self.assertTrue(login_resume.begin(task))
        self.assertIsNot(task._login_run, previous)
        self.assertEqual(task._login_run.account, "2")

    def test_old_queue_item_cannot_run_under_another_generation(self):
        task, login = self.task(TalosTask)
        self.assertTrue(self.wait(task))
        login._release_login_gated_batch()
        task._login_run = login_resume.Run(self.account)
        self.assertFalse(task.run())
        self.assertFalse(task._enabled)
        self.assertIn(NOT_STARTED_KEY, task.info)

    def test_disabling_login_cancels_special_tasks_before_and_after_enqueue(self):
        for cls in (DailyBatchTask, FishingTask, soul.SoulWagerTask):
            for queued in (False, True):
                with self.subTest(cls=cls, queued=queued):
                    task, login = self.task(cls)
                    login.config = {"_enabled": True}
                    login.executor._wake_executor = Mock()
                    self.assertTrue(self.wait(task))
                    if queued:
                        login._release_login_gated_batch()
                    login.disable()
                    self.assertFalse(task._enabled)
                    self.assertFalse(task._start_after_login)
                    self.assertFalse(login_resume.queued(task))
                    self.assertIn("已关闭自动登录", task.info["状态"])
                    self.assertIn(NOT_STARTED_KEY, task.info)
                    self.assertEqual(login.executor.enqueue_onetime_task.call_count, int(queued))

    def test_changed_account_after_enqueue_cannot_execute(self):
        for cls in (FishingTask, soul.SoulWagerTask, TalosTask, DailyBatchTask):
            with self.subTest(cls=cls):
                self.account = "1"
                task, login = self.task(cls)
                self.assertTrue(self.wait(task))
                login._release_login_gated_batch()
                login.executor.enqueue_onetime_task.assert_called_once_with(task)
                self.account = "2"
                task._run = task.run_claim = task._settle_login_in_game = Mock(
                    side_effect=AssertionError("账号变化后不应开始执行")
                )
                self.assertFalse(task.run())
                self.assertFalse(task._enabled)
                self.assertIn(NOT_STARTED_KEY, task.info)
                self.assertFalse(task._start_after_login)
                login.executor.remove_onetime_task.assert_called_with(task)

    def test_scheduled_switch_waits_during_login_and_after_enqueue(self):
        task, login = self.task(FishingTask)
        self.assertTrue(self.wait(task))
        task.executor.current_task = login
        task.executor.trigger_tasks = [login]
        with (
            patch.object(data, "executor", return_value=task.executor),
            patch.object(autorun, "remaining", return_value=[1]),
            patch.object(accounts, "switch") as switch,
        ):
            for phase in ("waiting", "queued"):
                if phase == "queued":
                    login._release_login_gated_batch()
                self.assertEqual(autorun.should_start(False, scheduled=True), "busy")
                self.assertFalse(data.switch_account("2"))
            switch.assert_not_called()

    def test_no_frames_during_login_end_wait_even_if_executor_skips_trigger(self):
        for skipped in (False, True):
            with self.subTest(skipped=skipped):
                task, login = self.task(FishingTask)
                self.assertTrue(self.wait(task))
                login.trigger_interval = 0
                login.config = {"_enabled": True}
                login._state = "waiting"
                login._login_retry_not_before = 0
                login._login_clicked_at = None
                login.capture_frame = Mock(side_effect=RuntimeError("无帧"))
                login._set_stage = login._set_action = login.info_set = Mock()
                login._game_closed = lambda: False
                login.executor.current_task = login
                capture = SimpleNamespace()
                login.executor.device_manager = SimpleNamespace(capture_method=capture)
                with (
                    patch("src.tasks.trigger.AutoLoginTask.monotonic") as clock,
                    patch("src.compat.windows_graphics.start_again") as restart,
                    patch("src.utils.scheduled_start.mark_run_pending") as pending,
                ):
                    for now in (0, 12, 20, LOADING_MAX_SECONDS + 1):
                        clock.return_value = now
                        if login.should_trigger() and not skipped:
                            login.run()
                    self.assertFalse(task._enabled)
                    self.assertFalse(task._start_after_login)
                    self.assertIn("画面", task.info["状态"])
                    restart.assert_called_once_with(capture, restart=True)
                    pending.assert_called_with(False)
                    login._release_login_gated_batch()
                    login.executor.enqueue_onetime_task.assert_not_called()

    def test_real_executor_skipping_run_still_reaches_the_no_frame_limit(self):
        task, login = self.task(FishingTask)
        self.assertTrue(self.wait(task))
        task._enabled = False  # 执行器在第一次 run 正常返回后禁用原任务
        login.config = {"_enabled": True}
        login._game_closed = lambda: False
        login.trigger_interval = 0
        login.run = Mock(side_effect=AssertionError("首帧失败时执行器应跳过 run"))
        ex = task.executor
        ex.lock, ex.exit_event, ex.paused = threading.RLock(), threading.Event(), False
        ex.onetime_task_queue = []
        ex.trigger_tasks = [login]
        ex.trigger_task_index = -1
        ex.trigger_sleep = ex.destroy = ex.reset_scene = ex._get_wake_version = Mock()
        ex._wait_for_activity = lambda *_: ex.exit_event.set()
        ex.next_trigger_delay = lambda: 1
        ex._frame = None
        ex._last_frame_time = 0
        ex.current_task = None
        ex.next_task = lambda: engine.TaskExecutor.next_task(ex)
        elapsed = 0

        def no_frame(**_):
            nonlocal elapsed
            elapsed += 4
            if elapsed > LOADING_MAX_SECONDS + 8:
                ex.exit_event.set()
            return None

        ex.next_frame = no_frame
        with (
            patch("src.tasks.trigger.AutoLoginTask.monotonic", lambda: elapsed),
            patch("src.compat.windows_graphics.start_again") as restart,
            patch("src.utils.scheduled_start.mark_run_pending"),
            patch.object(engine, "communicate"),
        ):
            engine.TaskExecutor.execute(ex)
        self.assertLessEqual(elapsed, LOADING_MAX_SECONDS + 4)
        restart.assert_called_once()
        login.run.assert_not_called()
        self.assertFalse(task._start_after_login)
        self.assertIn("未获取到游戏画面", task.info["状态"])

    def test_capture_recovery_and_another_request_get_new_deadlines(self):
        task, login = self.task(FishingTask)
        self.assertTrue(self.wait(task))
        login._login_retry_not_before = None
        login.capture_frame = Mock(return_value="有效帧")
        login._game_draws_nothing = Mock(return_value=True)
        with (
            patch("src.tasks.trigger.AutoLoginTask.monotonic") as clock,
            patch("src.compat.windows_graphics.start_again", return_value=True),
        ):
            clock.return_value = 0
            self.assertFalse(login._check_login_frames())
            clock.return_value = 30
            login.run()
            self.assertIsNone(login._capture_request)
            clock.return_value = 50
            self.assertFalse(login._check_login_frames())
            task.cancel_resume()
            self.assertTrue(login_resume.begin(task))
            self.assertTrue(self.wait(task))
            clock.return_value = 120
            self.assertFalse(login._check_login_frames())
            self.assertTrue(task._start_after_login)

    def test_clone_staged_task_does_not_start_after_no_frame_or_account_change(self):
        for cause in ("no_frame", "changed"):
            with self.subTest(cause=cause):
                task, login = self.task(FishingTask)
                pending = login_waiters.Pending("1")
                self.account = "1"
                with (
                    patch.dict(
                        clone_flow._waiting_job,
                        {"task": task, "run_mode": None, "login": pending},
                        clear=True,
                    ),
                    patch.object(clone_flow, "_check_started_job", return_value=False),
                    patch.object(data, "busy", return_value=False),
                    patch.object(actions, "start") as start,
                    patch("ok.core.events.communicate"),
                    patch("src.tasks.trigger.AutoLoginTask.monotonic") as clock,
                    patch("src.utils.scheduled_start.mark_run_pending"),
                ):
                    if cause == "no_frame":
                        login.config = {"_enabled": True}
                        clock.return_value = 0
                        self.assertFalse(login._check_login_frames())
                        clock.return_value = LOADING_MAX_SECONDS + 1
                        self.assertTrue(login._check_login_frames())
                        self.assertIn("未获取到游戏画面", pending.failure)
                    else:
                        self.account = "2"
                    clone_flow._run_pending_job()
                    self.assertFalse(clone_flow._waiting_job)
                    start.assert_not_called()

    def test_executor_does_not_run_soul_again_after_protection(self):
        for reason in ("account", "config"):
            with self.subTest(reason=reason):
                self.account = "1"
                task, _ = self.task(soul.SoulWagerTask)
                task.exit_after_task = False
                ex = task._executor
                ex.onetime_task_queue = [task]
                ex.lock, ex.exit_event, ex.paused = threading.RLock(), threading.Event(), False
                ex.trigger_tasks = []
                ex.current_task = None
                ex.reset_scene = ex.destroy = ex._get_wake_version = ex.next_trigger_delay = Mock()
                ex._wait_for_activity = lambda *_: ex.exit_event.set()
                ex.next_frame = lambda **_: True
                picked = []

                def next_task():
                    selection = engine.TaskExecutor.next_task(ex)
                    picked.append(selection[0])
                    if len(picked) > 1:
                        ex.exit_event.set()
                        return None, False, False
                    return selection

                ex.next_task = next_task

                def claim():
                    self.account = "2"
                    task._checked_account()

                task.run_claim = claim
                with (
                    patch.object(engine, "communicate"),
                    patch.object(engine, "prevent_sleeping"),
                    patch.object(
                        soul.options, "load", return_value={} if reason == "account" else None
                    ),
                ):
                    engine.TaskExecutor.execute(ex)
                self.assertEqual(picked, [task, None])
                self.assertFalse(task._enabled)
                self.assertFalse(task._start_after_login)
                ex.remove_onetime_task.assert_called_with(task)


if __name__ == "__main__":
    unittest.main()
