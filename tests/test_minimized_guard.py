from types import SimpleNamespace
import unittest
from unittest import mock

from ok import og
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QMainWindow

from src.compat.minimized_guard import (
    MINIMIZED_NOTIFICATION,
    install_minimized_guard,
    should_suppress_minimized_warning,
)
from src.utils import sidecar_client
from src.ui.shell.install import _install_notification_guards


class MinimizedGuardTests(unittest.TestCase):
    def test_suppression_follows_the_current_session_owner(self):
        executor = SimpleNamespace(current_task=None)
        client = SimpleNamespace(any_active=mock.Mock(return_value=False))
        notification = mock.Mock(return_value="shown")
        window = SimpleNamespace(show_notification=notification, navigate_tab=mock.Mock())
        install_minimized_guard(window, executor_getter=lambda: executor, sidecar_getter=lambda: client)
        wrapper = window.show_notification
        install_minimized_guard(window)
        self.assertIs(wrapper, window.show_notification)

        args = (MINIMIZED_NOTIFICATION, None, True, True, "start", None, None)
        with self.assertLogs("src.compat.minimized_guard", level="DEBUG"):
            self.assertIsNone(window.show_notification(*args))
            executor.current_task = object()
            client.any_active.return_value = True
            self.assertIsNone(window.show_notification(*args))
        notification.assert_not_called()
        window.navigate_tab.assert_not_called()

        client.any_active.return_value = False
        self.assertEqual(window.show_notification(*args), "shown")
        notification.assert_called_once_with(*args)
        self.assertEqual(window.show_notification("Game Exited", tray=True), "shown")
        notification.assert_called_with("Game Exited", tray=True)

    def test_missing_executor_is_idle(self):
        self.assertTrue(should_suppress_minimized_warning())
        self.assertFalse(should_suppress_minimized_warning(executor=SimpleNamespace(current_task=object())))

    def test_shell_reconnects_the_existing_qt_signal_to_the_guard(self):
        app = QApplication.instance() or QApplication([])

        class Events(QObject):
            notification = Signal(str, object, bool, bool, object, object, object)

        class Window(QMainWindow):
            def show_notification(self, *args):
                self.handle(*args)

        events, window = Events(), Window()
        window.handle = mock.Mock()
        self.addCleanup(window.close)
        events.notification.connect(window.show_notification)
        executor = SimpleNamespace(current_task=None)
        with (
            mock.patch.object(og, "executor", executor, create=True),
            mock.patch.object(sidecar_client, "get_sidecar_client", return_value=None),
        ):
            _install_notification_guards(window, events.notification)
            _install_notification_guards(window, events.notification)
            args = (MINIMIZED_NOTIFICATION, None, True, True, "start", None, None)
            events.notification.emit(*args)
            app.processEvents()
            window.handle.assert_not_called()
            executor.current_task = object()
            events.notification.emit(*args)
            app.processEvents()
            window.handle.assert_called_once_with(*args)

    def test_start_commands_pause_only_an_idle_executor_before_rpc(self):
        for current_task in (None, object()):
            for cmd in sorted(sidecar_client._START_COMMANDS):
                with self.subTest(current_task=current_task, cmd=cmd):
                    executor = SimpleNamespace(current_task=current_task, paused=False, pause=mock.Mock())
                    client = sidecar_client.SidecarClient()
                    client._process = object()

                    def request(*_):
                        self.assertEqual(executor.paused, current_task is None)
                        return {"type": "ack", "ok": True}

                    with (
                        mock.patch.object(og, "executor", executor, create=True),
                        mock.patch.object(client, "_request", side_effect=request),
                        mock.patch.object(sidecar_client.problem_report, "record_external_run"),
                    ):
                        client.send_command(cmd)
                    executor.pause.assert_not_called()
