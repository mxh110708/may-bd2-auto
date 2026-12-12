"""快速狩猎双倍策略的单选行为和启动提示时机。"""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.tasks.quick_hunt import QUICK_HUNT_TARGET_DEFAULTS
from src.tasks.QuickHuntTask import QuickHuntTask
from src.ui.shell import new_setting_notice
from src.ui.shell.config_form import ConfigForm
from src.ui.shell.widgets import Toggle

app = QApplication.instance() or QApplication([])


def _task() -> QuickHuntTask:
    task = object.__new__(QuickHuntTask)
    task.default_config = {}
    task.config_description = {}
    task.config_type = {}
    with mock.patch("src.tasks.DailyTask.BaseBD2Task.__init__", return_value=None):
        QuickHuntTask.__init__(task)
    task.config = dict(task.default_config)
    return task


class ToggleChoiceTest(unittest.TestCase):
    def _toggles(self, form: ConfigForm, key: str) -> list[Toggle]:
        _label, control, _sync = form._rows[key]
        return control.findChildren(Toggle)

    def test_always_exactly_one_switch_on_per_row(self):
        # Leo 2026-10-12: 「没有那种整行都关掉都不打的状况 一定要选一个」.
        task = _task()
        form = ConfigForm(task, keys=list(QUICK_HUNT_TARGET_DEFAULTS))
        gold, slime, ground = self._toggles(form, "都双倍时")
        self.assertEqual([True, False, False], [t.isChecked() for t in (gold, slime, ground)])

        ground.click()
        self.assertEqual("狩猎场", task.config["都双倍时"])
        self.assertEqual([False, False, True], [t.isChecked() for t in (gold, slime, ground)])

        ground.click()  # the one that is on stays on
        self.assertEqual("狩猎场", task.config["都双倍时"])
        self.assertEqual([False, False, True], [t.isChecked() for t in (gold, slime, ground)])
        # Other rows untouched.
        self.assertEqual("史莱姆", task.config["史莱姆双倍时"])


class NoticeTest(unittest.TestCase):
    def test_notice_waits_while_a_run_or_auto_run_is_pending(self):
        from src.ui.shell import autorun

        with mock.patch.object(new_setting_notice.data, "busy", return_value=True):
            self.assertFalse(new_setting_notice._ready())
        with (
            mock.patch.object(new_setting_notice.data, "busy", return_value=False),
            mock.patch.object(autorun, "seconds_left", return_value=5),
        ):
            self.assertFalse(new_setting_notice._ready())
        with (
            mock.patch.object(new_setting_notice.data, "busy", return_value=False),
            mock.patch.object(autorun, "seconds_left", return_value=None),
        ):
            self.assertTrue(new_setting_notice._ready())
