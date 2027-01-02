"""救赎之塔 快速战斗 on the 恶魔城 cartridge (Leo 2026-10-21).

Frames: Leo's 2K screenshots of 10-21 (field at the spawn, at the altar, the
恶魔城 page) and his 4K 游戏卡珍藏集 frames of 10-11, all at 1080.
"""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cv2
import numpy as np

from src.tasks.DoomBookTask import card_cover_match, playing_mark_slot
from src.tasks.RedemptionTowerTask import (
    BATTLE_BUTTON_POINT,
    CARD_SIDE_WIDTH,
    CARD_TEMPLATE,
    CLICK_UP_POINT,
    DRY_RUN_KEY,
    FALLBACK_TEST_KEY,
    KEYS_ROI,
    LEVEL_BADGE_ROI,
    LEVEL_FIRST_TICK_Y,
    LEVEL_ROW_LABEL_DY,
    LEVEL_ROW_LABEL_X,
    LEVEL_ROW_PITCH,
    MAX_POINT,
    MINUS_POINT,
    NO_AVAILABLE_KEYS_NOTE,
    QUICK_BATTLE_MANUAL,
    QUICK_BATTLE_MANUAL_COUNT_KEY,
    QUICK_BATTLE_MODE_KEY,
    QUICK_BATTLE_USE_PAID_KEYS_KEY,
    QUICK_BUTTON_BOX,
    SETTLING_NOTE,
    RedemptionTowerTask,
    find_castle_marker,
    highest_cleared,
    level_tick_points,
    level_ticks,
    parse_free_keys,
    parse_level,
    parse_reward_count,
    picked_row,
    quick_battle_lit,
    row_below,
    swept_note,
)
from tests.helpers import quick_bar_1203

try:
    from onnxocr.onnx_paddleocr import ONNXPaddleOcr
except ImportError:  # pragma: no cover - the tool always ships onnxocr
    ONNXPaddleOcr = None

MODULE = "src.tasks.RedemptionTowerTask"
FIXTURES = Path(__file__).parent / "fixtures" / "redemption_tower"


def load(name):
    return cv2.imdecode(np.fromfile(str(FIXTURES / name), np.uint8), cv2.IMREAD_COLOR)


def lit_buttons(frame):
    """``frame`` with the 快速战斗 / 开始挑战 buttons of Leo's lit frame."""
    frame = frame.copy()
    lit = load("tower_page_ticks_2k.jpg")
    frame[940:1030, 1310:1820] = lit[940:1030, 1310:1820]
    return frame


def row_label(level):
    x0, x1 = LEVEL_ROW_LABEL_X
    top, bottom = LEVEL_ROW_LABEL_DY
    y = LEVEL_FIRST_TICK_Y + (level - 1) * LEVEL_ROW_PITCH
    return slice(y + top, y + bottom), slice(x0, x1)


def lv7_picked_lit():
    """Leo's 繁中 frame as it looks once LV.7 is picked: LV.7's label white
    (LV.10's white label moved up), LV.10 grey like LV.9, 快速战斗 lit."""
    frame = lit_buttons(load("tower_page_lv10_grey_tw_2k.jpg"))
    frame[row_label(7)] = frame[row_label(10)].copy()
    frame[row_label(10)] = frame[row_label(9)].copy()
    return frame


def bar_frame(name):
    """The bottom 200 rows of a 2K clone frame (1080) back in a full frame,
    cards raised to where the 12-03 bar draws them."""
    frame = np.zeros((1080, 1920, 3), np.uint8)
    frame[880:] = load(name)
    return quick_bar_1203.raised(frame)


class CardTest(unittest.TestCase):
    def match(self, name):
        grey = cv2.cvtColor(load(name), cv2.COLOR_BGR2GRAY)
        template = cv2.imread(str(CARD_TEMPLATE), cv2.IMREAD_GRAYSCALE)
        return card_cover_match(grey, template, CARD_SIDE_WIDTH)

    def test_card_found_while_in_use_with_the_play_mark(self):
        score, (x, y) = self.match("collection_evil_castle_playing_4k.jpg")
        self.assertGreater(score, 0.9)
        self.assertLess(abs(x - 550) + abs(y - 443), 6)

    def test_card_found_on_a_scrolled_page(self):
        score, (x, y) = self.match("collection_scrolled_4k.jpg")
        self.assertGreater(score, 0.9)
        self.assertLess(abs(x - 550) + abs(y - 283), 6)

    def test_no_card_on_a_field(self):
        score, _here = self.match("field_spawn_2k.jpg")
        self.assertLess(score, 0.8)


