import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QKeyEvent, QMouseEvent, QPixmap
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from src.ui.shell import guide_page, home, picture_dialog, problem_page, report_page, theme
from src.ui.shell.picture_dialog import PictureDialog


def _save_png(folder: Path, name: str, width: int, height: int, color: QColor) -> Path:
    path = folder / name
    image = QImage(width, height, QImage.Format_ARGB32)
    image.fill(color)
    if not image.save(str(path), "PNG"):
        raise OSError(f"Failed to save test image: {path}")
    return path


def _render(dialog: PictureDialog, surface: QImage) -> list[tuple[QRectF, QSize, float]]:
    # A mock retaining the active QPainter past paintEvent can crash Qt on cleanup.
    draws = []
    draw_fitted = picture_dialog.draw_fitted

    def capture(painter, area, pixmap, ratio):
        draws.append((QRectF(area), pixmap.size(), ratio))
        draw_fitted(painter, area, pixmap, ratio)

    with mock.patch.object(picture_dialog, "draw_fitted", capture):
        dialog.render(surface)
    return draws


class PictureDialogBehaviorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp_dir = Path(self._tmp.name)

    def _cleanup_dialog(self, dialog: PictureDialog) -> None:
        dialog._open._anim.stop()
        dialog.close()

    def test_valid_image_path_flags_modal_animation_theme_and_dpi(self):
        red = QColor(220, 40, 40)
        img_path = _save_png(self.tmp_dir, "valid.png", 120, 60, red)
        dialog = PictureDialog(str(img_path))
        self.addCleanup(self._cleanup_dialog, dialog)

        self.assertTrue(bool(dialog.windowFlags() & Qt.FramelessWindowHint))
        self.assertEqual(dialog.windowType(), Qt.Dialog)
        self.assertTrue(dialog.testAttribute(Qt.WA_TranslucentBackground))
        self.assertTrue(dialog.isModal())
        self.assertFalse(dialog._pixmap.isNull())
        self.assertEqual(dialog._pixmap.size(), QSize(120, 60))

        dialog.resize(400, 300)
        dialog.show()
        self.app.processEvents()
        self.assertEqual(dialog._open.target, 1.0)

        dialog._open.go(1.0, animate=False)
        surface = QImage(400, 300, QImage.Format_ARGB32)
        surface.fill(Qt.transparent)
        dialog.render(surface)

        self.assertEqual(surface.pixelColor(200, 150), red)
        expected_bg = theme.color("shot", 0.86)
        border = surface.pixelColor(5, 5)
        self.assertAlmostEqual(border.red(), expected_bg.red(), delta=1)
        self.assertAlmostEqual(border.green(), expected_bg.green(), delta=1)
        self.assertAlmostEqual(border.blue(), expected_bg.blue(), delta=1)
        self.assertAlmostEqual(border.alpha(), expected_bg.alpha(), delta=1)

        # Mid-animation rise + high-DPI ratio passed to draw_fitted and theme backdrop
        dialog._open.go(0.5, animate=False)
        mid_surface = QImage(400, 300, QImage.Format_ARGB32)
        mid_surface.fill(Qt.transparent)
        with mock.patch.object(dialog, "devicePixelRatioF", return_value=2.0):
            draws = _render(dialog, mid_surface)

        self.assertEqual(draws, [(QRectF(40, 46, 320, 220), QSize(120, 60), 2.0)])

        expected_mid_bg = theme.color("shot", 0.86 * 0.5)
        mid_border = mid_surface.pixelColor(5, 5)
        self.assertAlmostEqual(mid_border.alpha(), expected_mid_bg.alpha(), delta=1)

    def test_empty_and_missing_paths_render_safely_without_drawing_image(self):
        for label, path in (
            ("empty", ""),
            ("missing", str(self.tmp_dir / "does_not_exist.png")),
        ):
            with self.subTest(case=label):
                dialog = PictureDialog(path)
                self.addCleanup(self._cleanup_dialog, dialog)
                self.assertTrue(dialog._pixmap.isNull())
                dialog.resize(300, 200)
                dialog.show()
                dialog._open.go(1.0, animate=False)
                surface = QImage(300, 200, QImage.Format_ARGB32)
                surface.fill(Qt.transparent)
                self.assertEqual(_render(dialog, surface), [])

    def test_in_memory_pixmap_overrides_path_and_works_with_empty_path(self):
        red_path = _save_png(self.tmp_dir, "disk.png", 100, 50, QColor(220, 40, 40))
        green = QColor(0, 180, 0)
        mem_pixmap = QPixmap(40, 20)
        mem_pixmap.fill(green)

        for label, path in (("overrides_path", str(red_path)), ("empty_path", "")):
            with self.subTest(case=label):
                dialog = PictureDialog(path, pixmap=mem_pixmap)
                self.addCleanup(self._cleanup_dialog, dialog)
                self.assertFalse(dialog._pixmap.isNull())
                self.assertEqual(dialog._pixmap.size(), QSize(40, 20))
                self.assertEqual(dialog._pixmap.toImage().pixelColor(10, 10), green)

    def test_follows_parent_window_geometry_on_init_and_resize(self):
        window = QWidget()
        child = QWidget(window)
        self.addCleanup(window.close)
        window.setGeometry(30, 40, 500, 360)
        window.show()
        self.app.processEvents()

        dialog = PictureDialog("", child)
        self.addCleanup(self._cleanup_dialog, dialog)
        self.assertEqual(dialog.geometry(), window.geometry())

        window.setGeometry(60, 80, 640, 480)
        self.app.processEvents()
        self.assertEqual(dialog.geometry(), window.geometry())

    def test_mouse_release_and_key_press_accept_dialog(self):
        mouse_dialog = PictureDialog("")
        self.addCleanup(self._cleanup_dialog, mouse_dialog)
        mouse_dialog.show()
        self.app.processEvents()
        mouse_event = QMouseEvent(
            QEvent.MouseButtonRelease,
            QPointF(10, 10),
            QPointF(10, 10),
            Qt.LeftButton,
            Qt.LeftButton,
            Qt.NoModifier,
        )
        mouse_dialog.mouseReleaseEvent(mouse_event)
        self.assertEqual(mouse_dialog.result(), QDialog.Accepted)
        self.assertFalse(mouse_dialog.isVisible())

        key_dialog = PictureDialog("")
        self.addCleanup(self._cleanup_dialog, key_dialog)
        key_dialog.show()
        self.app.processEvents()
        key_event = QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)
        key_dialog.keyPressEvent(key_event)
        self.assertEqual(key_dialog.result(), QDialog.Accepted)
        self.assertFalse(key_dialog.isVisible())


class PictureDialogEntriesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp_dir = Path(self._tmp.name)
        self.valid_png = _save_png(self.tmp_dir, "sample.png", 120, 60, QColor(40, 140, 220))
        self.missing_png = self.tmp_dir / "missing.png"

    def test_all_callers_use_standalone_picture_dialog_module(self):
        self.assertEqual(PictureDialog.__module__, "src.ui.shell.picture_dialog")
        self.assertIs(home.PictureDialog, PictureDialog)
        self.assertIs(guide_page.PictureDialog, PictureDialog)
        self.assertIs(problem_page.PictureDialog, PictureDialog)
        self.assertIs(report_page.PictureDialog, PictureDialog)

    def test_home_entry_opens_picture_dialog_with_path_and_page(self):
        page = home.HomePage(mock.Mock(), mock.Mock())
        self.addCleanup(page.close)
        self.addCleanup(page.game_size._watch_timer.stop)

        shown = page._fill_pictures(page.gacha_grid, [str(self.valid_png), str(self.missing_png)])
        self.assertTrue(shown)
        self.assertEqual(page.gacha_grid.count(), 1)
        picture = page.gacha_grid.itemAt(0).widget()

        with mock.patch.object(home, "PictureDialog") as dialog_cls:
            picture.clicked.emit()

        dialog_cls.assert_called_once_with(str(self.valid_png), page)
        dialog_cls.return_value.exec.assert_called_once_with()

    def test_guide_entries_open_picture_dialog_for_guide_and_slide_pictures(self):
        with (
            mock.patch.object(guide_page, "picture_path", return_value=str(self.valid_png)),
            mock.patch.object(guide_page, "SEEN_FILE", self.tmp_dir / "ui_guide.json"),
        ):
            guide_pic = guide_page.GuidePicture("synthetic", 300)
            self.addCleanup(guide_pic.close)
            with mock.patch.object(guide_page, "PictureDialog") as dialog_cls:
                guide_pic.clicked.emit()
            dialog_cls.assert_called_once_with(str(self.valid_png), guide_pic)
            dialog_cls.return_value.exec.assert_called_once_with()

            slide_pic = guide_page.SlidePicture("synthetic", 300)
            self.addCleanup(slide_pic.close)
            with mock.patch.object(guide_page, "PictureDialog") as dialog_cls:
                slide_pic.clicked.emit()
            dialog_cls.assert_called_once_with(str(self.valid_png), slide_pic)
            dialog_cls.return_value.exec.assert_called_once_with()

            page = guide_page.GuidePage()
            self.addCleanup(page.close)
            slides = page.findChildren(guide_page.SlidePicture)
            self.assertGreater(len(slides), 0)
            with mock.patch.object(guide_page, "PictureDialog") as dialog_cls:
                slides[0].clicked.emit()
            dialog_cls.assert_called_once_with(str(self.valid_png), slides[0])
            dialog_cls.return_value.exec.assert_called_once_with()

    def test_problem_entry_opens_picture_dialog_with_pixmap_and_ignores_empty_record(self):
        actions = problem_page.ReportActions(220)
        self.addCleanup(actions.close)
        self.addCleanup(actions._timer.stop)

        with mock.patch.object(problem_page, "PictureDialog") as dialog_cls:
            actions.preview.clicked.emit()
        dialog_cls.assert_not_called()

        blue = QColor(30, 120, 210)
        rendered = QImage(80, 40, QImage.Format_ARGB32)
        rendered.fill(blue)
        with mock.patch.object(problem_page.problem_image, "render", return_value=rendered):
            actions.set_record({"path": "synthetic.json"})
            with mock.patch.object(problem_page, "PictureDialog") as dialog_cls:
                actions.preview.clicked.emit()

        dialog_cls.assert_called_once()
        self.assertEqual(dialog_cls.call_args.args, ("", actions))
        pixmap = dialog_cls.call_args.kwargs.get("pixmap")
        self.assertIsInstance(pixmap, QPixmap)
        self.assertFalse(pixmap.isNull())
        self.assertEqual(pixmap.size(), QSize(80, 40))
        self.assertEqual(pixmap.toImage().pixelColor(10, 10), blue)
        dialog_cls.return_value.exec.assert_called_once_with()

    def test_report_entry_opens_picture_dialog_with_path_and_page(self):
        page = report_page.ReportPage()
        self.addCleanup(page.close)

        _card, grid = page.picture_cards["gacha"]
        with mock.patch.object(report_page, "PictureDialog") as dialog_cls:
            shown = page._fill_pictures(grid, [str(self.valid_png), str(self.missing_png)])
            self.assertTrue(shown)
            self.assertEqual(grid.count(), 1)
            picture = grid.itemAt(0).widget()
            picture.clicked.emit()

        dialog_cls.assert_called_once_with(str(self.valid_png), page)
        dialog_cls.return_value.exec.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
