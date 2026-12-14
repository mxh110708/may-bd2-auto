import inspect
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cv2
import numpy as np
from ok.task.exceptions import FinishedException, TaskDisabledException

from src.tasks.BaseBD2Task import CartridgeSpecialPageResult, PlayerSteppedIn
from src.tasks.map_trade import action_icons
from src.tasks.map_trade.models import MatchResult, ScreenState
from src.tasks.map_trade.navigator import Navigator
from src.tasks.map_trade.navigator_constants import FIRST_CARD_PAID_DIALOG_MESSAGE
from src.tasks.map_trade.vision import Vision
from src.tasks.MapTradeTask import MAP_VISION_THRESHOLD_KEY
from tests.helpers.recognition_fixtures import load_fhd_bgr

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "map_trade" / "video_fhd"
STORY_FIXTURES = ("story_sandbox_ready.png", "story_sandbox_used.png")


def _with_non_black_bg(frame: np.ndarray) -> np.ndarray:
    out = frame.copy()
    out[300:780, 600:1300] = 90
    return out


def _clear_group_buttons(frame: np.ndarray) -> np.ndarray:
    out = frame.copy()
    out[970:1055, 1630:1790] = 0
    return out


def _with_group_two(frame: np.ndarray) -> np.ndarray:
    out = _clear_group_buttons(frame)
    cv2.circle(out, action_icons.SKILL_GROUP_CENTERS_REFERENCE[2], 18, (0, 220, 255), -1)
    return out


def _clear_minimap(frame: np.ndarray) -> np.ndarray:
    out = frame.copy()
    out[360:430, 425:480] = 0
    return out


class _FieldHudTask:
    """Minimal task surface for real Vision and Navigator field-HUD tests."""

    vision_threshold_key = MAP_VISION_THRESHOLD_KEY

    def __init__(self, frames, clock: list[float], *, ocr_handler=None) -> None:
        self.config = {MAP_VISION_THRESHOLD_KEY: 0.72, "加载页面等待秒数": 15.0}
        self._frames = list(frames)
        self._clock = clock
        self._ocr_handler = ocr_handler
        self.captures = 0
        self.sleeps: list[float] = []
        self.clicks: list[tuple] = []
        self.inputs: list[tuple] = []
        self.infos: list[tuple] = []
        self.logs: list[str] = []
        self.warnings: list[str] = []
        self.errors: list[str] = []
        self.saved_frames: list[tuple[str, np.ndarray]] = []
        self.special_pages: list[dict] = []

    def set_frames(self, frames) -> None:
        self._frames = list(frames)

    def capture_frame(self):
        self.captures += 1
        if not self._frames:
            raise AssertionError("capture exceeded finite frame queue")
        item = self._frames.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def sleep(self, seconds: float) -> None:
        duration = float(seconds)
        self.sleeps.append(duration)
        self._clock[0] += duration

    def operate_click(self, *args, **kwargs) -> None:
        self.clicks.append((args, kwargs))
        self.inputs.append(("operate_click", args, kwargs))

    def click(self, *args, **kwargs) -> None:
        self.inputs.append(("click", args, kwargs))

    def send_key(self, *args, **kwargs) -> None:
        self.inputs.append(("send_key", args, kwargs))

    def press_key(self, *args, **kwargs) -> None:
        self.inputs.append(("press_key", args, kwargs))

    def tap_escape(self, *args, **kwargs) -> None:
        self.inputs.append(("tap_escape", args, kwargs))

    def info_set(self, *args) -> None:
        self.infos.append(args)

    def log_info(self, message, *_args, **_kwargs) -> None:
        self.logs.append(str(message))

    def log_warning(self, message, *_args, **_kwargs) -> None:
        self.warnings.append(str(message))

    def log_error(self, message, *_args, **_kwargs) -> None:
        self.errors.append(str(message))

    def ocr(self, **kwargs):
        if self._ocr_handler is not None:
            return self._ocr_handler(**kwargs)
        return []

    def save_frame(self, name: str, frame: np.ndarray) -> Path:
        self.saved_frames.append((name, frame))
        return Path(f"{name}.png")

    def _handle_recent_cartridge_special_pages(self, **kwargs):
        self.special_pages.append(kwargs)
        return CartridgeSpecialPageResult.ABSENT