class MarkerTest(unittest.TestCase):
    def test_marker_on_the_altar(self):
        found = find_castle_marker(load("field_altar_marker_2k.jpg"))
        self.assertIsNotNone(found)
        self.assertLess(abs(found[0] - 970) + abs(found[1] - 169), 6)

    def test_red_map_has_no_marker_at_the_spawn(self):
        # Torches, leaves and the 「!」 bubbles are red too.
        self.assertIsNone(find_castle_marker(load("field_spawn_2k.jpg")))
        self.assertIsNone(find_castle_marker(load("castle_page_2k.jpg")))

    def test_currency_hud_masks_the_same_swords_that_match_below_it(self):
        altar = load("field_altar_marker_2k.jpg")
        field = np.zeros_like(altar)
        swords = altar[139:199, 940:1000]
        field[220:280, 965:1025] = swords
        self.assertIsNotNone(find_castle_marker(field))
        field[:] = 0
        field[48:108, 965:1025] = swords
        self.assertIsNone(find_castle_marker(field))


class LevelTickTest(unittest.TestCase):
    """Leo 2026-10-21: no ✓ on the left = not played this season: leave."""

    def test_cleared_levels_are_seen(self):
        self.assertGreaterEqual(level_ticks(load("tower_page_ticks_2k.jpg")), 8)

    def test_no_ticks_without_the_list(self):
        frame = load("tower_page_ticks_2k.jpg")
        frame[100:1080, 230:440] = frame[150:151, 300:301]  # list painted over
        self.assertEqual(0, level_ticks(frame))
        self.assertEqual(0, level_ticks(load("castle_page_2k.jpg")))
        self.assertEqual(0, level_ticks(load("field_spawn_2k.jpg")))


class PlayingSlotTest(unittest.TestCase):
    """2K clone 10-21: the Evil Castle card in use shows only a yellow ▶ (its
    SEASON badge hides 「游戏中」), so the spawn reset could not find it."""

    def test_the_card_in_use_by_its_mark(self):
        for name in (
            "quick_bar_evil_castle_playing_2k.png",
            "quick_bar_evil_castle_playing_2k_b.jpg",
        ):
            with self.subTest(name):
                self.assertEqual(330, playing_mark_slot(bar_frame(name)))
        event = Path(__file__).parent / "fixtures" / "quick_switch"
        for name, slot in (
            ("event_bar_card1_playing_fhd.png", 150),
            ("event_bar_card2_playing_fhd.png", 330),
        ):
            with self.subTest(name):
                frame = quick_bar_1203.raised(cv2.imread(str(event / name)))
                self.assertEqual(slot, playing_mark_slot(frame))
        # 12-03 bar: 镜中之战 (card 1 of 最近 and of 战斗玩法) was in use.
        for name in ("recent", "battle"):
            with self.subTest(name):
                self.assertEqual(150, playing_mark_slot(quick_bar_1203.frame(name)))

    def test_no_mark_no_slot(self):
        for name in ("weekly", "shopkeeper", "story", "character", "character_end", "life"):
            with self.subTest(name):
                self.assertIsNone(playing_mark_slot(quick_bar_1203.frame(name)))
        self.assertIsNone(playing_mark_slot(load("field_spawn_2k.jpg")))
        frame = bar_frame("quick_bar_evil_castle_playing_2k.png")
        frame[900:960, 300:360] = 40  # the ▶ painted over
        self.assertIsNone(playing_mark_slot(frame))

    def test_unrecognised_slot_falls_back_to_the_second_card(self):
        task = RedemptionTowerTask(SimpleNamespace(scene=None), SimpleNamespace(debug=False))
        task.capture_frame = lambda: np.zeros((1080, 1920, 3), np.uint8)
        task.look_again = lambda look, *a, **k: look()
        task._playing_slot_by_text = lambda: None
        task.log_info = lambda *a, **k: None
        self.assertEqual(330, task._playing_slot_x())


