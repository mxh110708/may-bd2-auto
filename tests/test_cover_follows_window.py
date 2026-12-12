"""验证子遮罩和独立对话框在窗口缩放或最大化时跟随窗口。"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QWidget

from src.ui.shell import cover

app = QApplication.instance() or QApplication([])

SIZES = ((918, 585), (1920, 1080), (2560, 1380), (3840, 2160), (800, 600))


def _settle():
    for _ in range(5):
        app.processEvents()


def _window(size=SIZES[0]):
    window = QWidget()
    window.setAttribute(Qt.WA_StyledBackground, True)
    window.setStyleSheet("background: #f4f4f8;")
    window.resize(*size)
    target = QLabel("救赎之塔", window)
    target.setGeometry(260, 560, 280, 36)
    window.show()
    _settle()
    return window, target


def _dimmed(window, point: QPoint) -> bool:
    shot = window.grab().toImage()
    ratio = shot.devicePixelRatio()
    colour = QColor(shot.pixel(round(point.x() * ratio), round(point.y() * ratio)))
    return colour.lightness() < QColor("#f4f4f8").lightness() - 30


class ChildOverlayFollowWindowTest(unittest.TestCase):
    def _overlay(self, window):
        overlay = QWidget(window)
        overlay.setStyleSheet("background: rgba(0, 0, 0, 150);")
        follower = cover.follow(overlay, window)
        overlay.show()
        _settle()
        self.addCleanup(window.close)
        return overlay, follower

    def test_dims_whole_window_after_each_resize(self):
        window, target = _window()
        overlay, follower = self._overlay(window)
        for size in SIZES:
            with self.subTest(size=size):
                window.resize(*size)
                _settle()
                self.assertEqual(window.rect(), overlay.geometry())
                corner = QPoint(window.width() - 5, window.height() - 5)
                self.assertTrue(_dimmed(window, corner), "far corner is not dimmed")
                self.assertTrue(overlay.rect().contains(corner))
                self.assertFalse(follower.sync())
        overlay.close()

    def test_maximize_state_change_resyncs(self):
        window, target = _window()
        overlay, follower = self._overlay(window)
        window.setWindowState(Qt.WindowMaximized)
        window.resize(2560, 1380)
        _settle()
        self.assertEqual(window.rect(), overlay.geometry())
        self.assertTrue(_dimmed(window, QPoint(window.width() - 5, window.height() - 5)))
        overlay.close()

    def test_explicit_sync_catches_a_missed_resize(self):
        window, target = _window()
        overlay, follower = self._overlay(window)
        window.removeEventFilter(follower)
        window.resize(1920, 1080)
        self.assertTrue(follower.sync())
        _settle()
        self.assertEqual(window.rect(), overlay.geometry())
        self.assertTrue(overlay.rect().contains(QPoint(1915, 1075)))
        overlay.close()


class DialogFollowsWindowTest(unittest.TestCase):
    def test_dialog_tracks_window_geometry(self):
        window, _ = _window()
        dialog = QDialog(window)
        dialog.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        cover.follow(dialog, window)
        self.assertEqual(window.geometry(), dialog.geometry())
        window.setGeometry(0, 0, 2560, 1380)
        _settle()
        self.assertEqual(window.geometry(), dialog.geometry())

    def test_every_window_overlay_uses_cover(self):
        """New overlays must follow the window too, not copy its size once."""
        import pathlib
        import re

        shell = pathlib.Path(__file__).resolve().parents[1] / "src" / "ui" / "shell"
        once = re.compile(r"setGeometry\([^)]*(window\(\)|_window|window)\.(geometry|rect)\(\)")
        offenders = [
            path.name
            for path in shell.glob("*.py")
            if path.name != "cover.py" and once.search(path.read_text(encoding="utf-8"))
        ]
        self.assertEqual([], offenders)


if __name__ == "__main__":
    unittest.main()
