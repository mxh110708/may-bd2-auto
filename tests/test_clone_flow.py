import logging
import unittest
from types import SimpleNamespace
from unittest import mock

from src.ui.shell import actions, clone_flow
from src.utils import clone_desktop, clone_logs, unified_log


class CloneLogRelayTest(unittest.TestCase):
    def setUp(self):
        unified_log.clear()
        self.addCleanup(unified_log.clear)
        self.enterContext(mock.patch.object(clone_logs, "_log_cursors", {}))
        self.enterContext(mock.patch.object(clone_desktop, "in_clone", return_value=False))

    def test_incremental_visual_logs_include_first_and_terminal_entries(self):
        visual = {"pid": 1, "session": 100, "logs": [
            [1, 10.0, logging.INFO, "天赋技能练习开始", "天赋技能练习"],
            [3, 10.2, logging.WARNING, "天赋技能练习进度", "天赋技能练习"],
        ]}
        with (
            mock.patch.object(clone_desktop, "read_status", return_value=visual),
        ):
            self.assertEqual(2, clone_flow.relay_clone_logs())
            self.assertEqual(0, clone_flow.relay_clone_logs())
            visual.update(running=False)
            visual["logs"].append([4, 11.0, logging.INFO, "天赋技能练习结束", "天赋技能练习"])
            self.assertEqual(1, clone_flow.relay_clone_logs())
        entries = unified_log.entries()
        self.assertEqual(["vision"] * 3, [e.category for e in entries])
        self.assertEqual("天赋技能练习 (分身)", entries[0].source)
        self.assertEqual((10.2, logging.WARNING), (entries[1].at, entries[1].level))

    def test_log_identity_round_trip_and_legacy_missing_source(self):
        unified_log.emit(
            "进入关卡", source="塔洛斯教材", category="vision", run_id="s1", starts_run=True
        )
        lines = clone_logs.publish("vision")
        unified_log.clear()
        status = {"pid": 1, "session": 2, "task": "每日跑商", "logs": lines}
        self.assertEqual(1, clone_logs.relay(status, "vision"))
        self.assertEqual(0, clone_logs.relay(status, "vision"))
        entry, = unified_log.entries(run_id="s1")
        self.assertTrue(entry.starts_run)
        self.assertEqual(entry.source, "塔洛斯教材 (分身)")
        status["logs"] = [[lines[0][0] + 1, 10, 20, "无来源"]]
        clone_logs.relay(status, "vision")
        self.assertNotIn("每日跑商", unified_log.entries()[-1].source)

    def test_invalid_entries_neither_emit_nor_consume_sequence(self):
        for invalid in (42, None, "1234", {"1": "bad"}):
            self.assertEqual([], clone_flow.RemoteTask({"logs": invalid}).remote_logs)
            self.assertEqual(0, clone_logs.relay({"logs": invalid}, "vision"))
        status = {"logs": [
            "1234", [1, 1, 20, "开始"], [2, 1, float("inf"), "坏等级"],
            [2, 1, 20, {}], [2, 1, 20, "错误来源", {}], [2, 1, 20, "错误标识", "任务", 1],
            [2.5, 1, 20, "小数序号"], [2, 1, 20, "结束", "任务", "r", False],
            [99, float("inf"), 20, "坏时间"], [100, 1, 20, "坏标记", "任务", "r", "false"],
        ]}
        self.assertEqual(2, clone_logs.relay(status, "vision"))
        self.assertEqual(["开始", "结束"], [e.text for e in unified_log.entries()])
        status["logs"] = [[3, 2, 20, "后续", "任务", "r"]]
        self.assertEqual(1, clone_logs.relay(status, "vision"))
        status["logs"] = [[1, 1, 20, "旧快照", "任务", "r"]]
        self.assertEqual(0, clone_logs.relay(status, "vision"))

    def test_clear_then_replay_only_delivers_new_lines_until_restart(self):
        status = {"pid": 1, "session": 10, "logs": [
            [2, 2, 20, "后", "剧情", "a"], [1, 1, 20, "前", "剧情", "a", True],
        ]}
        with mock.patch.object(clone_desktop, "read_status", return_value=status):
            self.assertEqual(2, clone_flow.relay_clone_logs())
            self.assertEqual(["前", "后"], [e.text for e in unified_log.entries()])
            unified_log.clear()
            self.assertEqual(0, clone_flow.relay_clone_logs())
            status["logs"].append([3, 3, 20, "新", "剧情", "a"])
            self.assertEqual(1, clone_flow.relay_clone_logs())
            status["logs"] = [[1, 4, 20, "重启", "剧情", "b", True]]
            self.assertEqual(0, clone_flow.relay_clone_logs())
            status["session"] = 11
            self.assertEqual(1, clone_flow.relay_clone_logs())
            self.assertEqual(["新", "重启"], [e.text for e in unified_log.entries()])

    def test_malformed_snapshot_cannot_reset_cursor(self):
        status = {"pid": 1, "session": 2, "logs": [[8, 10, 20, "已转发", "任务", "r"]]}
        self.assertEqual(1, clone_logs.relay(status, "vision"))
        bad = {"pid": 2, "session": 3, "logs": [[10, 0, 20, None]]}
        self.assertEqual(0, clone_logs.relay(bad, "vision"))
        self.assertEqual(0, clone_logs.relay(status, "vision"))

    def test_restart_and_legacy_sequence_rollback(self):
        visual = {"pid": 1, "session": 100, "task": "天赋技能练习",
                  "logs": [[9, 10, 20, "旧任务"]]}
        with (
            mock.patch.object(clone_desktop, "read_status", return_value=visual),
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
    def setUp(self):
        self.enterContext(mock.patch("src.utils.clone_guard.conflict", return_value=None))

    def test_outdated_viewer_reports_update_or_busy_without_starting_a_job(self):
        for why, prompt in (("viewer_update", "更新失败"), ("viewer_busy", "任务结束后")):
            with (
                self.subTest(why=why),
                mock.patch.object(clone_desktop, "ready", return_value=True),
                mock.patch.object(clone_flow, "clone_outdated", return_value=False),
                mock.patch.object(clone_desktop, "viewer_running", return_value=False),
                mock.patch.object(clone_flow, "_request_job"),
                mock.patch.object(clone_desktop, "clear_job") as clear,
                mock.patch.object(clone_desktop, "open_viewer", return_value=False),
                mock.patch.object(clone_desktop, "open_failure", {"why": why}),
                mock.patch.object(clone_flow, "message") as message,
            ):
                self.assertFalse(clone_flow.open_clone(object(), SimpleNamespace(name="测试")))
                clear.assert_called_once()
                self.assertIn(prompt, message.call_args.args[1])
                self.assertTrue(message.call_args.kwargs["error"])

    def test_default_visual_start_reuses_a_ready_or_cold_viewer(self):
        task = SimpleNamespace(name="天赋技能练习", enabled=False, config={})
        window = object()
        for ready in (True, False):
            with (
                self.subTest(ready=ready),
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
        from src.ui.shell import (
            gacha_page,
            home,
            map_page,
            skill_practice_page,
            story_page,
            talos_page,
            task_page,
            trade,
        )

        task = SimpleNamespace(name="视觉任务", enabled=False, config={})
        window = object()
        page = SimpleNamespace(
            task=lambda: task,
            _task=lambda: task,
            batch=lambda: task,
            window=lambda: window,
            remote=lambda: None,
            _busy=lambda: False,
            running=lambda: False,
            _ready=lambda: True,
            _has_selection=lambda: True,
            picked=lambda: {2},
            _ticks=lambda: [2],
            refresh=mock.Mock(),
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
            clone_flow._request_job(
                window, SimpleNamespace(name="塔洛斯战术教材", chosen_stages=[2, 4]), None
            )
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
