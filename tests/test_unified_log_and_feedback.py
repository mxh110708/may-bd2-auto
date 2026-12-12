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
from src.utils import unified_log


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
        second = unified_log.emit("警告", level=logging.WARNING, source="推剧情", category="system")
        third = unified_log.emit("施放", source="天赋技能练习", category="vision")
        self.assertIsNone(unified_log.emit(" \n "))
        self.assertEqual(first.at, 0)
        self.assertEqual(received, [first, second, third])
        self.assertEqual(
            unified_log.entries(after_seq=first.seq, category="system", min_level=logging.WARNING),
            [second],
        )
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
        ring.emit(
            logging.LogRecord(
                "src.tasks.SkillPracticeTask", logging.ERROR, __file__, 1, raw, (), None
            )
        )
        self.assertEqual(unified_log.entries()[-1].text, expected)

    def test_threaded_emit_keeps_a_bounded_ordered_ring(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            items = list(pool.map(lambda index: unified_log.emit(str(index)), range(1600)))
        entries = unified_log.entries(limit=2000)
        self.assertEqual(len(entries), unified_log.MAX_ENTRIES)
        self.assertEqual(
            entries, sorted(items, key=lambda entry: entry.seq)[-unified_log.MAX_ENTRIES :]
        )
        self.assertEqual(len({item.seq for item in items}), 1600)

    def test_report_ring_bridges_cleaned_info_and_infers_source(self):
        ring = problem_report._Ring()
        here = __file__
        executor = SimpleNamespace(current_task=None)
        with mock.patch.object(problem_report, "_live_executor", return_value=executor):
            ring.emit(logging.LogRecord("ok", logging.DEBUG, here, 1, "debug", (), None))
            ring.emit(logging.LogRecord("ok", logging.INFO, here, 1, "  ", (), None))
            ring.emit(
                logging.LogRecord("ok", logging.INFO, here, 1, "Tool:初始状态\n细节", (), None)
            )
            ring.emit(
                logging.LogRecord("src.tasks.sample", logging.INFO, here, 1, "任务日志", (), None)
            )
            executor.current_task = SimpleNamespace(name="天赋技能练习")
            with mock.patch.object(problem_report, "_current", {
                "label": executor.current_task.name, "thread": threading.get_ident(), "started": 0,
            }):
                ring.emit(
                    logging.LogRecord(
                        "ok",
                        logging.WARNING,
                        here,
                        1,
                        r"Task:读到 C:\Users\private-name\files",
                        (),
                        None,
                    )
                )
            ring.emit(
                logging.LogRecord("ok", logging.INFO, here, 1, "Task:info_set 内容", (), None)
            )
        system, vision, active = unified_log.entries()
        self.assertEqual(
            (system.category, system.source, system.text), ("system", "系统", "初始状态")
        )
        self.assertEqual((vision.category, vision.source), ("vision", "sample"))
        self.assertEqual(
            (active.category, active.source, active.level),
            ("vision", "天赋技能练习", logging.WARNING),
        )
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
        self.enterContext(
            mock.patch.object(problem_report, "environment", return_value={"version": "1.2.3"})
        )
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
            mock.patch.object(
                problem_report, "_live_executor", return_value=SimpleNamespace(current_task=parent)
            ),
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
        self.assertEqual(
            [e.text for e in entries], ["开始执行", "准备采购", "出售", "收尾", "全部完成"]
        )
        self.assertEqual([e.text for e in unified_log.entries(run_id="")], ["后台检查"])
        self.assertFalse(problem_report.active_log_id())

    def test_external_run_schema_redaction_and_feedback_page(self):
        at = time.time()
        private_path = r"C:\Users\private-name\Documents\example"
        with mock.patch.object(problem_report, "_prune", wraps=problem_report._prune) as prune:
            path = problem_report.record_external_run(
                "每周跑图", "error", reason=f"无法读取 {private_path}",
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
        self.assertEqual(data["problem"]["task"], "每周跑图")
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
        first = problem_report.record_external_run(
            "推剧情", "done", steps=[(at, "连接完成")], finished=at
        )
        second = problem_report.record_external_run("每日跑商", "done", finished=at)
        self.assertNotEqual(first, second)
        records = {record["label"]: record for record in problem_report.records()}
        self.assertIsNone(records["推剧情"]["problem"])
        self.assertEqual(problem_report.steps_of(records["推剧情"])[0]["text"], "连接完成")
