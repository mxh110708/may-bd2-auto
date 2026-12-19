"""一键日常's 完成日常后关闭游戏 (Leo 2026-10-20 「全部完成无异常错误才关 让用户选择
预设做完不关 更新后提醒用户有改动」): the one-time notice and the close itself."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ok.util.config import Config

from src.tasks.DailyBatchTask import CLOSE_GAME_KEY, DailyBatchTask
from src.utils import game_process


class DefaultOptionTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(mock.patch.object(Config, "config_folder", str(self.folder)))

    def _load(self):
        task = DailyBatchTask(executor=SimpleNamespace(scene=None), app=SimpleNamespace())
        task.load_config()
        return task.config[CLOSE_GAME_KEY]

    def test_new_install_is_off_by_default(self):
        self.assertIs(self._load(), False)
        self.assertIs(self._load(), False)

    def test_saved_choice_is_preserved(self):
        path = self.folder / "DailyBatchTask.json"
        path.write_text(json.dumps({CLOSE_GAME_KEY: True}), encoding="utf-8")
        self.assertIs(self._load(), True)
        self.assertIs(json.loads(path.read_text(encoding="utf-8"))[CLOSE_GAME_KEY], True)
        self.assertIs(self._load(), True)


class ConfirmWindowTest(unittest.TestCase):
    """Leo 2026-10-21: the switch is in the window 一键完成日常 opens."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _ask(self, config, click=False):
        from src.ui.shell import run_confirm

        seen = {}

        def exec_(dialog):
            seen["box"] = dialog.close_game
            if click and dialog.close_game is not None:
                dialog.close_game.click()
            return 0

        batch = SimpleNamespace(config=config, child_tasks=())
        with (
            mock.patch.object(run_confirm.RunConfirm, "exec", exec_),
            mock.patch.object(run_confirm.data, "batch_children", return_value=[]),
        ):
            run_confirm.ask(None, batch)
        return seen["box"]

    def test_box_shows_the_saved_choice_and_keeps_a_click(self):
        config = {CLOSE_GAME_KEY: False}
        box = self._ask(config, click=True)
        self.assertIsNotNone(box)
        self.assertIs(True, config[CLOSE_GAME_KEY])

    def test_when_to_close_shows_only_while_ticked_and_is_kept(self):
        from src.tasks.DailyBatchTask import (
            CLOSE_GAME_WHEN_KEY,
            CLOSE_WHEN_ALWAYS,
            CLOSE_WHEN_CLEAN,
        )
        from src.ui.shell import run_confirm

        config = {CLOSE_GAME_KEY: False, CLOSE_GAME_WHEN_KEY: CLOSE_WHEN_CLEAN}
        seen = {}

        def exec_(dialog):
            seen["hidden_at_first"] = dialog.close_when.isHidden()
            dialog.close_game.click()
            seen["shown_after_tick"] = not dialog.close_when.isHidden()
            dialog.close_when._clicked(CLOSE_WHEN_ALWAYS)
            return 0

        batch = SimpleNamespace(config=config, child_tasks=())
        with (
            mock.patch.object(run_confirm.RunConfirm, "exec", exec_),
            mock.patch.object(run_confirm.data, "batch_children", return_value=[]),
        ):
            run_confirm.ask(None, batch)
        self.assertTrue(seen["hidden_at_first"])
        self.assertTrue(seen["shown_after_tick"])
        self.assertEqual(CLOSE_WHEN_ALWAYS, config[CLOSE_GAME_WHEN_KEY])

    def test_no_box_without_the_setting(self):
        self.assertIsNone(self._ask({}))


class TaskSettingsTest(unittest.TestCase):
    """Leo 2026-10-25: players who auto-run on open never see the confirm
    window, so the same switch is also in 任务设定, next to 关机."""

    def test_switch_sits_before_shutdown(self):
        from src.ui.shell.task_page import BATCH_OPTION_LABELS

        keys = list(BATCH_OPTION_LABELS)
        self.assertLess(keys.index(CLOSE_GAME_KEY), keys.index("完成日常后自动关机"))
        self.assertEqual("完成后关闭游戏", BATCH_OPTION_LABELS[CLOSE_GAME_KEY])

    def test_when_to_close_sits_right_after_the_switch(self):
        from src.tasks.DailyBatchTask import CLOSE_GAME_WHEN_KEY
        from src.ui.shell.task_page import BATCH_OPTION_LABELS

        keys = list(BATCH_OPTION_LABELS)
        self.assertEqual(keys.index(CLOSE_GAME_KEY) + 1, keys.index(CLOSE_GAME_WHEN_KEY))


class CloseGameTest(unittest.TestCase):
    def test_nothing_running_counts_as_closed(self):
        with mock.patch.object(game_process, "_game_processes", return_value=[]):
            self.assertTrue(game_process.close_game())

    def test_cannot_tell_is_not_closed(self):
        with mock.patch.object(game_process, "_game_processes", return_value=None):
            self.assertFalse(game_process.close_game())

    def test_presses_alt_f4_and_waits_until_gone(self):
        import psutil

        game = mock.Mock(pid=42)
        with (
            mock.patch.object(game_process, "_game_processes", return_value=[game]),
            mock.patch.object(game_process, "_press_alt_f4", return_value=1) as press,
            mock.patch.object(psutil, "wait_procs", return_value=([game], [])),
        ):
            self.assertTrue(game_process.close_game(wait=0))
        press.assert_called_once_with({42})
        game.terminate.assert_not_called()
        game.kill.assert_not_called()

    def test_sound_comes_back_before_the_game_is_closed(self):
        # 跑的时候静音 (2026-12-08): a game closed while muted opens muted next
        # time (Windows remembers), so its sound is given back first.
        import psutil

        from src.utils import game_sound

        order = []
        game = mock.Mock(pid=42)
        with (
            mock.patch.object(game_process, "_game_processes", return_value=[game]),
            mock.patch.object(
                game_sound, "before_close", lambda pids: order.append(("sound", pids))
            ),
            mock.patch.object(
                game_process,
                "_press_alt_f4",
                side_effect=lambda pids: order.append(("alt+f4", pids)) or 1,
            ),
            mock.patch.object(psutil, "wait_procs", return_value=([game], [])),
        ):
            self.assertTrue(game_process.close_game(wait=0))
        self.assertEqual(order, [("sound", {42}), ("alt+f4", {42})])

    def test_game_still_open_is_never_forced(self):
        import psutil

        game = mock.Mock(pid=42)
        with (
            mock.patch.object(game_process, "_game_processes", return_value=[game]),
            mock.patch.object(game_process, "_press_alt_f4", return_value=1),
            mock.patch.object(psutil, "wait_procs", return_value=([], [game])),
        ):
            self.assertFalse(game_process.close_game(wait=0))
        game.terminate.assert_not_called()
        game.kill.assert_not_called()

    def test_no_window_to_press_is_not_closed(self):
        with (
            mock.patch.object(game_process, "_game_processes", return_value=[mock.Mock(pid=42)]),
            mock.patch.object(game_process, "_press_alt_f4", return_value=0),
        ):
            self.assertFalse(game_process.close_game(wait=0))


if __name__ == "__main__":
    unittest.main()
