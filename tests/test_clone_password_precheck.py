"""桌面分身 「输啥都是直接进去然后就报错了」 (player 2026-12-03, via Leo).

The sign-in box took any password: the clone window opened, Remote Desktop
tried it and only then failed, so a wrong password looked like 「进去了」.
A Microsoft account's check (#653) already knew the password was wrong
(1326) but still connected.  Now Windows checks the password right after the
box: wrong → the box asks again (a few tries only), no password on the
account → say so, other account problems → say why, all without opening the
clone.  The viewer's words follow the tool's language (简中 / 繁中).

The viewer is C# built on the player's PC, so these tests read its source;
the real run is checked on Windows.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.utils import clone_desktop

REPO = Path(__file__).resolve().parents[1]
SOURCE = (REPO / "tools" / "clone_desktop" / "CloneDesktop.cs").read_text(encoding="utf-8")


def _method(name: str) -> str:
    start = SOURCE.index("static int Run(" if name == "Run" else f" {name}(")
    depth, i = 0, SOURCE.index("{", start)
    for j in range(i, len(SOURCE)):
        depth += {"{": 1, "}": -1}.get(SOURCE[j], 0)
        if depth == 0:
            return SOURCE[i : j + 1]
    raise AssertionError(name)


class CheckedBeforeTheCloneOpensTest(unittest.TestCase):
    def setUp(self):
        self.run_body = _method("Run")

    def test_password_is_checked_before_the_window_and_the_sign_in(self):
        self.assertLess(
            self.run_body.index("CheckBeforeSignIn(target, password)"),
            self.run_body.index("new Form"),
        )
        self.assertLess(
            self.run_body.index("StopsBeforeSignIn(account, preCheck)"),
            self.run_body.index("new Form"),
        )
        # Before the fix the first sign-in came with no check at all for a
        # local account, and a Microsoft account's 1326 still connected.
        self.assertNotIn("if (first == 1326)", SOURCE)

    def test_wrong_password_asks_again_in_the_box(self):
        loop = self.run_body[self.run_body.index("for (int tries = 1; ; tries++)") :]
        loop = loop[: loop.index("string typed = account;")]
        self.assertIn("if (preCheck != 1326) break;", loop)
        self.assertIn("authError = 1326;", loop)
        self.assertIn(
            "PromptCredentials(IntPtr.Zero, ref account, out "
            "password, out saveAfterLogin, authError, note)",
            loop,
        )
        # A few tries only, so wrong passwords never lock the account.
        self.assertIn("if (tries >= MaxPasswordTries) break;", loop)
        self.assertIn("const int MaxPasswordTries = 3;", SOURCE)
        self.assertIn(
            "CredUIPromptForWindowsCredentials(ref info, authError,", _method("PromptCredentials")
        )

    def test_account_without_password_is_named(self):
        loop = self.run_body[self.run_body.index("for (int tries = 1; ; tries++)") :]
        # asked once, only after Windows refused the typed password
        self.assertIn(
            "if (tries == 1 && HasNoPassword(target)) { noPassword = true; break; }", loop
        )
        body = _method("HasNoPassword")
        self.assertIn('CheckSignIn(account, "")', body)
        self.assertIn("return code == 0 || code == 1327;", body)
        # this PC's own accounts only: never a Microsoft or company account
        self.assertIn(
            'if (!account.StartsWith(Environment.MachineName + "\\\\", '
            'StringComparison.OrdinalIgnoreCase)) return false;',
            body,
        )
        self.assertIn("Tell(noPassword ? NoPasswordText", self.run_body)

    def test_account_problems_stop_before_the_clone(self):
        body = _method("StopsBeforeSignIn")
        for code in (1326, 1330, 1907, 1331, 1793, 1909):
            self.assertIn(f"case {code}:", body)
        # Company/school server or policy answers, and 1327 for a typed
        # password, may still sign in through Remote Desktop: as before.
        for code in (1311, 1385, 1786, 1327):
            self.assertNotIn(f"case {code}:", body)
        # A Microsoft account's 1326 comes from the runas-style check: after
        # the last try the clone still tries it (#653), never blocked.
        self.assertIn("case 1326: return !IsMicrosoftAccount(account);", body)
        stop = self.run_body[
            self.run_body.index("if (noPassword || StopsBeforeSignIn(account, preCheck))") :
        ]
        stop = stop[: stop.index("return 1;")]
        self.assertIn('WriteLaunchResult("failed 未能登录分身")', stop)

    def test_saved_password_that_stopped_working_is_asked_again(self):
        saved = self.run_body[
            self.run_body.index("if (ReadSaved(") : self.run_body.index("if (password == null)")
        ]
        self.assertIn("CheckBeforeSignIn(NormalizeAccount(account), savedPassword)", saved)
        # a saved Microsoft account password is still tried by the clone (#653)
        self.assertIn(
            "if (preCheck == 1326 && !IsMicrosoftAccount(NormalizeAccount(account)))", saved
        )
        self.assertIn("ForgetSaved();", saved)
        self.assertIn("savedRefused = true;", saved)

    def test_microsoft_check_is_not_done_twice_before_the_sign_in(self):
        self.assertEqual(1, SOURCE.count("CheckBeforeSignIn(target, password)"))
        start = SOURCE.index("timer.Start();")
        self.assertNotIn(
            "RefreshMicrosoftPassword(", SOURCE[start : SOURCE.index("connect();", start)]
        )


class SignInBoxTextTest(unittest.TestCase):
    def test_box_says_which_password(self):
        body = _method("PasswordHint")
        self.assertIn("微软账号密码", body)
        self.assertIn("不是开机 PIN", body)
        self.assertIn("若电脑未设置密码", body)
        self.assertIn("PasswordHint(account)", _method("PromptCredentials"))


class ViewerLanguageTest(unittest.TestCase):
    """CloneDesktop.cs uses native Mainland Simplified Chinese with no runtime converter."""

    def test_no_runtime_traditional_conversion_remains(self):
        self.assertNotIn("MainlandWords", SOURCE)
        self.assertNotIn("LCMapStringEx", SOURCE)
        self.assertIn("MessageBox.Show(text, Title", _method("Tell"))

    def test_windows_settings_names_are_native_simplified(self):
        self.assertIn("「设置 > 账户 > 登录选项 > 密码」", SOURCE)
        self.assertIn("「更改密码」", SOURCE)
        self.assertIn("「远程桌面服务」", SOURCE)
        self.assertIn("登录桌面分身失败：账号或密码错误。", SOURCE)

    def test_tool_writes_its_language_for_the_viewer(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            with mock.patch.object(clone_desktop, "DATA_DIR", data), mock.patch.object(
                clone_desktop, "VIEWER_LANGUAGE", data / "language.txt"
            ):
                for name in ("zh_CN", "en_US"):
                    with mock.patch(
                        "src.ui.quest_theme._app_locale_name", return_value=name, create=True
                    ):
                        clone_desktop.write_viewer_language()
                    self.assertEqual(name, (data / "language.txt").read_text(encoding="utf-8"))
                with mock.patch(
                    "src.ui.quest_theme._app_locale_name", return_value="", create=True
                ):
                    clone_desktop.write_viewer_language()
                self.assertFalse(os.path.exists(data / "language.txt"))

    def test_open_viewer_writes_it_and_passes_no_new_argument(self):
        body = Path(clone_desktop.__file__).read_text(encoding="utf-8")
        start = body.index("def open_viewer(")
        flow = body[start : body.index("\ndef ", start + 1)]
        self.assertIn("write_viewer_language()", flow)
        # An older viewer that was not rebuilt stops on an unknown argument.
        self.assertNotIn('"-lang"', flow)


if __name__ == "__main__":
    unittest.main()