class WalkTest(unittest.TestCase):
    """2K clone 10-21 dry runs: run 1 reached the 恶魔城 page but called it
    「离开了恶魔城地图」; runs 2-3 started on the altar circle."""

    def task(self, screens):
        task = RedemptionTowerTask(SimpleNamespace(scene=None), SimpleNamespace(debug=False))
        screens = iter(screens)
        state = {"now": "field"}

        def capture():
            state["now"] = next(screens, state["now"])
            return state["now"]

        task.capture_frame = capture
        task._field_visible = lambda frame: frame == "field"
        task._castle_page_visible = lambda frame: frame == "page"
        task._reference = lambda frame: np.zeros((1080, 1920, 3), np.uint8)
        task.hold_key = mock.Mock(return_value=True)
        task._click_reference = mock.Mock()
        task.sleep = lambda *_: None
        task.info_set = lambda *a: None
        task.log_info = lambda *a, **k: None
        task._keys_refused = False
        return task

    def test_page_after_a_fade_counts_as_arrived(self):
        task = self.task(["field", "fade", "fade", "page"])
        self.assertTrue(task._walk_up())
        task = self.task(["field", "field", "fade", "page"])
        self.assertTrue(task._click_up())

    def test_marker_close_to_currency_hud_uses_walk_point_until_it_is_safe(self):
        task = self.task(["field"])
        task._wait_for = mock.Mock(side_effect=[False, True])
        with mock.patch(f"{MODULE}.find_castle_marker", side_effect=[(995, 149), (995, 160)]):
            self.assertTrue(task._click_up())
        self.assertEqual(
            [call.args for call in task._click_reference.call_args_list],
            [CLICK_UP_POINT, (995, 160)],
        )

    def test_walk_dismisses_popup_once_and_resumes_when_field_returns(self):
        task = self.task(["popup"])
        task._wait_for = mock.Mock(side_effect=[False, True, True])
        task.tap_escape = mock.Mock()
        task.capture_frame = mock.Mock(side_effect=["popup", "popup", "field"])
        with mock.patch(f"{MODULE}.find_castle_marker", return_value=(995, 160)):
            self.assertTrue(task._click_up())
        task.tap_escape.assert_called_once()
        task._click_reference.assert_called_once_with(995, 160, after_sleep=0.3)

    def test_on_the_circle_steps_down_and_walks_up_again(self):
        task = self.task(["field"])
        results = iter([False, True])
        task._walk_up = lambda *a: next(results)
        self.assertTrue(task._walk_to_marker())
        task.hold_key.assert_called_once_with("s", mock.ANY, after_sleep=mock.ANY)

    def test_first_walk_steps_down_soon_when_no_marker_shows(self):
        task = self.task(["field"])
        with mock.patch(f"{MODULE}.find_castle_marker", return_value=None):
            self.assertFalse(task._walk_up(4))
        self.assertEqual(4, task.hold_key.call_count)

    def test_marker_seen_keeps_walking_past_the_unseen_limit(self):
        task = self.task(["field"] * 6 + ["page"])
        marks = iter([None, (958, 220)] + [(958, 300)] * 10)
        step = mock.Mock(key="w", seconds=0.35)
        with (
            mock.patch(f"{MODULE}.find_castle_marker", side_effect=lambda *_: next(marks)),
            mock.patch(f"{MODULE}.plan_step", return_value=step),
        ):
            self.assertTrue(task._walk_up(1))

    def test_on_the_circle_with_the_mouse_clicks_down_then_up(self):
        task = self.task(["field"])
        results = iter([False, True])
        task._click_up = lambda: next(results)
        self.assertTrue(task._click_to_marker())
        task._click_reference.assert_called_once()
        self.assertGreater(task._click_reference.call_args.args[1], 540)

    def test_no_step_back_off_the_field(self):
        task = self.task(["home"])
        task._walk_up = lambda *a: False
        self.assertFalse(task._walk_to_marker())
        task.hold_key.assert_not_called()


class ReadTest(unittest.TestCase):
    def test_free_key_count_rejects_ocr_outliers(self):
        for names, expected in ((["0/10+3"], 0), (["0/10 |+1"], 0), (["08:42", "0/10"], 0),
                                (["计时", "7 ／ 10"], 7), (["10/10"], 10),
                                (["69/10"], None), (["9/102"], None), (["19:069/10"], None)):
            with self.subTest(names=names):
                self.assertEqual(expected, parse_free_keys(names))

    def test_dialog_reward_line(self):
        self.assertEqual(10, parse_reward_count("战斗10次奖励"))
        self.assertEqual(1, parse_reward_count("战斗1次奖励"))


