"""Unit tests for the Alas-style portable auto-updater and proxy configuration."""

from __future__ import annotations

import io
import json
import os
import subprocess
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.ui.shell.about_page import AboutPage, PortableUpdaterPanel
from src.ui.shell.startup_update_dialog import StartupUpdateDialog
from src.utils import portable_updater, startup_update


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
        self.assertEqual(
            "http://127.0.0.1:7890", portable_updater.normalize_proxy_url("127.0.0.1:7890")
        )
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
    def test_official_update_channel_ignores_copied_branch_and_keeps_proxy(self):
        for channel, copied in (("beta", "main"), ("main", "beta")):
            with (
                self.subTest(channel=channel),
                tempfile.TemporaryDirectory() as folder,
                mock.patch.object(portable_updater, "DEFAULT_BRANCH", channel),
            ):
                root = Path(folder)
                self.assertEqual(channel, portable_updater.load_updater_config(root)["branch"])
                path = root / portable_updater.CONFIG_REL_PATH
                path.parent.mkdir()
                raw = json.dumps({"branch": copied, "proxy_mode": "direct"}).encode()
                path.write_bytes(raw)
                cfg = portable_updater.load_updater_config(root)
                self.assertEqual(channel, cfg["branch"])
                self.assertEqual("direct", cfg["proxy_mode"])
                self.assertEqual(raw, path.read_bytes())
                saved = portable_updater.save_updater_config({**cfg, "branch": copied}, root)
                self.assertEqual(channel, saved["branch"])
                custom = portable_updater.save_updater_config({"branch": "dev"}, root)
                self.assertEqual("dev", custom["branch"])

    def test_updater_leaves_legacy_user_folders_untouched(self):
        self.assertIn("plugins", portable_updater.PROTECTED_TOP_LEVEL)
        self.assertFalse(portable_updater.is_update_path("plugins/local/settings.json"))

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
            self.assertIn(
                f"sha={portable_updater.DEFAULT_BRANCH}&", fake_session.get.call_args.args[0]
            )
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
            (root / "configs" / "updater.json").write_text(
                '{"proxy_mode":"manual"}', encoding="utf-8"
            )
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
                [
                    "git",
                    "-C",
                    str(repo_root),
                    "check-attr",
                    "export-ignore",
                    "--",
                    *excluded,
                    *included,
                ],
                text=True,
                encoding="utf-8",
                # Windows 环境模拟结束后，原生环境可能丢失值为空的 Git 配置项。
                env=os.environ.copy(),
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
        raw = f"https://raw.githubusercontent.com/mxh110708/may-bd2-auto/{target_sha}"
        raw_files = {
            f"{raw}/recognition-assets/template-assets/image/%2B9.png": b"PNG+9",
            f"{raw}/src/mod.py": b"MOD = 2\n",
            f"{raw}/src/rename_new.py": b"RENAMED = True\n",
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
                json.dumps(
                    {"repo": portable_updater.DEFAULT_REPO, "branch": "main", "sha": base_sha}
                ),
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
            (root / "configs" / "updater.json").write_text(
                '{"proxy_mode":"system"}', encoding="utf-8"
            )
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
            manifest = json.loads(
                (staging / portable_updater.UPDATE_MANIFEST_FILE).read_text(encoding="utf-8")
            )
            self.assertEqual("incremental", manifest["mode"])
            self.assertTrue(progress)
            self.assertTrue(statuses)

            portable_updater.apply_staged_files(root, staging)
            self.assertEqual("KEEP = 1\n", (root / "src" / "keep.py").read_text(encoding="utf-8"))
            self.assertEqual("MOD = 2\n", (root / "src" / "mod.py").read_text(encoding="utf-8"))
            self.assertEqual(
                "RENAMED = True\n", (root / "src" / "rename_new.py").read_text(encoding="utf-8")
            )
            self.assertEqual(
                b"PNG+9",
                (root / "recognition-assets" / "template-assets" / "image" / "+9.png").read_bytes(),
            )
            self.assertFalse((root / "src" / "sub" / "old.py").exists())
            self.assertFalse(
                (root / "src" / "sub" / "__pycache__" / "old.cpython-312.pyc").exists()
            )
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
                json.dumps(
                    {"repo": portable_updater.DEFAULT_REPO, "branch": "main", "sha": base_sha}
                ),
                encoding="utf-8",
            )
            (root / "main.py").write_text("print('keep')\n", encoding="utf-8")

            target = portable_updater.CommitInfo(
                target_sha, "2222222", "mxh", "2026-12-06 16:00:00", "tests only"
            )
            fake_session = mock.MagicMock()
            fake_session.get.side_effect = fake_get

            staging = portable_updater.download_and_stage_update(
                target=target, root=root, session=fake_session
            )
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
                        "files": [
                            {"filename": f"src/f{i}.py", "status": "modified"} for i in range(300)
                        ],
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

                    target = portable_updater.CommitInfo(
                        target_sha, "2222222", "mxh", "2026-12-06 16:00:00", "full"
                    )
                    fake_session = mock.MagicMock()
                    fake_session.get.side_effect = fake_get

                    staging = portable_updater.download_and_stage_update(
                        target=target, root=root, session=fake_session
                    )
                    self.assertTrue(any("codeload.github.com" in u for u in requested_urls))
                    if label == "different_repo_in_meta":
                        self.assertFalse(any("/compare/" in u for u in requested_urls))
                    manifest = json.loads(
                        (staging / portable_updater.UPDATE_MANIFEST_FILE).read_text(
                            encoding="utf-8"
                        )
                    )
                    self.assertEqual("full", manifest["mode"])

                    portable_updater.apply_staged_files(root, staging)
                    self.assertEqual(
                        "print('full')\n", (root / "main.py").read_text(encoding="utf-8")
                    )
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
                json.dumps(
                    {"sha": "aaaaaaa111111111111111111111111111111111", "short_sha": "aaaaaaa"}
                ),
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
            self.assertEqual(
                "FRESH\n", (full_root / "src" / "fresh.py").read_text(encoding="utf-8")
            )
            self.assertFalse((full_root / "src" / "old.py").exists())
            self.assertFalse((full_root / "_update_staging").exists())

    def test_check_updates_forwards_timeout_and_cancel_event_aborts_download(self):
        base_sha = "1111111111111111111111111111111111111111"
        target_sha = "2222222222222222222222222222222222222222"

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            fake_session = mock.MagicMock()
            fake_session.get.return_value = _FakeResponse(
                200,
                json_data=[
                    {
                        "sha": target_sha,
                        "commit": {
                            "author": {"name": "mxh", "date": "2026-12-06T12:00:00Z"},
                            "message": "newest",
                        },
                    }
                ],
            )
            portable_updater.check_updates(
                root=root,
                cfg={
                    "proxy_mode": "direct",
                    "proxy_url": "",
                    "repo": portable_updater.DEFAULT_REPO,
                    "branch": "main",
                },
                timeout=6,
                session=fake_session,
            )
            self.assertEqual(6, fake_session.get.call_args.kwargs["timeout"])

            # Incremental path cancel
            (root / portable_updater.VERSION_META_FILE).write_text(
                json.dumps(
                    {"repo": portable_updater.DEFAULT_REPO, "branch": "main", "sha": base_sha}
                ),
                encoding="utf-8",
            )
            cancel = threading.Event()
            cancel.set()
            target = portable_updater.CommitInfo(
                target_sha, "2222222", "mxh", "2026-12-06 16:00:00", "cancel"
            )
            with self.assertRaises(portable_updater.UpdateCancelledError):
                portable_updater.download_and_stage_update(
                    target=target,
                    root=root,
                    session=fake_session,
                    cancel_event=cancel,
                )
            self.assertFalse((root / "_update_staging").exists())

            # Full-zip path cancel mid-stream
            (root / portable_updater.VERSION_META_FILE).unlink()
            cancel_mid = threading.Event()

            class _SlowZipResponse(_FakeResponse):
                def iter_content(self, chunk_size: int = 65536):
                    yield b"chunk1"
                    cancel_mid.set()
                    yield b"chunk2"

            fake_session.get.return_value = _SlowZipResponse(200, content=b"chunk1chunk2")
            with self.assertRaises(portable_updater.UpdateCancelledError):
                portable_updater.download_and_stage_update(
                    target=target,
                    root=root,
                    session=fake_session,
                    cancel_event=cancel_mid,
                )
            self.assertFalse((root / "_update_staging").exists())

    def test_launch_detached_apply_forwards_extra_args_to_relaunch(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            captured_cmds: list[list[str]] = []

            def fake_popen(cmd, **_kwargs):
                captured_cmds.append(list(cmd))

            helper_path = portable_updater.launch_detached_apply(
                base,
                base / "_update_staging",
                pid=0,
                popen=fake_popen,
                extra_args=(portable_updater.SKIP_STARTUP_UPDATE_FLAG,),
            )
            self.assertEqual(1, len(captured_cmds))
            self.assertEqual(portable_updater.SKIP_STARTUP_UPDATE_FLAG, captured_cmds[0][-1])

            script_text = helper_path.read_text(encoding="utf-8")
            self.assertIn("relaunch_args = sys.argv[4:]", script_text)
            self.assertIn("*relaunch_args", script_text)


class PortableUpdaterUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_channel_selection_persists_and_invalidates_stale_download(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            panel = PortableUpdaterPanel(app_dir=root)
            self.addCleanup(panel.close)
            first = panel.channel.value()
            other = "main" if first == "beta" else "beta"
            panel.apply_check_result({"has_update": True, "remote": object()})
            panel.channel._buttons[other].click()
            self.assertIsNone(panel._last_result)
            self.assertEqual(other, portable_updater.load_updater_config(root)["branch"])
            panel._checking = True
            panel.channel._buttons[first].click()
            self.assertEqual(other, panel.channel.value())
            panel._checking = False
            panel.channel._buttons[first].click()
            self.assertEqual(first, portable_updater.load_updater_config(root)["branch"])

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

            local = portable_updater.CommitInfo(
                "aaa", "aaaaaaa", "mxh", "2026-12-05 10:00:00", "old"
            )
            remote = portable_updater.CommitInfo(
                "bbb", "bbbbbbb", "mxh", "2026-12-05 12:00:00", "new"
            )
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

    def test_about_page_schedule_reflects_prelaunch_skip_and_never_auto_restarts(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            item = SimpleNamespace(
                badge="", set_badge=lambda text, _kind="": setattr(item, "badge", text)
            )
            sidebar = SimpleNamespace(items={"about": item})
            page = AboutPage(SimpleNamespace(about_tab=None), sidebar=sidebar)
            page.portable_updater._app_dir = root
            page.portable_updater.set_auto_update_on_start(True)

            local = portable_updater.CommitInfo(
                "aaa", "aaaaaaa", "mxh", "2026-12-06 10:00:00", "old"
            )
            remote = portable_updater.CommitInfo(
                "bbb", "bbbbbbb", "mxh", "2026-12-06 12:00:00", "new"
            )
            result = {
                "local": local,
                "remote": remote,
                "commits": [remote, local],
                "has_update": True,
                "behind_count": 1,
            }

            with (
                mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}, clear=False),
                mock.patch.object(portable_updater, "can_apply_in_place", return_value=True),
                mock.patch.object(page.portable_updater, "check_for_updates") as check_mock,
                mock.patch.object(page.portable_updater, "start_update") as start_mock,
                mock.patch("src.ui.shell.about_page.QTimer.singleShot") as timer_mock,
                mock.patch.object(startup_update, "skipped_by_flag", False),
                mock.patch.object(startup_update, "prelaunch_checked", True),
                mock.patch.object(startup_update, "prelaunch_result", result),
                mock.patch.object(startup_update, "prelaunch_error", None),
            ):
                page.schedule_portable_check()
                check_mock.assert_not_called()
                start_mock.assert_not_called()
                timer_mock.assert_not_called()
                self.assertEqual("新", item.badge)
                self.assertFalse(page.portable_update_button.isHidden())

            # When relaunched right after applying an update (--skip-startup-
            # update), skip scheduling
            with (
                mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}, clear=False),
                mock.patch.object(portable_updater, "can_apply_in_place", return_value=True),
                mock.patch("src.ui.shell.about_page.QTimer.singleShot") as timer_mock,
                mock.patch.object(startup_update, "skipped_by_flag", True),
                mock.patch.object(startup_update, "prelaunch_checked", False),
            ):
                page.schedule_portable_check()
                timer_mock.assert_not_called()

            # When auto_update_on_start is False and auto_check_on_start is True,
            # schedule check-only
            page.portable_updater.set_auto_update_on_start(False)
            with (
                mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}, clear=False),
                mock.patch.object(portable_updater, "can_apply_in_place", return_value=True),
                mock.patch("src.ui.shell.about_page.QTimer.singleShot") as timer_mock,
                mock.patch.object(startup_update, "skipped_by_flag", False),
                mock.patch.object(startup_update, "prelaunch_checked", False),
            ):
                page.schedule_portable_check()
                timer_mock.assert_called_once_with(2500, page.start_startup_check)

    def test_manual_update_staged_passes_skip_startup_flag(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            page = AboutPage(SimpleNamespace(about_tab=None))
            page.portable_updater._app_dir = root
            staging = root / "_update_staging" / "patch"
            staging.mkdir(parents=True)
            with (
                mock.patch.object(portable_updater, "launch_detached_apply") as launch_mock,
                mock.patch("src.ui.shell.about_page.QTimer.singleShot") as timer_mock,
            ):
                page._portable_update_staged(str(staging))
                launch_mock.assert_called_once_with(
                    root,
                    staging,
                    extra_args=(portable_updater.SKIP_STARTUP_UPDATE_FLAG,),
                )
                timer_mock.assert_called_once()

    def test_startup_check_network_failure_skips_silently_while_manual_shows_error(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            page = AboutPage(SimpleNamespace(about_tab=None))
            page.portable_updater._app_dir = root

            with mock.patch.object(page.portable_updater, "check_for_updates"):
                page.start_startup_check()
                page._portable_check_failed("连接 GitHub 超时")
                self.assertTrue(page.error_text.isHidden())
                self.assertIn("已跳过", page.portable_updater.status_hint.text())

                page.check_for_updates()
                page._portable_check_failed("manual offline error")
                self.assertFalse(page.error_text.isHidden())
                self.assertIn("manual offline error", page.error_text.text())


class PrelaunchAutoUpdateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_take_skip_flag_removes_all_occurrences(self):
        argv = ["main.py", "--skip-startup-update", "--other", "--skip-startup-update"]
        self.assertTrue(startup_update.take_skip_flag(argv))
        self.assertEqual(["main.py", "--other"], argv)
        self.assertFalse(startup_update.take_skip_flag(argv))

    def test_should_run_prelaunch_guards(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            portable_updater.save_updater_config({"auto_update_on_start": True}, root)

            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}, clear=False):
                self.assertTrue(startup_update.should_run_prelaunch(root))
                self.assertFalse(startup_update.should_run_prelaunch(root, skip_flag=True))
                self.assertFalse(startup_update.should_run_prelaunch(root, in_clone=True))
                self.assertFalse(startup_update.should_run_prelaunch(root, scheduled=True))

            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}, clear=False):
                self.assertFalse(startup_update.should_run_prelaunch(root))

            portable_updater.save_updater_config({"auto_update_on_start": False}, root)
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}, clear=False):
                self.assertFalse(startup_update.should_run_prelaunch(root))

            portable_updater.save_updater_config({"auto_update_on_start": True}, root)
            (root / ".git").mkdir()
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}, clear=False):
                self.assertFalse(startup_update.should_run_prelaunch(root))

    def test_run_prelaunch_update_opens_dialog_and_exits_for_apply_when_update_ready(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            portable_updater.save_updater_config({"auto_update_on_start": True}, root)
            staging = root / "_update_staging" / "patch"
            staging.mkdir(parents=True)

            local = portable_updater.CommitInfo(
                "aaa", "aaaaaaa", "mxh", "2026-12-06 10:00:00", "old"
            )
            remote = portable_updater.CommitInfo(
                "bbb", "bbbbbbb", "mxh", "2026-12-06 12:00:00", "new"
            )
            check_result = {
                "local": local,
                "remote": remote,
                "commits": [remote, local],
                "has_update": True,
                "behind_count": 1,
                "proxy_label": "系统代理",
            }
            launch_mock = mock.MagicMock()

            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}, clear=False):
                outcome = startup_update.run_prelaunch_update(
                    root=root,
                    check_fn=lambda **_kw: check_result,
                    dialog_runner=lambda _app_dir, _cfg, _res: ("apply", staging),
                    launch_apply=launch_mock,
                )
            self.assertEqual(startup_update.ACTION_EXIT_FOR_APPLY, outcome)
            launch_mock.assert_called_once_with(
                root,
                staging,
                extra_args=(startup_update.SKIP_FLAG,),
            )

    def test_run_prelaunch_update_handles_skip_no_update_and_network_error(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            portable_updater.save_updater_config({"auto_update_on_start": True}, root)
            local = portable_updater.CommitInfo(
                "aaa", "aaaaaaa", "mxh", "2026-12-06 10:00:00", "old"
            )
            remote = portable_updater.CommitInfo(
                "bbb", "bbbbbbb", "mxh", "2026-12-06 12:00:00", "new"
            )

            # User skips in dialog -> cleans staging, records result, continues opening app
            (root / "_update_staging" / "partial").mkdir(parents=True)
            launch_mock = mock.MagicMock()
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}, clear=False):
                outcome = startup_update.run_prelaunch_update(
                    root=root,
                    check_fn=lambda **_kw: {
                        "local": local,
                        "remote": remote,
                        "has_update": True,
                        "behind_count": 1,
                    },
                    dialog_runner=lambda _app_dir, _cfg, _res: ("skip", None),
                    launch_apply=launch_mock,
                )
            self.assertEqual(startup_update.ACTION_CONTINUE, outcome)
            self.assertTrue(startup_update.prelaunch_checked)
            self.assertTrue(startup_update.prelaunch_result["has_update"])
            self.assertFalse((root / "_update_staging").exists())
            launch_mock.assert_not_called()

            # Already up to date -> dialog never opened
            dialog_mock = mock.MagicMock()
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}, clear=False):
                outcome = startup_update.run_prelaunch_update(
                    root=root,
                    check_fn=lambda **_kw: {
                        "local": remote,
                        "remote": remote,
                        "has_update": False,
                        "behind_count": 0,
                    },
                    dialog_runner=dialog_mock,
                    launch_apply=launch_mock,
                )
            self.assertEqual(startup_update.ACTION_CONTINUE, outcome)
            dialog_mock.assert_not_called()

            # Network error -> dialog never opened, records error, continues opening app
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}, clear=False):
                outcome = startup_update.run_prelaunch_update(
                    root=root,
                    check_fn=mock.MagicMock(side_effect=RuntimeError("连接 GitHub 超时")),
                    dialog_runner=dialog_mock,
                    launch_apply=launch_mock,
                )
            self.assertEqual(startup_update.ACTION_CONTINUE, outcome)
            self.assertTrue(startup_update.prelaunch_checked)
            self.assertIn("超时", startup_update.prelaunch_error or "")
            dialog_mock.assert_not_called()

    def test_startup_update_dialog_progress_apply_skip_and_retry(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            local = portable_updater.CommitInfo(
                "1111111", "1111111", "mxh", "2026-12-06 10:00:00", "old"
            )
            remote = portable_updater.CommitInfo(
                "2222222", "2222222", "mxh", "2026-12-06 12:00:00", "fix startup"
            )
            cfg = portable_updater.load_updater_config(root)

            dialog = StartupUpdateDialog(
                app_dir=root,
                cfg=cfg,
                local=local,
                remote=remote,
                behind_count=2,
                proxy_label="系统代理 (http://127.0.0.1:2080)",
                auto_start=False,
            )
            self.assertTrue(dialog.windowTitle().startswith("May BD2 Auto "))
            self.assertIn("1111111", dialog.version_label.text())
            self.assertIn("2222222", dialog.version_label.text())
            self.assertIn("落后 2 个提交", dialog.version_label.text())

            dialog._on_status("正在增量更新（1/3）…")
            dialog._on_progress(32 * 1024, 0)
            self.assertIn("32 KB", dialog.status_label.text())
            dialog._on_progress(5 * 1024 * 1024, 20 * 1024 * 1024)
            self.assertIn("5.0 MB / 20.0 MB (25%)", dialog.status_label.text())
            self.assertEqual(25, dialog.progress_bar.value())

            # Failure shows error + retry button + auto-skip countdown
            dialog._on_failed("连接超时")
            self.assertFalse(dialog.error_label.isHidden())
            self.assertFalse(dialog.retry_button.isHidden())
            self.assertIn("连接超时", dialog.error_label.text())
            self.assertTrue(dialog._auto_skip_timer.isActive())

            # Skip stops timer, sets cancel event, sets action="skip"
            dialog.skip_update()
            self.assertFalse(dialog._auto_skip_timer.isActive())
            self.assertTrue(dialog._cancel_event.is_set())
            self.assertEqual("skip", dialog.action)

            # Staged sets action="apply" and staging_dir
            dialog2 = StartupUpdateDialog(
                app_dir=root,
                cfg=cfg,
                local=local,
                remote=remote,
                behind_count=1,
                auto_start=False,
            )
            with mock.patch("src.ui.shell.startup_update_dialog.QTimer.singleShot") as timer_mock:
                dialog2._on_staged(str(root / "_update_staging" / "patch"))
                self.assertEqual("apply", dialog2.action)
                self.assertEqual(str(root / "_update_staging" / "patch"), dialog2.staging_dir)
                self.assertEqual(100, dialog2.progress_bar.value())
                self.assertFalse(dialog2.skip_button.isEnabled())
                timer_mock.assert_called_once()

    def test_main_py_runs_prelaunch_update_before_importing_ok(self):
        main_src = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
        prelaunch_pos = main_src.index("startup_update.run_prelaunch_update(")
        import_ok_pos = main_src.index("import ok")
        ok_init_pos = main_src.index("ok_instance = ok.OK(config)")
        self.assertLess(prelaunch_pos, import_ok_pos)
        self.assertLess(prelaunch_pos, ok_init_pos)


if __name__ == "__main__":
    unittest.main()
