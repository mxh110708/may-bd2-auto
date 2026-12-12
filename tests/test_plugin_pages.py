"""Offscreen tests for the native plugin pages."""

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

from src.ui.shell import (
    clone_flow,
    fishing_page,
    lastnight_page,
    plugins_page,
    soul_page,
    territory_page,
)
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
            self.stack.addWidget(plugins)
            for page_type in (
                soul_page.SoulPage,
                lastnight_page.LastNightPage,
                fishing_page.FishingPage,
                territory_page.TerritoryPage,
            ):
                self.stack.addWidget(page_type(client))
            self.app.processEvents()
        self.assertEqual([], flashes)
        popen.assert_not_called()

    def test_local_install_toggle_and_uninstall_refresh_the_page(self):
        changed = mock.Mock()
        navigated = []
        page = plugins_page.PluginsPage(changed, self.root, self.stack, navigate=navigated.append)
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
        self.assertTrue(page.online_button.isHidden())
        self.assertFalse(page.update_link_button.isHidden())
        page.update_link_button.click()
        self.assertEqual(["about"], navigated)
        self.assertEqual(
            ["soul", "lastnight", "fishing", "territory", "territorydefense"],
            [f.key for f in plugin_manager.active_features(self.root)],
        )
        self.assertEqual(1, changed.call_count)

        page.enabled_toggle.click()
        self.assertEqual("已停用", page.status_badge.text())
        self.assertEqual([], plugin_manager.active_features(self.root))
        self.assertEqual(2, changed.call_count)
        with mock.patch.object(plugins_page.MessageBox, "exec", return_value=True):
            page.uninstall_button.click()
        self.assertFalse(plugin_manager.plugin_dir(PLUGIN_ID, self.root).exists())
        self.assertEqual("未安装", page.status_badge.text())
        self.assertFalse(page.uninstall_button.isEnabled())
        self.assertEqual(3, changed.call_count)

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

    def test_soul_uses_season_order_not_id_or_completed_count(self):
        from src.utils.plugin_progress import soul_location

        for i, dungeon in enumerate([11, 12, 13, 14, 15], 1):
            self.assertEqual(f"第 {i} 关", soul_location({"dungeon": dungeon}))
        order = [14, 11, 12, 15, 13]
        self.assertEqual("第 2 关", soul_location({"dungeon": 11, "dungeons": order, "completed": 4}))
        self.assertFalse(soul_location({"dungeon": 22, "dungeons": order}))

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
                "dungeons": [11, 12, 13, 14, 15],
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
            client._emit("status", {"type": "fishing.status", "running": True,
                                    "status": {"state": "Casting", "message": "抛竿中"}})
            # SoulPage must NOT cross-tag generic client on_log events as 魂之盘.
            client._emit("log", "warn", "跨功能诊断日志")

        navigated = []
        page.set_navigate(navigated.append)
        with (
            mock.patch.object(client, "start_soul") as start,
            mock.patch.object(client, "snapshot", return_value=live) as snapshot,
        ):
            page.resume_button.click()
            self.wait_for(lambda: not page._pending)
            start.assert_called_once_with()
            self.assertEqual(["overview"], navigated)
            sender = threading.Thread(target=stream)
            sender.start()
            sender.join()
            self.wait_for(lambda: page.state.text() == "规划中")
            self.assertFalse(
                any(
                    item.source == "魂之盘" and item.text == "跨功能诊断日志"
                    for item in __import__("src.utils.unified_log", fromlist=["entries"]).entries(
                        category="plugin", limit=20
                    )
                )
            )
            self.assertFalse(hasattr(page, "log"))
            self.assertEqual("规划中", page.state.text())
            self.assertEqual("玩家：旅人 · 测试规划", page.summary.text())
            self.assertEqual(
                {
                    "dungeon": "第 4 关 · 2/7 波",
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
            self.assertEqual(["overview", "overview"], navigated)

    def test_lastnight_page_edits_offline_and_renders_progress(self):
        sidecar_client.save_lastnight_settings({"minutes": 37, "threads": 2}, self.root)
        client = sidecar_client.SidecarClient(self.root)
        with mock.patch.object(sidecar_client.subprocess, "Popen") as popen:
            page = lastnight_page.LastNightPage(client, parent=self.stack)
            self.stack.addWidget(page)
            self.assertEqual("37", page.minutes.value())
            self.assertFalse(hasattr(page, "log"))
            self.assertTrue(page.read_button.isEnabled())
            self.assertFalse(page.optimize_button.isEnabled())
            self.assertFalse(page.write_button.isEnabled())
            page.minutes.button("15").click()
            page.intensity.button("light").click()
            self.assertFalse(page.apply_main_options.isChecked())
            page.apply_main_options.click()
            page.save_button.click()
            self.wait_for(lambda: page.settings_feedback.text() == "设置已保存")
            self.assertEqual(
                {"minutes": 15, "threads": 2, "intensity": "light", "applyMainOptions": True},
                sidecar_client.load_lastnight_settings(self.root),
            )
            self.emit_status(
                client,
                "lastnight",
                True,
                {
                    "state": "optimizing",
                    "busyOp": "optimize",
                    "message": "正在搜索前排配装…",
                    "player": "旅人",
                    "account": "账号一",
                    "baselineDamage": 9200,
                    "bestDamage": 12345,
                    "supportBonusHundredths": 315,
                    "evaluations": 156,
                    "elapsedSeconds": 13,
                    "frontlineCount": 4,
                    "hasCapture": True,
                },
            )
            self.wait_for(lambda: page.state.text() == "寻优中")
            self.assertEqual("12,345", page.metrics["bestDamage"].text())
            self.assertEqual("3.15%", page.metrics["supportBonusHundredths"].text())
            self.assertEqual("账号一 / 旅人", page.metrics["player"].text())
            self.assertTrue(
                any(
                    "正在搜索前排配装" in item.text
                    for item in __import__("src.utils.unified_log", fromlist=["entries"]).entries(
                        category="plugin", limit=20
                    )
                )
            )
            self.assertTrue(page.stop_button.isEnabled())
            self.emit_status(
                client,
                "lastnight",
                False,
                {
                    "state": "done",
                    "hasCapture": True,
                    "hasResult": True,
                    "canSave": True,
                },
            )
            self.wait_for(page.write_button.isEnabled)
            self.assertTrue(page.optimize_button.isEnabled())
            self.assertFalse(page.stop_button.isEnabled())
            page.close()
            self.emit_status(client, "lastnight", True, {"state": "reading"})
            self.app.processEvents()
            self.assertEqual("已完成", page.state.text())
            popen.assert_not_called()

    def test_fishing_page_edits_offline_and_uses_map_options_from_status(self):
        client = sidecar_client.SidecarClient(self.root)
        with mock.patch.object(sidecar_client.subprocess, "Popen") as popen:
            page = fishing_page.FishingPage(client, parent=self.stack)
            self.stack.addWidget(page)
            self.assertEqual("当前海域", page.target_map.currentText())
            self.assertTrue(page.connect_button.isEnabled())
            self.assertTrue(page.start_button.isEnabled())
            self.emit_status(
                client,
                "fishing",
                True,
                {
                    "connected": True,
                    "running": True,
                    "state": "Fighting",
                    "scene": "测试海域",
                    "catches": 10,
                    "bagCount": 12,
                    "bagCapacity": 40,
                    "soldCount": 3,
                    "reason": "瞄准弱点",
                    "baitStatus": "增益生效中",
                    "lastAction": "FightClick",
                    "maps": [
                        {"id": 7, "name": "近海", "unlocked": True},
                        {"id": 8, "name": "外海", "unlocked": False},
                    ],
                },
            )
            self.wait_for(lambda: page.state.text() == "收线中")
            self.assertEqual("12 / 40", page.metrics["bagCount"].text())
            self.assertEqual("收线", page.metrics["lastAction"].text())
            self.assertEqual(2, page.target_map.count())
            self.assertTrue(page.stop_button.isEnabled())
            self.assertFalse(page.start_button.isEnabled())
            page.target_map.setCurrentIndex(1)
            page.next_cast.button("500").click()
            page.toggles["autoBait"].click()
            page.save_button.click()
            self.wait_for(lambda: page.settings_feedback.text() == "设置已保存")
            stats = sidecar_client.load_fishing_settings(self.root)
            self.assertEqual(7, stats["targetMapGroupId"])
            self.assertEqual(500, stats["nextCastMilliseconds"])
            self.assertFalse(stats["autoBait"])
            self.emit_status(client, "fishing", False, {"error": "游戏连接已断开"})
            self.wait_for(lambda: page.control_feedback.text() == "游戏连接已断开")
            self.assertTrue(
                any(
                    "游戏连接已断开" in item.text
                    for item in __import__("src.utils.unified_log", fromlist=["entries"]).entries(
                        category="plugin", limit=20
                    )
                )
            )
            popen.assert_not_called()

    def test_territory_page_edits_offline_and_uses_crop_options_from_status(self):
        sidecar_client.save_territory_settings({"recipeId": 33}, self.root)
        client = sidecar_client.SidecarClient(self.root)
        with mock.patch.object(sidecar_client.subprocess, "Popen") as popen:
            page = territory_page.TerritoryPage(client, parent=self.stack)
            self.stack.addWidget(page)
            self.assertEqual("编号 33", page.recipe.currentText())
            self.assertTrue(page.seed.isHidden())
            self.emit_status(
                client,
                "territory",
                True,
                {
                    "connected": True,
                    "running": True,
                    "ready": True,
                    "workPhase": "Harvesting",
                    "workRemaining": 4,
                    "trees": 3,
                    "ores": 1,
                    "mature": 8,
                    "receivedItems": 80,
                    "soldItems": 7,
                    "saleCurrency": 250,
                    "reason": "收获本批作物",
                    "target": "小麦",
                    "recipes": [{"id": 33, "name": "面包", "unlocked": True}],
                    "seeds": [{"id": 715, "name": "小麦", "unlocked": True}],
                },
            )
            self.wait_for(lambda: page.state.text() == "运行中")
            self.assertEqual("面包", page.recipe.currentText())
            self.assertEqual("收获 / 4", page.metrics["workPhase"].text())
            self.assertEqual("3 / 1 / 8", page.metrics["resources"].text())
            self.assertEqual("7 / 250", page.metrics["sales"].text())
            self.assertTrue(page.stop_button.isEnabled())
            page.crop_mode.button("fixed").click()
            self.assertTrue(page.recipe.isHidden())
            page.seed.setCurrentIndex(1)
            page.planting_budget.button("5000").click()
            page.toggles["cooking"].click()
            self.assertFalse(page.recipe.isHidden())
            page.save_button.click()
            self.wait_for(lambda: page.settings_feedback.text() == "设置已保存")
            stats = sidecar_client.load_territory_settings(self.root)
            self.assertTrue(stats["fixedCrop"])
            self.assertTrue(stats["cooking"])
            self.assertEqual(715, stats["fixedSeedId"])
            self.assertEqual(5000, stats["plantingBudget"])
            popen.assert_not_called()
        before = len(client._listeners)
        page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertEqual(before - 1, len(client._listeners))

    def emit_status(self, client, feature, running, status):
        event = {"type": f"{feature}.status", "running": running, "status": status}
        # Exercise the protocol producer. Rendering a cached page must not write logs.
        process = sidecar_client._Process(mock.Mock())
        client._process = process
        sender = threading.Thread(target=client._receive, args=(process, event))
        sender.start()
        sender.join()

    def test_live_buttons_run_commands_on_daemon_workers(self):
        client = sidecar_client.SidecarClient(self.root)

        def fail():
            worker = threading.current_thread()
            self.assertIsNot(worker, threading.main_thread())
            self.assertTrue(worker.daemon)
            raise RuntimeError("测试操作失败")

        for page_type, method, button in (
            (lastnight_page.LastNightPage, "read_lastnight", "read_button"),
            (fishing_page.FishingPage, "start_fishing", "start_button"),
            (territory_page.TerritoryPage, "connect_territory", "connect_button"),
        ):
            with self.subTest(method=method), mock.patch.object(client, method, side_effect=fail):
                page = page_type(client, parent=self.stack)
                self.stack.addWidget(page)
                getattr(page, button).click()
                self.wait_for(lambda: page.control_feedback.text() == "测试操作失败")

    def test_sidebar_plugin_badges_track_each_feature(self):
        sidebar = Sidebar(self.window)
        features = plugin_manager.PLUGIN_CATALOG[PLUGIN_ID].features
        sidebar.sync_plugin_items([(f.key, f.title, f.icon) for f in features])
        with (
            mock.patch.object(sidecar_client, "is_feature_busy") as busy,
            mock.patch.object(clone_flow, "active_run", return_value=(None, None)),
        ):
            for running in ("soul", "lastnight", "fishing", "territory", None):
                busy.side_effect = lambda feature: feature == running
                sidebar._refresh_badges()
                self.assertEqual(
                    {f.key: "run" if f.key == running else "" for f in features},
                    {f.key: sidebar.items[f.key]._badge_kind for f in features},
                )


    def test_territory_defense_start_auto_syncs_mode_and_navigates_overview(self):
        from src.ui.shell import territory_defense_page

        client = sidecar_client.SidecarClient(self.root)
        navigated = []
        order = []

        def record_configure(settings):
            order.append(("configure", settings["mode"]))
            return {"type": "territorydefense.state", "settings": settings, "status": {}, "running": False}

        def record_start():
            order.append(("start", None))
            return {"type": "ack", "cmd": "territorydefense.start", "ok": True}

        with (
            mock.patch.object(client, "configure_territorydefense", side_effect=record_configure),
            mock.patch.object(client, "start_territorydefense", side_effect=record_start),
        ):
            page = territory_defense_page.TerritoryDefensePage(client, parent=self.stack)
            self.stack.addWidget(page)
            page.set_navigate(navigated.append)
            page.mode_switch.button("Boss5Farm").click()
            page.start_button.click()
            self.wait_for(lambda: not page._pending)
        self.assertEqual([("configure", "Boss5Farm"), ("start", None)], order)
        self.assertEqual(["overview"], navigated)

    def test_skill_practice_smart_mode_xp_preview_and_overview_jump(self):
        from src.ui.shell import skill_practice_page

        client = sidecar_client.SidecarClient(self.root)
        navigated = []
        with mock.patch.object(skill_practice_page.SkillPracticePage, "_sidecar_ready", return_value=True):
            page = skill_practice_page.SkillPracticePage(
                parent=self.stack, navigate=navigated.append, client=client
            )
            self.stack.addWidget(page)
            page._on_smart_status(
                {
                    "type": "practice.status",
                    "running": False,
                    "status": {
                        "connected": True,
                        "running": False,
                        "busy": False,
                        "state": "ready",
                        "message": "已读取天赋技能练习数据。",
                        "player": "浮世百态",
                        "potions": 201774,
                        "talents": [{"kind": 6, "name": "疾速"}],
                        "characters": [
                            {
                                "character": 1001,
                                "name": "露比雅",
                                "kind": 6,
                                "skillName": "疾速",
                                "level": 1,
                                "maxLevel": 5,
                                "experience": 0,
                                "previous": 0,
                                "target": 22,
                                "experienceCap": 1949,
                                "maximumExperience": 1949,
                                "remaining": 22,
                                "remainingToTarget": 22,
                                "remainingToCap": 1949,
                                "barValue": 0,
                                "barMax": 22,
                                "perUse": 11,
                                "cost": 30,
                                "full": False,
                                "trainingDataReady": True,
                            }
                        ],
                        "achievements": [],
                        "queue": [
                            {
                                "id": "job1",
                                "kind": 6,
                                "character": 1001,
                                "characterName": "露比雅",
                                "skillName": "疾速",
                                "achievement": False,
                                "continuePastCap": False,
                                "state": "pending",
                                "message": "",
                                "level": 1,
                            }
                        ],
                        "budget": {"potions": 60, "uses": 2, "unknownItems": 0, "shortage": 0},
                    },
                }
            )
            self.assertEqual("当前账号 · 浮世百态", page.smart_account_pill.text())
            self.assertIn("当前等级经验 0 / 22", page.smart_preview_text.text())
            self.assertIn("需再练 2 次", page.smart_preview_text.text())
            self.assertEqual(22, page.smart_xp_bar.maximum())
            page.smart_overflow_toggle.setChecked(True)
            self.assertIn("累计满级经验 0 / 1949", page.smart_preview_text.text())
            self.assertEqual(1949, page.smart_xp_bar.maximum())
            with mock.patch.object(client, "start_practice", return_value={"ok": True}):
                page.smart_start_btn.click()
                self.wait_for(lambda: not page._smart_pending)
            self.assertEqual(["overview"], navigated)


if __name__ == "__main__":
    unittest.main()
