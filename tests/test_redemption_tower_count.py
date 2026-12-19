import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src.tasks.RedemptionTowerTask import (
    BATTLE_BUTTON_POINT,
    MAX_POINT,
    MINUS_POINT,
    NO_AVAILABLE_KEYS_NOTE,
    QUICK_BATTLE_COUNT_KEY,
    QUICK_BATTLE_COUNT_MAX,
    QUICK_BATTLE_MANUAL,
    QUICK_BATTLE_MANUAL_COUNT_KEY,
    QUICK_BATTLE_MODE_KEY,
    QUICK_BATTLE_USE_PAID_KEYS_KEY,
    RedemptionTowerTask,
    quick_battle_count,
)

MODULE = "src.tasks.RedemptionTowerTask"


class RedemptionTowerCountTests(unittest.TestCase):
    def setUp(self):
        self.task = RedemptionTowerTask(SimpleNamespace(scene=None), SimpleNamespace(debug=False))
        self.effects = mock.Mock()
        for name in (
            "info_set",
            "log_info",
            "_cancel_dialog",
            "_note_why",
            "_save_flow_diagnostic",
            "done_already",
            "_after_battle",
            "_click_reference",
            "_dialog_count",
            "_open_dialog",
            "_pick_level",
        ):
            setattr(self.task, name, getattr(self.effects, name))
        self.task._after_battle.return_value = True
        self.task._open_tower = lambda: True
        self.task.look_again = lambda _: True
        self.task._free_keys = lambda: 10
        self.task._dialog_visible = lambda _: True
        self.task.capture_frame = lambda: None
        self.task._reference_boxes = lambda *_: []
        self.task.press_and_confirm = lambda _label, click, *_args, **_kwargs: click() or True
        self.add_note = self.enterContext(
            mock.patch(f"{MODULE}.run_report.add_current_note", self.effects.add_note)
        )

    def battle(self, reads, *, top=True, configured=None, free=10, mode=None, manual=None,
               paid=None, opens=True):
        self.effects.reset_mock()
        self.task.config = {}
        if configured is not None:
            self.task.config[QUICK_BATTLE_COUNT_KEY] = configured
        if mode is not None:
            self.task.config[QUICK_BATTLE_MODE_KEY] = mode
        if manual is not None:
            self.task.config[QUICK_BATTLE_MANUAL_COUNT_KEY] = manual
        if paid is not None:
            self.task.config[QUICK_BATTLE_USE_PAID_KEYS_KEY] = paid
        self.task._free_keys = lambda: free
        self.task._pick_level.return_value = (10 if top else 7, top)
        self.task._open_dialog.return_value = opens
        self.task._dialog_count.side_effect = reads
        return self.task._quick_battle()

    def positions(self):
        return [call.args for call in self.task._click_reference.call_args_list]

    def assert_sweep(self, note, *, minus_clicks=0):
        self.assertEqual(
            self.positions(), [MAX_POINT, *[MINUS_POINT] * minus_clicks, BATTLE_BUTTON_POINT]
        )
        self.task.log_info.assert_any_call(f"救赎之塔：{note}。")
        self.add_note.assert_called_once_with(note)
        self.task._cancel_dialog.assert_not_called()

    def assert_cancelled(self, *, minus_clicks=0):
        self.assertEqual(self.positions(), [MAX_POINT, *[MINUS_POINT] * minus_clicks])
        self.task._cancel_dialog.assert_called_once_with()
        self.task._after_battle.assert_not_called()
        self.add_note.assert_not_called()

    def test_default_max_and_config_schema(self):
        from PySide6.QtWidgets import QApplication

        from src.ui.shell.config_form import ConfigForm, visible_keys

        self.app = QApplication.instance() or QApplication([])
        self.task.config = dict(self.task.default_config)
        self.assertEqual(self.task.config[QUICK_BATTLE_MODE_KEY], QUICK_BATTLE_COUNT_MAX)
        self.assertIs(self.task.config[QUICK_BATTLE_USE_PAID_KEYS_KEY], False)
        self.assertNotIn(QUICK_BATTLE_COUNT_KEY, visible_keys(self.task))
        self.assertEqual(
            self.task.config_type[QUICK_BATTLE_MODE_KEY]["options"],
            [QUICK_BATTLE_COUNT_MAX, QUICK_BATTLE_MANUAL],
        )
        form = ConfigForm(self.task)
        self.addCleanup(form.close)
        paid = form._rows[QUICK_BATTLE_USE_PAID_KEYS_KEY][1]
        self.assertTrue(paid.isHidden())
        self.assertTrue(form._rows[QUICK_BATTLE_MANUAL_COUNT_KEY][1].isHidden())
        form._set(QUICK_BATTLE_MODE_KEY, QUICK_BATTLE_MANUAL)
        spin = form._rows[QUICK_BATTLE_MANUAL_COUNT_KEY][1]
        self.assertFalse(spin.isHidden())
        self.assertFalse(paid.isHidden())
        self.assertFalse(paid.isChecked())
        paid.click()
        self.assertIs(self.task.config[QUICK_BATTLE_USE_PAID_KEYS_KEY], True)
        self.assertEqual(10, spin.value())
        spin.setValue(100)
        self.assertEqual(99, spin.value())
        spin.setValue(0)
        self.assertEqual(1, spin.value())
        form._set(QUICK_BATTLE_MODE_KEY, QUICK_BATTLE_COUNT_MAX)
        self.assertTrue(spin.isHidden())
        self.assertTrue(paid.isHidden())

    def _load(self, raw):
        from ok.util.config import Config

        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.object(Config, "config_folder", folder))
        path = Path(folder) / "RedemptionTowerTask.json"
        path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        self.task.load_config()
        return path

    def _run_no_free(self):
        self.effects.reset_mock()
        self.task._free_keys = lambda: 0
        self.task._pick_level.return_value = (10, True)
        self.task._open_dialog.return_value = True
        self.task._dialog_count.side_effect = range(10, -1, -1)
        return self.task._quick_battle()

    def test_load_migrates_old_counts_once_and_preserves_an_explicit_mode(self):
        for old in ("5", 5):
            with self.subTest(old=old):
                path = self._load({QUICK_BATTLE_COUNT_KEY: old})
                original = path.read_bytes()
                self.task.load_config()
                self.assertEqual(original, path.read_bytes())
                saved = json.loads(original)
                self.assertEqual(saved[QUICK_BATTLE_MODE_KEY], QUICK_BATTLE_MANUAL)
                self.assertEqual(saved[QUICK_BATTLE_MANUAL_COUNT_KEY], 5)
                self.assertIs(saved[QUICK_BATTLE_USE_PAID_KEYS_KEY], False)
        self._load({QUICK_BATTLE_COUNT_KEY: 5, QUICK_BATTLE_MODE_KEY: QUICK_BATTLE_COUNT_MAX})
        self.assertEqual(self.task.config[QUICK_BATTLE_MODE_KEY], QUICK_BATTLE_COUNT_MAX)

    def test_paid_numeric_string_never_expands_to_default(self):
        path = self._load({
            QUICK_BATTLE_MODE_KEY: QUICK_BATTLE_MANUAL,
            QUICK_BATTLE_MANUAL_COUNT_KEY: "2",
            QUICK_BATTLE_USE_PAID_KEYS_KEY: True,
            "识别成功后等待秒数": 0.7,
        })
        self.assertEqual(self.task.config["识别后等待秒数"], 0.7)
        for _ in range(2):
            self.assertTrue(self._run_no_free())
            self.assert_sweep("已扫荡救赎之塔LV10 2场", minus_clicks=8)
            self.assertEqual(json.loads(path.read_bytes())[QUICK_BATTLE_MANUAL_COUNT_KEY], 2)
            self.task.load_config()

    def test_missing_or_bad_paid_count_stops_before_level_selection(self):
        for count in (None, 0, -2, True, "bad", "2.0", 2.5):
            with self.subTest(count=count):
                raw = {QUICK_BATTLE_MODE_KEY: QUICK_BATTLE_MANUAL,
                       QUICK_BATTLE_USE_PAID_KEYS_KEY: True}
                if count is not None:
                    raw[QUICK_BATTLE_MANUAL_COUNT_KEY] = count
                self._load(raw)
                for _ in range(2):
                    self.assertFalse(self._run_no_free())
                    self.task._pick_level.assert_not_called()
                    self.assertEqual([], self.positions())
                    self.assertIn("手动战斗次数无效", self.task._no_redo_why)
                    self.task.load_config()

    def test_non_object_config_does_not_get_overwritten_or_start_battle(self):
        path = self._load([])
        self.assertFalse(self._run_no_free())
        self.assertEqual(self.positions(), [])
        self.assertEqual(json.loads(path.read_bytes()), [])

    def test_invalid_count_is_visible_and_requires_new_authorization(self):
        from PySide6.QtWidgets import QApplication

        from src.ui.shell.config_form import ConfigForm

        QApplication.instance() or QApplication([])
        self._load({QUICK_BATTLE_MODE_KEY: QUICK_BATTLE_MANUAL,
                    QUICK_BATTLE_MANUAL_COUNT_KEY: False, QUICK_BATTLE_USE_PAID_KEYS_KEY: True})
        form = ConfigForm(self.task)
        self.addCleanup(form.close)
        spin = form._rows[QUICK_BATTLE_MANUAL_COUNT_KEY][1]
        paid = form._rows[QUICK_BATTLE_USE_PAID_KEYS_KEY][1]
        self.assertEqual(spin.value(), 0)
        self.assertFalse(paid.isChecked())
        spin.setValue(1)
        self._run_no_free()
        self.assertEqual(self.positions(), [])
        paid.click()
        self.assertTrue(self._run_no_free())
        self.assert_sweep("已扫荡救赎之塔LV10 1场", minus_clicks=9)

    def test_legacy_paid_flag_does_not_authorize_migrated_mode(self):
        for own in ({}, {QUICK_BATTLE_MANUAL_COUNT_KEY: 3}):
            with self.subTest(own=own):
                self._load({QUICK_BATTLE_COUNT_KEY: 5, QUICK_BATTLE_USE_PAID_KEYS_KEY: True, **own})
                self.assertIs(self.task.config[QUICK_BATTLE_USE_PAID_KEYS_KEY], False)
                self._run_no_free()
                self.assertEqual([], self.positions())

    def test_scheduled_override_checks_effective_count_without_changing_base(self):
        from collections import ChainMap

        base = {QUICK_BATTLE_MODE_KEY: QUICK_BATTLE_MANUAL,
                QUICK_BATTLE_USE_PAID_KEYS_KEY: True, QUICK_BATTLE_MANUAL_COUNT_KEY: 4}
        for count in (False, 0, None, "x", "2"):
            with self.subTest(count=count):
                overlay = {QUICK_BATTLE_MANUAL_COUNT_KEY: count}
                self.task.config = ChainMap(overlay, base)
                result = self._run_no_free()
                if count == "2":
                    self.assertTrue(result)
                    self.assert_sweep("已扫荡救赎之塔LV10 2场", minus_clicks=8)
                else:
                    self.assertFalse(result)
                    self.assertEqual([], self.positions())
                self.assertEqual(base[QUICK_BATTLE_MANUAL_COUNT_KEY], 4)
                self.assertEqual(overlay, {QUICK_BATTLE_MANUAL_COUNT_KEY: count})

    def test_clone_failed_reload_blocks_old_authorization_until_success(self):
        from collections import ChainMap

        from src.utils.clone_desktop import reload_config

        raw = {QUICK_BATTLE_MODE_KEY: QUICK_BATTLE_MANUAL,
               QUICK_BATTLE_USE_PAID_KEYS_KEY: True, QUICK_BATTLE_MANUAL_COUNT_KEY: 4}
        path = self._load(raw)
        config = self.task.config
        for bad in ("{", "[]", None):
            with self.subTest(bad=bad):
                saved = dict(config)
                if bad is None:
                    path.unlink()
                else:
                    path.write_text(bad, encoding="utf-8")
                self.assertFalse(reload_config(config))
                self.assertEqual(dict(config), saved)
                for effective in (config, ChainMap({QUICK_BATTLE_USE_PAID_KEYS_KEY: True}, config)):
                    self.task.config = effective
                    self.assertFalse(self._run_no_free())
                    self.assertIn("分身未能重新读取", self.task._no_redo_why)
                    self.assertEqual([], self.positions())
                if bad is None:
                    self.assertFalse(path.exists())
                else:
                    self.assertEqual(path.read_text(encoding="utf-8"), bad)
                raw[QUICK_BATTLE_MANUAL_COUNT_KEY] = "2"
                text = json.dumps(raw)
                path.write_text(text, encoding="utf-8")
                self.assertTrue(reload_config(config))
                self.assertEqual(path.read_text(encoding="utf-8"), text)
                self.task.config = config
                self.assertTrue(self._run_no_free())
                self.assert_sweep("已扫荡救赎之塔LV10 2场", minus_clicks=8)

    def test_reload_failure_is_local_and_free_only_mode_still_respects_free_limit(self):
        from src.utils.clone_desktop import reload_config

        raw = {QUICK_BATTLE_MODE_KEY: QUICK_BATTLE_MANUAL,
               QUICK_BATTLE_MANUAL_COUNT_KEY: 2, QUICK_BATTLE_USE_PAID_KEYS_KEY: True}
        path = self._load(raw)
        stale = self.task.config
        path.write_text("{", encoding="utf-8")
        self.assertFalse(reload_config(stale))
        self._load(raw)
        self.assertTrue(self._run_no_free())
        self.assert_sweep("已扫荡救赎之塔LV10 2场", minus_clicks=8)
        path.write_text(json.dumps({QUICK_BATTLE_COUNT_KEY: "5"}), encoding="utf-8")
        self.assertTrue(reload_config(stale))
        self.assertEqual(stale[QUICK_BATTLE_MANUAL_COUNT_KEY], 5)
        self.assertIs(stale[QUICK_BATTLE_USE_PAID_KEYS_KEY], False)
        self.task.config = stale
        self.assertTrue(self._run_no_free())
        self.assertEqual([], self.positions())

    def test_clone_job_rechecks_authorization_on_each_reload(self):
        from src.ui.shell import clone_flow

        raw = {QUICK_BATTLE_MODE_KEY: QUICK_BATTLE_MANUAL,
               QUICK_BATTLE_MANUAL_COUNT_KEY: 2, QUICK_BATTLE_USE_PAID_KEYS_KEY: True}
        path = self._load(raw)
        config = self.task.config
        with (
            mock.patch.object(clone_flow.data, "onetime_tasks", return_value=[self.task]),
            mock.patch.object(clone_flow.data, "trigger_tasks", return_value=[]),
            mock.patch.object(clone_flow.data, "executor", return_value=SimpleNamespace()),
        ):
            with mock.patch.object(config, "verify_config", side_effect=ValueError("bad")):
                clone_flow._reload_settings()
            self.assertFalse(self._run_no_free())
            self.assertEqual([], self.positions())
            path.write_text(json.dumps({**raw, QUICK_BATTLE_USE_PAID_KEYS_KEY: False}))
            clone_flow._reload_settings()
            self.assertTrue(self._run_no_free())
            self.assertEqual([], self.positions())
            path.write_text(json.dumps(raw))
            clone_flow._reload_settings()
            self.assertTrue(self._run_no_free())
            self.assert_sweep("已扫荡救赎之塔LV10 2场", minus_clicks=8)

    def test_max_free_caps_paid_balance_and_reserves_a_free_key_below_top(self):
        for maximum, free in ((15, 10), (12, 7), (6, 6)):
            for top in (True, False):
                with self.subTest(maximum=maximum, free=free, top=top):
                    count = free if top else free - 1
                    level = 10 if top else 7
                    self.assertTrue(
                        self.battle(list(range(maximum, count - 1, -1)), free=free, top=top)
                    )
                    self.assert_sweep(
                        f"已扫荡救赎之塔LV{level} {count}场", minus_clicks=maximum - count
                    )

    def test_lower_level_max_reserves_one_key(self):
        for max_count, expected in ((10, 9), (6, 5)):
            with self.subTest(max_count=max_count):
                self.assertTrue(self.battle([max_count, expected], top=False))
                self.assert_sweep(f"已扫荡救赎之塔LV7 {expected}场", minus_clicks=1)

    def test_lower_level_max_keeps_the_last_key(self):
        self.assertTrue(self.battle([1], top=False))
        self.assert_cancelled()
        self.task.done_already.assert_called_once()

    def test_unread_dialog_count_cancels_in_both_modes(self):
        for top in (True, False):
            for mode in (QUICK_BATTLE_COUNT_MAX, QUICK_BATTLE_MANUAL):
                with self.subTest(top=top, mode=mode):
                    self.assertFalse(self.battle([None], top=top, mode=mode, manual=5))
                    self.assert_cancelled()
                    self.task._save_flow_diagnostic.assert_called_once_with(
                        "redemption_tower_count_unread"
                    )

    def test_one_free_key_is_reserved_even_with_paid_keys(self):
        self.assertTrue(self.battle([12], top=False, free=1))
        self.assert_cancelled()
        self.task.done_already.assert_called_once()

    def test_manual_count_can_exceed_ten_and_explicit_free_mode_takes_precedence(self):
        self.assertTrue(
            self.battle([15, 14, 13], mode=QUICK_BATTLE_MANUAL, manual=13, free=7, paid=True)
        )
        self.assert_sweep("已扫荡救赎之塔LV10 13场", minus_clicks=2)
        self.assertTrue(
            self.battle([9, 8, 7], mode=QUICK_BATTLE_COUNT_MAX, configured="5", free=7, paid=True)
        )
        self.assert_sweep("已扫荡救赎之塔LV10 7场", minus_clicks=2)

    def test_zero_or_unread_free_keys_stops_before_level_pick_in_free_only_modes(self):
        for config in (
            {"mode": QUICK_BATTLE_COUNT_MAX, "paid": True},
            {"mode": QUICK_BATTLE_MANUAL, "manual": 5, "paid": False},
            {"configured": "5"},
        ):
            for free in (0, None):
                with self.subTest(config=config, free=free):
                    self.assertIs(self.battle([], free=free, **config), free == 0)
                    self.assertEqual([], self.positions())
                    self.task._pick_level.assert_not_called()
                    self.task._open_dialog.assert_not_called()
                    if free is None:
                        self.task._save_flow_diagnostic.assert_called_once_with(
                            "redemption_tower_free_keys_unread"
                        )
                    else:
                        self.task.log_info.assert_called_once_with(
                            "救赎之塔：免费钥匙余量为 0，已跳过救赎之塔快速战斗。"
                        )

    def test_manual_free_only_uses_all_free_sweeps_after_reserving_a_key(self):
        self.assertTrue(
            self.battle([5, 4, 3, 2], top=False, free=3, mode=QUICK_BATTLE_MANUAL, manual=4)
        )
        self.assert_sweep("已扫荡救赎之塔LV7 2场", minus_clicks=3)
        self.task.log_info.assert_any_call(
            "救赎之塔：设定 4 场，当前免费钥匙（未开启使用付费钥匙）可用于扫荡 2 场，已执行 2 场。"
        )
        self.assertTrue(self.battle([5], top=False, free=1, mode=QUICK_BATTLE_MANUAL, manual=4))
        self.assert_cancelled()
        self.task.done_already.assert_called_once()

    def test_paid_keys_honor_the_requested_count_and_reserve_a_key_below_top(self):
        for top, maximum, manual, expected in ((True, 2, 1, 1), (True, 2, 4, 2), (False, 2, 4, 1)):
            with self.subTest(top=top, maximum=maximum, manual=manual):
                self.assertTrue(self.battle(
                    range(maximum, expected - 1, -1),
                    mode=QUICK_BATTLE_MANUAL, manual=manual, free=0, paid=True, top=top,
                ))
                level = 10 if top else 7
                self.assert_sweep(
                    f"已扫荡救赎之塔LV{level} {expected}场", minus_clicks=maximum - expected
                )
                if expected < manual:
                    self.task.log_info.assert_any_call(
                        f"救赎之塔：设定 {manual} 场，当前免费和付费钥匙可用于扫荡 "
                        f"{expected} 场，已执行 {expected} 场。"
                    )

    def test_zero_free_with_paid_enabled_skips_if_dialog_never_opens_or_max_is_zero(self):
        for opens in (False, True):
            with self.subTest(opens=opens):
                self.assertTrue(self.battle([0], mode=QUICK_BATTLE_MANUAL, manual=5, free=0,
                                            paid=True, opens=opens))
                self.task.done_already.assert_called_once_with(NO_AVAILABLE_KEYS_NOTE)
                self.task._note_why.assert_not_called()
                if opens:
                    self.assert_cancelled()
                else:
                    self.assertEqual(2, self.task._open_dialog.call_count)
                    self.assertEqual([], self.positions())
                    self.task._after_battle.assert_not_called()

    def test_custom_count_verifies_each_step_and_retries_an_unchanged_step(self):
        self.assertTrue(self.battle([10, 9, 8, 8, 7, 6, 5], configured="5"))
        self.assert_sweep("已扫荡救赎之塔LV10 5场", minus_clicks=6)
        count_actions = [
            action[0]
            for action in self.effects.mock_calls
            if action[0] in ("_click_reference", "_dialog_count")
        ]
        self.assertEqual(
            count_actions, ["_click_reference", "_dialog_count"] * 7 + ["_click_reference"]
        )

    def test_top_level_explicit_ten_reduces_a_larger_max(self):
        self.assertTrue(self.battle([12, 11, 10], configured="10"))
        self.assert_sweep("已扫荡救赎之塔LV10 10场", minus_clicks=2)

    def test_lower_level_reserves_one_key_with_an_explicit_count(self):
        cases = (("5", [4, 3], 3, 1), ("5", [10, 9, 8, 7, 6, 5], 5, 5), ("10", [10, 9], 9, 1))
        for configured, reads, expected, clicks in cases:
            with self.subTest(configured=configured, max_count=reads[0]):
                self.assertTrue(self.battle(reads, top=False, configured=configured))
                self.assert_sweep(f"已扫荡救赎之塔LV7 {expected}场", minus_clicks=clicks)

    def test_top_level_uses_available_keys_below_configured_count(self):
        for configured, max_count in (("5", 3), ("10", 6)):
            with self.subTest(configured=configured, max_count=max_count):
                self.assertTrue(self.battle([max_count], configured=configured))
                self.assert_sweep(f"已扫荡救赎之塔LV10 {max_count}场")

    def test_unverified_decrement_never_battles(self):
        for reads, clicks in (([10, 10, 10], 2), ([10, 8], 1), ([10, None], 1), ([10, 11], 1)):
            with self.subTest(reads=reads):
                self.assertFalse(self.battle(reads, configured="5"))
                self.assert_cancelled(minus_clicks=clicks)
                self.task._save_flow_diagnostic.assert_called_once_with(
                    "redemption_tower_minus_failed"
                )
                self.task._note_why.assert_called_once_with("场数没能从 10 改成 9，没按战斗")

    def test_parse_max_and_invalid_counts(self):
        values = (
            "最大免费次数",
            "MAX",
            "max",
            "  MaX  ",
            "",
            None,
            0,
            "0",
            -1,
            True,
            False,
            "bad",
            1.5,
            "5.0",
        )
        for value in values:
            with self.subTest(value=value):
                self.assertIsNone(quick_battle_count(value))

    def test_parse_and_clamp_explicit_counts(self):
        for value, expected in (
            ("1", 1),
            ("5", 5),
            (5, 5),
            ("10", 10),
            (10, 10),
            ("99", 99),
            (99, 99),
            (100, 99),
        ):
            with self.subTest(value=value):
                self.assertEqual(quick_battle_count(value), expected)
