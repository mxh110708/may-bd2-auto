"""Exercise task configuration migrations at startup, on disk and in clone reloads."""

from __future__ import annotations

import copy
import json
import math
import tempfile
import unittest
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import ok.util.config as ok_config

from src.compat import safe_json
from src.tasks.BaseBD2Task import (
    OLD_RECOGNITION_SETTLE_KEY,
    RECOGNITION_SETTLE_KEY,
    RECOGNITION_SETTLE_SECONDS,
)
from src.tasks.DailyBatchTask import DailyBatchTask
from src.tasks.FreeGachaTask import (
    LEGACY_RESULT_SKIP_BURST_SECONDS,
    RESULT_SKIP_BURST_KEY,
    RESULT_SKIP_BURST_SECONDS,
    FreeGachaTask,
)
from src.tasks.map_trade import sale_days
from src.tasks.MapTradeTask import MapTradeTask
from src.tasks.PVPTask import PVPTask
from src.tasks.RedemptionTowerTask import RedemptionTowerTask
from src.utils import clone_desktop

REPO_ROOT = Path(__file__).resolve().parents[1]
VENV_DIR = REPO_ROOT / ".venv"
SALE_DATE = date(2026, 12, 14)

DOOM_BOOK_KEY = "末日之书"
AUTO_START_KEY = "打开工具时自动开始"
WEEKLY_FILENAME = "WeeklyBatchTask.json"
WEEKLY_TICKS_FILENAME = "weekly_ticks.json"

SETTLE_TASKS = (PVPTask, RedemptionTowerTask, MapTradeTask)


class _InjectedSaveError(OSError):
    """Narrow OSError subclass raised only by fault-injected temp-file saves."""


def _temp_config_dir() -> tempfile.TemporaryDirectory[str]:
    return tempfile.TemporaryDirectory(
        prefix="task_cfg_mig_", dir=VENV_DIR if VENV_DIR.is_dir() else None
    )


def _config_path(temp_dir: str, filename: str) -> Path:
    return Path(temp_dir).resolve() / filename


def _write_raw_text(temp_dir: str, filename: str, text: str) -> Path:
    path = _config_path(temp_dir, filename)
    path.write_text(text, encoding="utf-8")
    return path


def _write_json(temp_dir: str, filename: str, payload) -> Path:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    return _write_raw_text(temp_dir, filename, text)


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


@contextmanager
def _isolated_config_env(temp_dir: str, *, fail_write_paths: set[Path] | None = None):
    abs_dir = str(Path(temp_dir).resolve())
    writes: list[tuple[Path, object]] = []
    injected_failures: list[Path] = []

    def tracked_write(file_path, data):
        resolved = Path(file_path).resolve()
        if fail_write_paths is not None and resolved in fail_write_paths:
            injected_failures.append(resolved)
            raise _InjectedSaveError(f"injected write failure: {resolved}")
        snapshot = copy.deepcopy(dict(data)) if isinstance(data, dict) else copy.deepcopy(data)
        writes.append((resolved, snapshot))
        return safe_json.write_json_file(file_path, data)

    with (
        patch.object(ok_config.Config, "config_folder", abs_dir),
        patch.object(ok_config, "write_json_file", tracked_write),
        patch.object(sale_days, "current_sale_date", lambda _now=None: SALE_DATE),
    ):
        yield SimpleNamespace(writes=writes, injected_failures=injected_failures)


def _launch_task(task_cls, temp_dir: str, *, fail_write_paths: set[Path] | None = None):
    with _isolated_config_env(temp_dir, fail_write_paths=fail_write_paths) as env:
        task = task_cls(SimpleNamespace(scene=None), SimpleNamespace())
        task.load_config()
        return task, env.writes, env.injected_failures


