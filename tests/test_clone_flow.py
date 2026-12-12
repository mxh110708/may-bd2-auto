import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src.ui.shell import actions, clone_flow
from src.utils import clone_desktop, sidecar_client, unified_log


class CloneLogRelayTest(unittest.TestCase):
    def setUp(self):
        unified_log.clear()
        self.addCleanup(unified_log.clear)
        self.enterContext(mock.patch.object(clone_flow, "_log_cursors", {}))
        self.enterContext(mock.patch.object(clone_desktop, "in_clone", return_value=False))

    def test_incremental_visual_and_plugin_logs_include_first_and_terminal_entries(self):
        visual = {"pid": 1, "session": 100, "logs": [
            [1, 10.0, logging.INFO, "天赋技能练习开始", "天赋技能练习"],
            [2, 10.1, logging.INFO, "  "],
        ]}
        plugin = {"pid": 1, "session": 100, "logs": [
            [3, 10.2, logging.WARNING, "角色状态已刷新", "天赋技能练习（扩展）"],
        ]}
        with (
            mock.patch.object(clone_desktop, "read_status", return_value=visual),
            mock.patch.object(clone_flow, "remote_sidecar_status", return_value=plugin),
        ):
            self.assertEqual(2, clone_flow.relay_clone_logs())
            self.assertEqual(0, clone_flow.relay_clone_logs())
            visual.update(running=False)
            visual["logs"].append([4, 11.0, logging.INFO, "天赋技能练习结束", "天赋技能练习"])
            self.assertEqual(1, clone_flow.relay_clone_logs())
        entries = unified_log.entries()
        self.assertEqual(["vision", "plugin", "vision"], [e.category for e in entries])
        self.assertEqual("天赋技能练习 (分身)", entries[0].source)
        self.assertEqual((10.2, logging.WARNING), (entries[1].at, entries[1].level))

    def test_log_identity_round_trip_and_legacy_missing_source(self):
        unified_log.emit("进入关卡", source="魂之盘", category="plugin", run_id="s1", starts_run=True)
        lines = clone_flow._published_logs("plugin")
        unified_log.clear()
        status = {"pid": 1, "session": 2, "task": "自动钓鱼", "logs": lines}
        self.assertEqual(1, clone_flow._relay_logs(status, "plugin"))
        self.assertEqual(0, clone_flow._relay_logs(status, "plugin"))
        entry, = unified_log.entries(run_id="s1")
        self.assertTrue(entry.starts_run)
        self.assertEqual(entry.source, "魂之盘 (分身)")
        status["logs"] = [[lines[0][0] + 1, 10, 20, "无来源"]]
        clone_flow._relay_logs(status, "plugin")
        self.assertNotIn("自动钓鱼", unified_log.entries()[-1].source)

    def test_restart_and_legacy_sequence_rollback(self):
        visual = {"pid": 1, "session": 100, "task": "天赋技能练习",
                  "logs": [[9, 10, 20, "旧任务"]]}
        with (
            mock.patch.object(clone_desktop, "read_status", return_value=visual),
            mock.patch.object(clone_flow, "remote_sidecar_status", return_value=None),
        ):
            self.assertEqual(1, clone_flow.relay_clone_logs())
            visual.update(logs=[[1, 11, 20, "序号回退"]])
            self.assertEqual(1, clone_flow.relay_clone_logs())
            visual.update(session=101, logs=[[1, 12, 20, "新会话"]])
            self.assertEqual(1, clone_flow.relay_clone_logs())
            visual.update(pid=2, logs=[[1, 13, 20, "新进程"]])
            self.assertEqual(1, clone_flow.relay_clone_logs())
            self.assertEqual(0, clone_flow.relay_clone_logs())


