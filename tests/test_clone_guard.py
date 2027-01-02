"""MayAuto v1. Only randomized test mutexes and simulated Windows sessions."""

import ctypes
import json
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src.utils import clone_desktop as desktop
from src.utils import clone_guard as guard
from src.utils import clone_quality


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(desktop, "DATA_DIR", self.folder))
        self.enterContext(mock.patch.object(guard, "_bound", None))
        self.token = uuid.uuid4().hex
        self.owner = guard.BD2 + ".Owner." + self.token + ".15.12345678"
        self.live = guard.BD2 + ".Live." + self.token
        self.names = set()
        self.present = self.enterContext(
            mock.patch.object(guard, "_present", side_effect=self.names.__contains__)
        )
        self.child = self.enterContext(mock.patch.object(guard, "child_id", return_value=None))
        self.session = self.enterContext(mock.patch.object(guard, "_session", return_value=1))
        self.logon = self.enterContext(mock.patch.object(guard, "_logon", return_value=12345678))
        self.software = self.enterContext(mock.patch.object(guard, "_software", return_value=True))
        self.endpoint = self.folder / "session-owner.txt"
        self.endpoint.write_text(f"{self.token} 1 15 12345678", encoding="ascii")

    def publish(self):
        self.names.update([guard.SHARED, guard.BD2, guard.LEGACY, self.owner, self.live])
        self.child.return_value = 15

    def test_only_clear_state_allows_new_clone(self):
        self.assertIsNone(guard.conflict())
        for marker in (guard.AP, guard.BD2, guard.LEGACY, guard.SHARED):
            self.names.add(marker)
            self.assertTrue(guard.conflict())
            self.names.clear()
        self.child.return_value = 15
        self.assertTrue(guard.conflict())
        self.child.side_effect = PermissionError
        self.assertEqual(guard.UNKNOWN, guard.conflict())
        self.present.side_effect = PermissionError
        self.assertEqual(guard.UNKNOWN, guard.conflict())

    def test_ap_blocks_before_file_changes_launch_or_system_settings(self):
        from src.ui.shell import clone_flow

        self.names.add(guard.AP)
        with (
            mock.patch.object(desktop, "update_viewer") as update,
            mock.patch.object(desktop, "pause_startup_programs") as pause,
            mock.patch.object(desktop, "_record_hello") as record,
            mock.patch.object(desktop.subprocess, "run") as run,
            mock.patch.object(desktop.subprocess, "Popen") as start,
            mock.patch.object(clone_flow, "message") as message,
            mock.patch.object(clone_flow, "_request_job") as request,
            mock.patch.object(clone_flow, "_end_outdated_clone") as end,
        ):
            self.assertFalse(clone_flow.open_clone(None, object()))
            self.assertIn("May AP Auto", message.call_args.args[1])
            self.assertFalse(desktop.open_viewer())
            desktop.run_setup(undo=True)
            desktop.run_setup()
            self.assertFalse(desktop.enable_remote_desktop_service())
            self.assertFalse(desktop.turn_off_hello_only())
            self.assertFalse(clone_quality.apply_system_optimization(60))
            for action in (update, pause, record, run, start, request, end):
                action.assert_not_called()

    def test_stale_file_unknown_pid_or_unmarked_lock_is_not_ownership(self):
        self.child.return_value = 15
        for name in (guard.SHARED, guard.LEGACY, guard.BD2):
            self.names.add(name)
            self.assertIsNone(guard.endpoint())
            self.assertFalse(desktop.end_clone(timeout=0.01))
        self.publish()
        self.assertIsNone(guard.conflict())
        self.assertTrue(guard.conflict(maintenance=True))
        self.logon.return_value += 1
        self.assertIsNone(guard.endpoint())
        self.assertFalse(desktop.end_clone(timeout=0.01))
        self.assertFalse(list(self.folder.glob("request-*")))

    def test_disconnected_child_blocks_input_and_does_not_bind_to_new_login(self):
        from ok.task.exceptions import TaskDisabledException

        self.publish()
        self.session.return_value = 15
        self.assertTrue(guard.bind_inside())
        self.assertTrue(guard.input_allowed())
        self.names.remove(self.live)
        with self.assertRaises(TaskDisabledException):
            guard.require_input()
        self.assertIsNotNone(guard.endpoint(inside=True, live=False))
        other = uuid.uuid4().hex
        self.endpoint.write_text(f"{other} 1 15 12345678", encoding="ascii")
        self.names.update(
            [guard.BD2 + ".Owner." + other + ".15.12345678", guard.BD2 + ".Live." + other]
        )
        self.assertFalse(guard.input_allowed())
        self.assertFalse(guard.request_end("move", inside=True, timeout=1))

    def test_normal_desktop_never_claims_or_requires_the_shared_lock(self):
        with mock.patch.object(desktop, "launched_in_clone", return_value=False):
            guard.require_input()
        self.present.assert_not_called()

    def test_only_verified_host_can_receive_an_existing_job(self):
        from src.ui.shell import clone_flow

        self.publish()
        with (
            mock.patch.object(desktop, "in_clone", return_value=False),
            mock.patch.object(desktop, "tool_running_in_clone", return_value=True),
            mock.patch.object(clone_flow, "clone_outdated", return_value=False),
            mock.patch.object(clone_flow, "_request_job") as send,
        ):
            task = SimpleNamespace(name="测试")
            self.assertTrue(clone_flow.hand_to_clone(None, task))
            self.names.remove(self.live)
            self.assertFalse(clone_flow.hand_to_clone(None, task))
            send.assert_called_once()

    def test_software_only_and_read_failure_block(self):
        self.software.return_value = False
        self.assertEqual(guard.HARDWARE, guard.conflict())
        self.software.side_effect = PermissionError
        self.assertEqual(guard.UNKNOWN, guard.conflict())

    def test_startup_pause_waits_for_fresh_preparation_marker(self):
        self.names.update([guard.SHARED, guard.BD2, guard.LEGACY])
        job = self.folder / "job.json"
        payload = {"at": time.time(), "task": "test", "launch": "old"}
        job.write_text(json.dumps(payload))
        with (
            mock.patch.object(desktop, "JOB_FILE", job),
            mock.patch.object(desktop, "_launch_nonce", "new"),
            mock.patch.object(desktop, "write_startup_list"),
            mock.patch.object(desktop, "pause_startup_programs", return_value=[]) as pause,
        ):
            desktop.prepare_sign_in(self.token)
            pause.assert_not_called()
            self.names.add(guard.BD2 + ".Preparing." + self.token)
            desktop.prepare_sign_in(self.token)
            pause.assert_not_called()
            payload["launch"] = "new"
            job.write_text(json.dumps(payload))
            desktop.prepare_sign_in(self.token)
            pause.assert_called_once()
            self.assertEqual(self.token, desktop.read_job()["viewer"])
            self.assertTrue((self.folder / f"prepared-{self.token}.txt").exists())

    def test_launch_hands_exactly_one_job_to_the_new_login(self):
        for name in ("LAUNCH_RESULT", "JOB_FILE", "CONTROL_FILE"):
            self.enterContext(mock.patch.object(desktop, name, self.folder / name))
        for name in ("_launch_nonce", "_pending_launch"):
            self.enterContext(mock.patch.object(desktop, name, ""))
        for name in ("update_viewer", "is_admin", "saved_sign_in"):
            self.enterContext(mock.patch.object(desktop, name, return_value=True))
        for name in ("write_viewer_language", "write_startup_list", "viewer_running"):
            self.enterContext(mock.patch.object(desktop, name, return_value=False))
        with (
            mock.patch("src.utils.accounts.current_id", return_value="1"),
            mock.patch("src.utils.accounts.unreadable", return_value=False),
            mock.patch("src.utils.tray_mode.sync_viewer"),
            mock.patch("src.compat.starter_launch.starter_launch_uri", return_value="test"),
            mock.patch.object(clone_quality, "sync_viewer"),
            mock.patch.object(desktop, "pause_startup_programs", return_value=[]) as pause,
            mock.patch.object(desktop.subprocess, "Popen") as start,
        ):
            desktop.request_job("快速狩猎")
            self.assertTrue(desktop.open_viewer())
            pause.assert_not_called()
            args = start.call_args.args[0]
            nonce = args[args.index("-prepare") + 1]
            self.assertEqual(desktop.read_job()["launch"], nonce)
            self.names.update([guard.SHARED, guard.LEGACY, guard.BD2])
            self.names.add(guard.BD2 + ".Preparing." + self.token)
            desktop.LAUNCH_RESULT.write_text(f"{nonce} prepare {self.token}", encoding="ascii")
            self.assertEqual(desktop.launch_result(), f"prepare {self.token}")
            desktop.prepare_sign_in(self.token)
            desktop.prepare_sign_in(self.token)
            pause.assert_called_once()
        self.publish()
        self.session.return_value = 15
        self.assertTrue(guard.bind_inside())
        self.assertEqual("快速狩猎", desktop.take_job(600)["task"])
        self.assertIsNone(desktop.take_job(600))

    def test_old_files_alone_never_start_or_stop_a_new_login(self):
        self.publish()
        files = ("LAUNCH_RESULT", "JOB_FILE", "STATUS_FILE", "CONTROL_FILE")
        for name in files:
            self.enterContext(mock.patch.object(desktop, name, self.folder / name))
        self.enterContext(mock.patch.object(desktop, "_launch_nonce", "current"))
        desktop.LAUNCH_RESULT.write_text("stale started", encoding="ascii")
        self.assertIsNone(desktop.launch_result())
        desktop.LAUNCH_RESULT.write_text("current started", encoding="ascii")
        self.assertEqual("started", desktop.launch_result())
        data = {"child": 15, "at": time.time(), "viewer": "old", "pid": 62, "task": "test"}
        desktop.STATUS_FILE.write_text(json.dumps(data), encoding="ascii")
        self.assertIsNone(desktop.read_status(60))
        self.session.return_value = 15
        self.assertTrue(guard.bind_inside())
        desktop.CONTROL_FILE.write_text("old stop", encoding="ascii")
        self.assertIsNone(desktop.take_control())
        desktop.JOB_FILE.write_text(json.dumps(data), encoding="ascii")
        self.assertIsNone(desktop.take_job(600))
        data["viewer"] = self.token
        desktop.JOB_FILE.write_text(json.dumps(data), encoding="ascii")
        self.assertEqual("test", desktop.take_job(600)["task"])

    def test_disconnected_publish_only_pauses_once(self):
        from src.ui.shell import clone_flow

        current = mock.Mock(paused=False)
        with (
            mock.patch.object(guard, "input_allowed", return_value=False),
            mock.patch.object(clone_flow.data, "current_task", return_value=current),
            mock.patch.object(clone_flow.data, "onetime_tasks", return_value=[current]),
            mock.patch.object(clone_flow, "_keep_game_in_front") as front,
            mock.patch.object(clone_flow, "_apply_control") as control,
            mock.patch.object(clone_flow, "_check_started_job") as check,
        ):
            clone_flow._publish()
            current.paused = True
            clone_flow._publish()
            clone_flow._run_pending_job()
        current.pause.assert_called_once()
        front.assert_not_called()
        control.assert_not_called()
        check.assert_not_called()

    def test_disconnected_task_cannot_resume_from_either_button(self):
        from src.ui.shell import actions, clone_flow

        task = mock.Mock(paused=True, enabled=True)
        with (
            mock.patch.object(guard, "input_allowed", return_value=False),
            mock.patch.object(actions, "show_minimized_game") as show,
            mock.patch.object(clone_flow, "message"),
        ):
            self.assertFalse(actions.start(task))
            actions.toggle_pause(task)
        show.assert_not_called()
        task.unpause.assert_not_called()

    def test_windows_layout(self):
        self.assertEqual(216, ctypes.sizeof(guard._Info))
        self.assertEqual(200, guard._Info.logon.offset)
        self.assertEqual(4, guard._Info.session.offset)