class _ConfigAssertMixin:
    def _check_migration(self, cls, case, raw, key, expected, initial, weekly=None):
        def check(actual):
            if isinstance(expected, bool):
                self._assert_strict_bool(actual, expected)
            elif expected is None:
                self._assert_finite_non_negative_float(actual)
            else:
                self._assert_finite_float_equal(actual, expected)

        filename = f"{cls.__name__}.json"
        with _temp_config_dir() as folder:
            path = _write_json(folder, filename, raw)
            original = path.read_bytes()
            legacy = _config_path(folder, WEEKLY_FILENAME)
            if weekly is not None:
                _write_json(folder, WEEKLY_FILENAME, weekly)
                before = legacy.read_bytes()
            for stage in ("launch", "disk", "relaunch", "clone_reload"):
                with self.subTest(task=cls.__name__, case=case, stage=stage):
                    if stage == "disk":
                        check(_read_json(path)[key])
                    elif stage == "clone_reload":
                        _write_json(folder, filename, {key: initial})
                        with _isolated_config_env(folder) as env:
                            task = cls(SimpleNamespace(scene=None), SimpleNamespace())
                            task.load_config()
                            self.assertEqual(initial, task.config[key])
                            path.write_bytes(original)
                            env.writes.clear()
                            self.assertTrue(clone_desktop.reload_config(task.config))
                            check(task.config[key])
                            self.assertEqual(original, path.read_bytes())
                            self.assertEqual([], env.writes)
                    else:
                        task, _, _ = _launch_task(cls, folder)
                        check(task.config[key])
                    if weekly is not None:
                        self.assertEqual(before, legacy.read_bytes())
                    else:
                        self.assertFalse(legacy.exists())
                    self.assertFalse(_config_path(folder, WEEKLY_TICKS_FILENAME).exists())

    def _assert_finite_float_equal(self, actual, expected: float) -> None:
        self.assertIs(
            type(actual), float, f"expected float, got {type(actual).__name__}: {actual!r}"
        )
        self.assertTrue(math.isfinite(actual), f"expected finite float, got {actual!r}")
        self.assertEqual(expected, actual)

    def _assert_finite_non_negative_float(self, actual) -> None:
        self.assertIs(
            type(actual), float, f"expected float, got {type(actual).__name__}: {actual!r}"
        )
        self.assertTrue(math.isfinite(actual), f"expected finite float, got {actual!r}")
        self.assertGreaterEqual(actual, 0.0)

    def _assert_strict_bool(self, actual, expected: bool) -> None:
        self.assertIs(type(actual), bool, f"expected bool, got {type(actual).__name__}: {actual!r}")
        self.assertIs(actual, expected)


class RecognitionSettleMigrationTest(_ConfigAssertMixin, unittest.TestCase):
    """Group 1: recognition settle wait migration across PVP, Tower, and Trade."""

    def _check_settle_case(self, task_cls, case_name, raw_payload, expected):
        self._check_migration(
            task_cls, case_name, raw_payload, RECOGNITION_SETTLE_KEY, expected, 0.9
        )

    def test_old_default_and_valid_new_key_controls(self):
        cases = (
            ("old_default_1_0", {OLD_RECOGNITION_SETTLE_KEY: 1.0}, RECOGNITION_SETTLE_SECONDS),
            (
                "new_valid_0_5_priority",
                {RECOGNITION_SETTLE_KEY: 0.5, OLD_RECOGNITION_SETTLE_KEY: 0.8},
                0.5,
            ),
        )
        for task_cls in SETTLE_TASKS:
            for case_name, raw_payload, expected in cases:
                self._check_settle_case(task_cls, case_name, raw_payload, expected)

    def test_old_custom_0_7_and_zero_preserved(self):
        cases = (
            ("old_custom_0_7", {OLD_RECOGNITION_SETTLE_KEY: 0.7}, 0.7),
            ("old_zero_0", {OLD_RECOGNITION_SETTLE_KEY: 0}, 0.0),
        )
        for task_cls in SETTLE_TASKS:
            for case_name, raw_payload, expected in cases:
                self._check_settle_case(task_cls, case_name, raw_payload, expected)

    def test_new_int_one_and_new_zero_override_old(self):
        cases = (
            ("new_int_1", {RECOGNITION_SETTLE_KEY: 1}, 1.0),
            (
                "new_zero_with_old_0_8",
                {RECOGNITION_SETTLE_KEY: 0, OLD_RECOGNITION_SETTLE_KEY: 0.8},
                0.0,
            ),
        )
        for task_cls in SETTLE_TASKS:
            for case_name, raw_payload, expected in cases:
                self._check_settle_case(task_cls, case_name, raw_payload, expected)

    def test_non_finite_and_bool_fall_back_to_default(self):
        cases = (
            ("old_str_nan", {OLD_RECOGNITION_SETTLE_KEY: "NaN"}, RECOGNITION_SETTLE_SECONDS),
            (
                "new_pos_inf",
                {RECOGNITION_SETTLE_KEY: float("inf")},
                RECOGNITION_SETTLE_SECONDS,
            ),
            ("old_bool_false", {OLD_RECOGNITION_SETTLE_KEY: False}, RECOGNITION_SETTLE_SECONDS),
        )
        for task_cls in SETTLE_TASKS:
            for case_name, raw_payload, expected in cases:
                self._check_settle_case(task_cls, case_name, raw_payload, expected)


