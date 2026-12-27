"""Two Python processes sharing isolated task settings, with no game or desktop."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import ok.util.config as framework

from src.compat import safe_json
from src.tasks.DailyBatchTask import DailyBatchTask
from src.tasks.MapTradeTask import MapTradeTask
from src.tasks.RedemptionTowerTask import RedemptionTowerTask
from src.tasks.task_config import _writer_lock
from src.utils.clone_desktop import reload_config

ROOT = Path(__file__).resolve().parents[1]
CHILD = """
import sys
from types import SimpleNamespace
from src.compat.safe_json import install_safe_json
install_safe_json()
from ok.util.config import Config
from src.tasks.DailyBatchTask import DailyBatchTask
from src.tasks.RedemptionTowerTask import RedemptionTowerTask
Config.config_folder = sys.argv[1]
for cls, key in ((DailyBatchTask,'末日之书'), (RedemptionTowerTask,'使用付费钥匙')):
    task = cls(SimpleNamespace(scene=None), None)
    task.load_config()
    task.config[key] = False
"""


class SharedTaskConfigTest(unittest.TestCase):
    def setUp(self):
        root = ROOT / ".venv"
        self.folder = Path(
            self.enterContext(tempfile.TemporaryDirectory(dir=root if root.is_dir() else None))
        ).resolve()
        self.enterContext(patch.object(framework.Config, "config_folder", str(self.folder)))
        self.enterContext(patch.object(framework, "write_json_file", safe_json.write_json_file))

    def load(self, cls):
        task = cls(SimpleNamespace(scene=None), None)
        task.load_config()
        return task.config

    def test_secondary_soul_settings_use_the_same_process_lock(self):
        from src.tasks.soul_wager import options
        from src.utils import accounts

        child = """
import sys
from pathlib import Path
from src.tasks.soul_wager import options
from src.utils import accounts
accounts.CONFIG_DIR = Path(sys.argv[1])
accounts.current_id = lambda: '2'
accounts.unreadable = lambda: ''
sys.exit(1 if options.save(object(), '通关后自动兑换道具', True) else 0)
"""
        with (
            patch.object(accounts, "CONFIG_DIR", self.folder),
            patch.object(accounts, "current_id", return_value="2"),
            patch.object(accounts, "unreadable", return_value=""),
        ):
            path = accounts.path("SoulWagerTask.json")
            with _writer_lock(path.parent):
                subprocess.run(
                    [sys.executable, "-c", child, str(self.folder)],
                    cwd=ROOT,
                    check=True,
                    timeout=60,
                )
            self.assertFalse(path.exists())
            self.assertTrue(options.save(object(), "通关后自动兑换道具", False))

    def test_other_process_disables_weekly_and_paid_keys_between_load_and_edit(self):
        daily = self.load(DailyBatchTask)
        tower = self.load(RedemptionTowerTask)
        tower["快速战斗模式"] = "手动填写次数"
        tower["手动战斗次数"] = 2
        tower["使用付费钥匙"] = True
        self.assertTrue(daily["末日之书"])
        self.assertTrue(tower["使用付费钥匙"])
        subprocess.run(
            [sys.executable, "-c", CHILD, str(self.folder)], cwd=ROOT, check=True, timeout=60
        )
        for config, switch, key, value in (
            (daily, "末日之书", "公会、小屋、酒馆", False),
            (tower, "使用付费钥匙", "识别后等待秒数", 0.7),
        ):
            with self.subTest(switch=switch):
                path = Path(config.config_file)
                self.assertIs(json.loads(path.read_bytes())[switch], False)
                config[key] = value
                disk = json.loads(path.read_bytes())
                self.assertIs(disk[switch], False)
                self.assertEqual(value, disk[key])
                self.assertIs(config[switch], False)
                self.assertTrue(reload_config(config))
                self.assertEqual(disk, dict(config))

    def test_future_table_or_damaged_file_arriving_before_save_is_preserved(self):
        for raw in ('{"_出售价表":"future","未来字段":7}', "{", "null"):
            with self.subTest(raw=raw):
                config = self.load(MapTradeTask)
                path = Path(config.config_file)
                valid = path.read_bytes()
                path.write_text(raw, encoding="utf-8")
                config["买"] = False
                actual = path.read_bytes()
                path.write_bytes(valid)
                self.assertEqual(raw.encode(), actual)
                self.assertTrue(reload_config(config))
                self.assertTrue(config["买"])

    def test_paid_authorization_requires_current_count_but_can_always_be_revoked(self):
        first = self.load(RedemptionTowerTask)
        first["快速战斗模式"] = "手动填写次数"
        first["手动战斗次数"] = 2
        second = self.load(RedemptionTowerTask)
        second["手动战斗次数"] = 5
        path = Path(first.config_file)
        before = path.read_bytes()
        with self.assertLogs("src.tasks.task_config", level="WARNING"):
            first["使用付费钥匙"] = True
        self.assertEqual(before, path.read_bytes())
        self.assertFalse(first["使用付费钥匙"])
        self.assertEqual(5, first["手动战斗次数"])
        first["使用付费钥匙"] = True
        self.assertTrue(reload_config(second))
        second["手动战斗次数"] = 3
        first["使用付费钥匙"] = False
        disk = json.loads(path.read_bytes())
        self.assertFalse(disk["使用付费钥匙"])
        self.assertEqual(3, disk["手动战斗次数"])

    def test_conflicting_field_keeps_disk_and_next_edit_uses_latest_snapshot(self):
        first = self.load(MapTradeTask)
        second = self.load(MapTradeTask)
        second["识别后等待秒数"] = 0.7
        with self.assertLogs("src.tasks.task_config", level="WARNING"):
            first["识别后等待秒数"] = 0.9
        self.assertEqual(0.7, first["识别后等待秒数"])
        first["识别后等待秒数"] = 0.8
        self.assertTrue(reload_config(second))
        self.assertEqual(0.8, second["识别后等待秒数"])

    def test_writer_in_another_process_cannot_bypass_a_busy_lock(self):
        tasks = [self.load(DailyBatchTask), self.load(RedemptionTowerTask)]
        tasks[1]["使用付费钥匙"] = True
        files = [Path(t.config_file) for t in tasks]
        before = [p.read_bytes() for p in files]
        with _writer_lock(self.folder):
            subprocess.run(
                [sys.executable, "-c", CHILD, str(self.folder)], cwd=ROOT, check=True, timeout=60
            )
        self.assertEqual(before, [p.read_bytes() for p in files])
        tasks[0]["末日之书"] = False
        self.assertIs(json.loads(files[0].read_bytes())["末日之书"], False)

    def test_interrupted_save_does_not_create_a_file_or_restore_stale_values(self):
        config = self.load(DailyBatchTask)
        path = Path(config.config_file)
        original = path.read_bytes()
        with (
            patch.object(safe_json.os, "replace", side_effect=OSError),
            self.assertLogs("src.tasks.task_config", level="WARNING"),
        ):
            config["末日之书"] = False
        self.assertEqual(original, path.read_bytes())
        self.assertTrue(config.read_only_reason)
        self.assertIs(config["末日之书"], True)
        self.assertFalse(list(self.folder.glob("*.tmp")))
        self.assertTrue(reload_config(config))
        self.assertTrue(config["末日之书"])
        self.assertFalse(config.read_only_reason)
        path.unlink()
        with self.assertLogs("src.tasks.task_config", level="WARNING"):
            config["末日之书"] = False
        self.assertFalse(path.exists())
