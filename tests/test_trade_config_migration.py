"""Cross-table migration through real settings, restart and sale filtering."""

from __future__ import annotations

import json
import tempfile
import unittest
from collections import ChainMap
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ok.util.config import Config

from src.tasks.map_trade import sale_days
from src.tasks.map_trade.sale_days import (
    NEXT_TABLE,
    OLD_TABLE,
    SALE_TABLE_KEY,
    SECOND_NEXT_TABLE,
    bundled_sale_days,
    sale_day_key,
    ticks_after_change,
)
from src.tasks.map_trade.trader_sell import SellFlowMixin
from src.tasks.MapTradeTask import MapTradeTask
from src.utils.clone_desktop import reload_config

REPO_ROOT = Path(__file__).resolve().parents[1]
VENV_DIR = REPO_ROOT / ".venv"
SALE_DATE = date(2026, 12, 14)

DAY_2_OLD = ["水果罐头"]
DAY_2_NEW = ["藏红花甜茶"]
DAY_8_MEAT_ONLY = ["兽肉"]
DAY_11_BEFORE_SOUP = ["牛奶", "铜块", "虾"]
DAY_11_ALL = ["牛奶", "铜块", "虾", "土豆汤"]


def _temp_config_dir() -> tempfile.TemporaryDirectory[str]:
    return tempfile.TemporaryDirectory(
        prefix="trade_cfg_mig_", dir=VENV_DIR if VENV_DIR.is_dir() else None
    )


def _config_file(temp_dir: str) -> Path:
    return Path(temp_dir).resolve() / "MapTradeTask.json"


def _write_config(temp_dir: str, payload: dict) -> Path:
    path = _config_file(temp_dir)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _read_config_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _launch(temp_dir: str) -> MapTradeTask:
    abs_dir = str(Path(temp_dir).resolve())
    with (
        patch.object(Config, "config_folder", abs_dir),
        patch.object(sale_days, "current_sale_date", lambda _now=None: SALE_DATE),
    ):
        task = MapTradeTask(SimpleNamespace(scene=None), SimpleNamespace())
        task.load_config()
        return task


def _sell_checklist_items(config, day: int) -> tuple[list[str], list[str]]:
    logs: list[str] = []
    trader = object.__new__(SellFlowMixin)
    trader.task = SimpleNamespace(config=config, log_info=logs.append)
    trader._status = lambda *_args: None
    trader._sale_calendar_date = SALE_DATE
    with patch.object(sale_days, "current_sale_date", lambda _now=None: SALE_DATE):
        entries = list(bundled_sale_days(SALE_DATE)[day])
        keep = trader._apply_day_checklist(day, entries)
    return [entry.item for entry in keep], logs


