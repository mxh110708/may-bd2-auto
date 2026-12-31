"""自动搓粉专项页的计划、账号、进度和启动保护，使用离屏 Qt 和临时账号。"""

import gettext
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.tasks import powder_plan as plan
from src.ui.shell import powder_page as ui
from src.utils import accounts


class PowderPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(accounts, "CONFIG_DIR", root))
        self.enterContext(patch.object(plan, "PROGRESS_FILE", root / "powder_progress.json"))
        self.account = self.enterContext(patch.object(accounts, "current_id", return_value="1"))
        self.unreadable = self.enterContext(patch.object(accounts, "unreadable", return_value=""))
        self.task = SimpleNamespace(name=ui.TITLE, config={}, info={}, enabled=False)
        self.enterContext(patch.object(ui.data, "task_by_class_name", return_value=self.task))
        self.current = self.enterContext(patch.object(ui.data, "current_task", return_value=None))
        self.enterContext(patch.object(ui.actions, "can_start", return_value=True))
        self.enterContext(patch.object(ui.clone_flow, "available", return_value=True))
        self.enterContext(patch.object(ui.clone_flow, "busy_in_clone", return_value=False))
        self.remote = self.enterContext(
            patch.object(ui.clone_flow, "remote_task", return_value=None)
        )
        self.start = self.enterContext(patch.object(ui.actions, "start", return_value=True))
        self.clone = self.enterContext(patch.object(ui.clone_flow, "open_clone", return_value=True))
        self.ask = self.enterContext(
            patch.object(ui.clone_flow, "ask_and_start", return_value=False)
        )
        self.ready = self.enterContext(
            patch.object(ui.clone_flow, "ready_to_go", return_value=True)
        )
        self.page = ui.PowderPage()
        self.addCleanup(self.page.close)

    def choose(self):
        self.page.tiles["sword"].click()
        self.page.rows["sword"].count.setValue(30)
        return plan.orders(plan.load(self.task))

    def made(self, *, pending=False):
        rows = self.choose()
        plan.begin_round(rows, account="1")
        progress = plan.claim_round(rows, account="1")
        progress.add("sword", 12, 12, 95)
        if pending:
            progress.pending = {"id": "sword", "count": 18, "level": 5}
        plan.save_progress(progress, account="1")
        self.page.refresh()
        return progress

    def test_no_default_orders_or_start(self):
        self.assertEqual({}, self.task.config)
        self.assertEqual(10, len(self.page.tiles))
        self.assertTrue(all(not tile._picture.isNull() for tile in self.page.tiles.values()))
        self.assertTrue(self.page.rows_card.isHidden())
        self.assertFalse(self.page.start_button.isEnabled())
        self.assertFalse(self.page.start_clone.isEnabled())
        self.page.start()
        self.page.start_in_clone()
        self.start.assert_not_called()
        self.clone.assert_not_called()
        self.assertFalse(plan.progress_path().exists())

    def test_selected_items_keep_individual_levels_and_counts(self):
        self.choose()
        self.page.rows["sword"].level.setCurrentIndex(6)
        self.page.tiles["ring"].click()
        self.page.rows["ring"].count.setValue(40)
        self.page.tiles["ring"].click()
        self.assertTrue(self.page.rows["ring"].count.isHidden())
        self.page.tiles["ring"].click()
        self.page.rows["ring"].level.setCurrentIndex(8)
        saved = plan.orders(plan.load(self.task))
        self.assertEqual(
            [("sword", 7, 30), ("ring", 9, 40)],
            [(row.gear.id, row.level, row.count) for row in saved],
        )

    def test_numeric_input_survives_refresh_and_supports_large_counts(self):
        self.choose()
        box = self.page.rows["sword"].count
        box._edit.setText("45,000")
        self.page.refresh()
        self.assertEqual("45,000", box._edit.text())
        box._edit.editingFinished.emit()
        self.assertEqual(45000, plan.load(self.task)["sword"]["count"])
        box.setValue(10)
        steps = []
        for direction in (1, 1, -1, -1, -1):
            box._nudge(direction)
            steps.append(box.value())
        self.assertEqual([1000, 2000, 1000, 900, 800], steps)
        box._edit.setText("99,999")
        self.page.start()
        self.assertEqual(99999, plan.load(self.task)["sword"]["count"])
        self.start.assert_called_once_with(self.task, self.page.window(), here=True)

    def test_invalid_typed_count_does_not_spend_the_previous_count(self):
        self.choose()
        box = self.page.rows["sword"].count
        for text in ("-100", "2.5", "12,3", "1e4", "0", "", "999999", "x100"):
            with self.subTest(text=text):
                box._edit.setText(text)
                self.page.start()
                self.start.assert_not_called()
                self.assertEqual(30, plan.load(self.task)["sword"]["count"])
                self.assertFalse(plan.progress_path().exists())

    def test_current_round_does_not_replace_estimate_for_the_next_one(self):
        self.made()

        def totals(row):
            return [text.text() for text in row.amounts.values()]

        self.assertEqual(["+240", "−4,050", "−90"], totals(self.page.estimate))
        self.assertEqual(["+95", "−1,620", "−36"], totals(self.page.outcome))
        self.assertEqual("12 / 30", self.page.rows["sword"].made.text())
        self.page.rows["sword"].count.setValue(40)
        self.assertTrue(self.page.outcome.isHidden())
        self.assertEqual("0 / 40", self.page.rows["sword"].made.text())
        self.page.rows["sword"].count.setValue(30)
        self.assertFalse(self.page.outcome.isHidden())

    def test_account_switch_clears_settings_edits_and_progress(self):
        self.made()
        self.page.rows["sword"].count._edit.setText("45000")
        self.account.return_value = "2"
        self.page.refresh()
        self.assertTrue(self.page.rows_card.isHidden())
        self.page.tiles["sword"].click()
        self.assertEqual(plan.DEFAULT_COUNT, self.page.rows["sword"].count.value())
        self.assertEqual(f"{plan.DEFAULT_COUNT:,}", self.page.rows["sword"].count._edit.text())
        self.assertFalse(plan.progress_path().exists())
        self.account.return_value = "1"
        self.page.refresh()
        self.assertEqual("12 / 30", self.page.rows["sword"].made.text())
        self.assertEqual("30", self.page.rows["sword"].count._edit.text())

    def test_late_toggle_or_start_after_account_switch_does_not_write(self):
        self.choose()
        self.account.return_value = "2"
        self.page.start()
        self.assertFalse(plan.progress_path("1").exists())
        self.assertFalse(plan.progress_path("2").exists())
        self.start.assert_not_called()
        self.account.return_value = "1"
        self.page.tiles["ring"].click()
        self.assertNotIn("ring", plan.load(self.task))

    def test_stale_settings_cannot_be_overwritten_or_submitted(self):
        self.choose()
        self.task.config[plan.PLAN_KEY]["sword"]["count"] = 22
        self.page.rows["sword"].count.setValue(15)
        self.assertEqual(22, plan.load(self.task)["sword"]["count"])
        self.assertFalse(self.page.start_button.isEnabled())
        self.page.start()
        self.start.assert_not_called()
        self.page.rows["sword"].count.setValue(16)
        self.assertTrue(self.page.start_button.isEnabled())

    def test_broken_account_config_and_progress_block_start(self):
        self.choose()
        self.unreadable.return_value = "broken"
        self.page.refresh()
        self.assertFalse(self.page.start_button.isEnabled())
        self.assertFalse(self.page.tiles["sword"].isEnabled())
        self.unreadable.return_value = ""
        self.task.config[plan.PLAN_KEY]["sword"]["on"] = "false"
        self.page.refresh()
        self.assertFalse(self.page.start_clone.isEnabled())
        self.task.config[plan.PLAN_KEY]["sword"]["on"] = True
        plan.progress_path().write_text("[", encoding="utf-8")
        self.page.refresh()
        self.assertFalse(self.page.start_button.isEnabled())
        self.page.start_in_clone()
        self.clone.assert_not_called()
        self.assertEqual("[", plan.progress_path().read_text(encoding="utf-8"))

    def test_main_and_clone_both_need_a_fresh_explicit_start(self):
        self.made()
        self.page.start_button.click()
        self.start.assert_called_once_with(self.task, self.page.window(), here=True)
        progress = plan.load_progress()
        self.assertTrue(progress.armed)
        self.assertEqual(0, progress.made("sword"))
        plan.claim_round(plan.orders(plan.load(self.task)), account="1")
        self.page.start_in_clone()
        self.clone.assert_called_once_with(self.page.window(), self.task)
        self.assertTrue(plan.load_progress().armed)
        self.assertNotEqual(progress.revision, plan.load_progress().revision)

    def test_refused_or_cancelled_start_restores_progress_and_revokes_permission(self):
        self.made()
        self.ready.return_value = False
        self.start.return_value = False
        for start in (self.page.start, self.page.start_in_clone):
            start()
            progress = plan.load_progress()
            self.assertFalse(progress.armed)
            self.assertEqual(12, progress.made("sword"))
        self.ask.assert_called_once_with(self.page.window(), self.task)
        self.clone.assert_not_called()

    def test_unverified_previous_batch_is_not_cleared_by_default_or_failed_start(self):
        before = self.made(pending=True)
        with patch.object(self.page, "_confirm_restart", return_value=False):
            self.page.start_in_clone()
        self.clone.assert_not_called()
        self.assertEqual(before, plan.load_progress())
        self.start.return_value = False
        with patch.object(self.page, "_confirm_restart", return_value=True):
            self.page.start()
        self.assertEqual(before.pending, plan.load_progress().pending)
        self.assertFalse(plan.load_progress().armed)
        with patch.object(self.page, "_confirm_restart", return_value=True):
            self.page.start_in_clone()
        self.clone.assert_called_once()
        self.assertIsNone(plan.load_progress().pending)
        self.assertTrue(plan.load_progress().armed)

    def test_account_switch_in_confirmation_does_not_grant_permission(self):
        before = self.made(pending=True)

        def switch():
            self.account.return_value = "2"
            self.page.refresh()
            return True

        with patch.object(self.page, "_confirm_restart", switch):
            self.page.start()
        self.start.assert_not_called()
        self.assertEqual(before, plan.load_progress(plan.progress_path("1")))
        self.assertFalse(plan.progress_path("2").exists())

    def test_running_and_login_wait_disable_edits_and_keep_stop(self):
        self.choose()
        for waiting in (True, False):
            self.task._start_after_login = waiting
            self.current.return_value = None if waiting else self.task
            self.page.refresh()
            self.assertFalse(self.page.tiles["ring"].isEnabled())
            self.assertFalse(self.page.rows["sword"].count.isEnabled())
            self.assertTrue(self.page.start_clone.isHidden())
            with patch.object(ui.actions, "stop") as stop:
                self.page.start_button.click()
                stop.assert_called_once_with(self.task)

    def test_remote_status_and_stop(self):
        self.choose()
        self.remote.return_value = ui.clone_flow.RemoteTask({"task": ui.TITLE, "stage": "进度 1/3"})
        self.page.refresh()
        self.assertFalse(self.page.tiles["sword"].isEnabled())
        self.assertIn("进度 1/3", self.page.status.text())
        with (
            patch.object(ui.clone_flow, "log_remote_press"),
            patch.object(ui.clone_flow, "remote_control") as stop,
        ):
            self.page.start_button.click()
        stop.assert_called_once_with("stop")

    def test_all_rows_fit_narrow_pages_and_larger_text(self):
        tr = gettext.translation(
            "ok", Path(__file__).resolve().parents[1] / "i18n", languages=["en_US"]
        ).gettext
        for font in ("small", "medium", "large"):
            for english in (False, True):
                with (
                    self.subTest(font=font, english=english),
                    patch.object(ui.theme, "font_scale", return_value=font),
                    patch("src.ui.shell.widgets.ui_text", tr if english else str),
                ):
                    self.task.config = {
                        ui.PLAN_KEY: {
                            gear.id: {"on": True, "level": 9, "count": 99999} for gear in plan.GEARS
                        }
                    }
                    page = ui.PowderPage()
                    self.addCleanup(page.close)
                    page.show()
                    for width in (1120, 600, 880):
                        page.resize(width, 790)
                        for _ in range(4):
                            self.app.processEvents()
                        self.assertEqual(0, page.horizontalScrollBar().maximum())
                        for widget in (*page.tiles.values(), *page.estimate.amounts.values()):
                            self.assertLessEqual(
                                widget.geometry().right(), widget.parentWidget().width()
                            )
                        for amount in page.estimate.amounts.values():
                            self.assertGreaterEqual(amount.width(), amount.sizeHint().width())
                        for row in page.rows.values():
                            for widget in (row.level, row.count, row.progress, row.name):
                                self.assertLessEqual(
                                    widget.geometry().right(), widget.parentWidget().width()
                                )
                            self.assertGreaterEqual(row.made.width(), row.made.sizeHint().width())
                            self.assertGreaterEqual(
                                row.count._edit.width(),
                                row.count._edit.fontMetrics().horizontalAdvance("99,999"),
                            )
                    page.close()