class DailyBatchWeeklyInheritanceTest(_ConfigAssertMixin, unittest.TestCase):
    """Group 2: DailyBatchTask inheritance from WeeklyBatchTask.json and corrupt switches."""

    def test_fresh_install_defaults_and_autostart_off(self):
        with _temp_config_dir() as temp_dir:
            daily_path = _config_path(temp_dir, "DailyBatchTask.json")
            weekly_path = _config_path(temp_dir, WEEKLY_FILENAME)
            ticks_path = _config_path(temp_dir, WEEKLY_TICKS_FILENAME)
            self.assertFalse(daily_path.exists())
            self.assertFalse(weekly_path.exists())

            task1, writes1, _ = _launch_task(DailyBatchTask, temp_dir)
            self.assertTrue(daily_path.exists())
            self.assertFalse(weekly_path.exists())
            self.assertFalse(ticks_path.exists())
            self.assertEqual(1, len(writes1))
            self._assert_strict_bool(task1.config[DOOM_BOOK_KEY], True)
            self._assert_strict_bool(task1.config[AUTO_START_KEY], False)
            self.assertEqual(task1.default_config, dict(task1.config))

            disk1 = _read_json(daily_path)
            self._assert_strict_bool(disk1[DOOM_BOOK_KEY], True)
            self._assert_strict_bool(disk1[AUTO_START_KEY], False)

            task2, writes2, _ = _launch_task(DailyBatchTask, temp_dir)
            self.assertEqual(0, len(writes2))
            self._assert_strict_bool(task2.config[DOOM_BOOK_KEY], True)
            self._assert_strict_bool(task2.config[AUTO_START_KEY], False)
            self.assertFalse(weekly_path.exists())
            self.assertFalse(ticks_path.exists())

    def test_explicit_daily_booleans_override_opposite_weekly(self):
        for enabled in (False, True):
            self._check_migration(
                DailyBatchTask,
                f"daily_{enabled}",
                {DOOM_BOOK_KEY: enabled},
                DOOM_BOOK_KEY,
                enabled,
                not enabled,
                {DOOM_BOOK_KEY: not enabled},
            )

    def test_unreadable_weekly_does_not_commit_an_enabled_default(self):
        with _temp_config_dir() as folder:
            daily = _write_json(folder, "DailyBatchTask.json", {AUTO_START_KEY: True})
            weekly = _write_raw_text(folder, WEEKLY_FILENAME, "{")
            before = daily.read_bytes()
            task, writes, _ = _launch_task(DailyBatchTask, folder)
            self.assertEqual([], writes)
            self.assertFalse(task.config[DOOM_BOOK_KEY])
            self.assertFalse(task.config[AUTO_START_KEY])
            self.assertIn("周常", task.config.read_only_reason)
            self.assertEqual(before, daily.read_bytes())
            self.assertEqual(b"{", weekly.read_bytes())
            _write_json(folder, WEEKLY_FILENAME, {DOOM_BOOK_KEY: False})
            self.assertTrue(clone_desktop.reload_config(task.config))
            self.assertFalse(task.config.read_only_reason)
            self.assertFalse(task.config[DOOM_BOOK_KEY])
            self.assertTrue(task.config[AUTO_START_KEY])
            self.assertEqual(before, daily.read_bytes())

    def test_missing_daily_doom_book_inherits_weekly_false(self):
        self._check_migration(
            DailyBatchTask, "inherit", {}, DOOM_BOOK_KEY, False, True, {DOOM_BOOK_KEY: False}
        )

    def test_corrupted_non_bool_doom_book_stays_disabled(self):
        for value in ("false", 0):
            self._check_migration(
                DailyBatchTask, repr(value), {DOOM_BOOK_KEY: value}, DOOM_BOOK_KEY, False, True
            )

    def test_failed_clone_read_blocks_batch_before_login_and_finishes_report(self):
        with _temp_config_dir() as folder:
            task, _, _ = _launch_task(DailyBatchTask, folder)
            path = Path(task.config.config_file)
            valid = path.read_bytes()
            path.write_bytes(b"{")
            self.assertFalse(clone_desktop.reload_config(task.config))
            with (
                patch.object(task, "_auto_login_pending") as login,
                patch.object(task, "_run_children") as children,
                patch.object(task, "_begin_report"),
                patch.object(task, "info_set"),
                patch.object(task, "log_warning"),
                patch("src.tasks.DailyBatchTask.scheduled_start") as scheduled,
                patch("src.tasks.DailyBatchTask.keep_awake.released_after") as release,
                patch("src.tasks.DailyBatchTask.problem_report.run_scope"),
                patch("src.tasks.DailyBatchTask.game_size.fixed_for_run") as resize,
                patch("src.tasks.DailyBatchTask.run_report.finish") as finish,
            ):
                scheduled.take_run_pending.return_value = False
                self.assertFalse(task.run())
                login.assert_not_called()
                resize.assert_not_called()
                children.assert_not_called()
                release.return_value.__exit__.assert_called_once()
                finish.assert_called_once()
            self.assertIn("分身", task._why)
            self.assertEqual(b"{", path.read_bytes())
            path.write_bytes(valid)
            self.assertTrue(clone_desktop.reload_config(task.config))
            self.assertFalse(task.config.clone_reload_failed)