class WindowsReadTest(unittest.TestCase):
    def setUp(self):
        self.kernel = mock.Mock()
        self.wts = mock.Mock()
        self.enterContext(mock.patch.object(guard, "_api", return_value=(self.kernel, self.wts)))
        self.enterContext(mock.patch.object(guard, "_session", return_value=1))
        self.error = self.enterContext(mock.patch.object(ctypes, "get_last_error"))
        self.enterContext(mock.patch.object(ctypes, "set_last_error"))

    def test_only_file_not_found_means_a_marker_is_absent(self):
        self.kernel.OpenMutexW.return_value = 42
        self.assertTrue(guard._present("mock"))
        self.kernel.OpenMutexW.assert_called_once_with(0x100000, False, "mock")
        self.kernel.CloseHandle.assert_called_once_with(42)
        self.kernel.OpenMutexW.return_value = None
        self.error.return_value = 2
        self.assertFalse(guard._present("mock"))
        for code in (0, 5, 6, 1168):
            self.error.return_value = code
            with self.assertRaises(OSError):
                guard._present("mock")
        self.kernel.CloseHandle.assert_called_once_with(42)

    def test_only_the_two_known_wts_results_are_idle(self):
        for ok, code, child, expected in (
            (False, 1168, 0, None),
            (True, 0, 0xFFFFFFFF, None),
            (True, 0, 15, 15),
            (False, 5, 0xFFFFFFFF, "error"),
            (False, 0, 0, "error"),
            (True, 0, 0, "error"),
            (True, 0, 1, "error"),
        ):

            def query(out, value=child, success=ok):
                ctypes.cast(out, ctypes.POINTER(guard.w.DWORD))[0] = value
                return success

            self.error.return_value = code
            self.wts.WTSGetChildSessionId.side_effect = query
            if expected == "error":
                with self.assertRaises(OSError):
                    guard.child_id()
            else:
                self.assertEqual(expected, guard.child_id())

    def test_logon_time_is_an_exact_integer_and_invalid_buffers_are_freed(self):
        stamp = 98765432101234567
        info = guard._Info(session=15, logon=stamp)
        for size, session, logon in (
            (216, 15, stamp),
            (215, 15, stamp),
            (216, 12, stamp),
            (216, 15, 0),
        ):
            info.session, info.logon = session, logon

            def query(server, requested, field, out, length, n=size):
                self.assertEqual((None, 15, 24), (server, requested, field))
                ctypes.cast(out, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(info)
                ctypes.cast(length, ctypes.POINTER(guard.w.DWORD))[0] = n
                return True

            self.wts.WTSQuerySessionInformationW.side_effect = query
            self.wts.WTSFreeMemory.reset_mock()
            if size == 216 and session == 15 and logon == stamp:
                self.assertEqual(guard._logon(15), stamp)
            else:
                with self.assertRaises(OSError):
                    guard._logon(15)
            self.wts.WTSFreeMemory.assert_called_once()