class TradeConfigMigrationTest(unittest.TestCase):
    def _verify_upgrade(self, raw, day, expected, **also):
        key = sale_day_key(day)
        expected_config = {SALE_TABLE_KEY: NEXT_TABLE, key: expected, **also}
        self.assertEqual(expected, ticks_after_change(raw or {}, day))
        with _temp_config_dir() as folder:
            path = _config_file(folder)
            if raw is None:
                self.assertFalse(path.exists())
            else:
                _write_config(folder, raw)
            for stage in ("launch", "relaunch"):
                task = _launch(folder)
                with self.subTest(stage=stage):
                    for name, value in expected_config.items():
                        self.assertEqual(value, task.config[name])
                with self.subTest(stage="disk_after_" + stage):
                    disk = _read_config_json(path)
                    for name, value in expected_config.items():
                        self.assertEqual(value, disk[name])
            with self.subTest(stage="sell_checklist"):
                items, _ = _sell_checklist_items(task.config, day)
                self.assertEqual(expected, items)
                self.assertEqual(disk, _read_config_json(path))
            return task.config_type[key]["options"]

    def test_cross_day_unticked_item_stays_off_when_target_day_missing(self):
        raw = {SALE_TABLE_KEY: SECOND_NEXT_TABLE, sale_day_key(8): DAY_8_MEAT_ONLY}
        self._verify_upgrade(raw, 11, DAY_11_BEFORE_SOUP, 出售8号=DAY_8_MEAT_ONLY)

    def test_unmarked_legacy_config_upgrades_directly_without_old_date_boot(self):
        self._verify_upgrade({sale_day_key(2): DAY_2_OLD}, 2, DAY_2_NEW)

    def test_unknown_table_version_preserves_raw_file_and_blocks_expansion(self):
        raw = {
            SALE_TABLE_KEY: "future",
            sale_day_key(2): [],
            "未来新增选项": {"version": 99, "keep": True},
        }

        self.assertEqual([], ticks_after_change(raw, 2))
        with _temp_config_dir() as folder:
            path = _write_config(folder, raw)
            original = path.read_bytes()
            for stage in ("launch", "relaunch"):
                with self.subTest(stage=stage):
                    config = _launch(folder).config
                    self.assertEqual("future", config[SALE_TABLE_KEY])
                    self.assertEqual([], config[sale_day_key(2)])
                    self.assertEqual(original, path.read_bytes())
                    config["买"] = False
                    for candidate in (config, ChainMap({SALE_TABLE_KEY: NEXT_TABLE}, config)):
                        items, logs = _sell_checklist_items(candidate, 2)
                        self.assertEqual([], items)
                        self.assertIn("价表", "".join(logs))
                        self.assertEqual([], _sell_checklist_items(candidate, 11)[0])
                        trader = object.__new__(SellFlowMixin)
                        trader.task = SimpleNamespace(config=candidate, log_info=logs.append)
                        self.assertIsNone(trader._resolve_sale_entries())
                    self.assertEqual(original, path.read_bytes())

    def test_explicit_day11_selections_keep_unticked_potato_soup_off(self):
        for expected in ([], DAY_11_BEFORE_SOUP):
            with self.subTest(selected=expected):
                raw = {
                    SALE_TABLE_KEY: SECOND_NEXT_TABLE,
                    sale_day_key(8): DAY_8_MEAT_ONLY,
                    sale_day_key(11): expected,
                }
                self._verify_upgrade(raw, 11, expected, 出售8号=DAY_8_MEAT_ONLY)

    def test_ticked_potato_soup_moves_from_day8_to_day11_and_manual_untick_persists(self):
        raw = {
            SALE_TABLE_KEY: SECOND_NEXT_TABLE,
            sale_day_key(8): ["兽肉", "土豆汤"],
            sale_day_key(11): list(DAY_11_BEFORE_SOUP),
        }
        self.assertEqual(DAY_8_MEAT_ONLY, ticks_after_change(raw, 8))
        self.assertEqual(DAY_11_ALL, ticks_after_change(raw, 11))

        with _temp_config_dir() as temp_dir:
            saved = _write_config(temp_dir, raw)

            task1 = _launch(temp_dir)
            self.assertEqual(NEXT_TABLE, task1.config[SALE_TABLE_KEY])
            self.assertEqual(DAY_8_MEAT_ONLY, task1.config[sale_day_key(8)])
            self.assertEqual(DAY_11_ALL, task1.config[sale_day_key(11)])
            disk_1 = _read_config_json(saved)
            self.assertEqual(NEXT_TABLE, disk_1[SALE_TABLE_KEY])
            self.assertEqual(DAY_8_MEAT_ONLY, disk_1[sale_day_key(8)])
            self.assertEqual(DAY_11_ALL, disk_1[sale_day_key(11)])

            task2 = _launch(temp_dir)
            self.assertEqual(DAY_11_ALL, task2.config[sale_day_key(11)])
            disk_2 = _read_config_json(saved)
            self.assertEqual(DAY_11_ALL, disk_2[sale_day_key(11)])

            sell_items, _logs = _sell_checklist_items(task2.config, 11)
            self.assertEqual(DAY_11_ALL, sell_items)
            disk_after_sell = _read_config_json(saved)
            self.assertEqual(DAY_11_ALL, disk_after_sell[sale_day_key(11)])

            # Manually untick 土豆汤 after migration, then relaunch: must stay unticked.
            task2.config[sale_day_key(11)] = list(DAY_11_BEFORE_SOUP)
            disk_after_untick = _read_config_json(saved)
            self.assertEqual(DAY_11_BEFORE_SOUP, disk_after_untick[sale_day_key(11)])

            task3 = _launch(temp_dir)
            self.assertEqual(NEXT_TABLE, task3.config[SALE_TABLE_KEY])
            self.assertEqual(DAY_11_BEFORE_SOUP, task3.config[sale_day_key(11)])
            disk_3 = _read_config_json(saved)
            self.assertEqual(DAY_11_BEFORE_SOUP, disk_3[sale_day_key(11)])

            sell_after_untick, _logs = _sell_checklist_items(task3.config, 11)
            self.assertEqual(DAY_11_BEFORE_SOUP, sell_after_untick)
            disk_after_untick_sell = _read_config_json(saved)
            self.assertEqual(DAY_11_BEFORE_SOUP, disk_after_untick_sell[sale_day_key(11)])

    def test_fresh_install_defaults_and_current_table_explicit_empty(self):
        self._verify_upgrade(None, 11, DAY_11_ALL)
        self._verify_upgrade({SALE_TABLE_KEY: NEXT_TABLE, sale_day_key(11): []}, 11, [])

    def test_explicit_old_table_upgrades_day2_item_normally(self):
        options = self._verify_upgrade(
            {SALE_TABLE_KEY: OLD_TABLE, sale_day_key(2): DAY_2_OLD}, 2, DAY_2_NEW
        )
        self.assertEqual(DAY_2_NEW, options)

    def test_missing_target_table_preserves_old_marker_and_migrates_after_restore(self):
        raw = {
            SALE_TABLE_KEY: SECOND_NEXT_TABLE,
            sale_day_key(8): list(DAY_8_MEAT_ONLY),
            sale_day_key(11): list(DAY_11_BEFORE_SOUP),
        }

        with _temp_config_dir() as temp_dir:
            saved = _write_config(temp_dir, raw)
            missing_table = Path(temp_dir).resolve() / "missing_next_calendar.json"
            self.assertFalse(missing_table.exists())

            with patch.object(sale_days, "NEXT_CALENDAR_FILE", missing_table):
                task_missing = _launch(temp_dir)
                self.assertEqual(SECOND_NEXT_TABLE, task_missing.config[SALE_TABLE_KEY])
                self.assertEqual(DAY_8_MEAT_ONLY, task_missing.config[sale_day_key(8)])
                self.assertEqual(DAY_11_BEFORE_SOUP, task_missing.config[sale_day_key(11)])
                disk_missing = _read_config_json(saved)
                self.assertEqual(SECOND_NEXT_TABLE, disk_missing[SALE_TABLE_KEY])
                self.assertEqual(DAY_8_MEAT_ONLY, disk_missing[sale_day_key(8)])
                self.assertEqual(DAY_11_BEFORE_SOUP, disk_missing[sale_day_key(11)])

            task_restored = _launch(temp_dir)
            self.assertEqual(NEXT_TABLE, task_restored.config[SALE_TABLE_KEY])
            self.assertEqual(DAY_8_MEAT_ONLY, task_restored.config[sale_day_key(8)])
            self.assertEqual(DAY_11_BEFORE_SOUP, task_restored.config[sale_day_key(11)])
            disk_restored = _read_config_json(saved)
            self.assertEqual(NEXT_TABLE, disk_restored[SALE_TABLE_KEY])
            self.assertEqual(DAY_8_MEAT_ONLY, disk_restored[sale_day_key(8)])
            self.assertEqual(DAY_11_BEFORE_SOUP, disk_restored[sale_day_key(11)])

            task_relaunch = _launch(temp_dir)
            self.assertEqual(NEXT_TABLE, task_relaunch.config[SALE_TABLE_KEY])
            self.assertEqual(DAY_11_BEFORE_SOUP, task_relaunch.config[sale_day_key(11)])

            sell_items, _logs = _sell_checklist_items(task_relaunch.config, 11)
            self.assertEqual(DAY_11_BEFORE_SOUP, sell_items)
            disk_after_sell = _read_config_json(saved)
            self.assertEqual(DAY_11_BEFORE_SOUP, disk_after_sell[sale_day_key(11)])

    def test_non_table_setting_survives_upgrade_and_relaunch(self):
        raw = {
            SALE_TABLE_KEY: SECOND_NEXT_TABLE,
            sale_day_key(8): DAY_8_MEAT_ONLY,
            sale_day_key(11): DAY_11_BEFORE_SOUP,
            "买": False,
        }
        self._verify_upgrade(raw, 11, DAY_11_BEFORE_SOUP, 买=False)

    def test_clone_reload_migrates_in_memory_and_blocks_stale_choices(self):
        with (
            _temp_config_dir() as folder,
            patch.object(sale_days, "current_sale_date", return_value=SALE_DATE),
        ):
            config = _launch(folder).config
            path = _write_config(
                folder, {SALE_TABLE_KEY: SECOND_NEXT_TABLE, sale_day_key(8): DAY_8_MEAT_ONLY}
            )
            original = path.read_bytes()
            self.assertTrue(reload_config(config))
            self.assertEqual(DAY_11_BEFORE_SOUP, _sell_checklist_items(config, 11)[0])
            self.assertEqual(original, path.read_bytes())
            path.write_text("{", encoding="utf-8")
            self.assertFalse(reload_config(config))
            self.assertEqual([], _sell_checklist_items(config, 11)[0])
            _write_config(folder, {SALE_TABLE_KEY: "future"})
            self.assertTrue(reload_config(config))
            self.assertEqual([], _sell_checklist_items(config, 11)[0])
            path.write_bytes(original)
            self.assertTrue(reload_config(config))
            self.assertEqual(DAY_11_BEFORE_SOUP, _sell_checklist_items(config, 11)[0])
            self.assertEqual(original, path.read_bytes())

    def test_runtime_missing_source_does_not_sell_moved_item(self):
        raw = {SALE_TABLE_KEY: SECOND_NEXT_TABLE, sale_day_key(8): DAY_8_MEAT_ONLY}
        with (
            _temp_config_dir() as folder,
            patch.dict(
                sale_days._EARLIER_NEXT_FILES, {SECOND_NEXT_TABLE: Path(folder) / "missing.json"}
            ),
        ):
            self.assertEqual([], ticks_after_change(raw, 11))
            self.assertEqual([], _sell_checklist_items(raw, 11)[0])
            self.assertEqual(SECOND_NEXT_TABLE, raw[SALE_TABLE_KEY])
        self.assertEqual(DAY_11_BEFORE_SOUP, _sell_checklist_items(raw, 11)[0])

    def test_no_file_and_no_target_table_waits_for_recovery(self):
        with _temp_config_dir() as folder:
            with patch.object(sale_days, "NEXT_CALENDAR_FILE", Path(folder) / "missing.json"):
                config = _launch(folder).config
                self.assertIn("价表", sale_days.sale_config_issue(config))
                self.assertFalse(_config_file(folder).exists())
            self.assertEqual(DAY_11_ALL, _launch(folder).config[sale_day_key(11)])

    def test_other_migrations_are_saved_together_once(self):
        import ok.util.config as framework

        with _temp_config_dir() as folder:
            raw = {sale_day_key(2): DAY_2_OLD, "识别成功后等待秒数": 0.7, "额外料理": ["水果冰沙"]}
            path = _write_config(folder, raw)
            with patch.object(
                framework, "write_json_file", wraps=framework.write_json_file
            ) as writer:
                _launch(folder)
                disk = _read_config_json(path)
                self.assertEqual(0.7, disk["识别后等待秒数"])
                self.assertEqual(["水果冰沙", "三文鱼芥末寿司"], disk["额外料理"])
                self.assertEqual(DAY_2_NEW, disk[sale_day_key(2)])
                _launch(folder)
                writer.assert_called_once()

    def test_missing_source_does_not_stamp_new_version_or_fill_missing_day(self):
        with _temp_config_dir() as folder:
            path = _write_config(folder, {sale_day_key(2): DAY_2_OLD})
            original = path.read_bytes()
            with patch.object(sale_days, "BUNDLED_CALENDAR_FILE", Path(folder) / "missing.json"):
                config = _launch(folder).config
                self.assertEqual([], _sell_checklist_items(config, 2)[0])
                self.assertEqual(original, path.read_bytes())
            self.assertEqual(DAY_2_NEW, _launch(folder).config[sale_day_key(2)])
