"""MayAuto v1. Only randomized test mutexes and simulated Windows sessions."""

import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def present(name):
    import pywintypes
    import win32event

    try:
        handle = win32event.OpenMutex(0x100000, False, name)
    except pywintypes.error as exc:
        if exc.winerror == 2:
            return False
        raise
    handle.Close()
    return True


@unittest.skipUnless(sys.platform == "win32", "Windows kernel objects")
class MutexTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = cls.enterClassContext(tempfile.TemporaryDirectory())
        cls.exe = Path(folder) / "GuardProbe.exe"
        compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        subprocess.run(
            [
                compiler,
                "/nologo",
                "/codepage:65001",
                f"/out:{cls.exe}",
                ROOT / "tools/clone_desktop/CloneGuard.cs",
                ROOT / "tests/helpers/CloneGuardProbe.cs",
            ],
            check=True,
        )

        # Compile the complete viewer too, but never execute it or create an RDP control.
        subprocess.run(
            [
                compiler,
                "/nologo",
                "/codepage:65001",
                "/target:winexe",
                f"/out:{Path(folder) / 'Viewer.exe'}",
                "/r:System.Windows.Forms.dll",
                "/r:System.Drawing.dll",
                "/r:System.Core.dll",
                "/r:System.Management.dll",
                "/r:Microsoft.CSharp.dll",
                ROOT / "tools/clone_desktop/CloneGuard.cs",
                ROOT / "tools/clone_desktop/CloneDesktop.cs",
            ],
            check=True,
        )

    def setUp(self):
        self.key = "Global\\MayAuto.Test." + uuid.uuid4().hex

    def spawn(self, mode="hold", *args):
        proc = subprocess.Popen(
            [self.exe, self.key, mode, *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.addCleanup(self.finish, proc)
        return proc

    @staticmethod
    def finish(proc):
        if not proc.stdin.closed:
            proc.stdin.close()
        proc.wait(15)
        proc.stdout.close()

    def test_lifetime_wts_buffer_and_single_logoff(self):
        result = subprocess.run(
            [self.exe, self.key, "test"], check=False, capture_output=True, timeout=20
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(b"OK", result.stdout.strip())

    def test_python_requests_only_reach_the_verified_viewer(self):
        sys.path.insert(0, str(ROOT))
        self.addCleanup(sys.path.remove, str(ROOT))
        from src.utils import clone_guard as guard

        for inside, command in [(False, "end"), (True, "move")]:
            with self.subTest(inside=inside):
                proc = self.spawn("receive", command)
                token = proc.stdout.readline().strip()
                self.assertRegex(token, r"^[a-f0-9]{32}$")
                target = guard.Endpoint(token, 1, 42, 98765432101234567)
                with (
                    patch.object(guard, "_directory", return_value=self.exe.parent),
                    patch.object(guard, "endpoint", return_value=target),
                    patch.object(guard, "child_id", return_value=None),
                    patch.object(guard, "_bound", target if inside else None),
                    patch.object(guard, "SHARED", self.key),
                    patch.object(guard, "LEGACY", self.key + ".legacy"),
                ):
                    self.assertTrue(guard.request_end(command, inside=inside, timeout=5))
                self.assertEqual(0, proc.wait(10))

    def test_peer_first_or_unmarked_owner(self):
        import win32event

        main = win32event.CreateMutex(None, False, self.key)
        try:
            self.assertEqual("busy", self.spawn().stdout.readline().strip())
            peer = win32event.CreateMutex(None, False, self.key + ".AP")
            try:
                self.assertEqual("AP", self.spawn().stdout.readline().strip())
            finally:
                peer.Close()
            self.assertFalse(present(self.key + ".AP"))
            self.assertTrue(present(self.key))
        finally:
            main.Close()

    def test_bd2_first_and_process_exit(self):
        import win32api
        import win32event

        proc = self.spawn()
        self.assertEqual("BD2", proc.stdout.readline().strip())
        other = win32event.CreateMutex(None, False, self.key)
        try:
            self.assertEqual(183, win32api.GetLastError())
            self.assertTrue(present(self.key + ".BD2"))
        finally:
            other.Close()
        self.finish(proc)
        self.assertFalse(present(self.key))
        self.assertFalse(present(self.key + ".BD2"))

    def test_two_simultaneous_creators(self):
        procs = [self.spawn("race") for _ in range(2)]
        for proc in procs:
            self.assertEqual("ready", proc.stdout.readline().strip())
        for proc in procs:
            proc.stdin.write("go\n")
            proc.stdin.flush()
        self.assertCountEqual(["BD2", "busy"], [p.stdout.readline().strip() for p in procs])


if __name__ == "__main__":
    unittest.main(verbosity=2)