class CloneStartRoutingTest(unittest.TestCase):
    def test_default_visual_start_reuses_a_ready_or_cold_viewer(self):
        task = SimpleNamespace(name="天赋技能练习", enabled=False, config={})
        window = object()
        for ready in (True, False):
            with (
                self.subTest(ready=ready),
                mock.patch.object(actions, "_sidecar_busy", return_value=False),
                mock.patch.object(actions.data, "busy", return_value=False),
                mock.patch.object(actions, "wake_login"),
                mock.patch.object(actions, "notify_started") as notify,
                mock.patch.object(clone_flow, "busy_in_clone", return_value=False),
                mock.patch.object(clone_flow, "restart_outdated_clone", return_value=False),
                mock.patch.object(clone_flow, "hand_to_clone", return_value=ready) as hand,
                mock.patch.object(clone_flow, "clone_viewer_open", return_value=True),
                mock.patch.object(clone_flow, "open_clone", return_value=True) as open_clone,
                mock.patch.object(clone_flow, "end_idle_clone") as end,
            ):
                self.assertTrue(actions.start(task, window))
                hand.assert_called_once_with(window, task, None)
                end.assert_not_called()
                if ready:
                    notify.assert_called_once()
                    open_clone.assert_not_called()
                else:
                    open_clone.assert_called_once_with(window, task, None)

    def test_visual_page_buttons_all_hand_off_to_the_free_clone(self):
        from src.ui.shell import gacha_page, home, map_page, skill_practice_page
        from src.ui.shell import story_page, talos_page, task_page, trade

        task = SimpleNamespace(name="视觉任务", enabled=False, config={})
        window = object()
        page = SimpleNamespace(
            task=lambda: task, _task=lambda: task, batch=lambda: task, window=lambda: window,
            remote=lambda: None, _busy=lambda: False, running=lambda: False, _ready=lambda: True,
            _has_selection=lambda: True, picked=lambda: {2}, _ticks=lambda: [2], refresh=mock.Mock(),
        )
        calls = (
            (home.HomePage._start_batch, ("一键完成日常", True)),
            (task_page.TaskPage._start_one, (task,)),
            (task_page.TaskPage._start_batch, ()),
            (map_page.MapPage._start, ()),
            (trade.TradePage._start, ()),
            (story_page.StoryPage.toggle, ()),
            (talos_page.TalosPage.start, ()),
            (gacha_page.GachaPage.toggle, ()),
            (skill_practice_page.SkillPracticePage._start, ()),
        )
        with (
            mock.patch.object(actions, "_sidecar_busy", return_value=False),
            mock.patch.object(actions.data, "busy", return_value=False),
            mock.patch.object(actions.data, "task_by_name", return_value=task),
            mock.patch.object(actions, "wake_login"),
            mock.patch.object(actions, "notify_started") as notify,
            mock.patch.object(clone_flow, "busy_in_clone", return_value=False),
            mock.patch.object(clone_flow, "restart_outdated_clone", return_value=False),
            mock.patch.object(clone_flow, "hand_to_clone", return_value=True) as hand,
            mock.patch.object(clone_flow, "end_idle_clone") as end,
            mock.patch.object(story_page, "confirm_start", return_value=True),
        ):
            for method, args in calls:
                with self.subTest(method=method.__qualname__):
                    hand.reset_mock()
                    method(page, *args)
                    hand.assert_called_once()
                    self.assertEqual((window, task), hand.call_args.args[:2])
        self.assertEqual(len(calls), notify.call_count)
        end.assert_not_called()

    def test_handoff_preserves_talos_stage_selection_and_batch_subset(self):
        from src.utils import scheduled_start

        window = object()
        self.enterContext(mock.patch.object(scheduled_start, "_run_tasks", ["快速狩猎"]))
        with mock.patch.object(clone_desktop, "request_job") as request:
            clone_flow._request_job(window, SimpleNamespace(name="塔洛斯战术教材", chosen_stages=[2, 4]), None)
            clone_flow._request_job(window, SimpleNamespace(name="一键完成日常"), "all")
        self.assertEqual([
            mock.call("塔洛斯战术教材", None, stages=[2, 4]),
            mock.call("一键完成日常", "all", tasks=["快速狩猎"]),
        ], request.call_args_list)
        self.assertIsNone(scheduled_start.pending_run_tasks())

    def test_open_clone_notifies_when_a_running_tool_accepts_task(self):
        with (
            mock.patch.object(clone_desktop, "ready", return_value=True),
            mock.patch.object(clone_desktop, "viewer_running", return_value=True),
            mock.patch.object(clone_flow, "clone_outdated", return_value=False),
            mock.patch.object(clone_flow, "hand_to_clone", return_value=True),
            mock.patch.object(actions, "notify_started") as notify,
        ):
            self.assertTrue(clone_flow.open_clone(None, SimpleNamespace(name="天赋技能练习")))
        notify.assert_called_once()

    def test_remote_sidecar_execution_notifies_and_control_commands_do_not(self):
        with (
            mock.patch.object(clone_desktop, "in_clone", return_value=False),
            mock.patch.object(clone_desktop, "send_sidecar_command") as send,
            mock.patch.object(actions, "notify_started") as notify,
        ):
            for action in ("read", "connect", "refresh", "start", "optimize", "write", "preview",
                           "stop", "pause", "save"):
                self.assertTrue(clone_flow.send_sidecar_in_clone("lastnight", action))
        self.assertEqual(10, send.call_count)
        self.assertEqual(7, notify.call_count)

    def test_sidecar_uses_ready_viewer_or_wakes_it_with_payload(self):
        window = object()
        payload = {"settings": {"minutes": 6}}
        for ready in (True, False):
            with (
                self.subTest(ready=ready),
                mock.patch.object(clone_flow, "clone_tool_active", return_value=ready),
                mock.patch.object(clone_flow, "clone_viewer_open", return_value=True),
                mock.patch.object(clone_flow, "send_sidecar_in_clone") as send,
                mock.patch.object(clone_flow, "start_sidecar_in_clone") as start,
            ):
                self.assertTrue(clone_flow.route_sidecar_operation(window, "lastnight", "read", payload))
                if ready:
                    send.assert_called_once_with("lastnight", "read", payload)
                    start.assert_not_called()
                else:
                    start.assert_called_once_with(window, "lastnight", "read", payload)
                    send.assert_not_called()


