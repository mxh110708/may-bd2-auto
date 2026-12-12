import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication, QTextEdit

from src.ui.shell import clone_flow, data, home


class HomeDuringRunTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_clone_story_and_daily_keep_the_board_without_a_second_log(self):
        page = home.HomePage(mock.Mock(), mock.Mock())
        self.addCleanup(page.close)
        with (
            mock.patch.object(home.run_report, "active", return_value=None),
            mock.patch.object(data, "current_task", return_value=None),
            mock.patch.object(clone_flow, "remote_task") as remote,
            mock.patch.object(home.run_report, "load_run", return_value=None),
            mock.patch.object(clone_flow, "busy_in_clone", return_value=False),
            mock.patch.object(home.problem_report, "recent_log_entries") as read,
        ):
            page.show()
            for status in [
                {"task": "推剧情", "logs": [[1, 120.0, 20, "主线引导", "推剧情"]]},
                {"task": data.DAILY_BATCH, "report": {
                    "label": data.DAILY_BATCH, "current": "跑商",
                    "rows": [{"key": "跑商", "name": "每日跑商", "state": "run"}],
                }},
            ]:
                remote.return_value = clone_flow.RemoteTask(status)
                page.refresh()
                self.app.processEvents()
                self.assertIs(page.board_scroll.widget(), page.board)
                self.assertTrue(page.board.isVisible())
                self.assertIsNone(page.findChild(QTextEdit, "runLogView"))
                remote.return_value = None
                page.refresh()
                self.assertIs(page.board.parentWidget(), page.idle)
                self.assertTrue(page.board.isVisible())
            read.assert_not_called()
