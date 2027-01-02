import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import check_commit_attribution as checker

ROOT = Path(__file__).resolve().parents[1]
CHECKER = ROOT / "scripts" / "check_commit_attribution.py"


class CommitAttributionTest(unittest.TestCase):
    def run_checker(
        self, message: str, identity: str = "Player <player@example.com>"
    ) -> subprocess.CompletedProcess[str]:
        name, email = identity[:-1].split(" <")
        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": name,
            "GIT_AUTHOR_EMAIL": email,
            "GIT_COMMITTER_NAME": name,
            "GIT_COMMITTER_EMAIL": email,
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            message_path = Path(temp_dir) / "COMMIT_EDITMSG"
            message_path.write_text(message, encoding="utf-8")
            return subprocess.run(
                [sys.executable, str(CHECKER), "--message-file", str(message_path)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
                env=env,
            )

    def run_history_check(self, revision: str) -> subprocess.CompletedProcess[str]:
        # Windows 恢复临时环境时可能丢失空的 GIT_CONFIG_VALUE_n，显式传递完整副本。
        env = os.environ.copy()
        return subprocess.run(
            [sys.executable, str(CHECKER), "--revision", revision],
            env=env,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

    def test_accepts_regular_commit_message(self):
        result = self.run_checker("fix(ui): keep attribution local\n")

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("Commit attribution check passed.", result.stdout)

    def test_rejects_claude_coauthor_trailer(self):
        result = self.run_checker(
            "fix(ui): example\n\nCo-Authored-By: Claude Fable 5 <noreply@anthropic.com>\n"
        )

        self.assertEqual(1, result.returncode)
        self.assertIn("Prohibited commit attribution found", result.stderr)
        self.assertIn("Co-Authored-By: Claude Fable 5", result.stderr)

    def test_rejects_claude_identity_on_the_new_commit(self):
        result = self.run_checker("fix: example\n", identity="Claude <noreply@anthropic.com>")

        self.assertEqual(1, result.returncode)
        self.assertIn("Author: Claude", result.stderr)

    def test_repository_history(self):
        # A fork may lack the original dev commit even in a full clone.
        # Keep the real boundary when available. Otherwise check our HEAD.
        start = checker.CHECKED_AFTER
        if checker._known_commit(start):
            if checker._git("rev-parse", "--is-shallow-repository").strip() == "false":
                old = checker._git("log", "--format=%B", start)
                self.assertRegex(old, r"(?im)^co-authored-by:.*claude")
            revision = start
        else:
            revision = "HEAD^!"
        result = self.run_history_check(revision)
        self.assertEqual(0, result.returncode, result.stderr)

    def _history(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # Never inherit a hook's worktree, index, signing or hook configuration.
        self.enterContext(mock.patch.dict(os.environ))
        for key in list(os.environ):
            if key.startswith("GIT_"):
                del os.environ[key]
        os.environ.update(
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            GIT_AUTHOR_NAME="Player",
            GIT_AUTHOR_EMAIL="player@example.com",
            GIT_COMMITTER_NAME="Player",
            GIT_COMMITTER_EMAIL="player@example.com",
        )
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        os.environ.update(GIT_DIR=str(root / ".git"), GIT_WORK_TREE=str(root))

        def commit(message):
            checker._git("commit", "-q", "--allow-empty", "-m", message)
            return checker._git("rev-parse", "HEAD").strip()

        return commit

    def test_old_dev_history_is_left_alone(self):
        commit = self._history()
        trailer = "Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
        old = commit(f"old\n\n{trailer}")
        start = commit(f"boundary\n\n{trailer}")
        clean = commit("regular commit")
        with mock.patch.object(checker, "CHECKED_AFTER", start):
            self.assertEqual([], checker._check_history(clean))
            new = commit(f"new\n\n{trailer}")
            self.assertEqual([f"{new}: {trailer}"], checker._check_history("HEAD"))
            self.assertEqual([], checker._check_history(old))

    def test_missing_boundary_checks_the_entire_requested_history(self):
        commit = self._history()
        trailer = "Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>"
        old = commit(f"old\n\n{trailer}")
        commit("regular commit")
        result = self.run_history_check("HEAD")
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn(f"{old}: {trailer}", result.stderr)
        self.assertEqual([], checker._check_history(f"{old}..HEAD"))


if __name__ == "__main__":
    unittest.main()
