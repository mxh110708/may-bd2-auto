"""启动时已进入游戏的专属检查，不允许单帧误判或切号后沿用旧任务。"""

import unittest
from unittest import mock

import numpy as np

from src.tasks import recovery
from src.tasks.trigger import AutoLoginTask as login_module
from src.tasks.trigger.AutoLoginTask import AutoLoginTask, MatchResult


class LoginLooksAtOnceTest(unittest.TestCase):
    def setUp(self):
        self.now = [1000.0]
        self.inside = True
        self.looks = 0
        self.home_works = True

        def look(_task):
            self.looks += 1
            return self.inside

        for patch in (
            mock.patch.object(login_module, "monotonic", lambda: self.now[0]),
            mock.patch.object(recovery, "in_game_page", look),
            mock.patch.object(recovery, "recover_to_home", self._home),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.trips = []

    def _home(self, _task):
        self.trips.append(self.now[0])
        return self.home_works

    def _task(self, *, waiting=True, panel=False, text=""):
        miss = MatchResult(-1.0, (0, 0), (0, 0), pixel_score=-1.0)
        task = AutoLoginTask.__new__(AutoLoginTask)
        task.config, task._no_login_signal_since = {}, None
        task._finished, task._state, task.logged_in = False, "waiting", False
        for name in ("log_info", "log_warning", "info_set"):
            setattr(task, name, lambda *_a, **_k: None)
        task._set_stage = task._set_action = task._release_login_gated_batch = lambda *_a: None
        task.mark_logged_in = lambda: setattr(task, "logged_in", True)
        task._run_waits_for_login = lambda: waiting
        task._waiting_run_name = lambda: "自动钓鱼"
        task._login_page_ocr = lambda _frame: ([], text)
        for name in ("_maintenance_blocks", "_terms_dialog_blocks", "_server_notice_blocks",
                     "_is_browndustx_confirm", "_title_without_touch", "_already_fishing",
                     "_rest_when_nobody_waits"):
            setattr(task, name, lambda *_a: False)
        task._find_update_download_button = task._find_browndustx_confirm_ocr_box = lambda *_a: None
        task._download_progress_text = lambda *_a: ""
        task._match = lambda *_a: miss
        task._is_browndustx_present = lambda *_a: panel
        return task

    def _poll(self, task, seconds):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        end = self.now[0] + seconds
        while self.now[0] < end and not task._finished:
            task._wait_browndustx_then_login(frame)
            self.now[0] += 1.0

    def test_home_within_seconds_not_three_minutes(self):
        # panel=True is the live case: 每日结算 passed for the BrownDustX panel.
        for panel in (False, True):
            with self.subTest(taken_for_the_panel=panel):
                self.now[0], self.trips = 1000.0, []
                task = self._task(panel=panel)
                self._poll(task, 30)
                self.assertTrue(task._finished and task.logged_in)
                self.assertEqual([1001.0], self.trips)

    def test_one_look_alone_is_not_enough(self):
        task = self._task()
        self.assertFalse(task._already_in_game_page(""))
        self.inside = False
        self.assertFalse(task._already_in_game_page(""))
        self.inside = True
        self.now[0] += login_module.IN_GAME_LOOK_SECONDS
        self.assertFalse(task._already_in_game_page(""))
        self.assertEqual([], self.trips)

    def test_replacing_a_waiter_needs_two_new_reads(self):
        from src.tasks.login_resume import Run

        task = self._task()
        old, new = Run("1"), Run("1")
        current = [old]
        task._frame_waiters = lambda: tuple(current)
        with mock.patch.object(Run, "matches", return_value=True):
            self.assertFalse(task._already_in_game_page(""))
            current[0] = new
            self.assertFalse(task._already_in_game_page(""))
            self.assertEqual([], self.trips)
            self.assertTrue(task._already_in_game_page(""))

    def test_a_login_loading_is_looked_at_every_few_seconds_only(self):
        self.inside = False
        task = self._task()
        self._poll(task, 60)
        self.assertEqual(60 / login_module.IN_GAME_LOOK_SECONDS, self.looks)
        self.assertEqual([], self.trips)

    def test_nobody_waiting_or_the_panel_read_is_left_alone(self):
        for kwargs in ({"waiting": False}, {"text": "BrownDustX 1.9.4 CONFIRM"}, {"text": "BDX"}):
            with self.subTest(**kwargs):
                self._poll(self._task(**kwargs), 30)
                self.assertEqual(0, self.looks)

    def test_a_way_home_that_fails_is_not_pressed_for_ever(self):
        self.home_works = False
        task = self._task()
        self._poll(task, login_module.PRELOGIN_QUIET_RECOVERY_SECONDS)
        self.assertEqual(login_module.EARLY_HOME_TRIES, len(self.trips))
        gaps = [b - a for a, b in zip(self.trips, self.trips[1:])]
        self.assertTrue(all(gap >= login_module.SPECIAL_PAGE_RETRY_SECONDS for gap in gaps))
        # The check behind it goes on as before.
        self.home_works = True
        self._poll(task, 60)
        self.assertTrue(task._finished)


if __name__ == "__main__":
    unittest.main()
