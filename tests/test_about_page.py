import gettext
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QWidget

from src.ui.shell import about_page
from src.ui.shell.about_page import NOTICE, AboutPage

CATALOG_ROOT = Path(__file__).resolve().parents[1] / "i18n"


class _FakeUpdateCard(QWidget):
    update_available_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.checks = 0

    def check_for_updates(self):
        self.checks += 1


class _FakeItem(QObject):
    def __init__(self):
        super().__init__()
        self.badge = ""

    def set_badge(self, text, kind=""):
        self.badge = text


class AboutPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_notice_follows_english_catalog(self):
        texts = list(NOTICE) + ["关于", "使用须知", "检查更新", "BD2 自动日常"]
        for language in ("en_US",):
            catalog = gettext.translation("ok", CATALOG_ROOT, languages=[language])
            for text in texts:
                self.assertNotEqual(catalog.gettext(text), text, (language, text))

    def test_update_controls_move_to_the_new_page(self):
        from src.utils import portable_updater

        card = _FakeUpdateCard()
        window = SimpleNamespace(about_tab=SimpleNamespace(update_card=card))
        item = _FakeItem()
        sidebar = SimpleNamespace(items={"about": item})
        page = AboutPage(window, sidebar)
        self.assertIsNotNone(page.portable_updater)
        self.assertTrue(card.isHidden())
        with mock.patch.object(page.portable_updater, "check_for_updates") as check:
            page.check_for_updates()
            check.assert_called_once()
        local = portable_updater.CommitInfo("aaa", "aaaaaaa", "mxh", "2026-12-05 10:00:00", "old")
        remote = portable_updater.CommitInfo("bbb", "bbbbbbb", "mxh", "2026-12-05 12:00:00", "new")
        page._portable_check_finished(
            {
                "local": local,
                "remote": remote,
                "commits": [remote, local],
                "has_update": True,
                "behind_count": 1,
            }
        )
        self.assertTrue(item.badge)
        self.assertTrue(page.update_pill.text())
        self.assertFalse(page.portable_update_button.isHidden())
        page._portable_check_finished(
            {
                "local": remote,
                "remote": remote,
                "commits": [remote],
                "has_update": False,
                "behind_count": 0,
            }
        )
        self.assertEqual(item.badge, "")
        self.assertTrue(page.portable_update_button.isHidden())
        page._portable_check_failed("network error")
        self.assertIn("network error", page.error_text.text())

    def test_about_page_omits_credits_update_notes_and_commit_history(self):
        page = AboutPage(SimpleNamespace(about_tab=None))
        self.assertIsNotNone(page.portable_updater)
        self.assertFalse(page.check_button.isHidden())
        self.assertFalse(hasattr(about_page, "CREDITS"))
        self.assertFalse(hasattr(page, "notes_box"))
        self.assertFalse(hasattr(page, "credit_rows"))
        self.assertFalse(hasattr(page.portable_updater, "compare_table"))
        self.assertFalse(hasattr(page.portable_updater, "history_table"))
        self.assertEqual(about_page.PROJECT_URL, "https://github.com/mxh110708/may-bd2-auto")
        urls = [row.url for row in page.findChildren(about_page.LinkRow)]
        self.assertEqual([about_page.PROJECT_URL], urls)


if __name__ == "__main__":
    unittest.main()
