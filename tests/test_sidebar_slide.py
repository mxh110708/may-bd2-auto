import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.ui.shell.sidebar import Sidebar


class SidebarSelectionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        patches = (
            mock.patch.object(Sidebar, "_refresh_now", lambda self: None),
            mock.patch.object(Sidebar, "_refresh_map_now", lambda self: None),
        )
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.side = Sidebar()
        self.side.resize(self.side.width(), 700)
        self.addCleanup(self.side.close)

    def settle(self):
        for _ in range(5):
            self.app.processEvents()

    def test_selection_is_immediate_and_exclusive_even_before_show(self):
        for key in ("overview", "home", "story", "home", None, "missing"):
            with self.subTest(key=key):
                self.side.select(key)
                selected = [name for name, item in self.side.items.items() if item._selected]
                self.assertEqual([] if key in (None, "missing") else [key], selected)

    def test_selection_survives_resize_and_switches_workspace(self):
        self.side.show()
        for key in ("home", "settings", "overview"):
            self.side.select(key)
            self.side.resize(self.side.width(), 950)
            self.settle()
            self.assertTrue(self.side.items[key]._selected)
            self.assertEqual(self.side._active_rail, self.side._key_to_rail[key])
