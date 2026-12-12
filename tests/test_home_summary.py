import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication, QSplitter, QTextEdit

from src.ui.shell import clone_flow, data, home


class HomeDuringRunTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_login_wait_keeps_today_and_blocks_a_second_start(self):
        page = home.HomePage(mock.Mock(), mock.Mock())
        self.addCleanup(page.close)
        with (
            mock.patch.object(data, "busy", return_value=False),
            mock.patch.object(data, "waiting_for_login", return_value=True),
            mock.patch.object(home.run_report, "active", return_value=None),
        ):
            page.show()
            page.refresh()
            self.assertEqual(page.title.text(), "今天")
            self.assertTrue(page.hero.isVisible())
            self.assertIs(page.board.parentWidget(), page.idle)
            self.assertFalse(page.start_clone.isEnabled())
            self.assertFalse(page.start_all.isEnabled())

    def test_clone_story_and_daily_keep_the_board_without_a_second_log(self):
        page = home.HomePage(mock.Mock(), mock.Mock())
        self.addCleanup(page.close)
        with (
            mock.patch.object(home.run_report, "active", return_value=None) as active,
            mock.patch.object(data, "current_task", return_value=None) as current,
            mock.patch.object(clone_flow, "remote_task") as remote,
            mock.patch.object(home.run_report, "load_run", return_value=None),
            mock.patch.object(
                clone_flow, "busy_in_clone", side_effect=lambda: remote.return_value is not None
            ),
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
                for local in (False, True):
                    for paused in (False, True):
                        with self.subTest(task=status["task"], local=local, paused=paused):
                            task = clone_flow.RemoteTask(dict(status, paused=paused))
                            remote.return_value = None if local else task
                            current.return_value = task if local else None
                            active.return_value = status.get("report") if local else None
                            page.refresh()
                            self.app.processEvents()
                            self.assertEqual(page.title.text(), "今天")
                            self.assertIs(page.board.parentWidget(), page.idle)
                            for widget in (
                                page.board,
                                page.hero,
                                page.map_card,
                                page.schedule_card,
                                page.legend,
                            ):
                                self.assertTrue(widget.isVisible())
                            self.assertFalse(page.start_all.isEnabled())
                            self.assertFalse(page.start_clone.isEnabled())
                            self.assertIsNone(page.findChild(QSplitter))
                            self.assertIsNone(page.findChild(QTextEdit, "runLogView"))
                    remote.return_value = current.return_value = active.return_value = None
                    page.refresh()
                    self.assertTrue(page.hero.isVisible())
                    self.assertFalse(page.summary.isVisible())
            read.assert_not_called()