class QuickBattleTest(unittest.TestCase):
    """Leo 2026-10-21 「就直接max 不管那么多 不用对数字」: MAX, then 战斗 once;
    never 战斗 in a dry run, nothing at 0 keys."""

    def task(self, keys, dry=False):
        task = RedemptionTowerTask(SimpleNamespace(scene=None), SimpleNamespace(debug=False))
        task.config = {DRY_RUN_KEY: dry}
        task._open_tower = lambda: True
        task._free_keys = lambda: keys[0] if keys else None
        task.look_again = lambda look, *a, **k: look()
        self.ticks = mock.patch("src.tasks.RedemptionTowerTask.level_ticks", return_value=9)
        self.ticks.start()
        self.addCleanup(self.ticks.stop)
        task.capture_frame = lambda: np.zeros((1080, 1920, 3), np.uint8)
        task._reference_boxes = lambda *a: [
            SimpleNamespace(name="战斗", x=1000, y=790, width=60, height=30)
        ]
        task._dialog_visible = lambda frame: True
        task.press_and_confirm = mock.Mock(return_value=True)
        task._click_reference = mock.Mock()
        task._cancel_dialog = mock.Mock()
        task._after_battle = mock.Mock(return_value=True)
        task._pick_level = lambda **k: (10, True)
        task._dialog_count = lambda: keys[0] if keys else 10
        task.save_frame = lambda *a: None
        task.sleep = lambda *_: None
        task.info_set = lambda *a: None
        task.log_info = lambda *a, **k: None
        return task

    def test_max_then_battle_once(self):
        task = self.task((9, 10))
        self.assertTrue(task._quick_battle())
        task._click_reference.assert_any_call(*MAX_POINT, after_sleep=mock.ANY)
        self.assertEqual(2, task.press_and_confirm.call_count)  # 快速战斗, 战斗
        self.assertEqual(0, task.press_and_confirm.call_args.kwargs["retries"])
        task._cancel_dialog.assert_not_called()
        task.press_and_confirm.call_args.args[1]()
        task._click_reference.assert_called_with(1030, 805, after_sleep=mock.ANY)
        task._after_battle.assert_called_once_with()

    def test_dry_run_presses_max_and_cancels(self):
        for keys in ((10, 10), None):
            with self.subTest(keys=keys):
                task = self.task(keys, dry=True)
                self.assertTrue(task._quick_battle())
                task._click_reference.assert_any_call(*MAX_POINT, after_sleep=mock.ANY)
                task._cancel_dialog.assert_called_once()
                self.assertEqual(1, task.press_and_confirm.call_count)  # 快速战斗 only
                task._after_battle.assert_not_called()

    def test_unread_free_keys_cancel_before_opening_the_dialog(self):
        task = self.task(None)
        task._save_flow_diagnostic = mock.Mock()
        self.assertFalse(task._quick_battle())
        task._save_flow_diagnostic.assert_called_once_with("redemption_tower_free_keys_unread")
        task.press_and_confirm.assert_not_called()
        task._click_reference.assert_not_called()
        task._after_battle.assert_not_called()

    def test_unread_battle_word_uses_its_fixed_place_while_the_dialog_shows(self):
        task = self.task((9, 10))
        task._reference_boxes = lambda *a: []
        self.assertTrue(task._quick_battle())
        press = task.press_and_confirm.call_args.args[1]
        press()
        task._click_reference.assert_called_with(*BATTLE_BUTTON_POINT, after_sleep=mock.ANY)

    def test_no_battle_press_once_the_dialog_is_gone(self):
        task = self.task((9, 10))
        task._reference_boxes = lambda *a: []
        task._dialog_visible = lambda frame: False
        self.assertFalse(task._quick_battle())
        self.assertEqual(1, task.press_and_confirm.call_count)

    def test_fallback_test_only_in_a_dry_run(self):
        task = self.task((10, 10), dry=False)
        task.config[FALLBACK_TEST_KEY] = True
        self.assertFalse(task._fallback_test())
        task.config[DRY_RUN_KEY] = True
        self.assertTrue(task._fallback_test())

    def test_no_keys_left_is_done_without_a_press(self):
        task = self.task((0, 10))
        self.assertTrue(task._quick_battle())
        task.press_and_confirm.assert_not_called()

    def test_paid_only_sweep_when_the_corner_ocr_misses_the_paid_suffix(self):
        task = self.task((0, 10))
        task.config.update({
            QUICK_BATTLE_MODE_KEY: QUICK_BATTLE_MANUAL,
            QUICK_BATTLE_MANUAL_COUNT_KEY: 3,
            QUICK_BATTLE_USE_PAID_KEYS_KEY: True,
        })
        del task._free_keys
        task._roi_boxes = mock.Mock(
            return_value=[SimpleNamespace(name=text) for text in ("08:42", "0/10")]
        )
        task._dialog_count = lambda: 1
        with mock.patch(f"{MODULE}.run_report.add_current_note") as note:
            self.assertTrue(task._quick_battle())
        task._roi_boxes.assert_called_with(mock.ANY, KEYS_ROI, "救赎之钥匙")
        task._after_battle.assert_called_once_with()
        note.assert_called_once_with("已扫荡救赎之塔LV10 1场")

    def test_not_played_this_season_leaves_without_a_press(self):
        task = self.task((10, 10))
        with mock.patch("src.tasks.RedemptionTowerTask.level_ticks", return_value=0):
            self.assertTrue(task._quick_battle())
        task.press_and_confirm.assert_not_called()
        self.assertIn("请先手动通关一关", task.done_already_note)


