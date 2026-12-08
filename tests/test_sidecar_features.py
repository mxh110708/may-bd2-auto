import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from src.ui.shell import actions, clone_flow
from src.ui.shell.lastnight_page import LastNightPage
from src.ui.shell.skill_practice_page import SkillPracticePage
from src.utils import clone_desktop


class SidecarFeatureStartTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.client = mock.Mock()
        self.client.subscribe.return_value = lambda: None
        self.client.feature_snapshot.return_value = {
            "status": {"state": "ready"},
            "settings": {"minutes": 5, "threads": 0, "intensity": "balanced"},
        }
        self.client.practice_snapshot.return_value = {"type": "practice.state", "status": {}}
        self.navigate = mock.Mock()
        self.enterContext(mock.patch.object(clone_desktop, "in_clone", return_value=False))
        self.enterContext(mock.patch.object(clone_flow, "remote_sidecar_snapshot", return_value=None))

    def lastnight(self):
        page = LastNightPage(client=self.client)
        page.set_navigate(self.navigate)
        self.addCleanup(page.close)
        return page

    def test_local_read_navigates_as_soon_as_worker_starts(self):
        page = self.lastnight()
        with (
            mock.patch.object(clone_flow, "clone_viewer_open", return_value=False),
            mock.patch("src.ui.shell.sidecar_page.threading.Thread") as thread,
        ):
            page.read_button.click()
        thread.return_value.start.assert_called_once()
        self.client.read_lastnight.assert_not_called()
        self.navigate.assert_called_once_with("overview")

    def test_read_in_open_clone_sends_settings_and_notifies_at_dispatch(self):
        page = self.lastnight()
        with (
            mock.patch.object(clone_flow, "clone_tool_active", return_value=True),
            mock.patch.object(clone_desktop, "send_sidecar_command") as send,
            mock.patch.object(actions, "notify_started") as notify,
        ):
            page.read_button.click()
        self.client.read_lastnight.assert_not_called()
        self.client.configure_lastnight.assert_not_called()
        send.assert_called_once_with("lastnight", "read", {"settings": page._values()})
        notify.assert_called_once()

    def test_smart_refresh_start_and_stop_route_to_clone(self):
        page = SkillPracticePage(navigate=self.navigate, client=self.client)
        self.addCleanup(page.close)
        page._smart_queue = [{"id": "one", "kind": 1}]
        with (
            mock.patch.object(clone_flow, "clone_tool_active", return_value=True),
            mock.patch.object(clone_desktop, "send_sidecar_command") as send,
            mock.patch.object(actions, "notify_started") as notify,
        ):
            page._smart_refresh()
            page._smart_start()
            page._smart_stop()
        self.assertEqual([
            mock.call("practice", "refresh", None),
            mock.call("practice", "start", {"jobs": [{"id": "one", "kind": 1}]}),
            mock.call("practice", "stop", None),
        ], send.call_args_list)
        self.assertEqual(2, notify.call_count)
        self.client.refresh_practice.assert_not_called()
        self.client.start_practice.assert_not_called()
        self.client.stop_practice.assert_not_called()
