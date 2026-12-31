"""采集设置、日常开关与本机和分身共用的进度显示。"""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.tasks import GatherTask as keys
from src.tasks.gather import options
from src.ui.shell import gather_page as ui
from src.utils import accounts


class GatherPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.task = SimpleNamespace(name=keys.LABEL, config={}, info={})
        self.batch = SimpleNamespace(config={})
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(accounts, "CONFIG_DIR", root))
        self.account = self.enterContext(patch.object(accounts, "current_id", return_value="1"))
        self.broken = self.enterContext(patch.object(accounts, "unreadable", return_value=""))
        self.enterContext(patch.object(ui.data, "task_by_class_name", return_value=self.task))
        self.enterContext(patch.object(ui.data, "task_by_name", return_value=self.batch))
        self.enterContext(patch.object(ui.actions, "can_start", return_value=True))
        self.enterContext(patch.object(ui.clone_flow, "busy_in_clone", return_value=False))
        self.enterContext(patch.object(ui.clone_flow, "available", return_value=True))
        self.remote = self.enterContext(
            patch.object(ui.clone_flow, "remote_task", return_value=None)
        )
        self.current = self.enterContext(patch.object(ui.data, "current_task", return_value=None))
        self.page = ui.GatherPage()
        self.addCleanup(self.page.close)

    def test_default_one_round_and_daily_opt_in(self):
        page = self.page
        self.assertFalse(page.daily.isChecked())
        self.assertEqual(keys.STOP_ONCE, page.mode.itemData(page.mode.currentIndex()))
        self.assertFalse(page.hours.isEnabled())
        self.assertFalse(page.toggles[keys.NOTIFY_KEY].isChecked())
        self.assertTrue(page.toggles[keys.HOME_KEY].isChecked())
        self.assertEqual({}, self.task.config)
        page.daily.click()
        self.assertIs(self.batch.config[keys.LABEL], True)
        page.mode.setCurrentIndex(1)
        self.assertTrue(page.hours.isEnabled())
        page.hours._edit.setText("6")
        page.refresh()
        self.assertEqual("6", page.hours._edit.text())
        with patch.object(ui.actions, "start") as start:
            page.start_button.click()
            start.assert_called_once_with(self.task, page.window(), here=True)
        self.assertEqual(6, self.task.config[keys.HOURS_KEY])
        self.assertEqual(keys.STOP_HOURS, self.task.config[keys.STOP_KEY])

    def test_site_required_and_invalid_flags_ignored(self):
        page = self.page
        page.toggles[keys.CHOP_KEY].click()
        self.assertFalse(page.toggles[keys.GROW_KEY].isEnabled())
        self.task.config[keys.MINE_KEY] = "false"
        page.refresh()
        self.assertFalse(page.start_button.isEnabled())
        self.assertFalse(page.start_clone.isEnabled())
        with patch.object(ui.actions, "start") as start:
            page.start()
            start.assert_not_called()

    def test_accounts_do_not_share_settings_or_results(self):
        page = self.page
        page.mode.setCurrentIndex(2)
        self.task.info = {"采集账号": "1", "采集收获": "树枝 13、铁矿石 2"}
        page.refresh()
        self.assertEqual("13", page.counts["树枝"].text())
        self.account.return_value = "2"
        page.refresh()
        self.assertEqual("0", page.counts["树枝"].text())
        self.assertEqual(0, page.mode.currentIndex())
        page.toggles[keys.CHOP_KEY].click()
        self.assertIs(options.load(self.task)[keys.CHOP_KEY], False)
        self.account.return_value = "1"
        page.refresh()
        self.assertTrue(page.toggles[keys.CHOP_KEY].isChecked())
        self.assertEqual(2, page.mode.currentIndex())

    def test_broken_account_and_stale_setting_block_start(self):
        page = self.page
        self.account.return_value = "2"
        page.refresh()
        path = accounts.path("GatherTask.json", "2")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"停止方式":"持续采集"}', encoding="utf8")
        with patch.object(ui.actions, "start") as start:
            page.start()
            start.assert_not_called()
        path.write_text('{"停止方式":"只采一轮"}', encoding="utf8")
        page.mode.setCurrentIndex(1)
        self.assertEqual(keys.STOP_ONCE, options.load(self.task)[keys.STOP_KEY])
        self.assertFalse(page.start_button.isEnabled())
        path.write_text("[]", encoding="utf8")
        page.refresh()
        self.assertFalse(page.mode.isEnabled())
        self.assertFalse(page.start_clone.isEnabled())
        self.assertEqual("[]", path.read_text(encoding="utf8"))

    def test_local_and_clone_stop_and_progress(self):
        page = self.page
        self.current.return_value = self.task
        page.refresh()
        with patch.object(ui.actions, "stop") as stop:
            page.start_button.click()
            stop.assert_called_once_with(self.task)
        self.current.return_value = None
        page.refresh()
        with (
            patch.object(ui.clone_flow, "ready_to_go", return_value=True),
            patch.object(ui.clone_flow, "open_clone") as run,
        ):
            page.start_clone.click()
            run.assert_called_once_with(page.window(), self.task)
        self.remote.return_value = SimpleNamespace(
            name=keys.LABEL,
            info={
                "采集账号": "1",
                "采集收获": "铁矿石 42",
                "采集轮次": "4",
                "下一轮": "15:30",
            },
        )
        page.refresh()
        self.assertEqual("42", page.counts["铁矿石"].text())
        self.assertIn("15:30", page.progress.text())
        self.assertFalse(page.mode.isEnabled())
        self.assertTrue(page.start_clone.isHidden())
        with (
            patch.object(ui.clone_flow, "remote_control") as stop,
            patch.object(ui.clone_flow, "log_remote_press"),
        ):
            page.start_button.click()
            stop.assert_called_once_with("stop")

    def test_clone_batch_shows_its_own_gains_without_stopping_the_batch(self):
        self.task.info = {"采集账号": "1", "采集收获": "树枝 20"}
        status = {
            "task": ui.data.DAILY_BATCH,
            "report": {"current": keys.LABEL},
            "stage": "采矿",
            "gather": {"采集账号": "1", "采集收获": "铁矿石 8", "采集轮次": 1},
        }
        self.remote.return_value = ui.clone_flow.RemoteTask(status)
        page = self.page
        with patch.object(ui.clone_flow, "remote_control") as control:
            page.refresh()
            self.assertEqual("0", page.counts["树枝"].text())
            self.assertEqual("8", page.counts["铁矿石"].text())
            self.assertIn("1", page.progress.text())
            self.assertIn(ui.t("采矿"), page.status.text())
            self.assertIsNone(page.remote())
            self.assertFalse(page.start_button.isEnabled())
            self.assertFalse(page.start_clone.isEnabled())
            page.start_button.click()
            control.assert_not_called()
        self.account.return_value = "2"
        page.refresh()
        self.assertEqual("0", page.counts["铁矿石"].text())
        self.assertEqual("", page.progress.text())

    def test_local_batch_shows_child_stage_without_stopping_the_batch(self):
        self.current.return_value = self.batch
        self.batch.info = {"当前阶段": "日常"}
        self.task.info = {"采集账号": "1", "采集收获": "树枝 9", "当前阶段": "砍树"}
        with (
            patch.object(ui.run_report, "active", return_value={"current": keys.LABEL}),
            patch.object(ui.actions, "stop") as stop,
        ):
            self.page.refresh()
            self.assertEqual("9", self.page.counts["树枝"].text())
            self.assertIn(ui.t("砍树"), self.page.status.text())
            self.assertFalse(self.page.start_button.isEnabled())
            self.page.start_button.click()
            stop.assert_not_called()