class GreyedTopLevelTest(unittest.TestCase):
    """Leo 2026-11-13 (繁中 2K, new season): LV10 not cleared yet, so its
    快速战斗 is greyed; LV1-7 have ✓.  The tool pressed the grey button twice
    and failed with 「点了快速战斗没有出现场数窗口」.  Now: lit → MAX on the
    top level; greyed → the highest ✓ level, MAX-1, report
    「已扫荡救赎之塔LV7 9场」."""

    def test_leos_frame_greyed_and_lv7_is_the_highest_cleared(self):
        frame = load("tower_page_lv10_grey_tw_2k.jpg")
        self.assertFalse(quick_battle_lit(frame))
        level, (x, y) = highest_cleared(frame)
        self.assertEqual(7, level)
        # The click lands on the LV.7 row (its label, left of the ✓).
        self.assertTrue(230 <= x <= 330 and 715 <= y <= 775, (x, y))

    def test_cleared_top_level_is_lit(self):
        frame = load("tower_page_ticks_2k.jpg")
        self.assertTrue(quick_battle_lit(frame))
        self.assertEqual(10, highest_cleared(frame)[0])

    def test_lit_needs_the_button_not_the_page(self):
        # Pages without the tower buttons are not lit (the check is only used
        # on the tower page, but must not say lit on a dark page).
        self.assertFalse(quick_battle_lit(load("castle_page_2k.jpg")))
        self.assertFalse(quick_battle_lit(np.zeros((1080, 1920, 3), np.uint8)))

    def test_badge_and_note(self):
        self.assertEqual(10, parse_level("LV 10"))
        self.assertEqual(7, parse_level("7"))
        self.assertEqual(3, parse_level("3"))
        self.assertIsNone(parse_level("LV"))
        self.assertEqual("已扫荡救赎之塔LV7 9场", swept_note(7, 9))
        self.assertEqual("已扫荡救赎之塔LV10", swept_note(10, None))

    def task(self, counts, picked=(7, False)):
        task = RedemptionTowerTask(SimpleNamespace(scene=None), SimpleNamespace(debug=False))
        task.config = {DRY_RUN_KEY: False}
        task._open_tower = lambda: True
        task._free_keys = lambda: 10
        task.look_again = lambda look, *a, **k: look()
        ticks = mock.patch(f"{MODULE}.level_ticks", return_value=7)
        ticks.start()
        self.addCleanup(ticks.stop)
        task.capture_frame = lambda: np.zeros((1080, 1920, 3), np.uint8)
        task._reference_boxes = lambda *a: [
            SimpleNamespace(name="战斗", x=1000, y=790, width=60, height=30)
        ]
        task._dialog_visible = lambda frame: True
        task.press_and_confirm = mock.Mock(return_value=True)
        task._click_reference = mock.Mock()
        task._cancel_dialog = mock.Mock()
        task._after_battle = mock.Mock(return_value=True)
        task._pick_level = mock.Mock(return_value=picked)
        counts = iter(counts)
        task._dialog_count = lambda: next(counts)
        task._save_flow_diagnostic = lambda *a: None
        task.save_frame = lambda *a: None
        task.sleep = lambda *_: None
        task.info_set = lambda *a: None
        task.log_info = lambda *a, **k: None
        task.done_already_note = ""
        notes = mock.patch(f"{MODULE}.run_report.add_current_note")
        self.note = notes.start()
        self.addCleanup(notes.stop)
        return task

    def test_lower_level_max_minus_one_and_report(self):
        task = self.task([10, 9])
        self.assertTrue(task._quick_battle())
        task._click_reference.assert_any_call(*MAX_POINT, after_sleep=mock.ANY)
        task._click_reference.assert_any_call(*MINUS_POINT, after_sleep=mock.ANY)
        self.assertEqual(2, task.press_and_confirm.call_count)  # 快速战斗, 战斗
        task._after_battle.assert_called_once_with()
        self.note.assert_called_once_with("已扫荡救赎之塔LV7 9场")

    def test_top_level_max_no_minus(self):
        task = self.task([10], picked=(10, True))
        self.assertTrue(task._quick_battle())
        self.assertNotIn(
            mock.call(*MINUS_POINT, after_sleep=mock.ANY), task._click_reference.call_args_list
        )
        self.note.assert_called_once_with("已扫荡救赎之塔LV10 10场")

    def test_minus_not_taken_twice_never_fights(self):
        task = self.task([10, 10, 10])
        self.assertFalse(task._quick_battle())
        self.assertEqual(1, task.press_and_confirm.call_count)  # 快速战斗 only
        task._cancel_dialog.assert_called_once()
        task._after_battle.assert_not_called()

    def test_minus_taken_on_the_second_press(self):
        task = self.task([10, 10, 9])
        self.assertTrue(task._quick_battle())
        self.note.assert_called_once_with("已扫荡救赎之塔LV7 9场")

    def test_unread_count_on_a_lower_level_never_fights(self):
        task = self.task([None])
        self.assertFalse(task._quick_battle())
        self.assertEqual(1, task.press_and_confirm.call_count)
        task._after_battle.assert_not_called()

    def test_one_key_on_a_lower_level_is_kept(self):
        task = self.task([1])
        self.assertTrue(task._quick_battle())
        self.assertEqual(1, task.press_and_confirm.call_count)
        task._cancel_dialog.assert_called_once()
        self.assertIn("1 把钥匙", task.done_already_note)

    def test_no_lit_level_fails_with_its_reason_and_no_press(self):
        task = self.task([10])
        task._pick_level = mock.Mock(return_value=None)
        self.assertFalse(task._quick_battle())
        task.press_and_confirm.assert_not_called()

    def test_no_dialog_picks_the_row_again_and_retries_once(self):
        task = self.task([10, 9])
        task._pick_level = mock.Mock(side_effect=[(7, False), (7, False)])
        opened = iter([False, True])
        task._open_dialog = lambda: next(opened)
        self.assertTrue(task._quick_battle())
        task._pick_level.assert_called_with(always_click=True, allow_empty=False)
        self.note.assert_called_once_with("已扫荡救赎之塔LV7 9场")


