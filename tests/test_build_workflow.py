import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD_WORKFLOW = ROOT / ".github" / "workflows" / "build.yml"
TEST_WORKFLOW = ROOT / ".github" / "workflows" / "test.yml"
BUILD_PORTABLE_SCRIPT = ROOT / "scripts" / "build_portable.ps1"
RUN_CHECKS_SCRIPT = ROOT / "scripts" / "run_checks.ps1"


class BuildWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = BUILD_WORKFLOW.read_text(encoding="utf-8")
        cls.test_workflow = TEST_WORKFLOW.read_text(encoding="utf-8")
        cls.build_portable_script = BUILD_PORTABLE_SCRIPT.read_text(encoding="utf-8")
        cls.run_checks_script = RUN_CHECKS_SCRIPT.read_text(encoding="utf-8")

    def test_portable_build_job_and_artifacts_are_configured(self):
        self.assertIn("workflow_dispatch:", self.workflow)
        self.assertIn("  build-portable:", self.workflow)
        self.assertIn(r".\scripts\build_portable.ps1", self.workflow)
        self.assertIn("dist/may-bd2-auto-portable-win64.zip", self.workflow)
        self.assertIn("dist/may-bd2-auto-portable-win64.zip.sha256", self.workflow)
        self.assertIn("Upload portable artifact", self.workflow)
        self.assertIn("Publish GitHub Release", self.workflow)
        self.assertNotIn("China", self.workflow)
        self.assertNotIn("Global", self.workflow)

    def test_sidecar_build_and_release_artifacts_are_configured(self):
        steps = dict(
            step.split("\n", 1)
            for step in self.workflow.split("\n      - name: ")[1:]
        )
        step_names = list(steps)
        upload_portable = step_names.index("Upload portable artifact")
        self.assertEqual(
            [
                "Set up .NET 8",
                "Build sidecar plugin package",
                "Upload sidecar plugin artifact",
                "Build full package",
                "Upload full package artifact",
            ],
            step_names[upload_portable + 1 : upload_portable + 6],
        )
        upload_full = step_names.index("Upload full package artifact")
        for release_step in ("Prepare release notes", "Publish GitHub Release"):
            self.assertLess(upload_full, step_names.index(release_step))

        setup = steps["Set up .NET 8"]
        self.assertIn("uses: actions/setup-dotnet@v4", setup)
        self.assertIn('dotnet-version: "8.0.x"', setup)

        build = steps["Build sidecar plugin package"]
        self.assertIn(r".\scripts\build_sidecar.ps1", build)
        self.assertIn(r'-OutputDir "dist\MayBD2Sidecar"', build)
        self.assertIn(r'-ZipPath "dist\may-bd2-auto-sidecar-win64.zip"', build)

        build_full = steps["Build full package"]
        self.assertIn(r".\scripts\build_full.ps1", build_full)
        self.assertIn(r'-PortableDir "dist\MayBD2Auto"', build_full)
        self.assertIn(r'-SidecarDir "dist\MayBD2Sidecar"', build_full)
        self.assertIn(r'-OutputDir "dist\MayBD2Auto-Full"', build_full)
        self.assertIn(r'-ZipPath "dist\may-bd2-auto-full-win64.zip"', build_full)

        upload = steps["Upload sidecar plugin artifact"]
        self.assertIn("uses: actions/upload-artifact@v7", upload)
        self.assertIn("name: may-bd2-auto-sidecar-win64", upload)
        self.assertIn("if-no-files-found: error", upload)
        self.assertIn("retention-days: 14", upload)
        upload_paths = upload.partition("          path: |\n")[2].splitlines()

        upload_full_step = steps["Upload full package artifact"]
        self.assertIn("uses: actions/upload-artifact@v7", upload_full_step)
        self.assertIn("name: may-bd2-auto-full-win64", upload_full_step)
        self.assertIn("if-no-files-found: error", upload_full_step)
        self.assertIn("retention-days: 14", upload_full_step)
        upload_full_paths = upload_full_step.partition("          path: |\n")[2].splitlines()

        release = steps["Publish GitHub Release"]
        release_files = release.partition("          files: |\n")[2].splitlines()
        for asset in (
            "dist/may-bd2-auto-sidecar-win64.zip",
            "dist/may-bd2-auto-sidecar-win64.zip.sha256",
        ):
            with self.subTest(asset=asset):
                self.assertIn(f"            {asset}", upload_paths)
                self.assertIn(f"            {asset}", release_files)
        for asset in (
            "dist/may-bd2-auto-full-win64.zip",
            "dist/may-bd2-auto-full-win64.zip.sha256",
        ):
            with self.subTest(asset=asset):
                self.assertIn(f"            {asset}", upload_full_paths)
                self.assertIn(f"            {asset}", release_files)

    def test_required_portable_scripts_exist_and_legacy_installer_files_are_removed(self):
        required = (
            "build_full.ps1",
            "build_portable.ps1",
            "build_sidecar.ps1",
            "check_commit_attribution.py",
            "check_dependency_exports.ps1",
            "prepare_release_notes.ps1",
            "refresh_dependencies.ps1",
            "run_checks.ps1",
        )
        for script in required:
            with self.subTest(script=script):
                self.assertTrue((ROOT / "scripts" / script).is_file())

        removed = (
            ROOT / "pyappify.yml",
            ROOT / "deploy.txt",
            ROOT / ".update_repo_gitignore",
            ROOT / "scripts" / "prepare_pyappify_launcher.ps1",
            ROOT / "scripts" / "restore_pyappify_launcher.ps1",
            ROOT / "scripts" / "select_pyappify_profile.ps1",
            ROOT / "src" / "compat" / "launcher_env.py",
            ROOT / "src" / "compat" / "launcher_self_update.py",
            ROOT / "src" / "compat" / "launcher_shortcut.py",
            ROOT / "src" / "compat" / "launcher_swap.py",
            ROOT / "src" / "compat" / "launcher_update_notice.py",
            ROOT / "src" / "compat" / "update_card_ui.py",
            ROOT / "src" / "compat" / "about_tab_layout.py",
            ROOT / "src" / "utils" / "scheduled_update.py",
        )
        for path in removed:
            with self.subTest(removed=path.name):
                self.assertFalse(path.exists())

    def test_portable_bundle_ships_required_runtime_assets(self):
        for entry in (
            '"main.py"',
            '"pyproject.toml"',
            '"requirements.txt"',
            '"src"',
            '"icons"',
            '"assets"',
            '"i18n"',
            r'"tools\clone_desktop"',
        ):
            with self.subTest(entry=entry):
                self.assertIn(entry, self.build_portable_script)
        self.assertNotIn('"pyappify.yml"', self.build_portable_script)
        self.assertTrue((ROOT / "icons" / "icon.ico").is_file())
        self.assertTrue((ROOT / "icons" / "icon.png").is_file())
        self.assertTrue((ROOT / "tools" / "clone_desktop" / "setup.ps1").is_file())
        self.assertTrue((ROOT / "tools" / "clone_desktop" / "CloneDesktop.cs").is_file())

    def test_portable_bundle_excludes_sidecar_plugin(self):
        script = self.build_portable_script.replace("\\", "/").casefold()
        self.assertNotIn("tools/sidecar", script)
        self.assertNotRegex(script, r"""["'](?:\./)?plugins(?:/|["'])""")
        copy_items = script.split("$copyitems = @(", 1)[1].split("\n)", 1)[0]
        self.assertNotRegex(copy_items, r"""["'](?:\./)?tools["']""")

    def test_run_checks_separates_focused_final_and_release_gates(self):
        self.assertIn(
            '[ValidateSet("Focused", "Final", "Release")]',
            self.run_checks_script,
        )
        self.assertIn('if ($Mode -eq "Focused")', self.run_checks_script)
        self.assertIn(
            '@("-m", "unittest", "discover", "-s", "tests", "-q")',
            self.run_checks_script,
        )
        self.assertIn('if ($Mode -eq "Release")', self.run_checks_script)
        self.assertIn('"check_dependency_exports.ps1"', self.run_checks_script)
        self.assertIn(
            '@("pip", "check", "--python", $pythonExecutable)',
            self.run_checks_script,
        )
        self.assertIn('"may-bd2-ruff-cache"', self.run_checks_script)
        self.assertIn('"may-bd2-pycache"', self.run_checks_script)
        self.assertNotIn("exit 0", self.run_checks_script)

    def test_test_workflow_checks_complete_commit_attribution(self):
        self.assertIn("          fetch-depth: 0", self.test_workflow)
        self.assertIn(
            "run: python scripts/check_commit_attribution.py",
            self.test_workflow,
        )

    def test_workflows_validate_uv_lock_and_exports(self):
        action = "astral-sh/setup-uv@08807647e7069bb48b6ef5acd8ec9567f424441b"
        for workflow in (self.workflow, self.test_workflow):
            with self.subTest(workflow=workflow[:20]):
                self.assertIn(action, workflow)
                self.assertIn('version: "0.13.13"', workflow)
                self.assertIn(r".\scripts\check_dependency_exports.ps1", workflow)

    def test_build_tests_do_not_receive_release_credentials(self):
        run_tests = self.workflow.split("      - name: Install dev dependencies and run tests", 1)[
            1
        ].split("      - name: Build portable package", 1)[0]
        for variable in (
            "GITHUB_TOKEN",
            "GH_TOKEN",
            "ACTIONS_RUNTIME_TOKEN",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
        ):
            with self.subTest(variable=variable):
                self.assertIn(f'{variable}: ""', run_tests)

    def test_build_tests_run_before_building_and_publishing(self):
        run_tests = self.workflow.index("      - name: Install dev dependencies and run tests")
        build_portable = self.workflow.index("      - name: Build portable package")
        publish = self.workflow.index("      - name: Publish GitHub Release")

        self.assertLess(run_tests, build_portable)
        self.assertLess(build_portable, publish)

    def _release_notes(self, tags_and_titles, release_tag, start_tag=""):
        """Run prepare_release_notes.ps1 in a throwaway repository whose
        commits carry the given titles and tags (None = untagged)."""
        script = ROOT / "scripts" / "prepare_release_notes.ps1"
        with tempfile.TemporaryDirectory() as temporary_directory:
            repo = Path(temporary_directory)
            env = {key: value for key, value in os.environ.items() if key != "GH_TOKEN"}

            def git(*args):
                subprocess.run(
                    ["git", *args], cwd=repo, env=env, check=True,
                    capture_output=True, text=True, encoding="utf-8",
                )

            git("init", "--quiet")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.com")
            for index, (title, tag) in enumerate(tags_and_titles):
                (repo / "file.txt").write_text(str(index), encoding="utf-8")
                git("add", "file.txt")
                git("commit", "--quiet", "-m", title)
                if tag:
                    git("tag", "-a", tag, "-m", tag)
            pwsh = shutil.which("pwsh")
            if pwsh is None:
                self.fail(
                    "PowerShell 7 (pwsh) is not installed; install it with "
                    "`winget install Microsoft.PowerShell` to run this test."
                )
            result = subprocess.run(
                [
                    pwsh, "-NoProfile", "-File", str(script),
                    "-StartTag", start_tag,
                    "-EndTag", release_tag,
                    "-Changelog", "",
                    "-ReleaseTag", release_tag,
                    "-OutputPath", "release-notes.md",
                ],
                cwd=repo, env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return (repo / "release-notes.md").read_text(encoding="utf-8-sig")

    def test_release_notes_for_the_first_release(self):
        notes = self._release_notes([("May BD2 Auto", "v0.1.1")], "v0.1.1")

        self.assertIn("## May BD2 Auto v0.1.1", notes)
        self.assertIn("第一个公开版本", notes)
        self.assertIn("releases/download/v0.1.1/may-bd2-auto-full-win64.zip", notes)
        self.assertIn("releases/download/v0.1.1/may-bd2-auto-portable-win64.zip", notes)
        self.assertIn("releases/download/v0.1.1/may-bd2-auto-sidecar-win64.zip", notes)

    def test_build_full_script_bundles_sidecar_and_enables_plugin(self):
        from src.utils import plugin_manager

        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.fail("PowerShell 7 (pwsh) is not installed.")
        script = ROOT / "scripts" / "build_full.ps1"
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            portable = base / "portable"
            sidecar = base / "sidecar"
            out = base / "full"
            portable.mkdir()
            sidecar.mkdir()
            (portable / "MayBD2Auto.exe").write_bytes(b"MZ")
            (sidecar / "MayBD2Sidecar.exe").write_bytes(b"MZ")
            (sidecar / "plugin_manifest.json").write_text(
                '{"id":"dotnet-sidecar","version":"0.1.0","entry":"MayBD2Sidecar.exe","features":["soul"]}\n',
                encoding="utf-8",
            )
            (sidecar / "utility-host.json").write_text('{"protocol": 1}\n', encoding="utf-8")
            result = subprocess.run(
                [
                    pwsh,
                    "-NoProfile",
                    "-File",
                    str(script),
                    "-PortableDir",
                    str(portable),
                    "-SidecarDir",
                    str(sidecar),
                    "-OutputDir",
                    str(out),
                    "-SkipZip",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            status = plugin_manager.inspect_plugin("dotnet-sidecar", root=out)
            self.assertTrue(status.installed)
            self.assertTrue(status.healthy)
            self.assertTrue(status.enabled)
            self.assertEqual("0.1.0", status.version)
            self.assertEqual(
            ["soul", "lastnight", "fishing", "territory", "territorydefense"],
            [f.key for f in plugin_manager.active_features(root=out)],
        )

    def test_release_notes_list_the_changes_since_the_previous_tag(self):
        notes = self._release_notes(
            [
                ("YES-BD2", "v0.1.1"),
                ("修好跑商", None),
                ("魔兽战加快", "v0.1.2"),
            ],
            "v0.1.2",
        )

        self.assertIn("### 更新内容 v0.1.1 -> v0.1.2", notes)
        self.assertIn("- 修好跑商", notes)
        self.assertIn("- 魔兽战加快", notes)
        self.assertNotIn("- YES-BD2", notes)

    def test_release_notes_leave_out_maintenance_and_split_joined_notes(self):
        maintenance = "开发和测试调整，不影响工具使用"
        notes = self._release_notes(
            [
                ("YES-BD2", "v0.1.1"),
                (maintenance, None),
                (maintenance, None),
                ("修好跑商；角色名单新增：乙", "v0.1.2"),
            ],
            "v0.1.2",
        )

        self.assertNotIn(maintenance, notes)
        self.assertIn("- 修好跑商\n- 角色名单新增：乙", notes)


if __name__ == "__main__":
    unittest.main()
