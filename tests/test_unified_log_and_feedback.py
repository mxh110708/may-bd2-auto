import json
import logging
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication

from src.tasks import problem_report
from src.ui.shell import problem_image
from src.ui.shell.problem_page import ProblemPage
from src.utils import sidecar_client, unified_log


class UnifiedLogTests(unittest.TestCase):
    def setUp(self):
        unified_log.clear()
        self.addCleanup(unified_log.clear)

    def test_filters_subscription_and_cursor_survive_clear(self):
        received = []
        unsubscribe = unified_log.subscribe(received.append)
        self.addCleanup(unsubscribe)
        self.addCleanup(unified_log.subscribe(mock.Mock(side_effect=ValueError)))
        first = unified_log.emit("启动", at=0)
        second = unified_log.emit("警告", level=logging.WARNING, source="钓鱼", category="plugin")
        third = unified_log.emit("施放", source="天赋技能练习", category="vision")
        self.assertIsNone(unified_log.emit(" \n "))
        self.assertEqual(first.at, 0)
        self.assertEqual(received, [first, second, third])
        self.assertEqual(unified_log.entries(after_seq=first.seq, category="plugin", min_level=logging.WARNING), [second])
        self.assertEqual(unified_log.entries(limit=1), [third])
        self.assertEqual(unified_log.entries(limit=0), [])
        unsubscribe()
        unified_log.clear()
        newer = unified_log.emit("清空后")
        self.assertEqual(unified_log.entries(after_seq=third.seq), [newer])
        self.assertEqual(received, [first, second, third])

    def test_traceback_preserves_final_exception_summary_in_unified_log(self):
        raw = (
            "BaseBD2Task:天赋技能练习 exception stopped: Traceback (most recent call last):\n"
            "  File \"detector.py\", line 42, in scan\n"
            "    detect_icons()\n\n"
            "AttributeError: template is missing\n\n"
        )
        expected = "天赋技能练习 exception stopped: AttributeError: template is missing"
        self.assertEqual(problem_report._clean(raw), expected)
        ring = problem_report._Ring()
        ring.emit(logging.LogRecord("src.tasks.SkillPracticeTask", logging.ERROR, __file__, 1, raw, (), None))
        self.assertEqual(unified_log.entries()[-1].text, expected)

    def test_threaded_emit_keeps_a_bounded_ordered_ring(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            items = list(pool.map(lambda index: unified_log.emit(str(index)), range(1600)))
        entries = unified_log.entries(limit=2000)
        self.assertEqual(len(entries), unified_log.MAX_ENTRIES)
        self.assertEqual(entries, sorted(items, key=lambda entry: entry.seq)[-unified_log.MAX_ENTRIES:])
        self.assertEqual(len({item.seq for item in items}), 1600)

    def test_report_ring_bridges_cleaned_info_and_infers_source(self):
        ring = problem_report._Ring()
        here = __file__
        executor = SimpleNamespace(current_task=None)
        with mock.patch.object(problem_report, "_live_executor", return_value=executor):
            ring.emit(logging.LogRecord("ok", logging.DEBUG, here, 1, "debug", (), None))
            ring.emit(logging.LogRecord("ok", logging.INFO, here, 1, "  ", (), None))
            ring.emit(logging.LogRecord("ok", logging.INFO, here, 1, "Tool:初始状态\n细节", (), None))
            ring.emit(logging.LogRecord("src.tasks.sample", logging.INFO, here, 1, "任务日志", (), None))
            executor.current_task = SimpleNamespace(name="天赋技能练习")
            with mock.patch.object(problem_report, "_current", {
                "label": executor.current_task.name, "thread": threading.get_ident(), "started": 0,
            }):
                ring.emit(logging.LogRecord("ok", logging.WARNING, here, 1, r"Task:读到 C:\Users\private-name\files", (), None))
            ring.emit(logging.LogRecord("ok", logging.INFO, here, 1, "Task:info_set 内容", (), None))
        system, vision, active = unified_log.entries()
        self.assertEqual((system.category, system.source, system.text), ("system", "系统", "初始状态"))
        self.assertEqual((vision.category, vision.source), ("vision", "sample"))
        self.assertEqual((active.category, active.source, active.level), ("vision", "天赋技能练习", logging.WARNING))
        self.assertIn(r"Users\<用户>", active.text)
        self.assertNotIn("private-name", active.text)


class ExternalFeedbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(folder)
        self.enterContext(mock.patch.object(problem_report, "_root_override", folder))
        self.enterContext(mock.patch.object(problem_report, "environment", return_value={"version": "1.2.3"}))
        self.enterContext(mock.patch.object(sidecar_client, "_read_game_window", return_value=None))
        unified_log.clear()
        self.addCleanup(unified_log.clear)

    def test_visual_child_and_background_threads_do_not_share_attribution(self):
        parent = SimpleNamespace(name="一键完成日常")
        child = SimpleNamespace(name="每日跑商")
        ring = problem_report._Ring()

        def line(message):
            ring.emit(logging.LogRecord("ok", logging.INFO, __file__, 1, message, (), None))

        with (
            mock.patch.object(problem_report, "_ring", ring),
            mock.patch.object(problem_report, "_attach"),
            mock.patch.object(problem_report, "_live_executor", return_value=SimpleNamespace(current_task=parent)),
            problem_report.run_scope(parent),
        ):
            active = problem_report.active_log_id()
            with problem_report.run_scope(child):
                line("准备采购")
                problem_report.note_stage(child, "出售")
                problem_report.note_stage(child, "出售")
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pool.submit(line, "后台检查").result()
            line("收尾")
        entries = unified_log.entries(run_id=active)
        self.assertTrue(active)
        self.assertEqual([e.source for e in entries],
                         [parent.name, child.name, child.name, parent.name, parent.name])
        self.assertEqual([e.text for e in entries], ["开始执行", "准备采购", "出售", "收尾", "全部完成"])
        self.assertEqual([e.text for e in unified_log.entries(run_id="")], ["后台检查"])
        self.assertFalse(problem_report.active_log_id())

    def test_plugin_identity_survives_switches_unscoped_errors_and_duplicate_text(self):
        client, process = self.sidecar()
        first = client._begin_run("fishing", "start")
        first.process = process
        client._receive(process, {"type": "fishing.status", "running": True,
                                  "status": {"reason": "钓鱼中", "lastAction": "Hook", "catches": 2}})
        client._receive(process, {"type": "fishing.status", "running": False, "status": {"reason": "已停止"}})
        second = client._begin_run("soul", "start", {"resume": True})
        second.process = process
        self.assertNotEqual(first.run_id, second.run_id)
        client._receive(process, {"type": "log", "feature": "fishing", "message": "等待连接"})
        client._receive(process, {"type": "log", "feature": "soul", "message": "等待连接"})
        client._receive(process, {"type": "error", "message": "未指定来源"})
        self.assertIs(client._runs["soul"], second)
        self.assertEqual(unified_log.entries()[-1].source, "增强扩展引擎")
        self.assertTrue(any("提竿" in e.text and "已钓获 2" in e.text for e in unified_log.entries(run_id=first.run_id)))
        client._receive(process, {"type": "soul.state", "status": {"message": "历史状态"}})
        client._receive(process, {"type": "soul.status", "running": True, "status": {
            "state": "battling", "dungeons": [11, 12, 13, 14, 15], "dungeon": 11, "wave": 3, "waveCount": 5,
        }})
        self.assertEqual([e.text for e in unified_log.entries(run_id=second.run_id)],
                         ["操作：继续当前进度", "等待连接", "第 1 关 · 3/5 波 · 正在战斗"])
        self.assertEqual(client.feature_snapshot("soul")["log_run_id"], second.run_id)

    def test_external_run_schema_redaction_and_feedback_page(self):
        at = time.time()
        private_path = r"C:\Users\private-name\Documents\example"
        with mock.patch.object(problem_report, "_prune", wraps=problem_report._prune) as prune:
            path = problem_report.record_external_run(
                "领地布局", "error", reason=f"无法读取 {private_path}",
                logs=[(at, logging.ERROR, f"文件 {private_path}")],
                steps=[(at, f"打开 {private_path}")], reads=[(at, "输入来源", private_path)],
                started=at - 1, finished=at,
            )
        prune.assert_called_once_with()
        self.assertEqual(path.parent, self.root / problem_report._day_key(at))
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["started"], at - 1)
        self.assertEqual(data["finished"], at)
        self.assertEqual(data["problem"]["task"], "领地布局")
        self.assertEqual(data["env"], {"version": "1.2.3"})
        self.assertEqual(data["full_log"], data["log_file"])
        self.assertTrue((path.parent / data["log_file"]).is_file())
        self.assertTrue(data["log_file"].endswith(".log"))
        self.assertNotIn("private-name", json.dumps(data, ensure_ascii=False))

        page = ProblemPage()
        self.addCleanup(page.close)
        page.refresh()
        self.assertEqual(len(page._rows), 1)
        record, = page._records
        self.assertEqual(record["path"], str(path))
        self.assertFalse(problem_image.render(record).isNull())
        full_log = problem_image.full_log_text(record)
        self.assertIn("输入来源", full_log)
        self.assertIn("打开", full_log)
        self.assertIn("无法读取", full_log)
        self.assertNotIn("private-name", full_log)

    def test_external_records_allow_same_finish_time_and_successful_steps(self):
        at = time.time()
        first = problem_report.record_external_run("钓鱼", "done", steps=[(at, "连接完成")], finished=at)
        second = problem_report.record_external_run("领地", "done", finished=at)
        self.assertNotEqual(first, second)
        records = {record["label"]: record for record in problem_report.records()}
        self.assertIsNone(records["钓鱼"]["problem"])
        self.assertEqual(problem_report.steps_of(records["钓鱼"])[0]["text"], "连接完成")

    def sidecar(self):
        client = sidecar_client.SidecarClient(self.root)
        process = sidecar_client._Process(SimpleNamespace(poll=lambda: None, stdin=mock.Mock()))
        process.ready.set_result({"type": "ready"})
        client._process = process
        return client, process

    def test_sidecar_completes_each_feature_and_deduplicates_status_and_log(self):
        client, process = self.sidecar()
        commands = {
            "soul": "start", "lastnight": "read", "fishing": "connect", "territory": "start",
            "territorydefense": "start", "practice": "refresh", "territory.layout": "preview",
        }
        for feature, action in commands.items():
            with self.subTest(feature=feature):
                text = f"{feature} 正在执行"
                status = {"type": f"{feature}.status", "status": {"message": text, "busy": True}, "running": True}
                finished = {"type": f"{feature}.status", "status": {"message": f"{feature} 完成"}, "running": False}

                def request(*_):
                    client._receive(process, status)
                    client._receive(process, status)
                    client._receive(process, {"type": "log", "level": "info", "feature": feature, "message": text})
                    client._receive(process, finished)
                    client._receive(process, finished)
                    return {"type": "ack", "ok": True}

                with mock.patch.object(client, "_request", side_effect=request):
                    client.send_command(f"{feature}.{action}")
                matching = [entry for entry in unified_log.entries(category="plugin") if entry.text == text]
                self.assertEqual(len(matching), 1)
                self.assertEqual(matching[0].source, sidecar_client._LOG_TITLES[feature])

        records = problem_report.records()
        self.assertEqual(len(records), len(commands))
        self.assertEqual({record["label"] for record in records}, set(sidecar_client._LOG_TITLES.values()))
        self.assertTrue(all(record["ended"] == "done" and len(record["steps"]) == 3 for record in records))

    def test_soul_actions_and_status_use_chinese_and_explicit_log_feature_wins(self):
        client, process = self.sidecar()

        def request(*_):
            for state, running in (("connecting", True), ("planning", True), ("complete", False)):
                client._receive(process, {"type": "soul.status", "status": {"state": state}, "running": running})
                client._receive(process, {"type": "log", "feature": "soul", "message": state})
            return {"type": "ack", "ok": True}

        with mock.patch.object(sidecar_client, "_check_ok_script_idle"), mock.patch.object(client, "_request", side_effect=request):
            for resume, label in ((True, "继续当前进度"), (False, "重新开始五关")):
                unified_log.clear()
                client.start_soul(resume=resume)
                self.assertEqual(
                    [entry.text for entry in unified_log.entries(category="plugin")],
                    [f"操作：{label}", "正在连接游戏", "正在计算阵容", "已完成"],
                )
        client._receive(process, {"type": "log", "level": "warn", "feature": "fishing", "message": "连接已断开"})
        self.assertEqual(unified_log.entries()[-1].source, sidecar_client.FEATURE_TITLES["fishing"])

    def test_sidecar_error_response_and_rpc_timeout_record_the_calling_feature(self):
        client, process = self.sidecar()
        written = threading.Event()
        process.child.stdin.flush.side_effect = written.set
        with ThreadPoolExecutor(max_workers=1) as pool:
            call = pool.submit(client.send_command, "territory.layout.load_file", timeout=2)
            self.assertTrue(written.wait(1))
            request = json.loads(process.child.stdin.write.call_args.args[0])
            client._receive(process, {"type": "error", "message": "布局读取失败", "id": request["id"]})
            with self.assertRaisesRegex(RuntimeError, "布局读取失败"):
                call.result(timeout=2)
        with self.assertRaisesRegex(TimeoutError, "等待扩展引擎响应超时"):
            client.send_command("fishing.connect", timeout=0.001)

        records = {record["label"]: record for record in problem_report.records()}
        for feature, reason in (("territory.layout", "布局读取失败"), ("fishing", "等待扩展引擎响应超时")):
            record = records[sidecar_client._LOG_TITLES[feature]]
            self.assertEqual(record["ended"], "error")
            self.assertEqual(record["problem"]["note"], reason)
            self.assertIn(reason, problem_image.full_log_text(record))

    def test_startup_timeout_stop_and_unsolicited_error_end_runs(self):
        client, process = self.sidecar()
        with (
            mock.patch.object(sidecar_client, "_check_ok_script_idle"),
            mock.patch.object(client, "ensure_started", side_effect=TimeoutError("等待扩展引擎启动超时")),
            mock.patch.object(client, "shutdown"),
        ):
            with self.assertRaisesRegex(TimeoutError, "启动超时"):
                client.connect_territorydefense()

        def start(*_):
            client._receive(process, {"type": "soul.status", "status": {"state": "running"}, "running": True})
            return {"type": "ack", "ok": True}

        with mock.patch.object(client, "_request", side_effect=start):
            client.send_command("soul.start")
        client._receive(process, {"type": "error", "code": "soul_run_failed", "message": "魂之盘运行失败"})
        client._receive(process, {"type": "log", "feature": "soul", "level": "error", "message": "魂之盘运行失败"})
        self.assertEqual(sum(entry.text == "魂之盘运行失败" for entry in unified_log.entries()), 1)

        def stop(*_):
            client._receive(process, {"type": "practice.status", "status": {"state": "stopped"}, "running": False})
            return {"type": "ack", "ok": True}

        with mock.patch.object(client, "_request", side_effect=stop):
            client.stop_practice()
        records = {record["label"]: record for record in problem_report.records()}
        self.assertEqual(records[sidecar_client._LOG_TITLES["soul"]]["ended"], "error")
        self.assertEqual(records[sidecar_client._LOG_TITLES["practice"]]["ended"], "stopped")
        self.assertIn("启动超时", records[sidecar_client._LOG_TITLES["territorydefense"]]["problem"]["note"])

    def test_sidecar_records_disconnect_after_successful_connection(self):
        client, process = self.sidecar()

        def connect(*_):
            client._receive(process, {
                "type": "fishing.status", "status": {"connected": True, "reason": "已连接"}, "running": False,
            })
            return {"type": "ack", "ok": True}

        with mock.patch.object(client, "_request", side_effect=connect):
            client.send_command("fishing.connect")
        disconnected = {
            "type": "fishing.status", "status": {"connected": False, "reason": "游戏连接已断开"}, "running": False,
        }
        client._receive(process, disconnected)
        client._receive(process, disconnected)
        records = problem_report.records()
        self.assertEqual([record["ended"] for record in records], ["error", "done"])
        self.assertEqual(records[0]["problem"]["note"], "游戏连接已断开")

    def test_sidecar_exit_flushes_an_active_run_once(self):
        client, process = self.sidecar()

        def start(*_):
            client._receive(process, {
                "type": "territory.status", "status": {"running": True, "reason": "采集中"}, "running": True,
            })
            return {"type": "ack", "ok": True}

        with mock.patch.object(client, "_request", side_effect=start):
            client.send_command("territory.start")
        client._finish(process, 2)
        client._finish(process, 2)
        record, = problem_report.records()
        self.assertEqual(record["ended"], "error")
        self.assertIn("退出代码 2", record["problem"]["note"])
        self.assertIn("采集中", problem_image.full_log_text(record))