class PickLevelTest(unittest.TestCase):
    """The row pick on Leo's real frame: LV.7 clicked, confirmed by the lit
    button (the badge is read by OCR on the PC)."""

    def task(self, frames, badge):
        task = RedemptionTowerTask(SimpleNamespace(scene=None), SimpleNamespace(debug=False))
        frames = iter(frames)
        last = {}

        def capture():
            last["f"] = next(frames, last.get("f"))
            return last["f"]

        task.capture_frame = capture
        task._badge_level = lambda: badge
        task._click_reference = mock.Mock()
        task.press_and_confirm = lambda label, press, confirmed, **k: (press(), confirmed())[1]
        task._save_flow_diagnostic = lambda *a: None
        task.info_set = lambda *a: None
        task.log_info = lambda *a, **k: None
        task._why = ""
        return task

    def test_greyed_top_picks_lv7(self):
        grey = load("tower_page_lv10_grey_tw_2k.jpg")
        task = self.task([grey, lv7_picked_lit()], badge=None)
        self.assertEqual((7, False), task._pick_level())
        x, y = task._click_reference.call_args.args
        self.assertTrue(715 <= y <= 775, y)

    def test_pick_that_stays_grey_fails(self):
        grey = load("tower_page_lv10_grey_tw_2k.jpg")
        task = self.task([grey], badge=None)
        self.assertIsNone(task._pick_level())
        self.assertIn("LV7", task._why)
        self.assertIn("灰", task._why)

    def test_paid_enabled_with_zero_free_keys_skips_a_confirmed_cleared_row_with_grey_button(self):
        frame = lv7_picked_lit()
        grey = load("tower_page_lv10_grey_tw_2k.jpg")
        x, y, w, h = QUICK_BUTTON_BOX
        frame[y:y + h, x:x + w] = grey[y:y + h, x:x + w]
        self.assertEqual(7, picked_row(frame))
        self.assertFalse(quick_battle_lit(frame))
        task = self.task([grey, grey, frame], badge=7)
        task.config = {
            QUICK_BATTLE_MODE_KEY: QUICK_BATTLE_MANUAL,
            QUICK_BATTLE_MANUAL_COUNT_KEY: 3,
            QUICK_BATTLE_USE_PAID_KEYS_KEY: True,
        }
        task._open_tower = lambda: True
        task.look_again = lambda look: look()
        task._free_keys = lambda: 0
        task._open_dialog = mock.Mock()
        task._save_flow_diagnostic = mock.Mock()
        self.assertTrue(task._quick_battle())
        self.assertEqual(NO_AVAILABLE_KEYS_NOTE, task.done_already_note)
        self.assertEqual("", task._why)
        task._open_dialog.assert_not_called()
        task._save_flow_diagnostic.assert_not_called()

    def test_lit_but_another_row_picked_says_so(self):
        # 快速战斗 lit with LV.10 still the white row: not 「still grey」.
        frame = lit_buttons(load("tower_page_lv10_grey_tw_2k.jpg"))
        task = self.task([frame], badge=10)
        self.assertIsNone(task._pick_level())
        self.assertIn("选中的是 LV10，不是 LV7", task._why)

    def test_lit_top_stays(self):
        task = self.task([load("tower_page_ticks_2k.jpg")], badge=10)
        self.assertEqual((10, True), task._pick_level())
        task._click_reference.assert_not_called()

    def test_opened_on_lv7_lit_is_not_the_top_level(self):
        # Leo 2026-11-14: after yesterday's LV7 sweep the page opens on LV7
        # with 快速战斗 lit; v0.3.14 took that for 「LV10 cleared」 and swept
        # MAX.  LV8-10 rows below the last ✓ say it is not the top: MAX-1.
        frame = lv7_picked_lit()
        self.assertTrue(quick_battle_lit(frame))
        task = self.task([frame], badge=7)
        self.assertEqual((7, False), task._pick_level())
        task._click_reference.assert_not_called()  # already on LV7

    def test_badge_unread_still_picks_the_row(self):
        frame = lit_buttons(load("tower_page_lv10_grey_tw_2k.jpg"))
        task = self.task([frame, lv7_picked_lit()], badge=None)
        self.assertEqual((7, False), task._pick_level())
        task._click_reference.assert_called_once()

    # Player v0.5.7 简中, 1080p window at 150%, 2026-12-05 (three days the
    # same): LV1-3 cleared, LV3 picked, 快速战斗 lit, but the badge 「LV 3」
    # read 「13」 (「页面开在 LV13」), so the pick was never taken: 「点了 LV3
    # 后快速战斗还是灰的」.  The frame is the 问题摘要's game picture.

    def test_player_lv3_picked_and_lit_is_taken_whatever_the_badge_reads(self):
        frame = load("tower_page_lv3_picked_cn_player.jpg")
        self.assertTrue(quick_battle_lit(frame))
        self.assertEqual(3, highest_cleared(frame)[0])
        task = self.task([frame], badge=13)
        self.assertEqual((3, False), task._pick_level())
        task._click_reference.assert_not_called()

    def test_player_lv3_clicked_again_is_confirmed_by_the_white_row(self):
        frame = load("tower_page_lv3_picked_cn_player.jpg")
        task = self.task([frame, frame], badge=13)
        self.assertEqual((3, False), task._pick_level(always_click=True))
        x, y = task._click_reference.call_args.args
        self.assertTrue(330 <= y <= 380, y)  # the LV.3 row (the player's click: y=352)


