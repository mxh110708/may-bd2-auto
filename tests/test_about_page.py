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

    def test_about_page_shows_plugin_update_notice_and_navigates_to_plugins(self):
        from src.utils import plugin_manager, portable_updater

        about_badge = []
        plugins_badge = []
        navigated = []
        sidebar = SimpleNamespace(
            items={
                "about": SimpleNamespace(set_badge=lambda text: about_badge.append(text)),
                "plugins": SimpleNamespace(set_badge=lambda text: plugins_badge.append(text)),
            }
        )
        page = AboutPage(
            SimpleNamespace(about_tab=None),
            sidebar=sidebar,
            navigate=lambda key: navigated.append(key),
        )
        remote = portable_updater.CommitInfo("bbb", "bbbbbbb", "mxh", "2026-12-07 12:00:00", "ok")
        plugin_update = plugin_manager.PluginUpdateInfo(
            plugin_id="dotnet-sidecar",
            name="增强扩展引擎 (.NET 8 Sidecar)",
            local_version="0.6.5",
            remote_tag="v0.6.6",
            has_update=True,
        )
        page._portable_check_finished(
            {
                "local": remote,
                "remote": remote,
                "commits": [remote],
                "has_update": False,
                "behind_count": 0,
                "plugin_updates": [plugin_update],
            }
        )
        self.assertIn("v0.6.6", page.plugin_update_text.text())
        # Unified update badge lives on "about" (版本与更新), never split onto "plugins".
        self.assertEqual("新", about_badge[-1])
        self.assertEqual("", plugins_badge[-1])
        self.assertFalse(page.plugin_install_button.isHidden())

        # Auto-updated notice clears the badge.
        page._portable_check_finished(
            {
                "local": remote,
                "remote": remote,
                "commits": [remote],
                "has_update": False,
                "behind_count": 0,
                "plugin_updates": [],
                "plugin_auto_updated": [plugin_update],
            }
        )
        self.assertIn("v0.6.6", page.plugin_update_text.text())
        self.assertEqual("", about_badge[-1])
        self.assertEqual("", plugins_badge[-1])

        page._portable_check_finished(
            {
                "local": remote,
                "remote": remote,
                "commits": [remote],
                "has_update": False,
                "behind_count": 0,
                "plugin_updates": [],
                "plugin_auto_updated": [],
            }
        )
        self.assertEqual("", about_badge[-1])
        self.assertEqual("", plugins_badge[-1])

    def test_startup_plugin_only_check_after_skip_or_with_main_check_disabled(self):
        from src.utils import plugin_manager, portable_updater, startup_update

        page = AboutPage(SimpleNamespace(about_tab=None), on_plugins_changed=mock.Mock())
        self.addCleanup(page.close)
        update = SimpleNamespace(remote_tag="v2")
        for skip, checked in ((True, False), (False, True), (False, False)):
            with (
                self.subTest(skip=skip, checked=checked),
                mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}),
                mock.patch.object(about_page, "_in_clone_session", return_value=False),
                mock.patch.object(startup_update, "skipped_by_flag", skip),
                mock.patch.object(startup_update, "prelaunch_checked", checked),
                mock.patch.object(startup_update, "prelaunch_result", None),
                mock.patch.object(portable_updater, "load_updater_config", return_value={"auto_check_on_start": False}),
                mock.patch.object(plugin_manager, "has_auto_update_enabled_plugins", return_value=True),
                mock.patch.object(plugin_manager, "sync_auto_update_plugins", return_value=([], [update])) as sync,
                mock.patch.object(about_page.QTimer, "singleShot", side_effect=lambda _, callback: callback()),
                mock.patch.object(about_page.threading, "Thread", side_effect=lambda *, target, **_:
                                  SimpleNamespace(start=target)),
                mock.patch.object(page, "refresh_plugin_status") as refresh,
            ):
                page._on_plugins_changed.reset_mock()
                page.schedule_portable_check()
                sync.assert_called_once()
                refresh.assert_called_once()
                page._on_plugins_changed.assert_called_once()
                self.assertIn("v2", page.plugin_update_text.text())

    def test_manual_check_refreshes_installed_version_and_sidebar(self):
        from src.utils import plugin_manager, portable_updater

        changed = mock.Mock()
        page = AboutPage(SimpleNamespace(about_tab=None), on_plugins_changed=changed)
        self.addCleanup(page.close)
        commit = portable_updater.CommitInfo("abc", "abc", "mxh", "", "当前版本")
        result = {"has_update": False, "local": commit, "remote": commit, "behind_count": 0}
        with (
            mock.patch.object(portable_updater, "check_updates", return_value=result),
            mock.patch.object(plugin_manager, "sync_auto_update_plugins",
                              return_value=([], [SimpleNamespace(remote_tag="v2")])) as sync,
            mock.patch.object(about_page.threading, "Thread", side_effect=lambda *, target, **_:
                              SimpleNamespace(start=target)),
            mock.patch.object(page, "refresh_plugin_status") as refresh,
        ):
            page.check_for_updates()
        sync.assert_called_once()
        refresh.assert_called_once()
        changed.assert_called_once()
        self.assertIn("v2", page.plugin_update_text.text())


if __name__ == "__main__":
    unittest.main()