class CloneSidecarTest(unittest.TestCase):
    def test_practice_commands_and_status(self):
        client = mock.Mock()
        client.feature_snapshot.side_effect = lambda key: {"status": {"kind": key}}
        jobs = [{"kind": 1}]
        spawn = lambda *, target, **kwargs: SimpleNamespace(start=target)
        with (
            mock.patch.object(sidecar_client, "loaded_sidecar_client", return_value=client),
            mock.patch.object(sidecar_client, "get_sidecar_client", return_value=client),
            mock.patch.object(clone_flow.threading, "Thread", side_effect=spawn),
            mock.patch.object(clone_desktop, "write_sidecar_status") as publish,
        ):
            for action in ("refresh", "queue", "start", "stop"):
                clone_flow._dispatch_sidecar_command(
                    {"feature": "practice", "action": action, "payload": {"jobs": jobs}}
                )
            clone_flow._publish_sidecar_status()
        client.refresh_practice.assert_called_once()
        client.stop_practice.assert_called_once()
        self.assertIn(mock.call.set_practice_queue(jobs), client.mock_calls)
        self.assertIn(mock.call.start_practice(), client.mock_calls)
        self.assertEqual("practice", publish.call_args.args[0]["features"]["practice"]["status"]["kind"])

    def test_multiple_stop_commands_survive_until_clone_consumes_them(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(
            clone_desktop, "SIDECAR_CMD_FILE", Path(folder) / "sidecar.json"
        ):
            clone_desktop.send_sidecar_command("soul", "pause")
            clone_desktop.send_sidecar_command("practice", "stop")
            self.assertEqual("soul", clone_desktop.take_sidecar_command()["feature"])
            self.assertEqual("practice", clone_desktop.take_sidecar_command()["feature"])
            self.assertIsNone(clone_desktop.take_sidecar_command())
