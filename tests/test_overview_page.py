import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication, QLabel

from src.ui.shell import overview_page as overview
from src.ui.shell import actions, clone_flow, data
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
                labels.extend(label.text() for label in widget.findChildren(QLabel))
        return labels

    def test_idle_queue_and_special_gameplay(self):
        page = self.page()
        self.assertEqual("空闲", page.queue_count.text())
        self.assertIn("当前无运行中或排队任务", self.labels(page.queue_rows))
        labels = self.labels(page.feature_rows)
        for name in ("推剧情", "塔洛斯教材", "无限抽抽乐", "技能练习", "魂之盘", "领地保卫战"):
            self.assertIn(name, labels)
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
        self.assertEqual("进行中 2 · 排队 5", page.queue_count.text())
        labels = self.labels(page.queue_rows)
        self.assertLess(labels.index("跑商"), labels.index("每周跑图"))
        self.assertIn("排队中（桌面分身）", labels)
        self.assertIn("探查", labels)
        self.assertNotIn("已完成", labels)
        self.assertNotIn("完成项", labels)
        feature_labels = self.labels(page.feature_rows)
        i = feature_labels.index("技能练习")
        self.assertEqual("分身运行中", feature_labels[i + 1])

    def test_stop_covers_local_and_remote_targets_in_one_press(self):
        current = SimpleNamespace(name="推剧情", paused=False)
        waiting = SimpleNamespace(name="塔洛斯教材", enabled=True, _start_after_login=True)
        self.current.return_value = current
        self.tasks.return_value = [current, waiting]
        self.job.return_value = {"task": "无限抽抽乐"}
        self.remote.return_value = clone_flow.RemoteTask({"task": "技能练习", "stage": "扫描技能栏"})
        self.client.active_feature.return_value = "fishing"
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
        self.client.send_command.assert_called_once_with("fishing.stop")
        self.assertCountEqual(send.call_args_list, [mock.call("practice", "stop"), mock.call("soul", "pause")])
        refresh.assert_called_once()

    def test_remote_visual_scheduler_shows_clone_mode_and_stage(self):
        self.remote.return_value = clone_flow.RemoteTask({"task": "技能练习", "stage": "扫描快捷技能栏"})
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
