import json
import tempfile
import unittest
from itertools import product
from pathlib import Path
from unittest.mock import patch

from src.utils import clone_desktop as desktop
from src.utils import clone_quality as q


class CloneDisplayTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cfg = self.root / q.CONFIG_REL_PATH
        self.cfg.parent.mkdir()
        for mocker in (
            patch.object(q, "app_root", return_value=self.root),
            patch.object(desktop, "DATA_DIR", self.root),
        ):
            mocker.start()
            self.addCleanup(mocker.stop)

    def test_profiles(self):
        for res, fps, mode in product(("1080", "1440"), (30, 60, 90, 120), ("native", "fit")):
            with self.subTest(res=res, fps=fps, mode=mode):
                profile = q.Profile(res, fps, mode)
                q.save(profile)
                self.assertEqual(q.load(), profile)
                q.sync_viewer()
                text = (self.root / "display.txt").read_text()
                self.assertEqual(text, f"{res} {mode} {fps}")
        with self.assertRaises(ValueError):
            q.save(q.Profile(fps=15))

    def test_restore_reenable(self):
        with patch.object(desktop.subprocess, "Popen") as start:
            for tier, fps in (("eco", 15), ("balanced", 30), ("high", 120)):
                old = json.dumps({"quality": tier, "fps": fps, "fps_by_tier": {tier: fps}})
                self.cfg.write_text(old)
                desktop.run_setup(undo=True)
                self.assertIn("-Undo", start.call_args.args[0])
                self.assertEqual(old, self.cfg.read_text())
                desktop.run_setup()
                self.assertEqual(start.call_args.args[0][-2:], ["-Fps", "60"])
                self.assertEqual(
                    json.loads(self.cfg.read_text()),
                    {"schema_version": 2, "resolution": "1080", "fps": 60, "scaling": "native"},
                )
            q.save(q.Profile("1440", 120, "fit"))
            desktop.run_setup()
            self.assertEqual(start.call_args.args[0][-2:], ["-Fps", "120"])
            self.assertEqual(q.load(), q.Profile("1440", 120, "fit"))

    def test_invalid_profile(self):
        for raw in ("{", "[]", '{"schema_version":2,"resolution":"1080","fps":15,"scaling":"fit"}'):
            self.cfg.write_text(raw)
            self.assertEqual(q.load(), q.Profile())

    def test_policy(self):
        with patch.object(q, "read_policy", return_value=(33, 1, 1, 1, 0)):
            self.assertIn("硬件编码 1 → 0", q.policy_hint(60))
            self.assertIn("33 → 15 ms", q.policy_hint(60))
            self.assertIn("AVC444 0 → 1", q.policy_hint(60))
            self.assertIn("仍不一致", q.policy_hint(60, True))
        with patch.object(q, "read_policy", return_value=(15, 1, 0, 1, 1)):
            self.assertIn("已更新", q.policy_hint(60, True))
            self.assertIn("未完成", q.policy_hint(60, False))
        with patch.object(q, "read_policy", return_value=None):
            self.assertIn("无法核实", q.policy_hint(60))

    def test_diagnostics(self):
        with patch("psutil.Process") as process, patch.object(q, "read_policy", return_value=None):
            process.return_value.name.return_value = "CloneDesktop.exe"
            process.return_value.create_time.return_value = 1
            status = self.root / "display-status.txt"
            status.write_text("42 1 1920 1080 2560 1600 1920 1080 144 32 1 60 1080")
            self.assertIn("100.0%", q.diagnostics())
            process.return_value.create_time.return_value = status.stat().st_mtime + 1
            self.assertNotIn("100.0%", q.diagnostics())
