"""仅还原有成功记录的 Windows Hello 登录设置。所有系统调用均使用替身。"""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.utils import clone_desktop

ROOT = Path(__file__).resolve().parents[1]
SETUP = ROOT / "tools" / "clone_desktop" / "setup.ps1"


class HelloChangeTest(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = folder / "hello-only-change.json"
        self.old = folder / "hello-only-before.txt"
        self.enterContext(mock.patch.object(clone_desktop, "HELLO_RECORD", self.file))
        self.enterContext(mock.patch.object(clone_desktop, "HELLO_BEFORE", self.old))
        self.value = 2
        self.enterContext(
            mock.patch.object(clone_desktop, "_hello_value", side_effect=lambda: self.value)
        )
        self.enterContext(mock.patch("src.utils.clone_guard.conflict", return_value=None))
        self.request = self.enterContext(mock.patch.object(clone_desktop, "_request_hello_change"))

    def record(self):
        return json.loads(self.file.read_text("utf-8"))

    def test_saves_pending_before_write_and_success_after_readback(self):
        self.old.write_text("2", "utf-8")

        def change(_wait):
            self.assertEqual({"before": 2, "state": "pending"}, self.record())
            self.value = 0
            return True

        self.request.side_effect = change
        self.assertTrue(clone_desktop.turn_off_hello_only())
        self.assertEqual({"before": 2, "state": "applied"}, self.record())
        self.assertTrue(clone_desktop.turn_off_hello_only())
        self.request.assert_called_once()
        self.assertEqual("applied", self.record()["state"])
        self.assertEqual("2", self.old.read_text("utf-8"))

    def test_no_request_if_initial_backup_fails(self):
        with mock.patch.object(clone_desktop, "write_text_atomic", side_effect=PermissionError):
            self.assertFalse(clone_desktop.turn_off_hello_only())
        self.request.assert_not_called()
        self.assertFalse(self.file.exists())

    def test_incomplete_commit_retains_original_value(self):
        write = clone_desktop.write_text_atomic

        def store(path, content):
            if path.exists():
                raise PermissionError
            write(path, content)

        self.request.side_effect = lambda _wait: setattr(self, "value", 0) or True
        with mock.patch.object(clone_desktop, "write_text_atomic", side_effect=store):
            self.assertFalse(clone_desktop.turn_off_hello_only())
        self.assertEqual({"before": 2, "state": "pending"}, self.record())

    def test_denial_remains_unconfirmed_if_user_changes_setting_later(self):
        self.request.return_value = False
        self.assertFalse(clone_desktop.turn_off_hello_only())
        self.value = 0
        self.assertTrue(clone_desktop.turn_off_hello_only())
        self.assertEqual({"before": 2, "state": "cancelled"}, self.record())

    def test_unreadable_or_invalid_setting_never_prompts(self):
        for value in (None, "2", 1, 3):
            with self.subTest(value=value):
                self.value = value
                self.assertFalse(clone_desktop.turn_off_hello_only())
        self.request.assert_not_called()
        self.assertFalse(self.file.exists())

    def test_setup_uses_a_separate_matching_file(self):
        self.assertNotEqual(clone_desktop.SETUP_STATE, self.file)
        self.assertIn(
            "$helloRecord = Join-Path $DataDir 'hello-only-change.json'",
            SETUP.read_text(encoding="utf-8-sig"),
        )


def _function(text: str, name: str) -> str:
    match = re.search(r"^function " + re.escape(name) + r"\b[^\n]*\{$.*?^\}$", text, re.S | re.M)
    assert match, name
    return match.group(0)


class SetupUndoSourceTest(unittest.TestCase):
    def test_undo_admin_part_restores_hello(self):
        text = SETUP.read_text(encoding="utf-8-sig")
        admin = _function(text, "Invoke-AdminPart")
        undo = admin[
            admin.index("if ($Undo) {") : admin.index("return", admin.index("if ($Undo) {"))
        ]
        self.assertIn("Restore-HelloOnly", undo)


def _powershell() -> str | None:
    return shutil.which("pwsh") or shutil.which("powershell")


@unittest.skipIf(_powershell() is None, "PowerShell is not installed")
class RestoreHelloOnlyRunTest(unittest.TestCase):
    """Runs setup.ps1's Restore-HelloOnly with the registry cmdlets faked."""

    def _run(self, before_text, now, *, legacy=False, fail_write=False):
        temp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, temp, True)
        before_file = temp / ("hello-only-before.txt" if legacy else "hello-only-change.json")
        if before_text is not None:
            before_file.write_text(before_text, encoding="utf-8")
        text = SETUP.read_text(encoding="utf-8-sig")
        now_ps = "$null" if now is None else str(now)
        script = "\n".join(
            [
                "$ErrorActionPreference = 'Stop'",
                f"$logFile = '{temp / 'setup.log'}'",
                # Never the real key, even if the fakes below were not used.
                "$helloKey = 'HKCU:\\Software\\bd2-auto-test-never-exists'",
                f"$helloBeforeFile = '{temp / 'hello-only-before.txt'}'",
                f"$helloRecord = '{temp / 'hello-only-change.json'}'",
                f"$script:now = {now_ps}",
                "$script:writes = @()",
                "function Get-ItemProperty {",
                "    if ($null -eq $script:now) { return $null }",
                "    [pscustomobject]@{ DevicePasswordLessBuildVersion = $script:now }",
                "}",
                "function Set-ItemProperty {",
                "    param($Path, $Name, $Value, $Type)",
                "    $script:now = $Value" if not fail_write else "    return",
                '    $script:writes += "$Name=$Value/$Type"',
                "}",
                _function(text, "Say"),
                _function(text, "Restore-HelloOnly"),
                "try { Restore-HelloOnly | Out-Null } catch { Write-Output 'FAILED' }",
                "'NOW=' + $script:now",
                "'WRITES=' + ($script:writes -join ';')",
                f"'FILE=' + (Test-Path -LiteralPath '{before_file}')",
            ]
        )
        path = temp / "run.ps1"
        path.write_text(script, encoding="utf-8-sig")
        result = subprocess.run(
            [_powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        lines = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        return lines["NOW"], lines["WRITES"], lines["FILE"]

    applied = '{"before":2,"state":"applied"}'

    def test_puts_back_while_still_off(self):
        self.assertEqual(
            ("2", "DevicePasswordLessBuildVersion=2/DWord", "False"), self._run(self.applied, 0)
        )

    def test_leaves_a_setting_changed_since(self):
        self.assertEqual(("2", "", "False"), self._run(self.applied, 2))

    def test_missing_setting_or_failed_write_keeps_mark(self):
        self.assertEqual(("", "", "True"), self._run(self.applied, None))
        self.assertEqual(("0", "", "True"), self._run(self.applied, 0, fail_write=True))

    def test_unconfirmed_or_malformed_marks_never_change_the_system(self):
        for text in (
            "abc", "", '{"before":2,"state":"pending"}', '{"before":2,"state":"cancelled"}',
            '{"before":"2","state":"applied"}', '{"before":1,"state":"applied"}',
        ):
            with self.subTest(text=text):
                self.assertEqual(("0", "", "True"), self._run(text, 0))

    def test_legacy_backup_is_retained_but_not_assumed_applied(self):
        self.assertEqual(("0", "", "True"), self._run("2", 0, legacy=True))

    def test_no_file_no_change(self):
        self.assertEqual(("0", "", "False"), self._run(None, 0))


if __name__ == "__main__":
    unittest.main()