class FieldHudContractsTest(unittest.TestCase):
    def _make_navigator(self, frames, *, ocr_handler=None):
        clock = [0.0]
        task = _FieldHudTask(frames, clock, ocr_handler=ocr_handler)
        vision = Vision(task)
        navigator = Navigator(task, vision)
        nav_module = inspect.getmodule(Navigator._wait_for_field_hud)
        self.enterContext(mock.patch.object(nav_module, "monotonic", side_effect=lambda: clock[0]))
        return navigator, task, clock

    def test_real_fixtures_confirm_sandbox_and_consecutive_frames(self):
        for fixture_name in STORY_FIXTURES:
            raw = load_fhd_bgr(FIXTURE_ROOT / fixture_name)
            frame_bg = _with_non_black_bg(raw)

            with self.subTest(fixture=fixture_name, check="raw_signals"):
                nav, _task, _clock = self._make_navigator([])
                self.assertTrue(nav.sandbox_cues_shown(raw))
                self.assertEqual(action_icons.selected_skill_group(raw), 1)

            with self.subTest(fixture=fixture_name, check="current_sandbox_two_hits"):
                nav, task, _clock = self._make_navigator([frame_bg, frame_bg])
                result = nav._wait_for_current_sandbox(timeout=3.0, interval=0.5)
                self.assertTrue(result.success)
                self.assertEqual(result.state, ScreenState.SANDBOX)
                self.assertEqual(task.captures, 2)
                self.assertEqual(task.sleeps, [])
                self.assertEqual(task.clicks, [])
                self.assertEqual(task.inputs, [])
                self.assertFalse(nav._field_wait_only)

        with self.subTest(fixture=STORY_FIXTURES[0], check="story_sandbox_entry"):
            frame_bg = _with_non_black_bg(load_fhd_bgr(FIXTURE_ROOT / STORY_FIXTURES[0]))
            nav, task, _clock = self._make_navigator([frame_bg, frame_bg])
            result = nav._wait_for_story_sandbox(5, timeout=15.0, interval=0.5)
            self.assertTrue(result.success)
            self.assertEqual(result.state, ScreenState.SANDBOX)
            self.assertEqual(result.message, "Q_sp5")
            self.assertEqual(task.captures, 2)
            self.assertEqual(task.sleeps, [])
            self.assertEqual(task.clicks, [])
            self.assertEqual(task.inputs, [])
            self.assertEqual(task.special_pages, [])
            self.assertFalse(nav._field_wait_only)

    def test_skill_group_independence_minimap_occlusion_and_consecutive_reset(self):
        for fixture_name in STORY_FIXTURES:
            base_bg = _with_non_black_bg(load_fhd_bgr(FIXTURE_ROOT / fixture_name))
            no_group = _clear_group_buttons(base_bg)
            group_two = _with_group_two(base_bg)
            no_minimap = _clear_minimap(group_two)

            with self.subTest(fixture=fixture_name, variant="no_group_buttons"):
                self.assertIsNone(action_icons.selected_skill_group(no_group))
                nav, task, _clock = self._make_navigator([no_group, no_group])
                result = nav._wait_for_current_sandbox(timeout=3.0, interval=0.5)
                self.assertTrue(result.success)
                self.assertEqual(result.state, ScreenState.SANDBOX)
                self.assertEqual(task.captures, 2)
                self.assertEqual(task.sleeps, [])
                self.assertEqual(task.clicks, [])
                self.assertEqual(task.inputs, [])

            with self.subTest(fixture=fixture_name, variant="group_two_selected"):
                self.assertEqual(action_icons.selected_skill_group(group_two), 2)
                nav, task, _clock = self._make_navigator([group_two, group_two])
                result = nav._wait_for_current_sandbox(timeout=3.0, interval=0.5)
                self.assertTrue(result.success)
                self.assertEqual(result.state, ScreenState.SANDBOX)
                self.assertEqual(task.captures, 2)
                self.assertEqual(task.sleeps, [])
                self.assertEqual(task.clicks, [])
                self.assertEqual(task.inputs, [])

            # Counterexample: clearing minimap while keeping skill bar drops sandbox cues.
            with self.subTest(fixture=fixture_name, variant="minimap_cleared_counterexample"):
                self.assertEqual(action_icons.selected_skill_group(no_minimap), 2)
                nav, _task, _clock = self._make_navigator([])
                self.assertFalse(nav.sandbox_cues_shown(no_minimap))
                self.assertEqual(nav.classify(no_minimap), ScreenState.UNKNOWN)

        with self.subTest(variant="hit_miss_hit_hit_requires_fourth_frame"):
            base_bg = _with_non_black_bg(load_fhd_bgr(FIXTURE_ROOT / STORY_FIXTURES[0]))
            group_two = _with_group_two(base_bg)
            no_minimap = _clear_minimap(group_two)
            nav, task, _clock = self._make_navigator([group_two, no_minimap, group_two, group_two])
            result = nav._wait_for_current_sandbox(timeout=3.0, interval=0.5)
            self.assertTrue(result.success)
            self.assertEqual(result.state, ScreenState.SANDBOX)
            self.assertEqual(task.captures, 4)
            self.assertEqual(task.sleeps, [0.5])
            self.assertEqual(task.clicks, [])
            self.assertEqual(task.inputs, [])

    def test_stop_exceptions_propagate_and_navigator_reuses_cleanly(self):
        hit_frame = _with_non_black_bg(load_fhd_bgr(FIXTURE_ROOT / STORY_FIXTURES[0]))
        stop_cases = (
            ("stop", TaskDisabledException("stop")),
            ("finish", FinishedException("done")),
            ("takeover", PlayerSteppedIn("takeover")),
        )

        for label, exc in stop_cases:
            with self.subTest(exc=label):
                nav, task, _clock = self._make_navigator([hit_frame, exc, hit_frame])
                with self.assertRaises(type(exc)) as ctx:
                    nav._wait_for_current_sandbox(timeout=3.0, interval=0.5)
                self.assertIs(ctx.exception, exc)
                self.assertEqual(task.captures, 2)
                self.assertEqual(task.clicks, [])
                self.assertEqual(task.inputs, [])
                self.assertEqual(task.sleeps, [])
                self.assertFalse(nav._field_wait_only)

                # Reusing the same Navigator must require two fresh hits.
                task.set_frames([hit_frame, hit_frame])
                result = nav._wait_for_current_sandbox(timeout=3.0, interval=0.5)
                self.assertTrue(result.success)
                self.assertEqual(result.state, ScreenState.SANDBOX)
                self.assertEqual(task.captures, 4)
                self.assertEqual(task.clicks, [])
                self.assertEqual(task.inputs, [])
                self.assertEqual(task.sleeps, [])
                self.assertFalse(nav._field_wait_only)

    def test_paid_confirmation_dialog_refuses_immediately_without_retry(self):
        hit_frame = np.full((1080, 1920, 3), 90, dtype=np.uint8)
        paid_frame = np.full((1080, 1920, 3), 100, dtype=np.uint8)

        def fake_ocr(*, name="", **_kwargs):
            if name == "首次卡带确认":
                return [SimpleNamespace(name="确认", x=900, y=680, width=120, height=44)]
            if name == "首次卡带对话":
                return [SimpleNamespace(name="是否消耗100钻石购买道具")]
            return []

        nav, task, _clock = self._make_navigator(
            [hit_frame, paid_frame, hit_frame, hit_frame],
            ocr_handler=fake_ocr,
        )
        self.enterContext(
            mock.patch.object(
                nav,
                "classify",
                side_effect=[
                    ScreenState.SANDBOX,
                    ScreenState.UNKNOWN,
                    ScreenState.SANDBOX,
                    ScreenState.SANDBOX,
                ],
            )
        )
        self.enterContext(mock.patch.object(nav, "_auto_moving", return_value=False))
        self.enterContext(
            mock.patch.object(
                nav.vision,
                "match",
                return_value=MatchResult(-1.0, (0, 0), (0, 0)),
            )
        )

        result = nav._wait_for_story_sandbox(12, timeout=30.0, interval=0.5)

        self.assertFalse(result.success)
        self.assertEqual(result.message, FIRST_CARD_PAID_DIALOG_MESSAGE)
        self.assertEqual(task.clicks, [])
        self.assertEqual(task.inputs, [])
        self.assertEqual(task.captures, 2)
        self.assertEqual(task.special_pages, [])
        self.assertEqual(task.saved_frames, [("map_card_paid_dialog_failed", paid_frame)])
        self.assertTrue(any("map_card_paid_dialog_failed.png" in w for w in task.warnings))
        self.assertFalse(nav._field_wait_only)


if __name__ == "__main__":
    unittest.main()