class FreeGachaBurstMigrationTest(_ConfigAssertMixin, unittest.TestCase):
    """Group 3: FreeGachaTask RESULT_SKIP_BURST_KEY migration and reload only."""

    def _check_burst_case(self, case_name, raw_value, expected):
        self._check_migration(
            FreeGachaTask,
            case_name,
            {RESULT_SKIP_BURST_KEY: raw_value},
            RESULT_SKIP_BURST_KEY,
            expected,
            6.0,
        )

    def test_current_4_0_and_custom_5_0_preserved(self):
        self._check_burst_case("current_4_0", RESULT_SKIP_BURST_SECONDS, 4.0)
        self._check_burst_case("custom_5_0", 5.0, 5.0)

    def test_legacy_3_0_upgrades_to_4_0(self):
        self._check_burst_case(
            "legacy_3_0", LEGACY_RESULT_SKIP_BURST_SECONDS, RESULT_SKIP_BURST_SECONDS
        )

    def test_numeric_variants_and_pos_inf_handling(self):
        self._check_burst_case("int_2", 2, 2.0)
        self._check_burst_case("str_2_0", "2.0", 2.0)
        self._check_burst_case("int_0", 0, 0.0)
        self._check_burst_case("pos_inf", float("inf"), None)


class SingleCommitAndRecoveryTest(_ConfigAssertMixin, unittest.TestCase):
    """Group 4: single final save on migration, zero on relaunch, and save-failure recovery."""

    _SAMPLES = (
        (
            "pvp_old_0_7",
            PVPTask,
            {OLD_RECOGNITION_SETTLE_KEY: 0.7},
            {},
            RECOGNITION_SETTLE_KEY,
            0.7,
            "float",
        ),
        (
            "daily_empty_weekly_false",
            DailyBatchTask,
            {},
            {WEEKLY_FILENAME: {DOOM_BOOK_KEY: False}},
            DOOM_BOOK_KEY,
            False,
            "bool",
        ),
        (
            "free_gacha_old_3_0",
            FreeGachaTask,
            {RESULT_SKIP_BURST_KEY: LEGACY_RESULT_SKIP_BURST_SECONDS},
            {},
            RESULT_SKIP_BURST_KEY,
            RESULT_SKIP_BURST_SECONDS,
            "float",
        ),
    )

    def _assert_target(self, actual, expected, kind: str) -> None:
        if kind == "bool":
            self._assert_strict_bool(actual, expected)
        else:
            self._assert_finite_float_equal(actual, expected)

    def test_single_final_save_on_first_launch_and_none_on_relaunch(self):
        for name, task_cls, raw_payload, extra_files, key, expected, kind in self._SAMPLES:
            filename = f"{task_cls.__name__}.json"
            with _temp_config_dir() as temp_dir:
                target_path = _write_json(temp_dir, filename, raw_payload)
                extra_before = {
                    extra_name: _write_json(temp_dir, extra_name, extra_payload).read_bytes()
                    for extra_name, extra_payload in extra_files.items()
                }

                task1, writes1, _ = _launch_task(task_cls, temp_dir)
                launch_val = task1.config[key]
                disk1 = _read_json(target_path)
                extra_after_launch = {
                    extra_name: _config_path(temp_dir, extra_name).read_bytes()
                    for extra_name in extra_files
                }

                task2, writes2, _ = _launch_task(task_cls, temp_dir)
                relaunch_val = task2.config[key]
                extra_after_relaunch = {
                    extra_name: _config_path(temp_dir, extra_name).read_bytes()
                    for extra_name in extra_files
                }

            with self.subTest(sample=name, stage="first_launch"):
                self.assertEqual(1, len(writes1))
                self._assert_target(writes1[0][1][key], expected, kind)
                self._assert_target(launch_val, expected, kind)
                self._assert_target(disk1[key], expected, kind)
                self.assertEqual(extra_before, extra_after_launch)
            with self.subTest(sample=name, stage="relaunch"):
                self.assertEqual(0, len(writes2))
                self._assert_target(relaunch_val, expected, kind)
                self.assertEqual(extra_before, extra_after_relaunch)

    def test_all_saves_failing_preserves_raw_file_and_recovers_on_next_launch(self):
        for name, task_cls, raw_payload, extra_files, key, expected, kind in self._SAMPLES:
            filename = f"{task_cls.__name__}.json"
            with _temp_config_dir() as temp_dir:
                target_path = _write_json(temp_dir, filename, raw_payload)
                original_bytes = target_path.read_bytes()
                extra_before = {
                    extra_name: _write_json(temp_dir, extra_name, extra_payload).read_bytes()
                    for extra_name, extra_payload in extra_files.items()
                }

                injected_count = 0
                with _isolated_config_env(temp_dir, fail_write_paths={target_path}) as env:
                    try:
                        task1 = task_cls(SimpleNamespace(scene=None), SimpleNamespace())
                        task1.load_config()
                    except _InjectedSaveError:
                        pass
                    injected_count = len(env.injected_failures)

                bytes_after_failed_launch = target_path.read_bytes()
                extra_after_failed = {
                    extra_name: _config_path(temp_dir, extra_name).read_bytes()
                    for extra_name in extra_files
                }

                task_recovered, _recovery_writes, _ = _launch_task(task_cls, temp_dir)
                recovered_val = task_recovered.config[key]
                disk_recovered = _read_json(target_path)
                extra_after_recovery = {
                    extra_name: _config_path(temp_dir, extra_name).read_bytes()
                    for extra_name in extra_files
                }

            with self.subTest(sample=name, stage="failed_first_launch"):
                self.assertGreaterEqual(injected_count, 1)
                self.assertEqual(original_bytes, bytes_after_failed_launch)
                self.assertEqual(extra_before, extra_after_failed)
            with self.subTest(sample=name, stage="recovered_launch"):
                self._assert_target(recovered_val, expected, kind)
                self._assert_target(disk_recovered[key], expected, kind)
                self.assertEqual(extra_before, extra_after_recovery)


