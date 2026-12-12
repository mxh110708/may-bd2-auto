import unittest
from pathlib import Path

from src.tasks import problem_report
from src.utils import test_run


class TestRunScratchTest(unittest.TestCase):
    """Live 4K 2026-10-10: the suite left made-up problem records in the
    checkout the tool runs from."""

    def test_records_are_isolated_from_live_reports(self):
        self.assertTrue(test_run.active())
        root = problem_report.root().resolve()
        # 仓库内的隔离临时目录也可用，不能落到正式记录目录。
        live = Path.cwd().resolve() / "screenshots" / "problem_report"
        self.assertFalse(root.is_relative_to(live))
        self.assertTrue(test_run.scratch().name.startswith("bd2-tests-"))
        self.assertTrue(root.is_relative_to(test_run.scratch().resolve()))