class PickedRowTest(unittest.TestCase):
    """The picked row is the one with the white 「LV.N」 label."""

    def test_player_lv3_cn(self):
        self.assertEqual(3, picked_row(load("tower_page_lv3_picked_cn_player.jpg")))

    def test_leos_lv10_tw(self):
        self.assertEqual(10, picked_row(load("tower_page_lv10_grey_tw_2k.jpg")))
        self.assertEqual(10, picked_row(load("tower_page_ticks_2k.jpg")))

    def test_built_lv7(self):
        self.assertEqual(7, picked_row(lv7_picked_lit()))

    def test_no_row_stands_out(self):
        self.assertIsNone(picked_row(np.zeros((1080, 1920, 3), np.uint8)))
        frame = load("tower_page_lv10_grey_tw_2k.jpg").copy()
        frame[row_label(10)] = frame[row_label(9)].copy()  # every row grey
        self.assertIsNone(picked_row(frame))


@unittest.skipIf(ONNXPaddleOcr is None, "onnxocr not installed")
class BadgeReadTest(unittest.TestCase):
    """The badge's number line read by the real OCR, the way the task's
    reread does it (as cut, then bordered, then enlarged)."""

    engine = None

    def read(self, frame):
        from src.utils import ocr_reread

        if BadgeReadTest.engine is None:
            # Same engine as the tool (OpenVINO, src/config.py); the Windows
            # Build has no onnxruntime, so only fall back to it when OpenVINO
            # is missing.
            try:
                BadgeReadTest.engine = ONNXPaddleOcr(
                    use_angle_cls=False, use_openvino=True, use_npu=False
                )
            except ImportError:
                BadgeReadTest.engine = ONNXPaddleOcr(use_angle_cls=False, use_gpu=False)
        x, y, w, h = LEVEL_BADGE_ROI
        crop = frame[y : y + h, x : x + w]
        found = BadgeReadTest.engine.ocr(crop)[0] or []
        if not found:
            for attempt in ocr_reread.reread_images(crop):
                found = [
                    item for item in BadgeReadTest.engine.ocr(attempt.image)[0] or []
                    if item[1][1] >= ocr_reread.REREAD_MIN_CONFIDENCE
                ]
                if found:
                    break
        return parse_level(" ".join(item[1][0] for item in found))

    def test_player_lv3_cn_reads_3_not_13(self):
        frame = load("tower_page_lv3_picked_cn_player.jpg")
        for shift in (-4, 0, 4):  # the page a little higher or lower
            with self.subTest(shift=shift):
                self.assertEqual(3, self.read(np.roll(frame, shift, axis=0)))

    def test_leos_lv10_tw_reads_10(self):
        for name in ("tower_page_lv10_grey_tw_2k.jpg", "tower_page_ticks_2k.jpg"):
            frame = load(name)
            for shift in (-4, 0, 4):
                with self.subTest(name=name, shift=shift):
                    self.assertEqual(10, self.read(np.roll(frame, shift, axis=0)))


class RowBelowTest(unittest.TestCase):
    """Is the highest ✓ row the last level? (MAX there, MAX-1 below it.)"""

    def test_player_lv3_has_rows_below(self):
        frame = load("tower_page_lv3_picked_cn_player.jpg")
        _x, y = level_tick_points(frame)[-1]
        self.assertTrue(row_below(frame, y))

    def test_lv7_has_rows_below(self):
        frame = load("tower_page_lv10_grey_tw_2k.jpg")
        _x, y = level_tick_points(frame)[-1]
        self.assertTrue(row_below(frame, y))

    def test_lv10_is_the_last_row(self):
        frame = load("tower_page_ticks_2k.jpg")
        _x, y = level_tick_points(frame)[-1]
        self.assertFalse(row_below(frame, y))

    def test_every_cleared_row_above_lv10_has_a_row_below(self):
        for name in ("tower_page_lv10_grey_tw_2k.jpg", "tower_page_ticks_2k.jpg"):
            frame = load(name)
            for _x, y in level_tick_points(frame):
                if y < 1000:
                    with self.subTest(name=name, y=y):
                        self.assertTrue(row_below(frame, y))