class TaskRootTypeProtectionTest(_ConfigAssertMixin, unittest.TestCase):
    """Group 5: non-dict JSON root protection for PVPTask and safe_json array control."""

    def test_missing_file_creates_pvp_config_and_safe_json_keeps_arrays(self):
        with _temp_config_dir() as temp_dir:
            pvp_path = _config_path(temp_dir, "PVPTask.json")
            self.assertFalse(pvp_path.exists())

            task1, writes1, _ = _launch_task(PVPTask, temp_dir)
            self.assertTrue(pvp_path.exists())
            self.assertEqual(1, len(writes1))
            self._assert_finite_float_equal(
                task1.config[RECOGNITION_SETTLE_KEY], RECOGNITION_SETTLE_SECONDS
            )
            disk1 = _read_json(pvp_path)
            self.assertIsInstance(disk1, dict)
            self._assert_finite_float_equal(
                disk1[RECOGNITION_SETTLE_KEY], RECOGNITION_SETTLE_SECONDS
            )

            task2, writes2, _ = _launch_task(PVPTask, temp_dir)
            self.assertEqual(0, len(writes2))
            self._assert_finite_float_equal(
                task2.config[RECOGNITION_SETTLE_KEY], RECOGNITION_SETTLE_SECONDS
            )

            # safe_json must still support generic JSON arrays for non-task records.
            array_path = _config_path(temp_dir, "generic_array.json")
            sample_array = [1, {"k": "v"}, True]
            safe_json.write_json_file(str(array_path), sample_array)
            self.assertEqual(sample_array, safe_json.read_json_file(str(array_path)))

    def test_read_failure_and_truncated_json_are_not_a_fresh_install(self):
        with _temp_config_dir() as folder:
            path = _write_json(folder, "PVPTask.json", {OLD_RECOGNITION_SETTLE_KEY: 0.7})
            original = path.read_bytes()
            with patch("src.tasks.task_config.read_text_retrying", side_effect=PermissionError):
                task, writes, _ = _launch_task(PVPTask, folder)
            self.assertEqual([], writes)
            self.assertTrue(task.config.read_only_reason)
            task.config[RECOGNITION_SETTLE_KEY] = 0.9
            self.assertEqual(original, path.read_bytes())
            self.assertTrue(clone_desktop.reload_config(task.config))
            self.assertFalse(task.config.read_only_reason)
            self.assertEqual(0.7, task.config[RECOGNITION_SETTLE_KEY])
            path.write_bytes(b"{")
            task, writes, _ = _launch_task(PVPTask, folder)
            self.assertEqual([], writes)
            self.assertEqual(b"{", path.read_bytes())
            self.assertEqual(b"{", Path(str(path) + ".corrupt").read_bytes())

    def test_non_dict_roots_load_and_preserve_raw_bytes_across_relaunch(self):
        cases = (
            ("array", "[1, 2, 3]\n"),
            ("null", "null\n"),
            ("int_42", "42\n"),
            ("string", '"unexpected-string"\n'),
        )
        for root_name, raw_text in cases:
            with self.subTest(root=root_name):
                with _temp_config_dir() as temp_dir:
                    path = _write_raw_text(temp_dir, "PVPTask.json", raw_text)
                    original_bytes = path.read_bytes()

                    task1, writes1, _ = _launch_task(PVPTask, temp_dir)
                    self._assert_finite_float_equal(
                        task1.config[RECOGNITION_SETTLE_KEY], RECOGNITION_SETTLE_SECONDS
                    )
                    self.assertEqual(original_bytes, path.read_bytes())
                    self.assertEqual(0, len(writes1))

                    task2, writes2, _ = _launch_task(PVPTask, temp_dir)
                    self._assert_finite_float_equal(
                        task2.config[RECOGNITION_SETTLE_KEY], RECOGNITION_SETTLE_SECONDS
                    )
                    self.assertEqual(original_bytes, path.read_bytes())
                    self.assertEqual(0, len(writes2))


if __name__ == "__main__":
    unittest.main()
