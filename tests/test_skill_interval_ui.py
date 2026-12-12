"""跑图技能间隔对话框的步长、上下限与复位。"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.ui.shell.skill_interval_dialog import SkillIntervalDialog, seconds_text


class DialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_value_moves_in_tenths_and_resets_to_the_default(self):
        dialog = SkillIntervalDialog(1.5, (0.5, 2.0), 1.2)
        self.assertEqual(1.5, dialog.value())
        self.assertEqual("1.5s", dialog.value_text.text())
        dialog.slider.setValue(dialog.slider.maximum())
        self.assertEqual(2.0, dialog.value())
        dialog._reset()
        self.assertEqual(1.2, dialog.value())
        self.assertEqual("0.5s", seconds_text(0.5))


if __name__ == "__main__":
    unittest.main()
