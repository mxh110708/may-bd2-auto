"""Unit tests for the Alas-style portable auto-updater and proxy configuration."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.ui.shell.about_page import AboutPage, PortableUpdaterPanel
from src.utils import portable_updater


class _FakeResponse:
    def __init__(self, status_code: int = 200, json_data=None, content: bytes = b""):
        self.status_code = status_code
        self._json = json_data
        self._content = content
        self.headers = {"Content-Length": str(len(content))}

    def json(self):
        return self._json

    def iter_content(self, chunk_size: int = 65536):
        for i in range(0, len(self._content), chunk_size):
            yield self._content[i : i + chunk_size]

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class ProxyAndConfigTest(unittest.TestCase):
    def test_normalize_and_parse_windows_proxy_server(self):
        self.assertEqual("", portable_updater.normalize_proxy_url("  "))
        self.assertEqual("http://127.0.0.1:7890", portable_updater.normalize_proxy_url("127.0.0.1:7890"))
        self.assertEqual(
            "http://127.0.0.1:7897",
            portable_updater.normalize_proxy_url("http://127.0.0.1:7897/"),
        )
        self.assertEqual(
            "http://127.0.0.1:7898",
            portable_updater.parse_windows_proxy_server(
                "http=127.0.0.1:7897;https=127.0.0.1:7898;ftp=127.0.0.1:7899"
            ),
        )
        self.assertEqual(
            "http://127.0.0.1:7890",
            portable_updater.parse_windows_proxy_server("127.0.0.1:7890"),
        )
        self.assertEqual("", portable_updater.parse_windows_proxy_server(""))

    def test_resolve_proxy_modes_and_config_persistence(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cfg = portable_updater.load_updater_config(root)
            self.assertEqual("system", cfg["proxy_mode"])

            with mock.patch.object(
                portable_updater, "detect_system_proxy", return_value="http://127.0.0.1:7897"
            ):
                url, label = portable_updater.resolve_proxy(cfg)
                self.assertEqual("http://127.0.0.1:7897", url)
                self.assertIn("系统代理", label)

            saved = portable_updater.save_updater_config(
                {"proxy_mode": "manual", "proxy_url": "127.0.0.1:10809"}, root
            )
            reloaded = portable_updater.load_updater_config(root)
            self.assertEqual(saved, reloaded)
            url, label = portable_updater.resolve_proxy(reloaded)
            self.assertEqual("http://127.0.0.1:10809", url)
            self.assertIn("手动代理", label)

            url, label = portable_updater.resolve_proxy({"proxy_mode": "direct", "proxy_url": "x"})
            self.assertIsNone(url)
            self.assertIn("直连", label)

    def test_build_session_respects_proxy_and_trust_env_false(self):
        session = portable_updater._build_session("http://127.0.0.1:7890")
        try:
            self.assertFalse(session.trust_env)
            self.assertEqual(
                {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"},
                session.proxies,
            )
        finally:
            session.close()

        direct = portable_updater._build_session(None)
        try:
            self.assertFalse(direct.trust_env)
            self.assertEqual({}, direct.proxies)
        finally:
            direct.close()


class UpdateCheckAndApplyTest(unittest.TestCase):
    def test_check_updates_compares_local_and_remote(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / portable_updater.VERSION_META_FILE).write_text(
                json.dumps(
                    {
                        "repo": "mxh110708/may-bd2-auto",
                        "branch": "main",
                        "sha": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                        "short_sha": "1111111",
                        "author": "mxh",
                        "date": "2026-12-05T10:00:00Z",
                        "message": "old commit",
                    }
                ),
                encoding="utf-8",
            )
            api_payload = [
                {
                    "sha": "3333333ccccccccccccccccccccccccccccccccc",
                    "commit": {
                        "author": {"name": "mxh", "date": "2026-12-05T12:00:00Z"},
                        "message": "newest commit\n\ndetails",
                    },
                },
                {
                    "sha": "2222222bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                    "commit": {
                        "author": {"name": "mxh", "date": "2026-12-05T11:00:00Z"},
                        "message": "middle commit",
                    },
                },
                {
                    "sha": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "commit": {
                        "author": {"name": "mxh", "date": "2026-12-05T10:00:00Z"},
                        "message": "old commit",
                    },
                },
            ]
            fake_session = mock.MagicMock()
            fake_session.get.return_value = _FakeResponse(200, json_data=api_payload)
            result = portable_updater.check_updates(
                root=root,
                cfg={
                    "proxy_mode": "direct",
                    "proxy_url": "",
                    "repo": "mxh110708/may-bd2-auto",
                    "branch": "main",
                },
                session=fake_session,
            )
            self.assertTrue(result["has_update"])
            self.assertEqual(2, result["behind_count"])
            self.assertTrue(result["can_apply"])
            self.assertEqual("3333333", result["remote"].short_sha)
            self.assertEqual("newest commit", result["remote"].message)
            self.assertEqual(3, len(result["commits"]))

    def test_download_stage_and_apply_preserves_user_data_and_runtime(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("may-bd2-auto-newsha/main.py", "print('v2')\n")
            archive.writestr("may-bd2-auto-newsha/src/new_file.py", "VALUE = 2\n")
            archive.writestr("may-bd2-auto-newsha/README.md", "# Updated\n")
        zip_bytes = buf.getvalue()

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "main.py").write_text("print('v1')\n", encoding="utf-8")
            (root / "src").mkdir()
            (root / "src" / "old_file.py").write_text("OLD = 1\n", encoding="utf-8")
            (root / "runtime").mkdir()
            (root / "runtime" / "python.exe").write_bytes(b"py")
            (root / "configs").mkdir()
            (root / "configs" / "updater.json").write_text('{"proxy_mode":"manual"}', encoding="utf-8")
            (root / "logs").mkdir()
            (root / "logs" / "app.log").write_text("keep", encoding="utf-8")
            (root / "MayBD2Auto.exe").write_bytes(b"exe")

            target = portable_updater.CommitInfo(
                sha="abcdef1234567890abcdef1234567890abcdef12",
                short_sha="abcdef1",
                author="mxh",
                date="2026-12-05 20:00:00",
                message="release v2",
            )
            progress = []
            fake_session = mock.MagicMock()
            fake_session.get.return_value = _FakeResponse(200, content=zip_bytes)

            staging = portable_updater.download_and_stage_update(
                target=target,
                root=root,
                progress_cb=lambda d, t: progress.append((d, t)),
                session=fake_session,
            )
            self.assertTrue((staging / "main.py").is_file())
            self.assertTrue((staging / portable_updater.VERSION_META_FILE).is_file())
            self.assertTrue(progress)

            portable_updater.apply_staged_files(root, staging)
            self.assertEqual("print('v2')\n", (root / "main.py").read_text(encoding="utf-8"))
            self.assertTrue((root / "src" / "new_file.py").is_file())
            self.assertFalse((root / "src" / "old_file.py").exists())
            self.assertFalse((root / "_update_staging").exists())
            # Protected directories & files untouched
            self.assertEqual(b"py", (root / "runtime" / "python.exe").read_bytes())
            self.assertEqual(
                '{"proxy_mode":"manual"}',
                (root / "configs" / "updater.json").read_text(encoding="utf-8"),
            )
            self.assertEqual("keep", (root / "logs" / "app.log").read_text(encoding="utf-8"))
            self.assertEqual(b"exe", (root / "MayBD2Auto.exe").read_bytes())
            local_after = portable_updater.read_local_commit(root)
            self.assertEqual("abcdef1", local_after.short_sha)


class PortableUpdaterUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_about_page_shows_portable_updater_and_saves_proxy(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            panel = PortableUpdaterPanel(app_dir=root)
            self.assertTrue(panel.proxy_input.isHidden())

            panel.set_proxy_mode("manual")
            self.assertFalse(panel.proxy_input.isHidden())
            panel.set_proxy_url("127.0.0.1:7890")
            cfg = portable_updater.load_updater_config(root)
            self.assertEqual("manual", cfg["proxy_mode"])
            self.assertEqual("127.0.0.1:7890", cfg["proxy_url"])
            self.assertIn("http://127.0.0.1:7890", panel.proxy_hint.text())

            panel.set_proxy_mode("direct")
            self.assertTrue(panel.proxy_input.isHidden())
            self.assertIn("直连", panel.proxy_hint.text())

            local = portable_updater.CommitInfo("aaa", "aaaaaaa", "mxh", "2026-12-05 10:00:00", "old")
            remote = portable_updater.CommitInfo("bbb", "bbbbbbb", "mxh", "2026-12-05 12:00:00", "new")
            self.assertFalse(hasattr(panel, "compare_table"))
            self.assertFalse(hasattr(panel, "history_table"))
            panel.apply_check_result(
                {
                    "local": local,
                    "remote": remote,
                    "commits": [remote, local],
                    "has_update": True,
                    "behind_count": 1,
                }
            )
            self.assertIn("新版本", panel.status_hint.text())
            panel.apply_check_result(
                {
                    "local": remote,
                    "remote": remote,
                    "commits": [remote],
                    "has_update": False,
                    "behind_count": 0,
                }
            )
            self.assertIn("最新", panel.status_hint.text())

        page = AboutPage(SimpleNamespace(about_tab=None))
        self.assertIsNotNone(page.portable_updater)
        self.assertFalse(page.check_button.isHidden())

    def test_can_apply_in_place_defaults_true_for_non_git_dirs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("MAY_BD2_PORTABLE", None)
                self.assertTrue(portable_updater.can_apply_in_place(root))
            (root / ".git").mkdir()
            self.assertFalse(portable_updater.can_apply_in_place(root))

    def test_about_page_uses_portable_updater_when_ok_update_card_has_no_pyappify(self):
        from PySide6.QtWidgets import QWidget

        fake_ok_card = QWidget()
        fake_ok_card.pyappify_module = SimpleNamespace(pyappify_version=None)
        window = SimpleNamespace(about_tab=SimpleNamespace(update_card=fake_ok_card))

        page = AboutPage(window)
        self.assertIsNotNone(page.portable_updater)
        self.assertTrue(fake_ok_card.isHidden())
        with mock.patch.object(page.portable_updater, "check_for_updates") as check:
            page.check_for_updates()
            check.assert_called_once()

    def test_about_page_always_uses_portable_updater_by_default(self):
        from PySide6.QtWidgets import QWidget

        fake_ok_card = QWidget()
        fake_ok_card.pyappify_module = SimpleNamespace(pyappify_version="1.2.3")
        window = SimpleNamespace(about_tab=SimpleNamespace(update_card=fake_ok_card))

        page = AboutPage(window)
        self.assertIsNotNone(page.portable_updater)
        self.assertTrue(fake_ok_card.isHidden())


if __name__ == "__main__":
    unittest.main()
