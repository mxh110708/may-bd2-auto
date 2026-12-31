"""单项任务遇到标题画面时应让出执行器，登录完成后仅恢复一次。"""

import unittest
from types import SimpleNamespace
from unittest import mock

from src.tasks import login_resume, recovery
from src.tasks.BaseBD2Task import GAME_BACK_SECONDS, LOGIN_WAITS_MAX, BaseBD2Task
from src.tasks.DailyBatchTask import DailyBatchTask, WeeklyBatchTask
from src.tasks.FishingTask import FishingTask
from src.tasks.recovery import ReturnHomeTask
from src.tasks.run_history import NOT_STARTED_KEY
from src.tasks.SoulWagerTask import SoulWagerTask
from src.tasks.TalosTask import TalosTask
from src.tasks.trigger.AutoLoginTask import AutoLoginTask


class SingleTaskTest(unittest.TestCase):
    def make(self, cls=TalosTask, enabled=True, finished=False):
        task = object.__new__(cls)
        login = object.__new__(AutoLoginTask)
        login._enabled, login._finished = enabled, finished
        self.started, self.shown, self.ran = [], {}, []
        executor = SimpleNamespace(
            onetime_tasks=[task],
            current_task=task,
            get_task_by_class={cls: task, AutoLoginTask: login}.get,
            enqueue_onetime_task=lambda one: self.started.append(one) or True,
        )
        task._executor = login._executor = executor
        task.name = "塔洛斯战术教材"
        task.info, task.info_set = self.shown, self.shown.__setitem__
        for each in (task, login):
            each.log_info = each.log_warning = lambda *_a, **_k: None
        # What makes a run a real one (guarded_run), without a screen.
        task._action_interval_lock = object()
        task._accounts_stop = task._setup_stops = lambda: False
        task.run_claim = lambda: self.ran.append(1) or True
        task.log_completion = lambda *_a, **_k: None
        patches = (
            mock.patch(
                "src.tasks.BaseBD2Task.game_size.fixed_for_run", lambda _t: mock.MagicMock()
            ),
            mock.patch(
                "src.tasks.BaseBD2Task._run_tallied",
                lambda t, run, args, kwargs, *_a: run(t, *args, **kwargs),
            ),
        )
        for each in patches:
            each.start()
            self.addCleanup(each.stop)
        return task, login

    def at_title(self, title=True):
        def recover(task, *_a, **_k):
            task._recovery_saw_title = title
            task._recovery_why = recovery.TITLE_WHY if title else ""
            return not title

        patch = mock.patch.object(recovery, "recover_to_home", recover)
        patch.start()
        self.addCleanup(patch.stop)

    def test_it_waits_for_the_login_and_is_started_by_it(self):
        task, login = self.make()
        self.at_title()
        self.assertTrue(task.run())  # not a failure
        self.assertEqual([], self.ran)
        self.assertIn("等待自动登录", self.shown["状态"])
        self.assertIn(NOT_STARTED_KEY, self.shown)  # 今天做完了 is not written down
        self.assertTrue(login._gated_batch_waiting())
        self.assertEqual(task.name, login._waiting_run_name())
        login._release_login_gated_batch()
        self.assertEqual([task], self.started)
        self.assertTrue(task._enabled)
        self.assertIn(NOT_STARTED_KEY, self.shown)  # 尚未取出队列，不能提前记成功
        login._release_login_gated_batch()
        self.assertEqual([task], self.started)  # once
        self.at_title(False)
        self.assertTrue(task.run())
        self.assertEqual([1], self.ran)
        self.assertNotIn(NOT_STARTED_KEY, self.shown)

    def restarting(self, task, gone_at=0, back=True):
        """The game that was just opened closes itself, then comes back:
        there is no window from look ``gone_at`` on, for a while."""
        window = SimpleNamespace(exists=gone_at > 0)
        task._executor.device_manager = SimpleNamespace(hwnd_window=window)
        self.now, self.looks = 0.0, 0

        def recover(one, *_a, **_k):
            self.looks += 1
            if self.looks == gone_at:
                window.exists = False
            if not window.exists:
                raise RuntimeError("未能从 BD2 截取画面：游戏窗口不见了")
            one._recovery_saw_title = True
            return False

        def sleep(seconds):
            self.now += seconds
            window.exists = back and self.now >= 24

        task.sleep = sleep
        for each in (
            mock.patch.object(recovery, "recover_to_home", recover),
            mock.patch("src.tasks.BaseBD2Task.time.monotonic", lambda: self.now),
        ):
            each.start()
            self.addCleanup(each.stop)

    def test_a_game_that_restarts_itself_is_waited_for(self):
        # 2K live 2026-12-31 12:01: no window for 17 s as the task began; it
        # ran on the title screen instead of waiting for the login.
        for cls in (TalosTask, ReturnHomeTask):
            for gone_at in (0, 1):  # gone before the first look, or at it
                with self.subTest(cls=cls.__name__, gone_at=gone_at):
                    task, _login = self.make(cls)
                    self.restarting(task, gone_at)
                    self.assertTrue(task.run())
                    self.assertTrue(task._start_after_login)
                    self.assertEqual([], self.ran)
                    self.assertEqual(24, self.now)

    def test_a_game_that_does_not_come_back_is_not_waited_for_forever(self):
        task, _login = self.make()
        self.restarting(task, back=False)
        self.assertFalse(task.run())
        self.assertEqual([], self.ran)
        self.assertFalse(task._start_after_login)
        self.assertLessEqual(self.now, GAME_BACK_SECONDS)

    def test_an_item_of_the_batch_does_not_wait_for_the_window(self):
        task, _login = self.make()
        self.restarting(task)
        task._executor.current_task = object()
        task.run()
        self.assertEqual(0, self.now)

    def test_return_home_waits_too(self):
        task, login = self.make(ReturnHomeTask)
        self.at_title()
        self.assertTrue(task.run())
        self.assertTrue(task._start_after_login)
        login._release_login_gated_batch()
        self.assertEqual([task], self.started)

    def test_disabled_login_never_runs_a_task_on_the_title(self):
        task, _login = self.make(enabled=False)
        self.at_title()
        self.assertFalse(task.run())
        self.assertIn("标题画面", self.shown["状态"])
        self.assertFalse(self.ran)

    def test_disabling_auto_login_cancels_a_waiting_single(self):
        task, login = self.make()
        self.at_title()
        self.assertTrue(task.run())
        login.config = {"_enabled": True}
        login._executor.remove_onetime_task = mock.Mock()
        login._executor._wake_executor = mock.Mock()
        login.disable()
        login._release_login_gated_batch()
        self.assertFalse(self.started)
        self.assertFalse(task._start_after_login)
        self.assertIn("已关闭自动登录", self.shown["状态"])

    def test_stop_during_title_detection_does_not_resume_later(self):
        task, login = self.make()
        self.at_title()
        task._enabled = False
        self.assertFalse(task.run())
        login._release_login_gated_batch()
        self.assertFalse(self.started)
        self.assertFalse(self.ran)

    def test_a_failed_enqueue_does_not_leave_an_enabled_task(self):
        task, login = self.make()
        self.at_title()
        self.assertTrue(task.run())
        login._executor.enqueue_onetime_task = lambda _: False
        login._release_login_gated_batch()
        self.assertFalse(task._enabled)
        self.assertFalse(task._start_after_login)
        self.assertIn(NOT_STARTED_KEY, self.shown)
        self.assertIn("未能加入队列", self.shown["状态"])

    def test_terms_message_reaches_pending_singles_in_overview_order(self):
        task, login = self.make()
        self.at_title()
        self.assertTrue(task.run())
        other = object.__new__(ReturnHomeTask)
        other.info, other.name = {}, "回到主页"
        other.log_info = task.log_info
        other.info_set = other.info.__setitem__
        self.assertTrue(login_resume.wait(other))
        login._executor.onetime_tasks.append(other)
        login._tell_waiting_batches("请手动确认使用条款")
        self.assertIn("使用条款", self.shown["状态"])
        self.assertEqual(self.shown["状态"], other.info["状态"])
        self.assertEqual(task.name, login._gated_batch_label())
        login._release_login_gated_batch()
        login._release_login_gated_batch()
        self.assertEqual([task, other], self.started)

    def test_no_login_to_wait_for(self):
        for state in ({"enabled": False}, {"finished": True}):
            with self.subTest(**state):
                task, _login = self.make(ReturnHomeTask, **state)
                self.at_title()
                self.assertFalse(task.run())
                self.assertIn("回到主页失败", self.shown["状态"])
                self.assertIn("标题画面", task._why)
                self.assertFalse(task._start_after_login)

    def test_a_start_that_met_no_title_screen_runs_at_once(self):
        task, _login = self.make()
        self.at_title(False)
        self.assertTrue(task.run())
        self.assertEqual([1], self.ran)
        self.assertFalse(task._start_after_login)

    def test_an_item_of_the_batch_leaves_the_waiting_to_the_batch(self):
        task, _login = self.make()
        task._executor.current_task = object()
        self.at_title()
        task.run()
        self.assertFalse(task._start_after_login)

    def test_it_waits_only_so_often(self):
        task, _login = self.make(ReturnHomeTask)
        self.at_title()
        for _ in range(LOGIN_WAITS_MAX):
            self.assertTrue(task.run())
        self.assertFalse(task.run())
        task.cancel_resume()  # the player presses 开始
        self.assertTrue(task.run())

    def test_stop_and_a_login_given_up_end_the_wait(self):
        task, login = self.make(ReturnHomeTask)
        self.at_title()
        task.run()
        task.cancel_resume()
        login._release_login_gated_batch()
        self.assertEqual([], self.started)
        task.run()
        task.disable = mock.Mock()
        self.assertTrue(login._cancel_login_gated_batches())
        task.disable.assert_called_once()
        self.assertIn("未执行", self.shown["状态"])
        self.assertFalse(login._gated_batch_waiting())

    def test_the_runs_with_their_own_way_keep_it(self):
        for cls in (DailyBatchTask, WeeklyBatchTask):
            self.assertFalse(issubclass(cls, BaseBD2Task))
        for cls in (FishingTask, SoulWagerTask):
            with self.subTest(cls=cls.__name__):
                self.assertFalse(cls._waits_the_common_way())
        self.assertTrue(BaseBD2Task._waits_the_common_way())
        self.assertTrue(TalosTask._waits_the_common_way())


if __name__ == "__main__":
    unittest.main()
