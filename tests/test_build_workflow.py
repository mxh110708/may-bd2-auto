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

    def test_only_portable_package_and_checksum_are_published(self):
        steps = dict(
            step.split("\n", 1)
            for step in self.workflow.split("\n      - name: ")[1:]
        )
        step_names = list(steps)
        upload_portable = step_names.index("Upload portable artifact")
        self.assertLess(upload_portable, step_names.index("Prepare release notes"))
        self.assertLess(upload_portable, step_names.index("Publish GitHub Release"))
        expected = [
            "dist/may-bd2-auto-portable-win64.zip",
            "dist/may-bd2-auto-portable-win64.zip.sha256",
        ]
        for name in ("Upload portable artifact", "Publish GitHub Release"):
            self.assertEqual(expected, [line.strip() for line in steps[name].splitlines()
                                        if line.strip().startswith("dist/")])
        self.assertEqual(1, self.workflow.count("uses: actions/upload-artifact@"))

    def test_required_portable_scripts_exist_and_legacy_installer_files_are_removed(self):
        required = (
            "build_portable.ps1",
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
        self.assertIn("$env:UV_PROJECT_ENVIRONMENT = $prefix", self.run_checks_script)
        self.assertIn("$env:UV_PROJECT_ENVIRONMENT = $previousEnvironment", self.run_checks_script)
        self.assertIn(
            '@("sync", "--locked", "--check", "--python", $pythonExecutable)',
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

    def test_beta_release_is_separate_from_latest(self):
        self.assertIn("prerelease: ${{ contains(github.ref_name, '-') }}", self.workflow)
        self.assertIn("make_latest: ${{ !contains(github.ref_name, '-') }}", self.workflow)
        tag = "v0.1.2-beta.1"
        notes = self._release_notes([("旧版", "v0.1.1"), ("内部调整", tag)], tag)
        self.assertIn("公开测试版", notes)
        self.assertIn("独立目录", notes)
        self.assertIn(f"releases/download/{tag}/", notes)

    def test_release_notes_for_the_first_release(self):
        notes = self._release_notes([("May BD2 Auto", "v0.1.1")], "v0.1.1")

        self.assertIn("## May BD2 Auto v0.1.1", notes)
        self.assertIn("第一个公开版本", notes)
        self.assertIn("releases/download/v0.1.1/may-bd2-auto-portable-win64.zip", notes)
        self.assertEqual(1, notes.count("releases/download/v0.1.1/"))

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
