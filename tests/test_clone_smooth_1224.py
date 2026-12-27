"""流畅模式只影响下一次分身连接，不修改系统编码策略。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.utils import clone_desktop, clone_quality, clone_smooth


class SmoothSettingTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = self.root / "configs" / "clone_smooth.json"
        self.viewer = self.root / "clone-desktop"
        self.flag = self.viewer / clone_smooth.VIEWER_FLAG_NAME
        self.enterContext(mock.patch.object(clone_smooth, "SETTINGS_FILE", self.settings))
        self.enterContext(mock.patch.object(clone_desktop, "DATA_DIR", self.viewer))
        self.enterContext(mock.patch.object(clone_quality, "app_root", return_value=self.root))

    def test_off_by_default_and_only_json_true_enables_it(self):
        self.assertFalse(clone_smooth.enabled())
        clone_smooth.sync_viewer()
        self.assertFalse(self.flag.exists())
        clone_smooth.set_enabled(True)
        self.assertTrue(clone_smooth.enabled())
        self.assertEqual("1", self.flag.read_text(encoding="utf-8"))
        for value in (False, 1, "true", "false", [1], {}, None):
            with self.subTest(value=value):
                self.settings.write_text(
                    json.dumps({clone_smooth.SMOOTH_KEY: value}), encoding="utf-8"
                )
                self.assertFalse(clone_smooth.enabled())
                clone_smooth.sync_viewer()
                self.assertFalse(self.flag.exists())

    def test_bad_settings_remove_a_stale_request(self):
        for text in ("{", "[]", "true", '["smooth_view"]', "{}"):
            with self.subTest(text=text):
                clone_smooth.set_enabled(True)
                self.settings.write_text(text, encoding="utf-8")
                clone_smooth.sync_viewer()
                self.assertFalse(self.flag.exists())

    def test_disabling_and_saving_a_non_boolean_both_clear_the_request(self):
        for value in (False, 1, "false"):
            with self.subTest(value=value):
                clone_smooth.set_enabled(True)
                clone_smooth.set_enabled(value)
                self.assertFalse(clone_smooth.enabled())
                self.assertFalse(self.flag.exists())

    def test_setting_and_marker_are_both_written_atomically(self):
        with mock.patch.object(
            clone_smooth, "write_text_atomic", wraps=clone_smooth.write_text_atomic
        ) as write:
            clone_smooth.set_enabled(True)
        self.assertEqual(
            [self.settings, self.flag], [call.args[0] for call in write.call_args_list]
        )

    def test_failed_save_keeps_the_previous_request(self):
        clone_smooth.set_enabled(True)
        with (
            mock.patch.object(clone_smooth, "write_text_atomic", side_effect=PermissionError),
            self.assertRaises(PermissionError),
        ):
            clone_smooth.set_enabled(False)
        self.assertTrue(clone_smooth.enabled())
        self.assertTrue(self.flag.is_file())

    def test_viewer_gets_both_settings_before_start(self):
        clone_quality.save(clone_quality.Profile("1440", 90, "fit"))
        clone_smooth.set_enabled(True)
        self.flag.unlink()
        self.enterContext(mock.patch.object(clone_desktop, "open_paused", []))
        self.enterContext(mock.patch.object(clone_desktop, "open_failure", {}))
        for name in ("LAUNCH_RESULT", "END_REQUEST", "CONTROL_FILE", "VIEWER"):
            self.enterContext(mock.patch.object(clone_desktop, name, self.viewer / name))
        for name in ("update_viewer", "write_viewer_language", "write_startup_list"):
            self.enterContext(mock.patch.object(clone_desktop, name))
        for name in ("viewer_running", "saved_sign_in", "is_admin"):
            self.enterContext(mock.patch.object(clone_desktop, name, return_value=True))
        self.enterContext(mock.patch("src.utils.tray_mode.sync_viewer"))
        self.enterContext(
            mock.patch("src.compat.starter_launch.starter_launch_uri", return_value="")
        )
        self.enterContext(
            mock.patch.object(clone_desktop, "pause_startup_programs", return_value=[])
        )

        def start(*_args, **_kwargs):
            self.assertEqual("1", self.flag.read_text(encoding="utf-8"))
            self.assertEqual("1440 fit 90", (self.viewer / "display.txt").read_text())

        with mock.patch.object(clone_desktop.subprocess, "Popen", side_effect=start) as launch:
            self.assertTrue(clone_desktop.open_viewer(launch_tool=False))
            launch.assert_called_once()


class SmoothViewerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = clone_desktop.VIEWER_SOURCE.read_text(encoding="utf-8")
        cls.connect = cls.source.split("Action connect = delegate", 1)[1].split("};", 1)[0]

    def test_only_a_valid_marker_enables_redirection_before_connect(self):
        self.assertIn(
            f'smoothPath = Path.Combine(dataDir, "{clone_smooth.VIEWER_FLAG_NAME}")', self.source
        )
        self.assertIn("bool smoothAsked = false;", self.source)
        ask = self.connect.index('put_Property("EnableFrameBufferRedirection"')
        self.assertLess(self.connect.index('File.ReadAllText(smoothPath) == "1"'), ask)
        self.assertLess(self.connect.index("if (smooth || smoothAsked)"), ask)
        self.assertLess(self.connect.index("object share = smooth;"), ask)
        self.assertLess(ask, self.connect.index("smoothAsked = smooth;"))
        self.assertLess(ask, self.connect.index("ocx.Connect()"))

    def test_refused_option_still_reaches_encoding_monitor_and_connection(self):
        after = self.connect.split('put_Property("EnableFrameBufferRedirection"', 1)[1]
        self.assertLess(after.index("catch (Exception ex)"), after.index("WatchEncoder()"))
        self.assertLess(after.index("WatchEncoder()"), after.index("ocx.Connect()"))
        self.assertIn('Log("manual reconnect")', self.source)
