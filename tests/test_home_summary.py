import unittest
from types import SimpleNamespace
from unittest import mock

from src.ui.shell.clone_flow import RemoteTask
from src.ui.shell.home import HomePage


class HomeRemoteLogTest(unittest.TestCase):
    def test_live_panel_accepts_relay_metadata_and_filters_previous_run(self):
        panel = SimpleNamespace(_log_run_key=None, _logs=[], log_panel=mock.Mock())
        task = RemoteTask({"task": "天赋技能练习", "logs": [
            [1, 100.0, 20, "上一次运行", "天赋技能练习"],
            [2, 119.1, 20, "本次启动"],
            [3, 120.2, 20, "本次施放", "天赋技能练习"],
        ]})
        HomePage._update_logs(panel, task, started=120.0)
        HomePage._update_logs(panel, task, started=120.0)
        self.assertEqual(["本次启动", "本次施放"], [text for _, text in panel._logs])
        self.assertEqual(2, panel.log_panel.append_entry.call_count)
