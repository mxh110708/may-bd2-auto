"""本机和分身运行时都能从钓鱼页停止。"""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.ui.shell import fishing_page as ui
from src.ui.shell import overview_queue


class FishingPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.task = SimpleNamespace(name="自动钓鱼", config={}, enabled=False)
        self.enterContext(patch.object(ui.data, "task_by_class_name", return_value=self.task))
        self.enterContext(patch.object(ui.data, "busy", return_value=False))
        self.enterContext(patch.object(ui.actions, "can_start", return_value=True))
        self.enterContext(patch.object(ui.clone_flow, "busy_in_clone", return_value=False))
        self.enterContext(patch.object(ui.clone_flow, "available", return_value=True))
        self.remote = self.enterContext(
            patch.object(ui.clone_flow, "remote_task", return_value=None)
        )
        self.page = ui.FishingPage()
        self.addCleanup(self.page.close)

    def test_defaults_and_route(self):
        self.page.refresh()
        self.assertEqual("fishing", overview_queue.task_page(self.task.name, self.task))
        self.assertTrue(self.page.sell.isChecked())
        for option in (
            self.page.sell_rare,
            self.page.sell_legend,
            self.page.buy_bait,
            self.page.buy_rod,
            self.page.clear_first,
        ):
            self.assertFalse(option.isChecked())

    def test_mode_and_dex_keep_original_spot(self):
        keys = ui._keys()
        page = self.page
        self.assertTrue(page.count.isEnabled())
        self.assertFalse(page.hours.isEnabled())
        page.mode.setCurrentIndex(keys.STOP_CHOICES.index(keys.STOP_HOURS))
        self.assertEqual(keys.STOP_HOURS, self.task.config[keys.STOP_KEY])
        self.assertTrue(page.hours.isEnabled())
        self.assertFalse(page.count.isEnabled())
        page.spot.setCurrentIndex(1)
        page.dex.click()
        self.assertTrue(self.task.config[keys.DEX_KEY])
        self.assertFalse(page.spot.isEnabled())
        page.dex.click()
        self.assertEqual(1, page.spot.currentIndex())
        page.mode.setCurrentIndex(keys.STOP_CHOICES.index(keys.STOP_FULL))
        self.assertFalse(page.sell.isEnabled())
        self.assertFalse(page.clear_first.isEnabled())

    def test_unknown_rod_choices_and_invalid_switches_do_not_grant_permission(self):
        keys = ui._keys()
        price = 50000
        for value in ("false", "true", 1, None):
            self.task.config.update(
                dict.fromkeys(
                    (
                        keys.SELL_KEY,
                        keys.SELL_RARE_KEY,
                        keys.SELL_LEGEND_KEY,
                        keys.BUY_BAIT_KEY,
                        keys.BUY_ROD_KEY,
                        keys.CLEAR_FIRST_KEY,
                        keys.BAIT_KEY,
                    ),
                    value,
                )
            )
            self.page._load()
            for control in (
                self.page.sell, self.page.sell_rare, self.page.sell_legend, self.page.clear_first,
                self.page.buy_bait, self.page.buy_rod, self.page.bait,
            ):
                self.assertFalse(control.isChecked())
        self.task.config[keys.BUY_ROD_KEY] = True
        for value, shown in (
            ("不買", keys.NO_ROD), ("旧选项", keys.NO_ROD), ("rod_classic", keys.NO_ROD),
            ("rod_titan_trawl", "泰坦征服者"), ("命運之線", "命运之丝"),
        ):
            self.task.config[keys.ROD_TIER_KEYS[price]] = value
            self.page._load()
            index = self.page.rod_tiers[price].currentIndex()
            self.assertEqual(shown, keys.ROD_TIER_CHOICES[price][index])
            wanted = keys.FishingTask._wanted_rods(self.task)
            picked = keys.rods.pick({"rod_selfless"}, 50000, wanted)
            self.assertEqual(shown, picked.cn if picked else keys.NO_ROD)

    def test_stops_local_and_login_wait(self):
        with patch.object(ui.actions, "stop") as stop:
            for waiting in (False, True):
                self.task.enabled = not waiting
                self.task._start_after_login = waiting
                with patch.object(ui.data, "current_task", return_value=self.task):
                    self.page.refresh()
                    self.assertEqual("停止钓鱼", self.page.start_button.text())
                    self.page.start()
                    stop.assert_called_once_with(self.task)
                    stop.reset_mock()

    def test_remote_stop(self):
        self.remote.return_value = SimpleNamespace(name=self.task.name)
        with (
            patch.object(ui.clone_flow, "log_remote_press"),
            patch.object(ui.clone_flow, "remote_control") as stop,
        ):
            self.page.refresh()
            self.assertFalse(self.page.buy_rod.isEnabled())
            self.page.start()
            stop.assert_called_once_with("stop")
