import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication, QLabel

from src.ui.shell import actions, clone_flow, data
from src.ui.shell import overview_page as overview
from src.utils import clone_desktop


class OverviewPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.current = self.enterContext(mock.patch.object(data, "current_task", return_value=None))
        self.tasks = self.enterContext(mock.patch.object(data, "onetime_tasks", return_value=[]))
        self.report = self.enterContext(mock.patch.object(overview.run_report, "active", return_value=None))
        self.remote = self.enterContext(mock.patch.object(clone_flow, "remote_task", return_value=None))
        self.enterContext(mock.patch.object(clone_flow, "busy_in_clone", return_value=False))
        self.plugins = self.enterContext(mock.patch.object(clone_flow, "remote_sidecar_status", return_value=None))
        self.enterContext(mock.patch.object(clone_desktop, "in_clone", return_value=False))
        self.job = self.enterContext(mock.patch.object(clone_desktop, "read_job", return_value=None))
        self.client = mock.Mock()
        self.client.active_feature.return_value = None
        self.client.feature_snapshot.return_value = {}
        self.enterContext(mock.patch.object(overview, "get_sidecar_client", return_value=self.client))

    def page(self):
        page = overview.OverviewPage(mock.Mock())
        self.addCleanup(page.close)
        return page

    @staticmethod
    def labels(layout):
        labels = []
        for i in range(layout.count()):
            widget = layout.itemAt(i).widget()
            if isinstance(widget, QLabel):
                labels.append(widget.text())
            elif widget is not None:
                labels.extend(label.full_text() if isinstance(label, overview.Text) else label.text()
                              for label in widget.findChildren(QLabel))
        return labels

    def test_idle_has_two_empty_lists_without_duplicate_navigation(self):
        page = self.page()
        self.assertEqual("空闲", page.queue_count.text())
        self.assertEqual(["无任务"], self.labels(page.queue_rows))
        self.assertEqual(["无任务"], self.labels(page.running_rows))
        labels = [label.text() for label in page.findChildren(QLabel)]
        self.assertIn("待运行队列", labels)
        self.assertNotIn("专项玩法与扩展插件", labels)
        self.assertNotIn("推剧情", labels)
        self.assertFalse(page.stop_button.isEnabled())

    def test_real_batch_remote_plugin_and_pending_queue(self):
        self.report.return_value = {
            "label": data.DAILY_BATCH, "current": "当前",
            "rows": [
                {"key": "当前", "state": "run"}, {"key": "已完成", "state": "done"},
                {"key": "跑商", "state": "wait"}, {"key": "每周跑图", "state": "wait"},
            ],
        }
        self.job.return_value = {"task": "推剧情"}
        self.tasks.return_value = [SimpleNamespace(name="塔洛斯教材", enabled=True)]
        self.plugins.return_value = {"features": {
            "practice": {"status": {"running": True, "queue": [
                {"skillName": "当前任务", "state": "running"},
                {"skillName": "探查", "state": "pending"},
                {"skillName": "完成项", "state": "completed"},
            ]}}
        }}
        page = self.page()
        self.assertEqual("2 项", page.running_count.text())
        self.assertEqual("5 项", page.queue_count.text())
        labels = self.labels(page.queue_rows)
        self.assertLess(labels.index("跑商"), labels.index("每周跑图"))
        self.assertTrue(any("排队中（桌面分身）" in label for label in labels))
        self.assertIn("探查", labels)
        self.assertNotIn("已完成", labels)
        self.assertNotIn("完成项", labels)
        running = self.labels(page.running_rows)
        self.assertIn("当前", running)
        self.assertNotIn(data.DAILY_BATCH, running)
        self.assertIn("天赋技能练习（扩展）", running)
        self.assertTrue(any("桌面分身" in label for label in running))

    def test_stop_covers_local_and_remote_targets_in_one_press(self):
        current = SimpleNamespace(name="推剧情", paused=False)
        waiting = SimpleNamespace(name="塔洛斯教材", enabled=True, _start_after_login=True)
        self.current.return_value = current
        self.tasks.return_value = [current, waiting]
        self.job.return_value = {"task": "无限抽抽乐"}
        self.remote.return_value = clone_flow.RemoteTask({"task": "天赋技能练习", "stage": "扫描技能栏"})
        self.client.active_feature.return_value = "fishing"
        self.client.feature_snapshot.side_effect = lambda key: {"busy": key == "territory"}
        self.plugins.return_value = {"features": {
            "soul": {"running": True},
            "practice": {"status": {"busy": True}},
        }}
        page = self.page()
        self.assertTrue(page.stop_button.isEnabled())
        with (
            mock.patch.object(actions, "stop") as stop,
            mock.patch.object(actions, "cancel_login_wait") as cancel,
            mock.patch.object(clone_desktop, "clear_job") as clear,
            mock.patch.object(clone_flow, "log_remote_press") as log_press,
            mock.patch.object(clone_flow, "remote_control") as control,
            mock.patch.object(clone_flow, "send_sidecar_in_clone") as send,
            mock.patch.object(page, "refresh") as refresh,
            mock.patch.object(
                overview.threading, "Thread",
                side_effect=lambda *, target, args, **_: SimpleNamespace(start=lambda: target(*args)),
            ),
        ):
            page._stop_active()
        self.assertEqual([mock.call(current), mock.call(waiting)], stop.call_args_list)
        cancel.assert_called_once()
        clear.assert_called_once()
        log_press.assert_called_once_with("stop", "总览")
        control.assert_called_once_with("stop")
        self.assertCountEqual(self.client.send_command.call_args_list, [
            mock.call("fishing.stop"), mock.call("territory.stop"),
        ])
        self.assertCountEqual(send.call_args_list, [mock.call("practice", "stop"), mock.call("soul", "pause")])
        refresh.assert_called_once()

    def test_queues_clone_commands_and_local_practice_jobs(self):
        self.current.return_value = SimpleNamespace(name="推剧情")
        self.remote.return_value = clone_flow.RemoteTask({
            "task": "技能练习", "stage": "等待自动登录完成", "visual_pending": True,
        })
        self.client.feature_snapshot.side_effect = lambda feature: {"status": {
            "queue": [{"skillName": "偷窃", "state": "pending"}],
        }} if feature == "practice" else {}
        with mock.patch.object(clone_desktop, "pending_sidecar_commands",
                               return_value=[{"feature": "fishing", "action": "start"}]):
            page = self.page()
        labels = self.labels(page.queue_rows)
        for title in ("天赋技能练习", "偷窃", overview.FEATURE_TITLES["fishing"]):
            self.assertIn(title, labels)
        self.assertIn("推剧情", self.labels(page.running_rows))

    def test_automatic_daily_queue_can_be_stopped(self):
        with (
            mock.patch.object(overview.autorun, "pending_runs", return_value=[("", "即将自动启动")]),
            mock.patch.object(overview.autorun, "cancel") as cancel,
        ):
            page = self.page()
            self.assertIn(data.DAILY_BATCH, self.labels(page.queue_rows))
            self.assertTrue(page.stop_button.isEnabled())
            page.stop_button.click()
        cancel.assert_called_once()

    def test_trade_settings_from_clone_login_and_batch(self):
        self.remote.return_value = clone_flow.RemoteTask({
            "task": "每日跑商", "visual_pending": True, "stage": "等待自动登录完成",
        })
        page = self.page()
        self.assertFalse(hasattr(page, "goto_home_button"))
        page.queue_rows.itemAt(0).widget().findChild(overview.Button).click()
        page._navigate.assert_called_once_with("trade")
        self.remote.return_value = clone_flow.RemoteTask({
            "task": data.DAILY_BATCH, "stage": "采购", "queued": [data.DAILY_BATCH],
            "report": {"label": data.DAILY_BATCH, "current": "跑商",
                       "rows": [{"key": "跑商", "name": "每日跑商", "state": "run"}]},
        })
        page.refresh()
        self.assertEqual("每日跑商", page.active_name.text())
        self.assertEqual("空闲", page.queue_count.text())
        self.assertIn("每日跑商", self.labels(page.running_rows))
        page.running_rows.itemAt(0).widget().findChild(overview.Button).click()
        self.assertEqual([mock.call("trade")] * 2, page._navigate.call_args_list)

    def test_batch_follows_current_child_and_settings_key(self):
        self.report.return_value = {
            "label": data.DAILY_BATCH, "current": "公会、小屋、酒馆",
            "rows": [{"key": "公会、小屋、酒馆", "state": "run"},
                     {"key": "自动PVP", "name": "镜中之战", "state": "wait"}],
        }
        page = self.page()
        self.assertIn("公会签到", self.labels(page.running_rows))
        self.report.return_value["current"] = "自动PVP"
        page.refresh()
        self.assertIn("镜中之战", self.labels(page.running_rows))
        page.running_rows.itemAt(0).widget().findChild(overview.Button).click()
        page._navigate.assert_called_once_with("task:自动PVP")

    def test_log_focus_isolates_reruns_and_late_messages_and_all_keeps_history(self):
        log = overview.unified_log
        log.clear()
        self.addCleanup(log.clear)
        page = self.page()
        first = log.emit("上轮钓鱼", source="自动钓鱼", category="plugin", run_id="a", starts_run=True)
        second = log.emit("本轮钓鱼", source="自动钓鱼", category="plugin", run_id="b", starts_run=True)
        page._on_entry_added(second)
        page._on_entry_added(first)
        log.emit("上轮延迟到达", source="自动钓鱼", category="plugin", run_id="a")
        log.emit("后台消息")
        self.app.processEvents()
        self.assertIn("本轮钓鱼", page.log_view.toPlainText())
        self.assertEqual("1 条", page.log_count.text())
        page._on_filter_changed("all")
        self.assertEqual("4 条", page.log_count.text())
        page._on_filter_changed("run")
        self.remote.return_value = clone_flow.RemoteTask({"task": "推剧情", "log_run_id": "c"})
        page.refresh()
        self.assertEqual("", page.log_view.toPlainText())
        log.emit("主线引导", source="推剧情 (分身)", category="vision", run_id="c")
        self.app.processEvents()
        self.assertIn("主线引导", page.log_view.toPlainText())
        log.emit("尚未送达", category="vision", run_id="c")
        page._clear_logs()
        self.app.processEvents()
        self.assertEqual("", page.log_view.toPlainText())

    def test_unrelated_traffic_cannot_evict_the_current_run(self):
        log = overview.unified_log
        log.clear()
        self.addCleanup(log.clear)
        page = self.page()
        log.emit("正在推剧情", category="vision", source="推剧情", run_id="story", starts_run=True)
        for index in range(page.MAX_VISIBLE_LINES + 1):
            log.emit(str(index), category="plugin", source="自动钓鱼", run_id="old")
        self.app.processEvents()
        self.assertIn("正在推剧情", page.log_view.toPlainText())
        self.assertEqual("1 条", page.log_count.text())
        page._on_filter_changed("all")
        page._on_filter_changed("run")
        self.assertIn("正在推剧情", page.log_view.toPlainText())

    def test_scheduler_pauses_and_resumes_clone_story(self):
        self.remote.return_value = clone_flow.RemoteTask({"task": "推剧情"})
        page = self.page()
        with mock.patch.object(clone_flow, "remote_control") as control:
            page.pause_button.click()
            self.remote.return_value = clone_flow.RemoteTask({"task": "推剧情", "paused": True})
            page.refresh()
            self.assertIn("继续", page.pause_button.text())
            page.pause_button.click()
        self.assertEqual([mock.call("pause"), mock.call("resume")], control.call_args_list)

    def test_remote_visual_scheduler_shows_clone_mode_and_stage(self):
        self.remote.return_value = clone_flow.RemoteTask({"task": "天赋技能练习", "stage": "扫描快捷技能栏"})
        page = self.page()
        self.assertEqual("桌面分身运行中", page.sched_pill.text())
        self.assertEqual("扫描快捷技能栏", page.active_detail.text())
        self.assertTrue(page.stop_button.isEnabled())


class OverviewNavigationTest(unittest.TestCase):
    def test_unavailable_plugin_link_opens_the_plugin_manager(self):
        from src.ui.shell.install import Shell

        shell = SimpleNamespace(pages={}, navigate=mock.Mock())
        Shell.navigate(shell, "fishing")
        shell.navigate.assert_called_once_with("plugins")
