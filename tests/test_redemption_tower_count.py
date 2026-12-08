from types import SimpleNamespace
import unittest
from unittest import mock

from src.tasks.RedemptionTowerTask import (
    BATTLE_BUTTON_POINT,
    MAX_POINT,
    MINUS_POINT,
    QUICK_BATTLE_COUNT_KEY,
    QUICK_BATTLE_COUNT_MAX,
    QUICK_BATTLE_COUNT_OPTIONS,
    RedemptionTowerTask,
    quick_battle_count,
)

MODULE = "src.tasks.RedemptionTowerTask"


class RedemptionTowerCountTests(unittest.TestCase):
    def setUp(self):
        self.task = RedemptionTowerTask(SimpleNamespace(scene=None), SimpleNamespace(debug=False))
        self.effects = mock.Mock()
        for name in (
            "info_set", "log_info", "_cancel_dialog", "_note_why", "_save_flow_diagnostic",
            "done_already", "_after_battle", "_click_reference", "_dialog_count",
        ):
            setattr(self.task, name, getattr(self.effects, name))
        self.task._after_battle.return_value = True
        self.task._open_tower = lambda: True
        self.task.look_again = lambda _: True
        self.task._no_keys_left = lambda: False
        self.task._open_dialog = lambda: True
        self.task._dialog_visible = lambda _: True
        self.task.capture_frame = lambda: None
        self.task._reference_boxes = lambda *_: []
        self.task.press_and_confirm = lambda _label, click, *_args, **_kwargs: click() or True
        self.add_note = self.enterContext(
            mock.patch(f"{MODULE}.run_report.add_current_note", self.effects.add_note)
        )

    def battle(self, reads, *, top=True, configured=QUICK_BATTLE_COUNT_MAX):
        self.effects.reset_mock()
        self.task.config = {}
        if configured is not None:
            self.task.config[QUICK_BATTLE_COUNT_KEY] = configured
        self.task._pick_level = lambda: (10 if top else 7, top)
        self.task._dialog_count.side_effect = reads
        return self.task._quick_battle()

    def positions(self):
        return [call.args for call in self.task._click_reference.call_args_list]

    def assert_sweep(self, note, *, minus_clicks=0):
        self.assertEqual(self.positions(), [MAX_POINT, *[MINUS_POINT] * minus_clicks, BATTLE_BUTTON_POINT])
        self.task.log_info.assert_any_call(f"救赎之塔：{note}。")
        self.add_note.assert_called_once_with(note)
        self.task._cancel_dialog.assert_not_called()

    def assert_cancelled(self, *, minus_clicks=0):
        self.assertEqual(self.positions(), [MAX_POINT, *[MINUS_POINT] * minus_clicks])
        self.task._cancel_dialog.assert_called_once_with()
        self.task._after_battle.assert_not_called()
        self.add_note.assert_not_called()

    def test_default_max_and_config_schema(self):
        from src.ui.shell.config_form import visible_keys

        self.assertEqual(QUICK_BATTLE_COUNT_KEY, "快速战斗场数")
        self.assertEqual(self.task.default_config[QUICK_BATTLE_COUNT_KEY], QUICK_BATTLE_COUNT_MAX)
        self.assertEqual(QUICK_BATTLE_COUNT_MAX, "最大免费次数")
        self.assertEqual(QUICK_BATTLE_COUNT_OPTIONS, ("最大免费次数", *(str(count) for count in range(1, 11))))
        self.assertEqual(
            self.task.config_type[QUICK_BATTLE_COUNT_KEY],
            {"type": "drop_down", "options": list(QUICK_BATTLE_COUNT_OPTIONS)},
        )
        self.task.config = dict(self.task.default_config)
        self.assertIn(QUICK_BATTLE_COUNT_KEY, visible_keys(self.task))

    def test_top_level_max_uses_all_available_keys(self):
        for max_count in (10, 6, 12):
            with self.subTest(max_count=max_count):
                self.assertTrue(self.battle([max_count]))
                self.assert_sweep(f"已扫荡救赎之塔LV10 {max_count}场")

    def test_lower_level_max_reserves_one_key(self):
        for max_count, expected in ((10, 9), (6, 5)):
            with self.subTest(max_count=max_count):
                self.assertTrue(self.battle([max_count, expected], top=False))
                self.assert_sweep(f"已扫荡救赎之塔LV7 {expected}场", minus_clicks=1)

    def test_lower_level_max_keeps_the_last_key(self):
        self.assertTrue(self.battle([1], top=False))
        self.assert_cancelled()
        self.task.done_already.assert_called_once_with("救赎之塔只剩 1 把钥匙，留着打 LV7 以上，今天没扫荡")

    def test_top_level_max_proceeds_when_count_is_unreadable(self):
        for configured in (QUICK_BATTLE_COUNT_MAX, None):
            with self.subTest(configured=configured):
                self.assertTrue(self.battle([None], configured=configured))
                self.assert_sweep("已扫荡救赎之塔LV10")
                self.task._save_flow_diagnostic.assert_not_called()

    def test_lower_level_max_cancels_when_count_is_unreadable(self):
        self.assertFalse(self.battle([None], top=False))
        self.assert_cancelled()
        self.task._save_flow_diagnostic.assert_called_once_with("redemption_tower_count_unread")
        self.task._note_why.assert_called_once_with("场数窗口里读不到场数，没按战斗")

    def test_custom_count_verifies_each_step_and_retries_an_unchanged_step(self):
        self.assertTrue(self.battle([10, 9, 8, 8, 7, 6, 5], configured="5"))
        self.assert_sweep("已扫荡救赎之塔LV10 5场", minus_clicks=6)
        count_actions = [
            action[0]
            for action in self.effects.mock_calls
            if action[0] in ("_click_reference", "_dialog_count")
        ]
        self.assertEqual(count_actions, ["_click_reference", "_dialog_count"] * 7 + ["_click_reference"])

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

    def test_explicit_count_cancels_when_max_is_unreadable(self):
        for top, reason in (
            (True, "场数窗口里读不到场数，无法设为设定次数，没按战斗"),
            (False, "场数窗口里读不到场数，没按战斗"),
        ):
            for configured in ("5", "10"):
                with self.subTest(top=top, configured=configured):
                    self.assertFalse(self.battle([None], top=top, configured=configured))
                    self.assert_cancelled()
                    self.task._save_flow_diagnostic.assert_called_once_with("redemption_tower_count_unread")
                    self.task._note_why.assert_called_once_with(reason)

    def test_unverified_decrement_never_battles(self):
        for reads, clicks in (([10, 10, 10], 2), ([10, 8], 1), ([10, None], 1), ([10, 11], 1)):
            with self.subTest(reads=reads):
                self.assertFalse(self.battle(reads, configured="5"))
                self.assert_cancelled(minus_clicks=clicks)
                self.task._save_flow_diagnostic.assert_called_once_with("redemption_tower_minus_failed")
                self.task._note_why.assert_called_once_with("场数没能从 10 改成 9，没按战斗")

    def test_parse_max_and_invalid_counts(self):
        values = ("最大免费次数", "MAX", "max", "  MaX  ", "", None, 0, "0", -1, True, False, "bad", 1.5, "5.0")
        for value in values:
            with self.subTest(value=value):
                self.assertIsNone(quick_battle_count(value))

    def test_parse_and_clamp_explicit_counts(self):
        for value, expected in (("1", 1), ("5", 5), (5, 5), ("10", 10), (10, 10), ("99", 10), (99, 10)):
            with self.subTest(value=value):
                self.assertEqual(quick_battle_count(value), expected)
