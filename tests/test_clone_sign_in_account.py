"""The clone signs in to the account Windows says this user is (player
2026-10-14): a local account that also signed in to the Store / Xbox was
offered its Microsoft account, so the PC's own password never worked."""

import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.utils import clone_desktop


class SignInAccountTest(unittest.TestCase):
    def test_viewer_logs_hide_emails_without_changing_the_account(self):
        source = clone_desktop.VIEWER_SOURCE.read_text(encoding="utf-8")
        self.assertNotIn('Log("viewer start, user " + account', source)
        self.assertIn("lock (logLock) File.AppendAllText", source)
        self.assertIn("HideAccount(message) + Environment.NewLine", source)
        self.assertNotIn("WriteAllText(logPath", source)
        pattern = re.search(r'new System.Text.RegularExpressions.Regex\(@"([^"]+)"\)', source)
        self.assertIsNotNone(pattern)
        address = "user+test@example.invalid"
        message = f"MicrosoftAccount\\{address} (typed {address})"
        self.assertEqual(
            "MicrosoftAccount\\*** (typed ***)", re.sub(pattern.group(1), "***", message)
        )
        self.assertIn("encoderWatch = WatchEncoder()", source)
        self.assertIn('Log("event: disconnected, reason " + discReason)', source)
        self.assertIn('Log("display state=" + state', source)
        self.assertNotIn("EnableFrameBufferRedirection", source)

    def test_viewer_tray_only_shows_or_closes_the_window(self):
        source = clone_desktop.VIEWER_SOURCE.read_text(encoding="utf-8")
        self.assertEqual(
            ["显示窗口", "关闭桌面分身（退出游戏与工具）"],
            re.findall(r'menu\.Items\.Add\("([^"]+)"', source),
        )
        self.assertIn("tray.MouseClick +=", source)
        self.assertIn("tray.DoubleClick +=", source)
        self.assertIn("form.ClientSizeChanged += delegate { layoutViewer(); };", source)
        self.assertIn("RedrawWindow(shell,", source)
        for removed in ("RedrawWindow(rdp.", "requestPaint", "repaint", "manual reconnect"):
            self.assertNotIn(removed, source)

    def test_viewer_does_not_restart_an_established_connection(self):
        source = clone_desktop.VIEWER_SOURCE.read_text(encoding="utf-8")
        self.assertIn("EnableAutoReconnect = false", source)
        for removed in ("ocx.Disconnect(", "MaxReconnects", "failedReconnects", "wantReconnect"):
            self.assertNotIn(removed, source)
        self.assertEqual(1, source.count("ocx.Connect();"))
        self.assertEqual(2, len(re.findall(r"\bconnect\(\);", source)))
        poll = source.split("timer.Tick += delegate", 1)[1].split("timer.Start();", 1)[0]
        self.assertIn("if (rdp.Sink.LoginTime != DateTime.MinValue) everConnected = true;", poll)
        disconnected = poll.split("if (everConnected)", 1)[1].split("if (signInStarted.", 1)[0]
        self.assertIn("if (launchPending)", disconnected)
        self.assertIn('WriteLaunchResult("failed disconnected");', disconnected)
        self.assertRegex(disconnected, r"return;\s*}\s*$")
        for command in ("connect();", "LaunchOnce(", "SignOutChild(", "ForgetSaved("):
            self.assertNotIn(command, disconnected)

    def _account(self, identity, machine="DESKTOP-ABC"):
        with (
            mock.patch.object(clone_desktop, "_windows_identity", return_value=identity),
            mock.patch.dict(clone_desktop.os.environ, {"COMPUTERNAME": machine}),
        ):
            return clone_desktop.sign_in_account()

    def test_local_account_signs_in_as_machine_user(self):
        # The Store e-mail Windows still knows about is not the Windows account.
        self.assertEqual("DESKTOP-ABC\\leo", self._account((False, "", "leo")))

    def test_microsoft_account_signs_in_with_its_e_mail(self):
        self.assertEqual(
            "MicrosoftAccount\\leo@outlook.com",
            self._account((True, "leo@outlook.com", "leo")),
        )

    def test_unsure_leaves_the_guess_to_the_viewer(self):
        self.assertIsNone(self._account(None))
        self.assertIsNone(self._account((True, "", "leo")))
        self.assertIsNone(self._account((False, "", "leo"), machine=""))

    def test_internet_identity_still_reads_the_link(self):
        linked = (True, "a@b.c", "x")
        with mock.patch.object(clone_desktop, "_windows_identity", return_value=linked):
            self.assertTrue(clone_desktop._internet_identity())
        with mock.patch.object(clone_desktop, "_windows_identity", return_value=None):
            self.assertIsNone(clone_desktop._internet_identity())

    def test_no_windows_no_identity(self):
        # ctypes on non-Windows platforms has no windll.
        with mock.patch.object(clone_desktop, "ctypes", object()):
            self.assertIsNone(clone_desktop._windows_identity())

    def test_saved_sign_in_reads_the_viewer_target(self):
        for found in (0, 1):
            advapi = mock.Mock()
            advapi.CredReadW.return_value = found
            windll = mock.Mock(advapi32=advapi)
            with mock.patch.object(clone_desktop.ctypes, "windll", windll, create=True):
                self.assertEqual(bool(found), clone_desktop.saved_sign_in())
            self.assertEqual("bd2-auto/clone-desktop", advapi.CredReadW.call_args.args[0])
            self.assertEqual(found, advapi.CredFree.call_count)


class OpenViewerAccountTest(unittest.TestCase):
    def _args(self, *, saved, account="DESKTOP-ABC\\leo"):
        started = []
        # The real 桌面分身 folder and startup programs stay as they are:
        # opening the viewer also writes its language and tray files and
        # pauses startup programs in the registry (2026-12-05: this test did
        # all three on the PC that ran it).
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        here = Path(folder.name)
        with (
            mock.patch.object(clone_desktop, "LAUNCH_RESULT", here / "launch-result.txt"),
            mock.patch.object(clone_desktop, "END_REQUEST", here / "end-request.txt"),
            mock.patch.object(clone_desktop, "CONTROL_FILE", here / "clone-control.txt"),
            mock.patch.object(clone_desktop, "write_viewer_language"),
            mock.patch("src.utils.tray_mode.sync_viewer"),
            mock.patch("src.utils.clone_quality.sync_viewer"),
            mock.patch.object(clone_desktop, "pause_startup_programs", return_value=[]),
            mock.patch.object(clone_desktop, "update_viewer"),
            mock.patch.object(clone_desktop, "write_startup_list"),
            mock.patch.object(clone_desktop, "saved_sign_in", return_value=saved),
            mock.patch.object(clone_desktop, "sign_in_account", return_value=account),
            mock.patch.object(clone_desktop, "is_admin", return_value=True),
            mock.patch.object(
                clone_desktop.subprocess, "Popen", side_effect=lambda cmd, **_k: started.append(cmd)
            ),
        ):
            self.assertTrue(clone_desktop.open_viewer(launch_tool=False))
        return started[0][1:]

    def test_the_account_is_handed_to_the_sign_in_box(self):
        args = self._args(saved=False)
        self.assertEqual(["-user", "DESKTOP-ABC\\leo"], args[:2])

    def test_a_saved_sign_in_keeps_its_own_account(self):
        self.assertNotIn("-user", self._args(saved=True))

    def test_unknown_account_passes_nothing(self):
        self.assertNotIn("-user", self._args(saved=False, account=None))


if __name__ == "__main__":
    unittest.main()
