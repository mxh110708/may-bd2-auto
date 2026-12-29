"""魂之盘在本仓专项玩法、分身和多账号下的行为。"""

import gettext
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.tasks import SoulWagerTask as keys
from src.tasks.soul_wager import options, run_state
from src.ui.shell import overview_queue
from src.ui.shell import soul_wager_page as ui
from src.ui.shell.sidebar import SPECIAL_TOOL_ITEMS, Sidebar
from src.ui.shell.tool_catalog import VISION_TOOLS, tool_live_state
from src.utils import accounts


class SoulWagerPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.task = SimpleNamespace(name=keys.LABEL, config={}, info={}, enabled=False)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(accounts, "CONFIG_DIR", root))
        self.enterContext(patch.object(run_state, "BOARDS_FILE", root / "boards.json"))
        self.account = self.enterContext(patch.object(accounts, "current_id", return_value="1"))
        self.broken = self.enterContext(patch.object(accounts, "unreadable", return_value=""))
        self.enterContext(patch.object(ui.data, "task_by_class_name", return_value=self.task))
        self.enterContext(patch.object(ui.actions, "can_start", return_value=True))
        self.enterContext(patch.object(ui.clone_flow, "busy_in_clone", return_value=False))
        self.enterContext(patch.object(ui.clone_flow, "available", return_value=True))
        self.remote = self.enterContext(
            patch.object(ui.clone_flow, "remote_task", return_value=None)
        )
        self.current = self.enterContext(patch.object(ui.data, "current_task", return_value=None))
        self.page = ui.SoulWagerPage()
        self.addCleanup(self.page.close)

    def test_home_and_overview_route(self):
        for items in (SPECIAL_TOOL_ITEMS, Sidebar.PAGES):
            self.assertIn(("soul_wager", keys.LABEL, "skull"), items)
        self.assertEqual("soul_wager", overview_queue.task_page(keys.LABEL, self.task))
        tool = next(item for item in VISION_TOOLS if item.key == "soul_wager")
        with (
            patch.object(ui.clone_flow, "active_run", return_value=(None, self.task)),
            patch.object(ui.data, "task_by_name", return_value=self.task),
        ):
            self.assertEqual(("运行中", "ok"), tool_live_state(tool))

    def test_defaults_and_strict_flags(self):
        page = self.page
        self.assertEqual({}, self.task.config)
        self.assertEqual(keys.DEFAULT_RUNS, page.runs.value())
        self.assertTrue(all(tile.check.isChecked() for tile in page.tiles.values()))
        self.assertFalse(page.again.isEnabled())
        self.assertFalse(page.shop.isChecked())
        self.assertTrue(page.wares.isHidden())
        self.assertFalse(any(tick.isChecked() for tick in page.ticks.values()))
        self.task.config.update(
            {
                keys.SHOP_KEY: "false",
                keys.AGAIN_KEY: 1,
                keys.WARES_KEY: "金币",
                keys.BOARD_KEY: keys.BOARD_CHOICES[1],
            }
        )
        page.refresh()
        self.assertFalse(page.shop.isChecked())
        self.assertFalse(page.again.isChecked())
        self.assertFalse(page.ticks["金币"].isChecked())

    def test_reset_authorization_is_dropped_on_board_change(self):
        page = self.page
        page.tiles[2].check.click()
        self.assertEqual(2, page.picked)
        self.assertFalse(page.tiles[1].check.isChecked())
        page.again.click()
        self.assertIs(self.task.config[keys.AGAIN_KEY], True)
        page.tiles[3].check.click()
        self.assertEqual(keys.BOARD_CHOICES[3], self.task.config[keys.BOARD_KEY])
        self.assertIs(self.task.config[keys.AGAIN_KEY], False)
        page.tiles[3].check.click()
        self.assertEqual(keys.NEXT_BOARD, self.task.config[keys.BOARD_KEY])
        page.runs.setValue(4)
        self.assertEqual(4, self.task.config[keys.RUNS_KEY])

    def test_refresh_does_not_discard_uncommitted_input(self):
        self.page.runs._edit.setText("12")
        self.page.refresh()
        self.assertEqual("12", self.page.runs._edit.text())
        self.page.runs._edit.editingFinished.emit()
        self.assertEqual(12, self.task.config[keys.RUNS_KEY])

    def test_isolated_settings_progress_and_exchange_order(self):
        page = self.page
        run_state.note_board(1, True)
        page.shop.click()
        page.ticks["金币"].click()
        page.ticks["女神之泪"].click()
        self.assertEqual(["金币", "女神之泪"], self.task.config[keys.WARES_KEY])
        self.assertEqual("1", page.pictures["金币"]._label)
        self.assertIn("1/", page.progress.text())
        self.account.return_value = "2"
        page.refresh()
        self.assertFalse(page.shop.isChecked())
        self.assertFalse(page.ticks["金币"].isChecked())
        self.assertNotIn("1/", page.progress.text())
        page.shop.click()
        page.ticks["火圣石"].click()
        self.assertEqual(["火圣石"], options.load(self.task)[keys.WARES_KEY])
        self.account.return_value = "1"
        page.refresh()
        self.assertTrue(page.ticks["金币"].isChecked())
        self.assertFalse(page.ticks["火圣石"].isChecked())
        self.assertIn("1/", page.progress.text())

    def test_pictures_and_checkboxes_share_the_persisted_order(self):
        page = self.page
        page.shop.click()
        self.assertTrue(all(not picture._pixmap.isNull() for picture in page.pictures.values()))
        self.assertFalse(any(tick.isChecked() for tick in page.ticks.values()))
        page.pictures["黑暗圣石"].clicked.emit()
        page.pictures["女神之泪"].clicked.emit()
        page.ticks["金币"].click()
        page.ticks["女神之泪"].click()
        page.pictures["女神之泪"].clicked.emit()
        page.refresh()
        wanted = ["黑暗圣石", "金币", "女神之泪"]
        self.assertEqual(wanted, self.task.config[keys.WARES_KEY])
        self.assertEqual(["1", "2", "3"], [page.pictures[name]._label for name in wanted])
        self.assertTrue(all(page.ticks[name].isChecked() for name in wanted))
        self.assertEqual("", page.pictures["火圣石"]._label)

    def test_invalid_selection_and_late_click_never_authorize_a_different_ware(self):
        self.task.config[keys.SHOP_KEY] = True
        self.task.config[keys.WARES_KEY] = ["金币", "金币"]
        self.page.refresh()
        self.assertFalse(any(tick.isChecked() for tick in self.page.ticks.values()))
        self.task.config[keys.WARES_KEY] = ["女神之泪"]
        self.page.pictures["火圣石"].clicked.emit()
        self.assertEqual(["女神之泪"], self.task.config[keys.WARES_KEY])
        self.assertFalse(self.page.start_button.isEnabled())

    def test_account_switch_before_refresh_does_not_grant_permission(self):
        self.account.return_value = "2"
        self.page.shop.click()
        self.assertEqual({}, options.load(self.task))
        self.broken.return_value = "broken"
        self.page.refresh()
        self.assertFalse(self.page.shop.isEnabled())
        self.assertFalse(self.page.start_button.isEnabled())

    def test_failed_clone_reload_revokes_cached_reset_and_exchange(self):
        from src.utils import clone_desktop

        task = keys.SoulWagerTask(SimpleNamespace(scene=None), SimpleNamespace())
        with patch.object(task.config_class, "config_folder", str(accounts.CONFIG_DIR)):
            task.load_config()
        task.config[keys.SHOP_KEY] = True
        task.config[keys.WARES_KEY] = ["金币"]
        task.config[keys.AGAIN_KEY] = True
        task.config[keys.BOARD_KEY] = keys.BOARD_CHOICES[2]
        Path(task.config.config_file).write_text("[]", encoding="utf-8")
        self.assertFalse(clone_desktop.reload_config(task.config))
        self.assertIsNone(options.load(task))
        with patch.object(task, "info_set"), patch.object(task, "log_info"):
            with self.assertRaises(keys.TaskDisabledException):
                task._wanted_wares()

    def test_unreadable_account_options_are_not_replaced(self):
        self.account.return_value = "2"
        path = accounts.path("SoulWagerTask.json")
        path.parent.mkdir(parents=True)
        path.write_text("[]", encoding="utf-8")
        self.page.refresh()
        self.assertFalse(self.page.start_button.isEnabled())
        self.assertFalse(options.save(self.task, keys.SHOP_KEY, True))
        self.assertEqual("[]", path.read_text(encoding="utf-8"))

    def test_write_error_does_not_switch_reset_to_a_different_board(self):
        self.account.return_value = "2"
        self.page.refresh()
        self.page.tiles[2].check.click()
        self.page.again.click()
        with patch.object(options, "write_text_atomic", side_effect=PermissionError):
            self.page.tiles[3].check.click()
        self.assertEqual(2, self.page.picked)
        self.assertFalse(self.page.start_button.isEnabled())

    def test_other_desktop_changed_the_board_before_reset_was_enabled(self):
        self.account.return_value = "2"
        self.page.refresh()
        self.page.tiles[2].check.click()
        self.assertTrue(options.save(self.task, keys.BOARD_KEY, keys.BOARD_CHOICES[3]))
        self.page.again.click()
        saved = options.load(self.task)
        self.assertEqual(keys.BOARD_CHOICES[3], saved[keys.BOARD_KEY])
        self.assertIs(saved[keys.AGAIN_KEY], False)
        self.assertFalse(self.page.start_button.isEnabled())

    def test_board_and_reset_are_written_together_and_keep_independent_edits(self):
        self.account.return_value = "2"
        self.page.refresh()
        self.page.tiles[2].check.click()
        self.page.again.click()
        self.assertTrue(options.save(self.task, keys.RUNS_KEY, 4))
        with patch.object(options, "write_text_atomic", wraps=options.write_text_atomic) as write:
            self.page.tiles[3].check.click()
        write.assert_called_once()
        saved = options.load(self.task)
        self.assertEqual(keys.BOARD_CHOICES[3], saved[keys.BOARD_KEY])
        self.assertIs(saved[keys.AGAIN_KEY], False)
        self.assertEqual(4, saved[keys.RUNS_KEY])

    def test_start_on_both_desktops(self):
        with (
            patch.object(ui.actions, "start") as start,
            patch.object(ui.clone_flow, "ready_to_go", return_value=True),
            patch.object(ui.clone_flow, "open_clone") as clone,
        ):
            self.page.start()
            start.assert_called_once_with(self.task, self.page.window())
            self.page.start_in_clone()
            clone.assert_called_once_with(self.page.window(), self.task)

    def test_waiting_and_running_can_stop_but_cannot_change_options(self):
        for waiting in (True, False):
            self.task._start_after_login = waiting
            self.current.return_value = None if waiting else self.task
            self.page.refresh()
            self.assertFalse(self.page.shop.isEnabled())
            self.assertFalse(self.page.runs.isEnabled())
            with patch.object(ui.actions, "stop") as stop:
                self.page.start()
                stop.assert_called_once_with(self.task)

    def test_remote_progress_and_stop(self):
        self.remote.return_value = ui.clone_flow.RemoteTask(
            {
                "task": keys.LABEL,
                "stage": "第 2 盘 第 1/5 关：战斗中",
            }
        )
        with (
            patch.object(ui.clone_flow, "log_remote_press"),
            patch.object(ui.clone_flow, "remote_control") as stop,
        ):
            self.page.refresh()
            self.assertFalse(self.page.shop.isEnabled())
            self.assertIn("第 2 盘", self.page.status.text())
            self.assertEqual("挑战中", self.page.tiles[2].word.text())
            self.page.start()
            stop.assert_called_once_with("stop")

    def test_english_controls_keep_the_original_keys_and_active_board(self):
        root = Path(__file__).resolve().parents[1]
        tr = gettext.translation("ok", root / "i18n", languages=["en_US"]).gettext
        with patch("src.ui.shell.widgets.ui_text", tr):
            page = ui.SoulWagerPage()
            self.addCleanup(page.close)
            self.assertIn("Tear of Goddess", page.ticks["女神之泪"].text())
            page.tiles[2].check.click()
            self.assertIn("board 2", page.selection.text())
            self.assertEqual("第 2 盘", self.task.config[keys.BOARD_KEY])
            self.remote.return_value = ui.clone_flow.RemoteTask(
                {"task": keys.LABEL, "stage": "第 2 盘 第 1/5 关：战斗中"}
            )
            page.refresh()
            self.assertIn("Board 2, stage 1/5", page.status.text())
            self.assertEqual("Playing", page.tiles[2].word.text())

    def test_reflow_keeps_controls_in_view(self):
        self.page.shop.click()
        self.page.show()
        for width in (1120, 600, 880):
            self.page.resize(width, 700)
            for _ in range(4):
                self.app.processEvents()
            self.assertEqual(0, self.page.horizontalScrollBar().maximum())
            for widget in (*self.page.tiles.values(), *self.page.ticks.values()):
                if widget in self.page.ticks.values():
                    self.assertGreaterEqual(
                        widget.width(), widget.sizeHint().width(), widget.text()
                    )
                self.assertGreaterEqual(widget.width(), widget.minimumSizeHint().width())
                self.assertLessEqual(widget.geometry().right(), widget.parentWidget().width())
