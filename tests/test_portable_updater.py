"""Unit tests for the Alas-style portable auto-updater and proxy configuration."""

from __future__ import annotations

import io
import json
import os
import subprocess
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

    def test_gitattributes_export_ignore_excludes_tests_and_dev_files(self):
        repo_root = Path(__file__).resolve().parents[1]
        gitattributes = (repo_root / ".gitattributes").read_text(encoding="utf-8")
        for expected in (
            "/tests export-ignore",
            "/.github export-ignore",
            "/.githooks export-ignore",
            "/docs export-ignore",
            "/scripts export-ignore",
            "/run_tests.ps1 export-ignore",
            "/requirements-dev.txt export-ignore",
            "/uv.lock export-ignore",
        ):
            with self.subTest(rule=expected):
                self.assertIn(expected, gitattributes)

        if (repo_root / ".git").exists():
            excluded = (
                "tests",
                ".github",
                ".githooks",
                "docs",
                "scripts",
                "run_tests.ps1",
                "requirements-dev.txt",
                "uv.lock",
            )
            included = (
                "main.py",
                "src/utils/portable_updater.py",
                "tools/clone_desktop/setup.ps1",
                "recognition-assets/template-assets/home.png",
            )
            out = subprocess.check_output(
                ["git", "-C", str(repo_root), "check-attr", "export-ignore", "--", *excluded, *included],
                text=True,
                encoding="utf-8",
            )
            attrs = {}
            for line in out.splitlines():
                path_part, _attr, val = line.rsplit(": ", 2)
                attrs[path_part] = val.strip()
            for rel in excluded:
                with self.subTest(excluded=rel):
                    self.assertEqual("set", attrs.get(rel))
            for rel in included:
                with self.subTest(included=rel):
                    self.assertEqual("unspecified", attrs.get(rel))

    def test_is_update_path_filters_runtime_and_rejects_unsafe_paths(self):
        for valid in (
            "main.py",
            "src/ui/shell/home.py",
            "recognition-assets/template-assets/image/+9.png",
            "tools/clone_desktop/setup.ps1",
        ):
            with self.subTest(valid=valid):
                self.assertTrue(portable_updater.is_update_path(valid))

        for invalid in (
            "tests/test_a.py",
            "scripts/build_portable.ps1",
            "tools/dev/render_home.py",
            "recognition-assets/other.png",
            "configs/updater.json",
            "runtime/python.exe",
            "../escape.py",
            "/main.py",
            "src\\a.py",
            "src2/a.py",
            "C:/main.py",
            "",
        ):
            with self.subTest(invalid=invalid):
                self.assertFalse(portable_updater.is_update_path(invalid))

    def test_incremental_update_stages_applies_and_cleans_stale_files(self):
        base_sha = "1111111111111111111111111111111111111111"
        target_sha = "2222222222222222222222222222222222222222"
        compare_payload = {
            "status": "ahead",
            "files": [
                {"filename": "recognition-assets/template-assets/image/+9.png", "status": "added"},
                {"filename": "src/mod.py", "status": "modified"},
                {"filename": "src/sub/old.py", "status": "removed"},
                {
                    "filename": "src/rename_new.py",
                    "previous_filename": "src/rename_old.py",
                    "status": "renamed",
                },
                {"filename": "tests/ignored.py", "status": "modified"},
            ],
        }
        raw_files = {
            f"https://raw.githubusercontent.com/mxh110708/may-bd2-auto/{target_sha}/recognition-assets/template-assets/image/%2B9.png": b"PNG+9",
            f"https://raw.githubusercontent.com/mxh110708/may-bd2-auto/{target_sha}/src/mod.py": b"MOD = 2\n",
            f"https://raw.githubusercontent.com/mxh110708/may-bd2-auto/{target_sha}/src/rename_new.py": b"RENAMED = True\n",
        }
        requested_urls: list[str] = []

        def fake_get(url, **_kwargs):
            requested_urls.append(url)
            if f"/compare/{base_sha}...{target_sha}" in url:
                return _FakeResponse(200, json_data=compare_payload)
            if url in raw_files:
                return _FakeResponse(200, content=raw_files[url])
            return _FakeResponse(404)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / portable_updater.VERSION_META_FILE).write_text(
                json.dumps({"repo": portable_updater.DEFAULT_REPO, "branch": "main", "sha": base_sha}),
                encoding="utf-8",
            )
            (root / "src" / "sub" / "__pycache__").mkdir(parents=True)
            (root / "src" / "keep.py").write_text("KEEP = 1\n", encoding="utf-8")
            (root / "src" / "mod.py").write_text("MOD = 1\n", encoding="utf-8")
            (root / "src" / "sub" / "old.py").write_text("OLD = 1\n", encoding="utf-8")
            (root / "src" / "sub" / "__pycache__" / "old.cpython-312.pyc").write_bytes(b"pyc")
            (root / "src" / "rename_old.py").write_text("OLD_NAME = 1\n", encoding="utf-8")
            (root / "runtime").mkdir()
            (root / "runtime" / "python.exe").write_bytes(b"py")
            (root / "configs").mkdir()
            (root / "configs" / "updater.json").write_text('{"proxy_mode":"system"}', encoding="utf-8")
            (root / "logs").mkdir()
            (root / "logs" / "app.log").write_text("log", encoding="utf-8")
            (root / "MayBD2Auto.exe").write_bytes(b"exe")

            target = portable_updater.CommitInfo(
                sha=target_sha,
                short_sha="2222222",
                author="mxh",
                date="2026-12-06 16:00:00",
                message="incremental test",
            )
            statuses: list[str] = []
            progress: list[tuple[int, int]] = []
            fake_session = mock.MagicMock()
            fake_session.get.side_effect = fake_get

            staging = portable_updater.download_and_stage_update(
                target=target,
                root=root,
                progress_cb=lambda d, t: progress.append((d, t)),
                status_cb=statuses.append,
                session=fake_session,
            )

            self.assertFalse(any("codeload.github.com" in u for u in requested_urls))
            self.assertFalse(any("tests/ignored.py" in u for u in requested_urls))
            self.assertTrue(any("%2B9.png" in u for u in requested_urls))
            manifest = json.loads((staging / portable_updater.UPDATE_MANIFEST_FILE).read_text(encoding="utf-8"))
            self.assertEqual("incremental", manifest["mode"])
            self.assertTrue(progress)
            self.assertTrue(statuses)

            portable_updater.apply_staged_files(root, staging)
            self.assertEqual("KEEP = 1\n", (root / "src" / "keep.py").read_text(encoding="utf-8"))
            self.assertEqual("MOD = 2\n", (root / "src" / "mod.py").read_text(encoding="utf-8"))
            self.assertEqual("RENAMED = True\n", (root / "src" / "rename_new.py").read_text(encoding="utf-8"))
            self.assertEqual(
                b"PNG+9",
                (root / "recognition-assets" / "template-assets" / "image" / "+9.png").read_bytes(),
            )
            self.assertFalse((root / "src" / "sub" / "old.py").exists())
            self.assertFalse((root / "src" / "sub" / "__pycache__" / "old.cpython-312.pyc").exists())
            self.assertFalse((root / "src" / "sub").exists())
            self.assertFalse((root / "src" / "rename_old.py").exists())
            self.assertFalse((root / "_update_staging").exists())
            self.assertEqual(b"py", (root / "runtime" / "python.exe").read_bytes())
            self.assertEqual(b"exe", (root / "MayBD2Auto.exe").read_bytes())
            self.assertEqual("2222222", portable_updater.read_local_commit(root).short_sha)

    def test_incremental_update_with_only_non_runtime_changes_downloads_zero_files(self):
        base_sha = "1111111111111111111111111111111111111111"
        target_sha = "2222222222222222222222222222222222222222"
        requested_urls: list[str] = []

        def fake_get(url, **_kwargs):
            requested_urls.append(url)
            if f"/compare/{base_sha}...{target_sha}" in url:
                return _FakeResponse(
                    200,
                    json_data={
                        "status": "ahead",
                        "files": [{"filename": "tests/foo.py", "status": "modified"}],
                    },
                )
            return _FakeResponse(500)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / portable_updater.VERSION_META_FILE).write_text(
                json.dumps({"repo": portable_updater.DEFAULT_REPO, "branch": "main", "sha": base_sha}),
                encoding="utf-8",
            )
            (root / "main.py").write_text("print('keep')\n", encoding="utf-8")

            target = portable_updater.CommitInfo(target_sha, "2222222", "mxh", "2026-12-06 16:00:00", "tests only")
            fake_session = mock.MagicMock()
            fake_session.get.side_effect = fake_get

            staging = portable_updater.download_and_stage_update(target=target, root=root, session=fake_session)
            self.assertEqual(1, len(requested_urls))
            self.assertIn("/compare/", requested_urls[0])
            portable_updater.apply_staged_files(root, staging)
            self.assertEqual("print('keep')\n", (root / "main.py").read_text(encoding="utf-8"))
            self.assertEqual("2222222", portable_updater.read_local_commit(root).short_sha)

    def test_incremental_update_falls_back_to_full_zip_on_edge_cases(self):
        base_sha = "1111111111111111111111111111111111111111"
        target_sha = "2222222222222222222222222222222222222222"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("may-bd2-auto-newsha/main.py", "print('full')\n")
            archive.writestr("may-bd2-auto-newsha/src/app.py", "FULL = True\n")
        zip_bytes = buf.getvalue()

        cases = [
            ("compare_404", portable_updater.DEFAULT_REPO, lambda u: _FakeResponse(404)),
            ("compare_403", portable_updater.DEFAULT_REPO, lambda u: _FakeResponse(403)),
            (
                "compare_diverged",
                portable_updater.DEFAULT_REPO,
                lambda u: _FakeResponse(200, json_data={"status": "diverged", "files": []}),
            ),
            (
                "compare_truncated_300",
                portable_updater.DEFAULT_REPO,
                lambda u: _FakeResponse(
                    200,
                    json_data={
                        "status": "ahead",
                        "files": [{"filename": f"src/f{i}.py", "status": "modified"} for i in range(300)],
                    },
                ),
            ),
            (
                "too_many_runtime_files",
                portable_updater.DEFAULT_REPO,
                lambda u: _FakeResponse(
                    200,
                    json_data={
                        "status": "ahead",
                        "files": [
                            {"filename": f"src/f{i}.py", "status": "modified"}
                            for i in range(portable_updater.MAX_INCREMENTAL_FILES + 1)
                        ],
                    },
                ),
            ),
            (
                "raw_download_500",
                portable_updater.DEFAULT_REPO,
                lambda u: (
                    _FakeResponse(
                        200,
                        json_data={
                            "status": "ahead",
                            "files": [{"filename": "src/app.py", "status": "modified"}],
                        },
                    )
                    if "/compare/" in u
                    else _FakeResponse(500)
                ),
            ),
            ("different_repo_in_meta", "other/repo", lambda u: _FakeResponse(500)),
        ]

        for label, meta_repo, compare_or_raw in cases:
            with self.subTest(case=label):
                requested_urls: list[str] = []

                def fake_get(url, **_kwargs):
                    requested_urls.append(url)
                    if "codeload.github.com" in url:
                        return _FakeResponse(200, content=zip_bytes)
                    return compare_or_raw(url)

                with tempfile.TemporaryDirectory() as folder:
                    root = Path(folder)
                    (root / portable_updater.VERSION_META_FILE).write_text(
                        json.dumps({"repo": meta_repo, "branch": "main", "sha": base_sha}),
                        encoding="utf-8",
                    )
                    (root / "main.py").write_text("print('old')\n", encoding="utf-8")
                    (root / "src").mkdir()
                    (root / "src" / "stale.py").write_text("STALE = 1\n", encoding="utf-8")

                    target = portable_updater.CommitInfo(target_sha, "2222222", "mxh", "2026-12-06 16:00:00", "full")
                    fake_session = mock.MagicMock()
                    fake_session.get.side_effect = fake_get

                    staging = portable_updater.download_and_stage_update(target=target, root=root, session=fake_session)
                    self.assertTrue(any("codeload.github.com" in u for u in requested_urls))
                    if label == "different_repo_in_meta":
                        self.assertFalse(any("/compare/" in u for u in requested_urls))
                    manifest = json.loads(
                        (staging / portable_updater.UPDATE_MANIFEST_FILE).read_text(encoding="utf-8")
                    )
                    self.assertEqual("full", manifest["mode"])

                    portable_updater.apply_staged_files(root, staging)
                    self.assertEqual("print('full')\n", (root / "main.py").read_text(encoding="utf-8"))
                    self.assertTrue((root / "src" / "app.py").is_file())
                    self.assertFalse((root / "src" / "stale.py").exists())

    def test_detached_helper_script_applies_incremental_and_full_updates(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            helper_path = portable_updater.launch_detached_apply(
                base, base / "_update_staging", pid=0, popen=lambda *_a, **_kw: None
            )
            script_text = helper_path.read_text(encoding="utf-8")
            ns: dict[str, object] = {}
            exec(compile(script_text, str(helper_path), "exec"), ns)
            apply_update = ns["apply_update"]

            # Incremental mode
            inc_root = base / "inc_app"
            (inc_root / "src").mkdir(parents=True)
            (inc_root / "src" / "keep.py").write_text("KEEP\n", encoding="utf-8")
            (inc_root / "src" / "remove_me.py").write_text("DEL\n", encoding="utf-8")
            inc_staging = inc_root / "_update_staging" / "patch"
            (inc_staging / "src").mkdir(parents=True)
            (inc_staging / "src" / "added.py").write_text("NEW\n", encoding="utf-8")
            (inc_staging / portable_updater.UPDATE_MANIFEST_FILE).write_text(
                json.dumps(
                    {
                        "mode": "incremental",
                        "upsert": ["src/added.py"],
                        "delete": ["src/remove_me.py"],
                    }
                ),
                encoding="utf-8",
            )
            (inc_staging / portable_updater.VERSION_META_FILE).write_text(
                json.dumps({"sha": "aaaaaaa111111111111111111111111111111111", "short_sha": "aaaaaaa"}),
                encoding="utf-8",
            )
            apply_update(inc_root, inc_staging)
            self.assertEqual("KEEP\n", (inc_root / "src" / "keep.py").read_text(encoding="utf-8"))
            self.assertEqual("NEW\n", (inc_root / "src" / "added.py").read_text(encoding="utf-8"))
            self.assertFalse((inc_root / "src" / "remove_me.py").exists())
            self.assertFalse((inc_root / "_update_staging").exists())

            # Full mode
            full_root = base / "full_app"
            (full_root / "src").mkdir(parents=True)
            (full_root / "src" / "old.py").write_text("OLD\n", encoding="utf-8")
            full_staging = full_root / "_update_staging" / "extract"
            (full_staging / "src").mkdir(parents=True)
            (full_staging / "src" / "fresh.py").write_text("FRESH\n", encoding="utf-8")
            (full_staging / portable_updater.UPDATE_MANIFEST_FILE).write_text(
                json.dumps({"mode": "full"}), encoding="utf-8"
            )
            apply_update(full_root, full_staging)
            self.assertEqual("FRESH\n", (full_root / "src" / "fresh.py").read_text(encoding="utf-8"))
            self.assertFalse((full_root / "src" / "old.py").exists())
            self.assertFalse((full_root / "_update_staging").exists())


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

    def test_about_page_always_hides_legacy_update_card_and_uses_portable_updater(self):
        from PySide6.QtWidgets import QWidget

        fake_ok_card = QWidget()
        window = SimpleNamespace(about_tab=SimpleNamespace(update_card=fake_ok_card))

        page = AboutPage(window)
        self.assertIsNotNone(page.portable_updater)
        self.assertTrue(fake_ok_card.isHidden())
        with mock.patch.object(page.portable_updater, "check_for_updates") as check:
            page.check_for_updates()
            check.assert_called_once()

    def test_progress_label_formats_kb_mb_and_status(self):
        with tempfile.TemporaryDirectory() as folder:
            panel = PortableUpdaterPanel(app_dir=Path(folder))
            panel._on_download_status("正在检查增量变更…")
            self.assertEqual("正在检查增量变更…", panel.progress_label.text())

            panel._on_download_progress(49152, 0)
            self.assertIn("48 KB", panel.progress_label.text())
            self.assertNotIn("0.0 MB", panel.progress_label.text())

            panel._on_download_progress(5 * 1024 * 1024, 48 * 1024 * 1024)
            self.assertIn("5.0 MB / 48.0 MB", panel.progress_label.text())
            self.assertIn("10%", panel.progress_label.text())

    def test_auto_update_on_start_config_and_toggle_persistence(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cfg = portable_updater.load_updater_config(root)
            self.assertFalse(cfg["auto_update_on_start"])

            panel = PortableUpdaterPanel(app_dir=root)
            self.assertFalse(panel.auto_update_toggle.isChecked())
            self.assertFalse(panel.auto_update_enabled())

            panel.set_auto_update_on_start(True)
            self.assertTrue(panel.auto_update_toggle.isChecked())
            self.assertTrue(panel.auto_update_enabled())
            self.assertTrue(portable_updater.load_updater_config(root)["auto_update_on_start"])

            reloaded = PortableUpdaterPanel(app_dir=root)
            self.assertTrue(reloaded.auto_update_toggle.isChecked())

            reloaded.set_auto_update_on_start(False)
            self.assertFalse(portable_updater.load_updater_config(root)["auto_update_on_start"])

    def test_startup_auto_update_triggers_download_and_apply_when_enabled_and_idle(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            page = AboutPage(SimpleNamespace(about_tab=None))
            page.portable_updater._app_dir = root
            page.portable_updater.set_auto_update_on_start(True)

            local = portable_updater.CommitInfo("aaa", "aaaaaaa", "mxh", "2026-12-06 10:00:00", "old")
            remote = portable_updater.CommitInfo("bbb", "bbbbbbb", "mxh", "2026-12-06 12:00:00", "new")
            result = {
                "local": local,
                "remote": remote,
                "commits": [remote, local],
                "has_update": True,
                "behind_count": 1,
            }

            with (
                mock.patch.object(page.portable_updater, "check_for_updates") as check_mock,
                mock.patch.object(page.portable_updater, "start_update") as start_mock,
                mock.patch.object(portable_updater, "can_apply_in_place", return_value=True),
                mock.patch.object(page, "_is_busy_for_auto_update", return_value=False),
                mock.patch.object(portable_updater, "launch_detached_apply") as launch_mock,
                mock.patch("src.ui.shell.about_page.QTimer.singleShot") as timer_mock,
            ):
                page.start_startup_check(auto_update=True)
                check_mock.assert_called_once()
                page._portable_check_finished(result)
                start_mock.assert_called_once()
                self.assertTrue(page._auto_updating)

                staging = root / "_update_staging" / "patch"
                staging.mkdir(parents=True)
                page._portable_update_staged(str(staging))
                launch_mock.assert_called_once_with(root, staging)
                timer_mock.assert_called_once()

    def test_startup_check_does_not_auto_download_when_disabled(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            page = AboutPage(SimpleNamespace(about_tab=None))
            page.portable_updater._app_dir = root
            page.portable_updater.set_auto_update_on_start(False)

            local = portable_updater.CommitInfo("aaa", "aaaaaaa", "mxh", "2026-12-06 10:00:00", "old")
            remote = portable_updater.CommitInfo("bbb", "bbbbbbb", "mxh", "2026-12-06 12:00:00", "new")
            result = {
                "local": local,
                "remote": remote,
                "commits": [remote, local],
                "has_update": True,
                "behind_count": 1,
            }

            with (
                mock.patch.object(page.portable_updater, "check_for_updates"),
                mock.patch.object(page.portable_updater, "start_update") as start_mock,
                mock.patch.object(portable_updater, "can_apply_in_place", return_value=True),
                mock.patch.object(page, "_is_busy_for_auto_update", return_value=False),
            ):
                page.start_startup_check(auto_update=False)
                page._portable_check_finished(result)
                start_mock.assert_not_called()
                self.assertFalse(page.portable_update_button.isHidden())

    def test_startup_network_failure_skips_update_without_blocking_ui(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            page = AboutPage(SimpleNamespace(about_tab=None))
            page.portable_updater._app_dir = root
            page.portable_updater.set_auto_update_on_start(True)

            with (
                mock.patch.object(page.portable_updater, "check_for_updates"),
                mock.patch.object(page.portable_updater, "start_update") as start_mock,
                mock.patch.object(portable_updater, "launch_detached_apply") as launch_mock,
            ):
                # Startup check network failure skips silently
                page.start_startup_check(auto_update=True)
                page._portable_check_failed("连接 GitHub 超时")
                self.assertTrue(page.error_text.isHidden())
                self.assertIn("已跳过", page.portable_updater.status_hint.text())
                self.assertFalse(page._pending_startup_auto_update)
                start_mock.assert_not_called()

                # Startup auto-download network failure skips silently & re-enables buttons
                page._start_portable_update(auto=True)
                page._portable_update_failed("下载更新包失败")
                self.assertTrue(page.error_text.isHidden())
                self.assertIn("已跳过", page.portable_updater.status_hint.text())
                self.assertTrue(page.check_button.isEnabled())
                self.assertTrue(page.portable_update_button.isEnabled())
                launch_mock.assert_not_called()

                # Manual check failure still displays error_text
                page.check_for_updates()
                page._portable_check_failed("manual offline error")
                self.assertFalse(page.error_text.isHidden())
                self.assertIn("manual offline error", page.error_text.text())

    def test_startup_auto_update_skips_when_app_is_busy(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            page = AboutPage(SimpleNamespace(about_tab=None))
            page.portable_updater._app_dir = root
            page.portable_updater.set_auto_update_on_start(True)

            local = portable_updater.CommitInfo("aaa", "aaaaaaa", "mxh", "2026-12-06 10:00:00", "old")
            remote = portable_updater.CommitInfo("bbb", "bbbbbbb", "mxh", "2026-12-06 12:00:00", "new")
            result = {
                "local": local,
                "remote": remote,
                "commits": [remote, local],
                "has_update": True,
                "behind_count": 1,
            }

            with (
                mock.patch.object(page.portable_updater, "check_for_updates"),
                mock.patch.object(page.portable_updater, "start_update") as start_mock,
                mock.patch.object(portable_updater, "can_apply_in_place", return_value=True),
                mock.patch.object(page, "_is_busy_for_auto_update", return_value=True),
                mock.patch.object(portable_updater, "launch_detached_apply") as launch_mock,
            ):
                # Busy when check finishes -> does not auto-download
                page.start_startup_check(auto_update=True)
                page._portable_check_finished(result)
                start_mock.assert_not_called()
                self.assertIn("任务运行中", page.portable_updater.status_hint.text())

                # Becomes busy before download finishes -> cancels auto-restart and cleans staging
                staging = root / "_update_staging" / "patch"
                staging.mkdir(parents=True)
                page._auto_updating = True
                page._portable_update_staged(str(staging))
                launch_mock.assert_not_called()
                self.assertFalse((root / "_update_staging").exists())
                self.assertTrue(page.check_button.isEnabled())
                self.assertTrue(page.portable_update_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