class SeasonSettlingTest(unittest.TestCase):
    """繁中 4K 2026-11-05: between seasons the card opens 排名 with 赛季结算中;
    the run is 跳过 (not 失败) and nothing is pressed there."""

    def task(self, text):
        task = RedemptionTowerTask(SimpleNamespace(scene=None), SimpleNamespace(debug=False))
        task.config = {DRY_RUN_KEY: False}
        task.capture_frame = lambda: np.zeros((1080, 1920, 3), np.uint8)
        task._wait_boxes = lambda *a, **k: []
        task._box_with = lambda *a: None
        task.press_and_confirm = mock.Mock(return_value=False)
        task._wait_for = lambda look, timeout=0: look(task.capture_frame())
        task._tower_page_visible = lambda frame: False
        task._text_in = lambda frame, roi, name: text
        task._click_reference = mock.Mock()
        task.info_set = lambda *a: None
        task.log_info = lambda *a, **k: None
        return task

    def test_settling_page_is_skipped_without_a_battle(self):
        task = self.task("赛季结算中 离结算结束还有7小时56分钟")
        task.done_already_note = ""
        self.assertTrue(task._quick_battle())
        self.assertEqual(SETTLING_NOTE, task.done_already_note)
        self.assertEqual(1, task.press_and_confirm.call_count)  # the card only

    def test_other_page_still_fails(self):
        task = self.task("排名")
        task.done_already_note = ""
        self.assertFalse(task._open_tower())
        self.assertEqual("", task.done_already_note)


class AfterBattleTest(unittest.TestCase):
    def task(self, screens):
        task = RedemptionTowerTask(SimpleNamespace(scene=None), SimpleNamespace(debug=False))
        screens = iter(screens)
        task.capture_frame = lambda: next(screens)
        task._result_visible = lambda frame: frame == "result"
        task._tower_page_visible = lambda frame: frame == "page"
        task._click_reference = mock.Mock()
        task.close_known_popup = lambda *a: False
        task.sleep = lambda *_: None
        task.info_set = lambda *a: None
        task.log_info = lambda *a, **k: None
        return task

    def test_result_screen_tapped_then_done(self):
        task = self.task(["result", "page"])
        self.assertTrue(task._after_battle())
        task._click_reference.assert_called_once()

    def test_page_without_result_waits_for_it_to_stay(self):
        task = self.task(["page"] * 10)
        clock = iter(float(n) for n in range(100))
        with mock.patch(f"{MODULE}.monotonic", lambda: next(clock)):
            self.assertTrue(task._after_battle())
        task = self.task(["page", "result", "page"])
        self.assertTrue(task._after_battle())
        task._click_reference.assert_called_once()  # the late result is tapped


def _real_ocr_vision():
    """ocr_boxes like the tool's (v6 recognizer, ROI read at 1080 scale)."""
    from src.compat.ocr_models import install_v6_recognizer

    install_v6_recognizer()
    from onnxocr.onnx_paddleocr import ONNXPaddleOcr

    try:
        engine = ONNXPaddleOcr(use_angle_cls=False, use_openvino=True)
    except ImportError:
        engine = ONNXPaddleOcr(use_angle_cls=False)

    def ocr_boxes(frame, name, relative_roi, target_height, ocr_scale):
        h, w = frame.shape[:2]
        x1, y1, x2, y2 = relative_roi
        crop = frame[int(y1 * h) : int(y2 * h), int(x1 * w) : int(x2 * w)]
        crop = cv2.resize(crop, None, fx=ocr_scale, fy=ocr_scale)
        found = engine.ocr(crop)[0] or []
        return [SimpleNamespace(name=text) for _box, (text, _score) in found]

    return SimpleNamespace(ocr_boxes=ocr_boxes)


class RealKeysReadTest(unittest.TestCase):
    """The corner of the 4K clone frames of 10-21, where the tool read 69/10,
    29/10 and 9/102 for 9/10 (the refill timer above joined in)."""

    def test_nine_of_ten_is_not_empty_at_every_size(self):
        try:
            vision = _real_ocr_vision()
        except ImportError as missing:
            self.skipTest(f"OCR engine unavailable: {missing}")
        task = RedemptionTowerTask(SimpleNamespace(scene=None), SimpleNamespace(debug=False))
        task._quick_vision = lambda: vision
        task.sleep = lambda *_: None
        task.log_info = lambda *a, **k: None
        for name in ("corner_timer_keys_4k_a.png", "corner_timer_keys_4k_b.png"):
            frame = np.zeros((1080, 1920, 3), np.uint8)
            frame[0:110, 1600:1920] = load(name)
            for size in ((1920, 1080), (2560, 1440), (3840, 2160)):
                with self.subTest(name=name, size=size):
                    task.capture_frame = lambda f=cv2.resize(frame, size): f
                    self.assertIn(task._free_keys(), (9, None))


if __name__ == "__main__":
    unittest.main()
