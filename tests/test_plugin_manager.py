"""Optional plugin lifecycle and sidebar integration tests."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import requests

from src.utils import plugin_manager, portable_updater

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PLUGIN_ID = plugin_manager.DOTNET_SIDECAR_ID
SPEC = plugin_manager.get_plugin_spec(PLUGIN_ID)
ZIP_URL = "https://example.test/sidecar.zip"
SHA_URL = "https://example.test/sidecar.zip.sha256"


def _response(body: bytes, status: int = 200) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = body
    response._content_consumed = True
    response.headers["Content-Length"] = str(len(body))
    return response


def _release_response(
    size: int = 1024, *, checksum: bool = True, tag: str = "v1.2.3"
) -> requests.Response:
    assets = [{"name": SPEC.asset_name, "browser_download_url": ZIP_URL, "size": size}]
    if checksum:
        assets.append({"name": SPEC.sha256_asset_name, "browser_download_url": SHA_URL})
    return _response(json.dumps({"tag_name": tag, "assets": assets}).encode())


class PluginManagerTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.zip_path = self.root / "sidecar.zip"
        self.install_dir = self.root / "plugins" / PLUGIN_ID

    def make_zip(self, wrapper: str = "", version: str = "1.2.3") -> Path:
        with zipfile.ZipFile(self.zip_path, "w") as archive:
            archive.writestr(wrapper + SPEC.entry_rel, b"test executable")
            archive.writestr(wrapper + SPEC.manifest_rel, json.dumps({"version": version}))
        return self.zip_path

    def make_download_payload(self) -> bytes:
        with zipfile.ZipFile(self.make_zip(), "a") as archive:
            archive.writestr("module.dll", b"\0" * 65536)
        return self.zip_path.read_bytes()

    def assert_no_work_dirs(self):
        parent = self.install_dir.parent
        if parent.is_dir():
            self.assertFalse([path for path in parent.iterdir() if path.name.startswith(".")])

    def test_dotnet_catalog_contains_the_four_native_tools(self):
        self.assertEqual(
            [
                ("soul", "魂之盘", "sparkles"),
                ("lastnight", "末日配装", "book-open"),
                ("fishing", "自动钓鱼", "droplet"),
                ("territory", "领地助手", "castle"),
                ("territorydefense", "领地保卫战", "shield"),
            ],
            [(feature.key, feature.title, feature.icon) for feature in SPEC.features],
        )

    def test_fresh_root(self):
        status = plugin_manager.inspect_plugin(PLUGIN_ID, self.root)
        self.assertEqual(SPEC, status.spec)
        self.assertEqual(self.install_dir, status.install_dir)
        self.assertFalse(status.installed)
        self.assertFalse(status.enabled)
        self.assertFalse(status.healthy)
        self.assertEqual("", status.version)
        self.assertIsNone(status.entry_path)
        self.assertEqual([], plugin_manager.active_features(self.root))

    def test_corrupt_state_and_incomplete_install(self):
        path = plugin_manager.state_path(self.root)
        path.parent.mkdir()
        for value in ("{broken", "[]", '{"dotnet-sidecar": false}'):
            with self.subTest(value=value):
                path.write_text(value, encoding="utf-8")
                self.assertEqual({}, plugin_manager.load_plugin_state(self.root))
        self.install_dir.mkdir(parents=True)
        status = plugin_manager.set_plugin_enabled(PLUGIN_ID, True, self.root)
        self.assertFalse(status.installed)
        self.assertFalse(status.enabled)
        (self.install_dir / "extra.dll").touch()
        status = plugin_manager.inspect_plugin(PLUGIN_ID, self.root)
        self.assertTrue(status.installed)
        self.assertFalse(status.healthy)
        self.assertIn(SPEC.entry_rel, status.error)
        self.assertEqual([], plugin_manager.active_features(self.root))
        (self.install_dir / SPEC.entry_rel).touch()
        self.assertEqual("unknown", plugin_manager.inspect_plugin(PLUGIN_ID, self.root).version)

    def test_install_root_level_and_replace_with_wrapped_zip(self):
        status = plugin_manager.install_from_zip(PLUGIN_ID, self.make_zip(), root=self.root)
        self.assertTrue(status.installed and status.healthy and status.enabled)
        self.assertEqual("1.2.3", status.version)
        self.assertEqual(self.install_dir / SPEC.entry_rel, status.entry_path)
        self.assertEqual(list(SPEC.features), plugin_manager.active_features(self.root))

        old_file = self.install_dir / "old.dll"
        old_file.touch()

        def stop():
            self.assertTrue(old_file.is_file())

        stop_cb = mock.Mock(side_effect=stop)
        status = plugin_manager.install_from_zip(
            PLUGIN_ID, self.make_zip("wrapper/", "2.0.0"), root=self.root, stop_cb=stop_cb
        )
        stop_cb.assert_called_once_with()
        self.assertEqual("2.0.0", status.version)
        self.assertFalse(old_file.exists())
        self.assertFalse((self.install_dir / "wrapper").exists())
        self.assert_no_work_dirs()

    def test_sha256_parsing_and_verification(self):
        zip_path = self.make_zip()
        digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
        for text in (digest, f"{digest.upper()}  {SPEC.asset_name}\n"):
            with self.subTest(text=text):
                self.assertEqual(digest, plugin_manager.parse_sha256_text(text))
        for text in ("invalid checksum", digest + "a"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                plugin_manager.parse_sha256_text(text)
        plugin_manager.verify_zip_sha256(zip_path, digest)
        with self.assertRaisesRegex(ValueError, "校验失败"):
            plugin_manager.install_from_zip(PLUGIN_ID, zip_path, "0" * 64, self.root)
        self.assertFalse(self.install_dir.exists())

    def test_zip_slip_and_symlink_are_rejected(self):
        symlink = zipfile.ZipInfo("link.txt")
        symlink.create_system = 3
        symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
        for unsafe in ("../evil.txt", "/absolute.txt", "\\evil.txt", "C:evil.txt", symlink):
            with self.subTest(unsafe=unsafe):
                with zipfile.ZipFile(self.zip_path, "w") as archive:
                    archive.writestr(SPEC.entry_rel, b"test executable")
                    archive.writestr(unsafe, "evil")
                with self.assertRaisesRegex(ValueError, "不安全的路径"):
                    plugin_manager.install_from_zip(PLUGIN_ID, self.zip_path, root=self.root)
                self.assertFalse(self.install_dir.exists())
                self.assert_no_work_dirs()

    def test_missing_entry_preserves_install_and_cleans_staging(self):
        plugin_manager.install_from_zip(PLUGIN_ID, self.make_zip(), root=self.root)
        with zipfile.ZipFile(self.zip_path, "w") as archive:
            archive.writestr("wrapper/other.txt", b"missing executable")
        stop_cb = mock.Mock()
        with self.assertRaisesRegex(ValueError, "缺少入口程序"):
            plugin_manager.install_from_zip(
                PLUGIN_ID, self.zip_path, root=self.root, stop_cb=stop_cb
            )
        stop_cb.assert_not_called()
        self.assertEqual("1.2.3", plugin_manager.inspect_plugin(PLUGIN_ID, self.root).version)
        self.assert_no_work_dirs()

    def test_state_write_failure_restores_previous_install(self):
        plugin_manager.install_from_zip(PLUGIN_ID, self.make_zip(), root=self.root)
        plugin_manager.set_plugin_enabled(PLUGIN_ID, False, self.root)
        replacement = self.make_zip("wrapper/", "2.0.0")
        with (
            mock.patch.object(plugin_manager, "save_plugin_state", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            plugin_manager.install_from_zip(PLUGIN_ID, replacement, root=self.root)
        status = plugin_manager.inspect_plugin(PLUGIN_ID, self.root)
        self.assertEqual("1.2.3", status.version)
        self.assertFalse(status.enabled)
        self.assert_no_work_dirs()

    def test_enable_and_disable_persist_and_toggle_active_features(self):
        plugin_manager.install_from_zip(PLUGIN_ID, self.make_zip(), root=self.root)
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                status = plugin_manager.set_plugin_enabled(PLUGIN_ID, enabled, self.root)
                self.assertEqual(enabled, status.enabled)
                self.assertEqual({PLUGIN_ID: {"enabled": enabled}}, self.read_saved_state())
                expected = list(SPEC.features) if enabled else []
                self.assertEqual(expected, plugin_manager.active_features(self.root))

    def read_saved_state(self):
        path = self.root / "configs" / "plugins.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def test_uninstall_stops_sidecar_removes_files_and_disables_plugin(self):
        from src import utils

        plugin_manager.install_from_zip(PLUGIN_ID, self.make_zip(), root=self.root)
        stop_cb = mock.Mock()
        sidecar = mock.Mock()
        with mock.patch.object(utils, "sidecar_client", sidecar, create=True):
            status = plugin_manager.uninstall_plugin(PLUGIN_ID, root=self.root, stop_cb=stop_cb)
        stop_cb.assert_called_once_with()
        sidecar.stop_all_if_loaded.assert_called_once_with()
        self.assertFalse(self.install_dir.exists())
        self.assertFalse(status.installed)
        self.assertFalse(status.enabled)
        self.assertEqual({PLUGIN_ID: {"enabled": False}}, self.read_saved_state())
        self.assertEqual([], plugin_manager.active_features(self.root))

    def test_fetch_latest_release_uses_config_and_proxy(self):
        portable_updater.save_updater_config(
            {"repo": "test/project", "proxy_mode": "manual", "proxy_url": "localhost:7890"},
            self.root,
        )
        client = mock.Mock()
        client.get.return_value = _release_response(1024)
        with mock.patch.object(portable_updater, "_build_session", return_value=client) as build:
            release = plugin_manager.fetch_latest_release_asset(PLUGIN_ID, root=self.root)
        build.assert_called_once_with("http://localhost:7890")
        client.get.assert_called_once_with(
            "https://api.github.com/repos/test/project/releases/latest", timeout=15
        )
        client.close.assert_called_once_with()
        self.assertEqual(
            plugin_manager.RemotePluginRelease("v1.2.3", ZIP_URL, SHA_URL, 1024), release
        )

    def test_fetch_latest_release_missing_checksum_and_errors(self):
        client = mock.Mock()
        client.get.return_value = _release_response(1024, checksum=False)
        release = plugin_manager.fetch_latest_release_asset(
            PLUGIN_ID, "test/project", session=client
        )
        self.assertEqual("", release.sha256_url)
        for response, message in (
            (_response(b"", 404), "HTTP 404"),
            (_response(b'{"assets": []}'), "未找到插件安装包"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(RuntimeError, message):
                client.get.return_value = response
                plugin_manager.fetch_latest_release_asset(PLUGIN_ID, "test/project", session=client)
        client.get.side_effect = requests.exceptions.ConnectionError
        with self.assertRaisesRegex(RuntimeError, "请检查网络或代理设置"):
            plugin_manager.fetch_latest_release_asset(PLUGIN_ID, "test/project", session=client)
        client.close.assert_not_called()

    def test_download_and_install_streams_and_verifies_checksum(self):
        payload = self.make_download_payload()
        digest = hashlib.sha256(payload).hexdigest()
        client = mock.Mock()
        client.get.side_effect = [
            _release_response(len(payload)),
            _response(payload),
            _response(f"{digest}  {SPEC.asset_name}".encode()),
        ]
        progress = mock.Mock()
        status_cb = mock.Mock()
        stop_cb = mock.Mock()
        status = plugin_manager.download_and_install_plugin(
            PLUGIN_ID,
            "test/project",
            progress_cb=progress,
            status_cb=status_cb,
            stop_cb=stop_cb,
            session=client,
            root=self.root,
        )
        self.assertTrue(status.healthy and status.enabled)
        self.assertEqual("1.2.3", status.version)
        self.assertEqual(
            [mock.call(65536, len(payload)), mock.call(len(payload), len(payload))],
            progress.call_args_list,
        )
        self.assertTrue(status_cb.called)
        stop_cb.assert_called_once_with()
        self.assertEqual(
            [
                mock.call("https://api.github.com/repos/test/project/releases/latest", timeout=30),
                mock.call(ZIP_URL, stream=True, timeout=30),
                mock.call(SHA_URL, timeout=30),
            ],
            client.get.call_args_list,
        )
        self.assert_no_work_dirs()

    def test_download_cancelled_during_stream_cleans_temp_directory(self):
        payload = self.make_download_payload()
        client = mock.Mock()
        client.get.side_effect = [_release_response(len(payload)), _response(payload)]
        cancel = threading.Event()
        stop_cb = mock.Mock()
        with self.assertRaises(portable_updater.UpdateCancelledError):
            plugin_manager.download_and_install_plugin(
                PLUGIN_ID,
                "test/project",
                progress_cb=lambda *_: cancel.set(),
                stop_cb=stop_cb,
                cancel_event=cancel,
                session=client,
                root=self.root,
            )
        self.assertEqual(2, client.get.call_count)
        stop_cb.assert_not_called()
        self.assertFalse(self.install_dir.exists())
        self.assert_no_work_dirs()

    def test_is_remote_newer_and_check_enabled_plugin_updates(self):
        self.assertTrue(plugin_manager.is_remote_newer("0.6.5", "v0.6.6"))
        self.assertFalse(plugin_manager.is_remote_newer("0.6.6", "v0.6.6"))
        self.assertFalse(plugin_manager.is_remote_newer("0.6.7", "v0.6.6"))
        self.assertFalse(plugin_manager.is_remote_newer("0.1.0", "v0.6.6", installed_tag="v0.6.6"))
        self.assertTrue(plugin_manager.is_remote_newer("unknown", "v0.6.6"))

        # Uninstalled / disabled plugin makes zero HTTP requests.
        client = mock.Mock()
        self.assertEqual(
            [], plugin_manager.check_enabled_plugin_updates(root=self.root, session=client)
        )
        client.get.assert_not_called()

        # Installed + disabled still makes zero HTTP requests.
        plugin_manager.install_from_zip(
            PLUGIN_ID,
            self.make_zip(version="0.6.5"),
            root=self.root,
        )
        self.assertFalse(plugin_manager.is_auto_update_enabled(PLUGIN_ID, self.root))
        updated_status = plugin_manager.set_plugin_auto_update(PLUGIN_ID, True, self.root)
        self.assertTrue(updated_status.auto_update)
        self.assertTrue(plugin_manager.is_auto_update_enabled(PLUGIN_ID, self.root))
        plugin_manager.set_plugin_enabled(PLUGIN_ID, False, root=self.root)
        self.assertEqual(
            [], plugin_manager.check_enabled_plugin_updates(root=self.root, session=client)
        )
        client.get.assert_not_called()

        # Enabled + older local version -> has_update=True.
        plugin_manager.set_plugin_enabled(PLUGIN_ID, True, root=self.root)
        client.get.return_value = _release_response(tag="v0.6.6")
        updates = plugin_manager.check_enabled_plugin_updates(root=self.root, session=client)
        self.assertEqual(1, len(updates))
        self.assertTrue(updates[0].has_update)
        self.assertEqual("v0.6.6", updates[0].remote_tag)

        # Same version -> has_update=False.
        client.get.return_value = _release_response(tag="v0.6.5")
        updates = plugin_manager.check_enabled_plugin_updates(root=self.root, session=client)
        self.assertEqual(1, len(updates))
        self.assertFalse(updates[0].has_update)

        # Network error is swallowed cleanly.
        client.get.side_effect = RuntimeError("offline")
        self.assertEqual(
            [], plugin_manager.check_enabled_plugin_updates(root=self.root, session=client)
        )

        # Uninstall resets auto_update too.
        plugin_manager.uninstall_plugin(PLUGIN_ID, root=self.root)
        self.assertFalse(plugin_manager.is_auto_update_enabled(PLUGIN_ID, self.root))


class PluginNavigationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_sidebar_mounts_and_removes_plugin_item(self):
        from PySide6.QtWidgets import QMainWindow, QWidget

        from src.ui.shell.sidebar import Sidebar

        window = QMainWindow()
        self.addCleanup(window.deleteLater)
        sidebar = Sidebar(window)
        window.setCentralWidget(sidebar)
        window.show()
        self.addCleanup(window.close)
        self.app.processEvents()

        feature = ("soul", "魂之盘", "sparkles")
        flashes = []
        set_visible = QWidget.setVisible

        def record_visible(widget, visible):
            if visible and widget.parent() is None:
                flashes.append(widget)
            return set_visible(widget, visible)

        with mock.patch.object(QWidget, "setVisible", record_visible):
            sidebar.sync_plugin_items([feature, feature, ("home", "首页", "house")])
            self.app.processEvents()
        self.assertEqual([], flashes)
        nav = sidebar.items["soul"]
        self.assertTrue(sidebar.isAncestorOf(nav))
        plugin_layout = sidebar.groups["plugin_tools"].body_layout
        self.assertGreaterEqual(plugin_layout.indexOf(nav), 0)
        self.assertEqual(["soul"], sidebar._plugin_keys)
        sidebar.navigate.connect(sidebar.select)
        nav.click()
        self.assertEqual("soul", sidebar._selected)
        self.assertEqual("tasks", sidebar.active_rail())
        self.assertTrue(nav.isVisible())

        sidebar.sync_plugin_items([])
        self.assertNotIn("soul", sidebar.items)
        self.assertIsNone(sidebar._selected)
        self.assertTrue(nav.isHidden())
        self.assertEqual(-1, plugin_layout.indexOf(nav))

    def test_shell_unmounts_current_plugin_page_and_navigates_to_plugins(self):
        from PySide6.QtCore import QObject
        from PySide6.QtWidgets import QMainWindow, QStackedWidget, QWidget

        from src.ui.shell.fishing_page import FishingPage
        from src.ui.shell.install import LaterPages, Shell
        from src.ui.shell.lastnight_page import LastNightPage
        from src.ui.shell.nav_history import History
        from src.ui.shell.sidebar import Sidebar
        from src.ui.shell.soul_page import SoulPage
        from src.ui.shell.territory_defense_page import TerritoryDefensePage
        from src.ui.shell.territory_page import TerritoryPage
        from src.utils import sidecar_client

        window = QMainWindow()
        self.addCleanup(window.deleteLater)
        stack = window.stackedWidget = QStackedWidget(window)
        window.switchTo = stack.setCurrentWidget
        shell = Shell.__new__(Shell)
        QObject.__init__(shell, window)
        shell.window = window
        shell.sidebar = Sidebar(window)
        shell.history = History()
        shell.pages = LaterPages(shell._add_later_page)
        shell.pages["home"] = QWidget(stack)
        shell.pages.later("plugins", shell._make_plugins_page)
        shell._plugin_page_keys = set()
        shell._add_later_page(shell.pages["home"])
        stack.currentChanged.connect(shell._on_page_changed)
        shell._on_page_changed(stack.currentIndex())

        test_root = self.enterContext(tempfile.TemporaryDirectory())
        with (
            mock.patch.object(plugin_manager, "active_features", return_value=list(SPEC.features)),
            mock.patch.dict(sidecar_client._clients, clear=True),
            mock.patch.object(portable_updater, "app_root", return_value=Path(test_root)),
        ):
            shell.sync_plugins()
            page = shell.pages["soul"]
            shell.sync_plugins()
        for feature, page_type in zip(
            SPEC.features,
            (SoulPage, LastNightPage, FishingPage, TerritoryPage, TerritoryDefensePage),
            strict=True,
        ):
            with self.subTest(feature=feature.key):
                self.assertIsInstance(shell.pages[feature.key], page_type)
                shell.navigate(feature.key)
                self.assertIs(stack.currentWidget(), shell.pages[feature.key])
        self.assertIs(shell.pages["soul"], page)
        shell.navigate("soul")
        self.assertIs(stack.currentWidget(), page)

        with mock.patch.object(plugin_manager, "active_features", return_value=[]):
            shell.sync_plugins()
        self.assertIs(stack.currentWidget(), shell.pages["plugins"])
        self.assertEqual("plugins", shell.sidebar._selected)
        self.assertEqual(["home"], shell.history.back)
        self.assertTrue(all(feature.key not in shell.pages for feature in SPEC.features))
        self.assertEqual(-1, stack.indexOf(page))


class AutoUpdatePluginTest(unittest.TestCase):
    def test_sync_installs_idle_plugins_and_defers_failures_or_busy_operations(self):
        updates = [
            plugin_manager.PluginUpdateInfo(name, name, "1", "v2", True)
            for name in ("失败项", "空闲项", "忙碌项", "手动项")
        ]
        with (
            mock.patch.object(plugin_manager, "check_enabled_plugin_updates", return_value=updates),
            mock.patch.object(plugin_manager, "is_auto_update_enabled",
                              side_effect=lambda name, root: name != "手动项"),
            mock.patch.object(plugin_manager, "download_and_install_plugin",
                              side_effect=[OSError("更新失败"), None]) as install,
        ):
            pending, updated = plugin_manager.sync_auto_update_plugins(
                cfg={"repo": "test/project", "proxy_mode": "direct"},
                is_busy_fn=mock.Mock(side_effect=[False, False, True]),
            )
        self.assertEqual([updates[0], updates[2], updates[3]], pending)
        self.assertEqual([updates[1]], updated)
        self.assertEqual(["失败项", "空闲项"], [call.args[0] for call in install.call_args_list])
        self.assertIs(plugin_manager.stop_sidecar_if_loaded, install.call_args.kwargs["stop_cb"])


if __name__ == "__main__":
    unittest.main()
