"""桌面分身 never changes the game's own 画面模式.

A player on 2026-12-05 (简中, via Leo): 「我现在用那个系统镜像，怎么会把我游戏搞全屏，
怎么设置都换不回来窗口化」.  The tool in the clone pressed Alt+Enter on any
windowed game (twice per game window, and again for every new game window),
so 窗口模式 chosen in the game's 设置 was switched back to fullscreen.  Now
nothing sends Alt+Enter; a framed window that does not fit the clone's screen
stays borderless while the clone is open.
"""

import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src.utils import game_size

ROOT = Path(__file__).resolve().parents[1]


def _executor(width=1920, height=1080):
    method = SimpleNamespace(width=width, height=height, connected=lambda: True)
    window = SimpleNamespace(exists=True, width=width, height=height)
    return SimpleNamespace(
        device_manager=SimpleNamespace(capture_method=method, hwnd_window=window)
    )


class _Task:
    def __init__(self, found):
        self.executor = found
        self.info = {}
        self.infos = []
        self.warnings = []

    def info_set(self, key, value):
        self.info[key] = value

    def log_info(self, message, notify=False):
        self.infos.append(message)

    def log_warning(self, message, notify=False):
        self.warnings.append(message)


def _reset():
    game_size._last_notified["at"] = 0.0
    game_size._last_failed_fix.clear()
    game_size._last_failed_fix["at"] = 0.0
    game_size._to_restore.clear()


class NoAltEnterTest(unittest.TestCase):
    def test_nothing_in_the_tool_sends_alt_enter(self):
        # Alt+Enter toggles the game's own 全屏/窗口模式 and the game keeps it.
        offenders = [
            str(path.relative_to(ROOT))
            for path in (ROOT / "src").rglob("*.py")
            if re.search(r"\bVK_RETURN\b", path.read_text(encoding="utf-8"))
        ]
        self.assertEqual([], offenders)

    def test_clone_no_longer_switches_the_game_to_fullscreen(self):
        from src.ui.shell import clone_flow

        self.assertFalse(hasattr(clone_flow, "_make_game_fullscreen"))
        self.assertNotIn("fullscreen", clone_flow._publish.__code__.co_names)


class CloneCoverForRunTest(unittest.TestCase):
    def setUp(self):
        _reset()

    def tearDown(self):
        _reset()

    def _cover(self, found, why=""):
        calls = []

        def cover(target):
            calls.append(target)
            return why

        cover.calls = calls
        return cover

    def test_framed_window_off_the_clone_screen_stays_covered_after_run(self):
        found = _executor()
        task = _Task(found)
        cover = self._cover(found)
        given_back = []
        with game_size.fixed_for_run(
            task, off_screen=lambda e: True, cover=cover,
            restore=lambda entry: given_back.append(entry) or "",
        ):
            self.assertEqual([found], cover.calls)
            self.assertEqual([], given_back)
            self.assertEqual(game_size.clone_cover_message(), task.info[game_size.NOTICE_KEY])
        self.assertEqual([], given_back)
        self.assertEqual({}, game_size._to_restore)
        self.assertEqual([], task.warnings)

    def test_window_that_fits_or_outside_the_clone_is_left_alone(self):
        found = _executor()
        task = _Task(found)
        cover = self._cover(found)
        with game_size.fixed_for_run(task, off_screen=lambda e: False, cover=cover):
            pass
        self.assertEqual([], cover.calls)
        self.assertEqual({}, task.info)

    def test_cover_that_failed_says_why_and_the_run_goes_on(self):
        found = _executor()
        task = _Task(found)
        cover = self._cover(found, why="游戏窗口已最小化，请先恢复窗口。")
        self.assertFalse(game_size.fix_or_warn(task, off_screen=lambda e: True, cover=cover))
        self.assertEqual(1, len(task.infos))
        self.assertEqual(
            "桌面分身中的游戏窗口未能铺满分身画面：游戏窗口已最小化，请先恢复窗口。", task.infos[0]
        )
        self.assertEqual({}, game_size._to_restore)

    def test_outside_the_clone_nothing_is_checked(self):
        with mock.patch("src.utils.clone_desktop.in_clone", return_value=False):
            self.assertFalse(game_size.clone_window_off_screen(_executor()))

    def test_cover_does_not_register_a_window_to_restore(self):
        from src.ui import manual_resolution

        found = _executor()
        found.device_manager.hwnd_window.hwnd = 77
        found.device_manager.hwnd_window.do_update_window_size = mock.Mock()
        with mock.patch.object(manual_resolution, "cover_monitor", return_value=True) as cover:
            self.assertEqual("", game_size.cover_clone_screen(found))
        cover.assert_called_once_with(77)
        self.assertEqual({}, game_size._to_restore)
        restore = mock.Mock()
        game_size.give_back_now(_Task(found), restore=restore)
        restore.assert_not_called()

    def test_idle_cover_uses_game_handle_and_does_not_repeat_the_resize(self):
        import win32con

        from src.ui import manual_resolution
        from src.ui.shell import clone_flow
        from src.utils import clone_desktop

        hwnd, bounds = 77, (-1920, 0, 0, 1080)
        backend = mock.Mock()
        backend.is_window.return_value = True
        backend.is_minimized.return_value = False
        backend.is_maximized.return_value = False
        backend.get_monitor_bounds.return_value = bounds
        # The rect alone can already match the monitor while the frame is present.
        backend.get_window_rect.return_value = bounds
        backend.get_style.return_value = win32con.WS_CAPTION | win32con.WS_THICKFRAME

        def set_style(_hwnd, style):
            backend.get_style.return_value = style

        backend.set_style.side_effect = set_style
        with (
            mock.patch.object(clone_desktop, "in_clone", return_value=True),
            mock.patch.object(clone_flow, "_game_window", return_value=hwnd),
            mock.patch.object(manual_resolution, "Win32WindowBackend", return_value=backend),
        ):
            self.assertTrue(game_size.ensure_clone_screen_covered())
            self.assertFalse(game_size.ensure_clone_screen_covered(SimpleNamespace(hwnd=hwnd)))
            backend.is_minimized.return_value = True
            self.assertFalse(game_size.ensure_clone_screen_covered())
        backend.set_window_pos.assert_called_once_with(hwnd, bounds, frame_changed=True)
        self.assertFalse(
            backend.get_style.return_value & (win32con.WS_CAPTION | win32con.WS_THICKFRAME)
        )
        self.assertEqual({}, game_size._to_restore)



if __name__ == "__main__":
    unittest.main()
