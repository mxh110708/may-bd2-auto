"""Offscreen tests for the native plugin and Soul pages."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QMainWindow, QStackedWidget, QWidget

from src.ui.shell import clone_flow, plugins_page, soul_page
from src.ui.shell.sidebar import Sidebar
from src.utils import plugin_manager, portable_updater, sidecar_client

PLUGIN_ID = plugin_manager.DOTNET_SIDECAR_ID


class PluginPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.window = QMainWindow()
        self.stack = QStackedWidget(self.window)
        self.window.setCentralWidget(self.stack)
        self.addCleanup(self.delete_window)

    def delete_window(self):
        self.window.close()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def make_zip(self):
        spec = plugin_manager.get_plugin_spec(PLUGIN_ID)
        path = self.root / "sidecar.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(spec.entry_rel, b"test executable")
            archive.writestr(spec.manifest_rel, json.dumps({"version": "1.2.3"}))
        return path

    def wait_for(self, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(condition())

    def test_page_construction_never_shows_parentless_widgets_or_starts_sidecar(self):
        flashes = []
        set_visible = QWidget.setVisible

        def record_visible(widget, visible):
            if visible and widget.parent() is None:
                flashes.append(widget)
            return set_visible(widget, visible)

        client = sidecar_client.SidecarClient(self.root)
        with (
            mock.patch.object(QWidget, "setVisible", record_visible),
            mock.patch.object(sidecar_client.subprocess, "Popen") as popen,
        ):
            plugins = plugins_page.PluginsPage(root=self.root)
            soul = soul_page.SoulPage(client)
            self.stack.addWidget(plugins)
            self.stack.addWidget(soul)
            self.app.processEvents()
        self.assertEqual([], flashes)
        popen.assert_not_called()

    def test_local_install_toggle_and_uninstall_refresh_the_page(self):
        changed = mock.Mock()
        page = plugins_page.PluginsPage(changed, self.root, self.stack)
        self.stack.addWidget(page)
        self.assertEqual("未安装", page.status_badge.text())
        self.assertFalse(page.enabled_toggle.isEnabled())
        with mock.patch.object(
            plugins_page.QFileDialog, "getOpenFileName", return_value=(str(self.make_zip()), "")
        ):
            page.local_button.click()
        self.assertEqual("已启用", page.status_badge.text())
        self.assertEqual("v1.2.3", page.version.text())
        self.assertTrue(page.enabled_toggle.isEnabled())
        self.assertTrue(page.enabled_toggle.isChecked())
        self.assertTrue(page.auto_update_toggle.isEnabled())
        self.assertFalse(page.auto_update_toggle.isChecked())
        page.auto_update_toggle.click()
        self.assertTrue(plugin_manager.is_auto_update_enabled(PLUGIN_ID, self.root))
        self.assertEqual("检查更新", page.online_button.text())
        self.assertEqual(["soul"], [f.key for f in plugin_manager.active_features(self.root)])
        self.assertEqual(2, changed.call_count)

        page.enabled_toggle.click()
        self.assertEqual("已停用", page.status_badge.text())
        self.assertEqual([], plugin_manager.active_features(self.root))
        self.assertEqual(3, changed.call_count)
        with mock.patch.object(plugins_page.MessageBox, "exec", return_value=True):
            page.uninstall_button.click()
        self.assertFalse(plugin_manager.plugin_dir(PLUGIN_ID, self.root).exists())
        self.assertEqual("未安装", page.status_badge.text())
        self.assertFalse(page.uninstall_button.isEnabled())
        self.assertFalse(page.auto_update_toggle.isEnabled())
        self.assertEqual(4, changed.call_count)

    def test_online_install_progress_and_cancellation_on_close(self):
        changed = mock.Mock()
        page = plugins_page.PluginsPage(changed, self.root, self.stack)
        self.stack.addWidget(page)

        def download(plugin_id, *, root, progress_cb, status_cb, cancel_event, stop_cb):
            status_cb("正在下载插件…")
            progress_cb(100, 200)
            if cancel_event.wait(5):
                raise portable_updater.UpdateCancelledError("已取消下载插件。")
            raise AssertionError("Download did not receive the cancellation signal")

        with mock.patch.object(plugin_manager, "download_and_install_plugin", side_effect=download):
            page.online_button.click()
            self.wait_for(lambda: page.progress_bar._value == 0.5)
            self.assertEqual("正在下载插件…", page.feedback.text())
            self.assertFalse(page.progress_bar.isHidden())
            self.assertTrue(page.cancel_button.isEnabled())
            page.close()
            self.wait_for(lambda: page._download is None)
        self.assertTrue(page.progress_bar.isHidden())
        self.assertEqual("已取消下载插件。", page.feedback.text())
        changed.assert_not_called()

    def test_soul_settings_are_loaded_and_saved_offline(self):
        sidecar_client.save_soul_settings(2, [1000, 3000, 3000, 10000, 30000], self.root)
        client = sidecar_client.SidecarClient(self.root)
        with mock.patch.object(sidecar_client.subprocess, "Popen") as popen:
            page = soul_page.SoulPage(client, parent=self.stack)
            self.stack.addWidget(page)
            self.assertEqual("2", page.worker_limit.value())
            self.assertEqual(
                ["1000", "3000", "3000", "10000", "30000"],
                [switch.value() for switch in page.chapter_candidates],
            )
            page.worker_limit.set_value("1")
            page.chapter_candidates[3].set_value("30000")
            page.save_button.click()
            self.wait_for(lambda: page.settings_feedback.text() == "设置已保存")
            popen.assert_not_called()
        self.assertEqual(
            {"workerLimit": 1, "chapterCandidates": [1000, 3000, 3000, 30000, 30000]},
            sidecar_client.load_soul_settings(self.root),
        )

    def test_soul_renders_queued_status_and_controls(self):
        client = sidecar_client.SidecarClient(self.root)
        page = soul_page.SoulPage(client, parent=self.stack)
        self.stack.addWidget(page)
        self.assertTrue(page.resume_button.isEnabled())
        self.assertTrue(page.restart_button.isEnabled())
        self.assertFalse(page.pause_button.isEnabled())
        self.assertEqual("待机", page.state.text())

        live = {
            "type": "soul.status",
            "running": True,
            "status": {
                "state": "planning",
                "player": "旅人",
                "message": "测试规划",
                "dungeon": 14,
                "wave": 2,
                "waveCount": 7,
                "life": 5,
                "coins": 11,
                "completed": 1,
                "wins": 2,
                "losses": 1,
                "seconds": 68.1,
                "simulatedWinRate": 0.625,
                "decisionPhase": "verify",
                "evaluatedPlans": 230,
                "candidateTarget": 1000,
            },
        }
        paused = {**live, "running": False, "status": {**live["status"], "state": "paused"}}

        def stream():
            client._emit("status", live)
            for n in range(501):
                client._emit("log", "info", f"日志 {n}")

        with (
            mock.patch.object(client, "start_soul") as start,
            mock.patch.object(client, "snapshot", return_value=live) as snapshot,
        ):
            page.resume_button.click()
            self.wait_for(lambda: not page._pending)
            start.assert_called_once_with()
            sender = threading.Thread(target=stream)
            sender.start()
            sender.join()
            self.wait_for(lambda: page.log.toPlainText().endswith("日志 500"))
            self.assertEqual(500, page.log.blockCount())
            self.assertEqual("规划中", page.state.text())
            self.assertEqual("玩家：旅人 · 测试规划", page.summary.text())
            self.assertEqual(
                {
                    "dungeon": "关卡 14 · 2/7 波",
                    "life": "5",
                    "coins": "11",
                    "completed": "1/5",
                    "record": "2 / 1",
                    "win_rate": "62.5%",
                    "decision": "验证方案 · 230/1000",
                    "elapsed": "1 分 8 秒",
                },
                {key: value.text() for key, value in page.metrics.items()},
            )
            self.assertFalse(page.resume_button.isEnabled())
            self.assertFalse(page.restart_button.isEnabled())
            self.assertTrue(page.pause_button.isEnabled())
            with mock.patch.object(client, "pause_soul") as pause:
                snapshot.return_value = paused
                page.pause_button.click()
                self.wait_for(lambda: not page._pending)
                pause.assert_called_once_with()
            self.assertEqual("已暂停", page.state.text())
            self.assertTrue(page.resume_button.isEnabled())
            self.assertTrue(page.restart_button.isEnabled())
            self.assertFalse(page.pause_button.isEnabled())
            with mock.patch.object(soul_page.MessageBox, "exec", return_value=True):
                page.restart_button.click()
                self.wait_for(lambda: not page._pending)
            self.assertEqual([mock.call(), mock.call(resume=False)], start.call_args_list)

    def test_sidebar_soul_badge_tracks_busy_state(self):
        sidebar = Sidebar(self.window)
        sidebar.sync_plugin_items([("soul", "魂之盘", "sparkles")])
        item = sidebar.items["soul"]
        with (
            mock.patch.object(sidecar_client, "is_busy", return_value=True) as busy,
            mock.patch.object(clone_flow, "active_run", return_value=(None, None)),
        ):
            sidebar._refresh_badges()
            self.assertEqual(("", "run"), (item._badge, item._badge_kind))
            busy.return_value = False
            sidebar._refresh_badges()
            self.assertEqual(("", ""), (item._badge, item._badge_kind))


if __name__ == "__main__":
    unittest.main()
