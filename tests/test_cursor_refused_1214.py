"""剧情任务锁屏后等待鼠标恢复，无法确认位置时禁止点击。"""

import unittest
from unittest import mock

from src.tasks import BaseBD2Task as base


class _WinError(Exception):
    """pywintypes.error's shape: (code, function, words)."""


class StoryMouseLookTest(unittest.TestCase):
    """YES-BD2 #191 (v0.6.11): 推剧情 looks at the mouse before each press,
    outside operate(); 「(5, 'GetCursorPos', 'Access is denied.')」 ended it."""

    def _story(self, answers, desktop_open):
        from src.tasks.MainStoryTask import MainStoryTask

        task = object.__new__(MainStoryTask)
        answers = iter(answers)
        task.warnings = []
        task.info_set = lambda *_a: None
        task._frozen_watch = None

        def cursor():
            answer = next(answers, (5, 5))
            if isinstance(answer, Exception):
                raise answer
            return answer

        task.sleep = lambda seconds: None
        task.log_info = lambda *a, **k: None
        task.log_warning = lambda text, *a, **k: task.warnings.append(text)
        task._mouse_button_held = lambda: False
        for patch in (
            mock.patch("win32api.GetCursorPos", side_effect=cursor, create=True),
            mock.patch.object(base, "_input_desktop_open", side_effect=[desktop_open, True]),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        return task

    @staticmethod
    def _denied():
        return _WinError(5, "GetCursorPos", "Access is denied.")

    def test_locked_waits_and_goes_on(self):
        for before in ([], [(5, 5)] * 3):  # at the first look, or while it waits
            with self.subTest(looks=len(before)):
                task = self._story([*before, self._denied()], desktop_open=False)
                task._mouse_quiet()
                self.assertEqual(1, len(task.warnings))

    def test_a_short_refusal_is_waited_out(self):
        task = self._story([self._denied()], desktop_open=True)
        task._mouse_quiet()
        self.assertEqual([], task.warnings)

    def test_refused_on_and_on_prevents_the_press(self):
        task = self._story([self._denied()] * 500, desktop_open=True)
        with self.assertRaisesRegex(RuntimeError, "鼠标位置"):
            task._mouse_quiet()

    def test_never_unlocked_says_so_in_player_words(self):
        task = self._story([self._denied()], desktop_open=False)
        with (
            mock.patch.object(base, "wait_for", return_value=None),
            self.assertRaisesRegex(RuntimeError, "解锁超时"),
        ):
            task._mouse_quiet()

    def test_locked_keypress_never_borrows_foreground(self):
        task = self._story([], desktop_open=False)
        task._borrowing = mock.Mock(side_effect=AssertionError("不应尝试切换前景窗口"))
        with mock.patch.object(base, "wait_for", return_value=None):
            self.assertFalse(task._send_game_key(ord("E"), 0.1))

    def test_an_unrelated_access_error_is_propagated(self):
        for error in (_WinError(5, "OpenProcess", "拒绝访问"), _WinError(87, "GetCursorPos", "")):
            with self.subTest(error=error):
                task = self._story([error], desktop_open=False)
                with self.assertRaises(_WinError):
                    task._mouse_quiet()
                self.assertFalse(task.warnings)

    def test_other_errors_are_not_hidden(self):
        task = self._story([ValueError("boom")], desktop_open=True)
        with self.assertRaises(ValueError):
            task._mouse_quiet()

    def test_no_task_reads_the_cursor_on_its_own(self):
        """Through _cursor_position or inside operate() only: anywhere else a
        locked PC ends the item."""
        from pathlib import Path

        root = Path(base.__file__).parent
        # BaseBD2Task: _cursor_position and _click_caption (own except).
        allowed = {"BaseBD2Task.py": 2}
        for path in root.rglob("*.py"):
            code = [line.split("#")[0] for line in path.read_text(encoding="utf-8").splitlines()]
            count = sum("win32api.GetCursorPos" in line for line in code)
            self.assertLessEqual(count, allowed.get(path.name, 0), path)


if __name__ == "__main__":
    unittest.main()
