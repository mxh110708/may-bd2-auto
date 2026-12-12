"""Unit tests for May BD2 Auto personal customizations."""

from __future__ import annotations

import json
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication
from qfluentwidgets import SmoothMode

from src.compat import taskbar_icon
from src.tasks import problem_report
from src.ui.shell import clone_flow
from src.ui.shell.install import Shell
from src.ui.shell.overview_page import OverviewPage
from src.ui.shell.page import Page
from src.ui.shell.problem_page import ProblemPage
from src.utils import clone_desktop, unified_log

REPO = Path(__file__).resolve().parents[1]


class OverviewLogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def panel(self):
        with mock.patch.object(unified_log, "entries", return_value=[]):
            panel = OverviewPage()
        self.addCleanup(panel.close)
        return panel

    def append(self, panel, stamp, level, text):
        from datetime import datetime

        at = datetime.fromisoformat("2026-12-12T" + stamp).timestamp()
        panel._on_entry_added(unified_log.LogEntry(panel._last_seq + 1, at, level, "测试", "vision", text))

    def test_appends_multiple_lines_caps_and_clears(self):
        panel = self.panel()
        self.append(panel, "12:00:01", logging.INFO, "开始执行任务")
        self.append(panel, "12:00:02", logging.WARNING, "等待画面恢复")
        self.append(panel, "12:00:03", logging.ERROR, "识别超时")
        text = panel.log_view.toPlainText()
        self.assertIn("INFO  12:00:01 │ [测试] 开始执行任务", text)
        self.assertIn("WARN  12:00:02 │ [测试] 等待画面恢复", text)
        self.assertIn("ERR   12:00:03 │ [测试] 识别超时", text)
        self.assertEqual("3 条", panel.log_count.text())

        for i in range(panel.MAX_VISIBLE_LINES + 25):
            self.append(panel, "12:01:00", logging.INFO, f"line {i}")
        self.assertEqual(panel.MAX_VISIBLE_LINES, len(panel._entries))
        self.assertEqual(f"{panel.MAX_VISIBLE_LINES} 条", panel.log_count.text())

        with mock.patch.object(unified_log, "clear"):
            panel._clear_logs()
        self.assertEqual("", panel.log_view.toPlainText())
        self.assertEqual("0 条", panel.log_count.text())

    def test_wrapped_and_multiline_logs_use_hanging_indent(self):
        panel = self.panel()
        panel.resize(420, 260)
        panel.show()
        self.app.processEvents()
        self.append(
            panel,
            "11:42:38",
            logging.INFO,
            "活动入口前主页确认：还没认出主页（左边按钮字样、画面亮度、抽抽乐字样没有同时对上）\n第二行补充说明",
        )
        self.app.processEvents()
        block = panel.log_view.document().firstBlock()
        fmt = block.blockFormat()
        self.assertGreater(fmt.leftMargin(), 0)
        self.assertAlmostEqual(-fmt.leftMargin(), fmt.textIndent(), places=2)
        self.assertIn("\u2028", block.text())
        layout = block.layout()
        self.assertGreaterEqual(layout.lineCount(), 2)
        self.assertGreater(layout.lineAt(1).x(), layout.lineAt(0).x())
        panel.close()

    def test_auto_scroll_toggle_and_manual_pause_resume(self):
        panel = self.panel()
        panel.resize(460, 260)
        panel.show()
        self.app.processEvents()
        for i in range(60):
            self.append(panel, "12:00:00", logging.INFO, f"log line {i}")
        self.app.processEvents()

        self.assertTrue(panel._auto_scroll)
        panel.toggle_auto_scroll()
        self.assertFalse(panel._auto_scroll)
        panel.toggle_auto_scroll()
        self.assertTrue(panel._auto_scroll)

        bar = panel.log_view.verticalScrollBar()
        if bar.maximum() > 10:
            bar.setValue(0)
            self.assertFalse(panel._auto_scroll)
            bar.setValue(bar.maximum())
            self.assertTrue(panel._auto_scroll)
        panel.close()

    def test_recent_log_entries_monotonic_and_clone_remote_logs(self):
        ring = problem_report._Ring()
        with mock.patch.object(problem_report, "_ring", ring):
            rec1 = logging.LogRecord("test", logging.INFO, "", 0, "first line", (), None)
            rec2 = logging.LogRecord("test", logging.WARNING, "", 0, "second line", (), None)
            ring.emit(rec1)
            ring.emit(rec2)
            entries = problem_report.recent_log_entries(after_seq=0, limit=10)
            self.assertEqual(2, len(entries))
            seq1 = entries[0][0]
            seq2 = entries[1][0]
            self.assertGreater(seq2, seq1)
            only_new = problem_report.recent_log_entries(after_seq=seq1, limit=10)
            self.assertEqual(1, len(only_new))
            self.assertEqual(seq2, only_new[0][0])

        remote = clone_flow.RemoteTask(
            {
                "task": "推剧情",
                "logs": [[1, 1700000000.0, logging.INFO, "clone step 1"]],
            }
        )
        self.assertEqual(1, len(remote.remote_logs))
        self.assertEqual("clone step 1", remote.remote_logs[0][3])


class ProblemLogDeletionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_record(self, root: Path, day: str, stem: str, finished: float) -> Path:
        day_dir = root / day
        day_dir.mkdir(parents=True, exist_ok=True)
        rec_path = day_dir / f"{stem}.json"
        rec_path.write_text(
            json.dumps(
                {
                    "label": "一键完成日常",
                    "started": finished - 30,
                    "finished": finished,
                    "ended": "done",
                    "counts": {"done": 1, "skip": 0, "fail": 0},
                    "problem": None,
                }
            ),
            encoding="utf-8",
        )
        (day_dir / f"{stem}-log.txt").write_text("log", encoding="utf-8")
        (day_dir / f"{stem}.jpg").write_bytes(b"jpg")
        (day_dir / f"{stem}-b0.jpg").write_bytes(b"b0")
        return rec_path

    def test_delete_record_and_delete_all_records(self):
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as outside:
            root = Path(folder)
            problem_report.set_root(root)
            self.addCleanup(problem_report.set_root, None)

            p1 = self._make_record(root, "2026-12-05", "100000", 1_791_520_000.0)
            p2 = self._make_record(root, "2026-12-05", "100100", 1_791_520_060.0)

            outside_file = Path(outside) / "escape.json"
            outside_file.write_text("{}", encoding="utf-8")
            self.assertFalse(problem_report.delete_record(outside_file))
            self.assertTrue(outside_file.exists())

            self.assertTrue(problem_report.delete_record(p1))
            self.assertFalse(p1.exists())
            self.assertFalse((root / "2026-12-05" / "100000-log.txt").exists())
            self.assertFalse((root / "2026-12-05" / "100000.jpg").exists())
            self.assertFalse((root / "2026-12-05" / "100000-b0.jpg").exists())
            self.assertTrue(p2.exists())

            removed = problem_report.delete_all_records()
            self.assertEqual(1, removed)
            self.assertFalse(p2.exists())
            self.assertFalse((root / "2026-12-05").exists())

    def test_problem_page_single_delete_and_clear_all(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            problem_report.set_root(root)
            self.addCleanup(problem_report.set_root, None)

            p1 = self._make_record(root, "2026-12-05", "100000", 1_791_520_000.0)
            p2 = self._make_record(root, "2026-12-05", "100100", 1_791_520_060.0)

            page = ProblemPage()
            page.refresh()
            self.assertEqual(2, len(page._rows))
            self.assertTrue(page.clear_all_button.isEnabled())

            page._delete_one(str(p2))
            self.assertEqual(1, len(page._rows))
            self.assertEqual(str(p1), page._rows[0].path)

            page.clear_all()
            self.assertEqual(0, len(page._rows))
            self.assertFalse(page.clear_all_button.isEnabled())


class CloneDesktopIconAndResponsivenessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_clone_wallpaper_guard_respects_slideshow_and_connection_order(self):
        source = (REPO / "tools" / "clone_desktop" / "CloneDesktop.cs").read_text(encoding="utf-8")
        self.assertLess(source.index("new WallpaperGuard()"), source.index("ocx.Connect()"))
        self.assertLess(source.index(".NetworkConnectionType ="), source.index(".PerformanceFlags ="))
        self.assertIn(".PerformanceFlags = flags & ~1", source)
        self.assertIn("wallpaper.Check(false)", source)
        self.assertIn("wallpaper.Check(true)", source)
        self.assertNotIn("RestoreDesktopWallpaper", source)
        self.assertIn("mode == 0 && flags >= 0 && (flags & 6) == 0", source)
        check = source.split("public void Check(bool closing)", 1)[1]
        self.assertLess(check.index("if (managed || live == null"), check.index("SystemParametersInfo(SpiSet"))
        self.assertIn("!IsStatic(BackgroundType(), SlideshowStatus(), original, ConfiguredPath())", check)

    def test_rotation_guard_waits_for_stable_missing_binding_and_rearms_only_after_recovery(self):
        source = (REPO / "tools" / "clone_desktop" / "CloneDesktop.cs").read_text(encoding="utf-8")
        self.assertIn("desktop.GetWallpaper(monitor, out image) == 0", source)
        self.assertIn("desktop.AdvanceSlideshow(null, 0)", source)
        self.assertIn("flags != 3 || count != 1 || interval != 1800000", source)
        self.assertIn("!LenovoRotation()", source)
        self.assertIn("if (!closing && mode == 2)", source)
        self.assertIn("missingStamp != stamp", source)
        self.assertIn("if (bound) attempted = false", source)
        self.assertIn("(now - missingSince).TotalSeconds < 10", source)
        self.assertIn("(now - lastAttempt).TotalMinutes < 5", source)

    def test_clone_desktop_icon_wiring(self):
        setup_ps1 = (REPO / "tools" / "clone_desktop" / "setup.ps1").read_text(encoding="utf-8")
        viewer_cs = (REPO / "tools" / "clone_desktop" / "CloneDesktop.cs").read_text(
            encoding="utf-8"
        )
        self.assertIn("/win32icon:", setup_ps1)
        self.assertIn('"-icon"', viewer_cs)
        self.assertIn("ApplyWindowIcons", viewer_cs)
        self.assertTrue(clone_desktop.VIEWER_ICON.is_file())

        with tempfile.TemporaryDirectory() as folder:
            fake_viewer = Path(folder) / "CloneDesktop.exe"
            fake_viewer.write_bytes(b"exe")
            with (
                mock.patch.object(clone_desktop, "LAUNCH_RESULT", Path(folder) / "launch-result.txt"),
                mock.patch.object(clone_desktop, "END_REQUEST", Path(folder) / "end-request.txt"),
                mock.patch.object(clone_desktop, "CONTROL_FILE", Path(folder) / "clone-control.txt"),
                mock.patch("src.utils.tray_mode.sync_viewer"),
                mock.patch("src.utils.clone_quality.sync_viewer"),
                mock.patch.object(clone_desktop, "update_viewer", return_value=True),
                mock.patch.object(clone_desktop, "write_viewer_language"),
                mock.patch.object(clone_desktop, "write_startup_list"),
                mock.patch.object(clone_desktop, "pause_startup_programs", return_value=[]),
                mock.patch.object(clone_desktop, "saved_sign_in", return_value=True),
                mock.patch.object(clone_desktop, "is_admin", return_value=True),
                mock.patch.object(clone_desktop, "VIEWER", fake_viewer),
                mock.patch.object(clone_desktop.subprocess, "Popen") as popen,
            ):
                self.assertTrue(clone_desktop.open_viewer(launch_tool=False))
                args = popen.call_args.args[0]
                self.assertIn("-icon", args)
                self.assertIn(str(clone_desktop.VIEWER_ICON), args)
                self.assertIn("-quality", args)

    def test_page_disables_smooth_scroll_and_shell_switches_without_cover(self):
        page = Page("shellTestNoSmooth", "测试页")
        delegate = getattr(page, "scrollDelagate", None) or getattr(page, "scrollDelegate", None)
        self.assertIsNotNone(delegate)
        self.assertEqual(SmoothMode.NO_SMOOTH, delegate.verticalSmoothScroll.smoothMode)

        called = []
        fake_page = object()
        fake_shell = SimpleNamespace(
            window=SimpleNamespace(
                stackedWidget=SimpleNamespace(currentWidget=lambda: fake_page),
                about_tab=None,
            ),
            pages={"home": fake_page},
            history=SimpleNamespace(arrived=lambda k: called.append(("arrived", k))),
            sidebar=SimpleNamespace(select=lambda k: called.append(("select", k))),
            cover=SimpleNamespace(play=lambda _p: called.append("cover")),
        )
        Shell._on_page_changed(fake_shell, 0)
        self.assertNotIn("cover", called)
        self.assertIn(("select", "home"), called)

    def test_portable_relaunch_and_files(self):
        self.assertTrue((REPO / "tools" / "portable" / "MayBD2AutoLauncher.cs").is_file())
        self.assertTrue((REPO / "tools" / "portable" / "MayBD2Auto.manifest").is_file())
        self.assertTrue((REPO / "scripts" / "build_portable.ps1").is_file())

        with tempfile.TemporaryDirectory() as folder:
            portable_exe = Path(folder) / "MayBD2Auto.exe"
            portable_exe.write_bytes(b"exe")
            self.assertEqual(str(portable_exe), taskbar_icon.relaunch_command(folder).strip('"'))

    def test_home_has_no_live_preview_and_languages_are_zh_en_only(self):
        from src.ui.i18n import ui_text
        from src.ui.shell import settings
        from src.ui.shell.home import HomePage
        from src.utils import clone_quality

        self.assertEqual({"zh_CN", "en_US", "auto"}, set(settings.LANGUAGE_LABELS))
        self.assertEqual("问题反馈", ui_text("问题反馈"))
        self.assertFalse((REPO / "src" / "ui" / "traditional.py").exists())
        self.assertFalse((REPO / "src" / "utils" / "chinese.py").exists())
        self.assertFalse((REPO / "src" / "utils" / "game_text.py").exists())
        self.assertFalse((REPO / "src" / "utils" / "game_language.py").exists())

        home = HomePage(lambda *_a: None, lambda *_a: None)
        self.assertFalse(hasattr(home, "live"))
        self.assertFalse(hasattr(home, "log_panel"))

        self.assertTrue(clone_desktop.VIEWER_MANIFEST.is_file())
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            qfile = root / "quality.txt"
            self.assertEqual("balanced", clone_quality.current_tier(root))
            clone_quality.set_tier("high", app_dir=root, sync=False)
            self.assertEqual("high", clone_quality.current_tier(root))
            clone_quality.sync_viewer("high", viewer_file=qfile)
            self.assertEqual("high", qfile.read_text(encoding="ascii").strip())

        eco = clone_quality.TIER_SPECS["eco"]
        balanced = clone_quality.TIER_SPECS["balanced"]
        high = clone_quality.TIER_SPECS["high"]
        self.assertEqual((1920, 1080), (eco.desktop_width, eco.desktop_height))
        self.assertEqual((1280, 720), (eco.window_width, eco.window_height))
        self.assertIn("1280×720", eco.summary)
        self.assertEqual((1920, 1080), (balanced.desktop_width, balanced.desktop_height))
        self.assertEqual((1920, 1080), (balanced.window_width, balanced.window_height))
        self.assertIn("1920×1080", balanced.summary)
        self.assertEqual((2560, 1440), (high.desktop_width, high.desktop_height))
        self.assertEqual((2560, 1440), (high.window_width, high.window_height))
        self.assertIn("2560×1440", high.summary)
        viewer_cs = (REPO / "tools" / "clone_desktop" / "CloneDesktop.cs").read_text(encoding="utf-8")
        self.assertIn('quality == "high" ? new Size(2560, 1440) : new Size(1920, 1080)', viewer_cs)
        self.assertIn('quality == "high" ? 2560 : quality == "eco" ? 1280 : 1920', viewer_cs)

    def test_clone_quality_fps_options_persistence_and_ui(self):
        from PySide6.QtWidgets import QMainWindow, QStackedWidget

        from src.ui.shell.clone_guide_page import CloneGuidePage
        from src.ui.shell.settings import SettingsPage
        from src.utils import clone_quality

        self.assertEqual((15, 30), clone_quality.fps_options("eco"))
        self.assertEqual((30, 60), clone_quality.fps_options("balanced"))
        self.assertEqual((60, 90, 120), clone_quality.fps_options("high"))
        self.assertEqual(
            {15: 66, 30: 33, 60: 15, 90: 11, 120: 8},
            clone_quality.FPS_INTERVAL_MS,
        )
        self.assertEqual(15, clone_quality.normalize_fps("eco", 120))
        self.assertEqual(30, clone_quality.normalize_fps("balanced", "bad"))
        self.assertEqual(90, clone_quality.normalize_fps("high", "90"))
        self.assertEqual(120, clone_quality.normalize_fps("high", 120))

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            # Legacy profile without fps / fps_by_tier still resolves defaults cleanly.
            cfg = root / clone_quality.CONFIG_REL_PATH
            cfg.parent.mkdir(parents=True, exist_ok=True)
            cfg.write_text('{"quality": "high"}\n', encoding="utf-8")
            self.assertEqual(60, clone_quality.current_fps(app_dir=root))

            # Per-tier FPS choices are remembered independently across tier switches.
            self.assertEqual(30, clone_quality.set_fps(30, tier="eco", app_dir=root, sync=False))
            self.assertEqual(60, clone_quality.set_fps(60, tier="balanced", app_dir=root, sync=False))
            self.assertEqual(120, clone_quality.set_fps(120, tier="high", app_dir=root, sync=False))
            self.assertEqual(120, clone_quality.current_fps("high", app_dir=root))
            self.assertEqual(8, clone_quality.fps_interval_ms("high", app_dir=root))

            clone_quality.set_tier("eco", app_dir=root, sync=False)
            self.assertEqual(30, clone_quality.current_fps(app_dir=root))
            self.assertIn("~30 FPS", clone_quality.tier_summary(app_dir=root))

            clone_quality.set_tier("balanced", app_dir=root, sync=False)
            self.assertEqual(60, clone_quality.current_fps(app_dir=root))
            self.assertIn("~60 FPS", clone_quality.tier_summary(app_dir=root))

            clone_quality.set_tier("high", app_dir=root, sync=False)
            self.assertEqual(120, clone_quality.current_fps(app_dir=root))
            self.assertIn("120 FPS", clone_quality.tier_summary(app_dir=root))
            self.assertIn("DWMFRAMEINTERVAL=8 ms", clone_quality.fps_hint(app_dir=root))

            with (
                mock.patch.object(clone_quality, "app_root", return_value=root),
                mock.patch.object(clone_quality, "sync_viewer"),
                mock.patch("src.utils.clone_quality.subprocess.run") as run_mock,
            ):
                run_mock.return_value = mock.Mock(returncode=0)
                self.assertTrue(clone_quality.apply_system_optimization("high", 90))
                cmd = run_mock.call_args[0][0]
                self.assertIn("-Quality", cmd)
                self.assertIn("high", cmd)
                self.assertIn("-Fps", cmd)
                self.assertIn("90", cmd)

                guide = CloneGuidePage()
                self.assertEqual(["60", "90", "120"], list(guide.fps_switch._buttons.keys()))
                self.assertEqual("120", guide.fps_switch.value())
                guide._on_quality_changed("eco")
                self.assertEqual(["15", "30"], list(guide.fps_switch._buttons.keys()))
                self.assertEqual("30", guide.fps_switch.value())
                guide._on_fps_changed("15")
                self.assertEqual(15, clone_quality.current_fps("eco", app_dir=root))

                win = QMainWindow()
                win.stackedWidget = QStackedWidget(win)
                settings_page = SettingsPage(win)
                self.assertEqual(["15", "30"], list(settings_page.clone_fps_switch._buttons.keys()))
                self.assertEqual("15", settings_page.clone_fps_switch.value())
                settings_page._set_clone_quality("balanced")
                self.assertEqual(["30", "60"], list(settings_page.clone_fps_switch._buttons.keys()))
                self.assertEqual("60", settings_page.clone_fps_switch.value())
                settings_page._set_clone_quality("high")
                self.assertEqual(["60", "90", "120"], list(settings_page.clone_fps_switch._buttons.keys()))
                settings_page._set_clone_fps("90")
                self.assertEqual(90, clone_quality.current_fps("high", app_dir=root))

        setup_ps1 = (REPO / "tools" / "clone_desktop" / "setup.ps1").read_text(encoding="utf-8")
        self.assertIn("[int]$Fps = 0", setup_ps1)
        for expected in ("@(15, 30)", "@(30, 60)", "@(60, 90, 120)", "90  { 11 }", "120 { 8 }"):
            self.assertIn(expected, setup_ps1)

    def test_building_shell_pages_never_shows_parentless_widgets(self):
        from PySide6.QtWidgets import QMainWindow, QStackedWidget, QWidget

        from src.ui.shell import clone_flow, data
        from src.ui.shell.about_page import AboutPage
        from src.ui.shell.clone_guide_page import CloneGuidePage
        from src.ui.shell.gacha_page import GachaPage
        from src.ui.shell.guide_page import GuidePage
        from src.ui.shell.home import HomePage
        from src.ui.shell.map_page import MapPage
        from src.ui.shell.problem_page import ProblemPage
        from src.ui.shell.report_page import ReportPage
        from src.ui.shell.settings import SettingsPage
        from src.ui.shell.sidebar import Sidebar
        from src.ui.shell.story_page import StoryPage
        from src.ui.shell.talos_page import TalosPage
        from src.ui.shell.task_page import TaskPage
        from src.ui.shell.trade import TradePage

        flashes: list[tuple[str, str]] = []
        orig_set_visible = QWidget.setVisible

        def guarded_set_visible(widget, visible):
            if visible and widget.parent() is None and not isinstance(widget, QMainWindow):
                flashes.append((type(widget).__name__, widget.objectName()))
            return orig_set_visible(widget, visible)

        win = QMainWindow()
        win.stackedWidget = QStackedWidget(win)
        with (
            mock.patch.object(QWidget, "setVisible", guarded_set_visible),
            mock.patch.object(clone_flow, "available", return_value=True),
            mock.patch.dict("src.config.config", {"version": "0.5.0"}),
        ):
            sidebar = Sidebar()
            pages = [
                HomePage(lambda *_a: None, lambda *_a: None),
                ReportPage(),
                TaskPage("shellDaily", "任务设置", batch_name=data.DAILY_BATCH, navigate=lambda *_a: None),
                TradePage(),
                MapPage(),
                StoryPage(),
                TalosPage(),
                GachaPage(),
                SettingsPage(win),
                AboutPage(win, sidebar),
                GuidePage(lambda *_a: None, sidebar),
                CloneGuidePage(),
                ProblemPage(),
            ]
            for page in pages:
                win.stackedWidget.addWidget(page)

        self.assertEqual([], flashes, f"Parentless widgets shown during page init: {flashes}")

    def test_font_scale_tiers_live_qss_and_persistence(self):
        from src.ui.shell import theme

        self.assertEqual(("small", "medium", "large"), theme.FONT_SCALES)
        self.assertEqual("medium", theme.DEFAULT_FONT_SCALE)
        self.assertEqual(
            {"small": "小号", "medium": "标准", "large": "大号"},
            theme.FONT_SCALE_LABELS,
        )
        self.assertEqual(2, theme.FONT_SCALE_DELTAS["medium"])

        old_scale = theme.font_scale()
        self.addCleanup(theme.set_font_scale, old_scale)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertEqual("medium", theme.font_scale(root))
            theme.set_font_scale("large", app_dir=root)
            self.assertEqual("large", theme.font_scale(root))
            theme.set_font_scale("small", app_dir=root)
            self.assertEqual("small", theme.font_scale(root))

        theme.set_font_scale("small")
        small_px = theme.font_px(13)
        small_qss = theme.style_sheet()
        theme.set_font_scale("large")
        large_px = theme.font_px(13)
        large_qss = theme.style_sheet()
        self.assertEqual(small_px + 4, large_px)
        self.assertNotEqual(small_qss, large_qss)
        self.assertIn(f"font-size: {theme.font_px(23)}px;", large_qss)

    def test_game_status_overlay_hidden_inside_clone(self):
        from src.ui.shell import game_status

        with mock.patch.object(clone_desktop, "in_clone", return_value=True):
            watch = game_status.Watch(None)
            self.assertFalse(watch._timer.isActive())
            watch.tick()
            self.assertIsNone(watch.bar)

    def test_clone_setup_and_viewer_are_simplified_and_dpi_safe(self):
        setup_ps1 = (REPO / "tools" / "clone_desktop" / "setup.ps1").read_text(encoding="utf-8")
        viewer_cs = (REPO / "tools" / "clone_desktop" / "CloneDesktop.cs").read_text(
            encoding="utf-8"
        )
        self.assertIn("=== 配置桌面分身 ===", setup_ps1)
        self.assertIn("按 Enter 键关闭", setup_ps1)
        self.assertNotIn("安装桌面分身", setup_ps1)
        self.assertNotIn("按 Enter 关闭", setup_ps1)
        self.assertIn("May BD2 Auto · 桌面分身", viewer_cs)
        self.assertIn("TableLayoutPanel", viewer_cs)
        self.assertIn("直接关闭", viewer_cs)
        self.assertIn("切回主桌面", viewer_cs)

    def test_display_names_and_about_page_cleanup(self):
        from src.tasks.DailyBatchTask import DAILY_BATCH_CHILDREN
        from src.tasks.FreeGachaTask import FreeGachaTask
        from src.tasks.JunkGearTask import LABEL as JUNK_GEAR_LABEL
        from src.tasks.scheduler import TASK_POLICIES
        from src.ui.shell import about_page, data

        self.assertEqual("低星装备强化分解", JUNK_GEAR_LABEL)
        self.assertFalse(hasattr(data, "TASK_DISPLAY_NAMES"))
        self.assertFalse(hasattr(data, "display_name"))
        self.assertIn("低星装备强化分解", data.CHILD_META)
        self.assertNotIn("烂装强化分解", data.CHILD_META)
        self.assertIn("低星装备强化分解", [c.config_key for c in DAILY_BATCH_CHILDREN])
        self.assertIn("低星装备强化分解", TASK_POLICIES)
        self.assertIn("免费抽抽乐", TASK_POLICIES)
        self.assertNotIn("白嫖抽抽乐", TASK_POLICIES)
        self.assertNotIn("烂装强化分解", TASK_POLICIES)
        self.assertEqual("免费抽抽乐", FreeGachaTask.__init__.__code__.co_consts[1])

        page = about_page.AboutPage(SimpleNamespace(about_tab=None))
        self.assertEqual(0, page.interval)
        self.assertFalse(hasattr(page, "notes_box"))
        self.assertFalse(hasattr(page, "credit_rows"))
        self.assertFalse(hasattr(page.portable_updater, "compare_table"))
        self.assertFalse(hasattr(page.portable_updater, "history_table"))

    def test_all_shell_icons_exist_and_wechat_removed(self):
        import re

        from src.ui.shell import guide_page, icons, settings

        available = {p.stem for p in icons.ICON_DIR.glob("*.svg")}
        missing = []
        for py_file in (REPO / "src" / "ui" / "shell").glob("*.py"):
            source = py_file.read_text(encoding="utf-8")
            for match in re.finditer(
                r"(?:HubRow|IconTile|IconLabel|Tile|SmallCard|Chip)\(\s*[\"']([a-z0-9-]+)[\"']",
                source,
            ):
                if match.group(1) not in available:
                    missing.append((py_file.name, match.group(1)))
        self.assertEqual([], missing, f"Missing SVG icons: {missing}")

        self.assertFalse((REPO / "src" / "utils" / "run_notify.py").exists())
        self.assertFalse((REPO / "src" / "ui" / "shell" / "run_notify_dialog.py").exists())
        self.assertEqual("start", guide_page.GuidePage.TOPICS[0][0])
        self.assertNotIn("wechat", [key for key, _label in guide_page.GuidePage.TOPICS])

        page = settings.SettingsPage(SimpleNamespace())
        self.assertFalse(hasattr(page, "wechat_row"))
        self.assertFalse(hasattr(page, "wechat_toggle"))
        page.close()

    def test_no_console_flash_and_legacy_background_silencing(self):
        import subprocess

        from src.compat import no_console_flash
        from src.ui.shell import data
        from src.ui.shell.install import _silence_legacy_background

        self.assertTrue(
            no_console_flash.should_hide_console(
                stdout=subprocess.PIPE,
                stderr=None,
                creationflags=0,
                platform="win32",
                has_console=False,
            )
        )
        self.assertTrue(
            no_console_flash.should_hide_console(
                stdin=subprocess.PIPE,
                creationflags=0,
                platform="win32",
                has_console=False,
            )
        )
        self.assertTrue(
            no_console_flash.should_hide_console(
                args="ver",
                shell=True,
                creationflags=0,
                platform="win32",
                has_console=False,
            )
        )
        self.assertTrue(
            no_console_flash.should_hide_console(
                args=["schtasks", "/Query"],
                creationflags=0,
                platform="win32",
                has_console=False,
            )
        )
        self.assertFalse(
            no_console_flash.should_hide_console(
                stdout=subprocess.PIPE,
                stderr=None,
                creationflags=0,
                platform="win32",
                has_console=True,
            )
        )
        self.assertFalse(
            no_console_flash.should_hide_console(
                args=["D:\\Games\\BrownDust II.exe"],
                stdout=None,
                stderr=None,
                creationflags=0,
                platform="win32",
                has_console=False,
            )
        )
        self.assertFalse(
            no_console_flash.should_hide_console(
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=no_console_flash.CREATE_NEW_CONSOLE,
                platform="win32",
                has_console=False,
            )
        )

        update_timer = mock.Mock()
        onetime_timer = mock.Mock()
        trigger_timer = mock.Mock()
        grouped_timer = mock.Mock()
        rotate_timer = mock.Mock()
        start_handler = mock.Mock()
        status_bar = mock.Mock(rotateTimer=rotate_timer)
        update_card = SimpleNamespace(check_for_updates=mock.Mock())
        about_tab = SimpleNamespace(check_for_updates=mock.Mock(), update_card=update_card)
        orig_notify = mock.Mock()
        fake_window = SimpleNamespace(
            update_check_timer=update_timer,
            _schedule_update_check=mock.Mock(),
            show_startup_version_change_notice=mock.Mock(),
            show_update_copyright=mock.Mock(),
            show_notification=orig_notify,
            main_window_config={"last_version": "0.5.0"},
            version="0.5.3",
            about_tab=about_tab,
            onetime_tab=SimpleNamespace(timer=onetime_timer),
            trigger_tab=SimpleNamespace(timer=trigger_timer),
            grouped_task_tabs=[SimpleNamespace(timer=grouped_timer)],
            start_tab=SimpleNamespace(
                start_card=SimpleNamespace(
                    status_bar=status_bar,
                    handler=start_handler,
                    check_hotkey=mock.Mock(),
                    update_status=mock.Mock(),
                    update_task=mock.Mock(),
                )
            ),
        )
        _silence_legacy_background(fake_window)
        update_timer.stop.assert_called_once()
        onetime_timer.stop.assert_called_once()
        trigger_timer.stop.assert_called_once()
        grouped_timer.stop.assert_called_once()
        rotate_timer.stop.assert_called_once()
        start_handler.stop.assert_called_once()
        status_bar.hide.assert_called_once()
        self.assertEqual("0.5.3", fake_window.main_window_config["last_version"])
        self.assertIsNone(fake_window._schedule_update_check())
        self.assertIsNone(fake_window.show_startup_version_change_notice())
        self.assertIsNone(fake_window.show_update_copyright())
        self.assertIsNone(about_tab.check_for_updates())
        self.assertIsNone(update_card.check_for_updates())
        self.assertIsNone(status_bar.show())

        with (
            mock.patch.object(data, "busy", return_value=False),
            mock.patch.object(data, "waiting_for_login", return_value=False),
        ):
            fake_window.show_notification("Game Exited", None, True, True)
            orig_notify.assert_not_called()
            fake_window.show_notification("Task Done", None, False, True)
            orig_notify.assert_called_once()


class HomeRunningLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_timeline_width_scales_compactly_without_eliding_task_names(self):
        from src.tasks import run_report
        from src.ui.shell import home, theme

        original_scale = theme.font_scale()
        original_split = theme.run_timeline_width()
        self.addCleanup(lambda: theme.set_font_scale(original_scale))
        self.addCleanup(lambda: theme.set_run_timeline_width(original_split))
        theme.set_run_timeline_width(None)

        rows = [
            {"key": "a", "name": "快速狩猎", "state": "done", "duration": 27},
            {"key": "b", "name": "公会、小屋、酒馆", "state": "done", "duration": 6},
            {"key": "c", "name": "镜中之战", "state": "done", "duration": 38, "note": "后台战斗 0/1"},
            {"key": "d", "name": "活动每日战斗", "state": "done", "duration": 51},
            {
                "key": "e",
                "name": "救赎之塔",
                "state": "done",
                "duration": 80,
                "note": "已扫荡救赎之塔LV5 9场",
            },
            {"key": "f", "name": "低星装备强化分解", "state": "run", "started": 0},
            {"key": "g", "name": "每周制作装备", "state": "wait"},
            {"key": "h", "name": "领取人气投票", "state": "wait"},
        ]
        active_report = {"label": "一键完成日常", "started": 0, "current": "f", "rows": rows}

        with mock.patch.object(run_report, "active", return_value=active_report):
            page = home.HomePage(open_task=lambda *_: None, navigate=lambda *_: None)
            self.addCleanup(page.close)
            page.resize(1200, 740)
            page.show()

            for scale, expected_width in (("small", 252), ("medium", 276), ("large", 320)):
                theme.set_font_scale(scale)
                page.setStyleSheet(theme.style_sheet())
                page.running.layout().activate()
                for _ in range(4):
                    self.app.sendPostedEvents()
                    self.app.processEvents()
                self.assertEqual(expected_width, page.run_timeline.width(), scale)
                for win_width in (1024, 1200):
                    page.resize(win_width, 740)
                    page.view.resize(win_width, page.view.height())
                    page.running.layout().activate()
                    for _ in range(6):
                        self.app.sendPostedEvents()
                        self.app.processEvents()
                    self.assertGreater(
                        page.live_card.width(),
                        page.run_timeline.width(),
                        (scale, win_width),
                    )
                    if win_width >= 1200:
                        self.assertGreaterEqual(
                            page.live_card.width(),
                            page.run_timeline.width() * 2,
                            (scale, win_width),
                        )
                    for row_widget in page.run_timeline._rows.values():
                        self.assertEqual(
                            row_widget.name.full_text(),
                            row_widget.name.text(),
                            (scale, win_width, row_widget.name.full_text()),
                        )

    def test_home_board_stretches_to_bottom_and_splitter_persists_and_resets(self):
        from src.tasks import run_report
        from src.ui.shell import home, settings, theme

        original_scale = theme.font_scale()
        original_split = theme.run_timeline_width()
        self.addCleanup(lambda: theme.set_font_scale(original_scale))
        self.addCleanup(lambda: theme.set_run_timeline_width(original_split))
        theme.set_font_scale("medium")
        theme.set_run_timeline_width(None)

        active_report = {
            "label": "单独运行",
            "started": 0,
            "current": "story",
            "rows": [{"key": "story", "name": "推剧情", "state": "run", "started": 0}],
        }

        with mock.patch.object(run_report, "active", return_value=active_report):
            page = home.HomePage(open_task=lambda *_: None, navigate=lambda *_: None)
            self.addCleanup(page.close)
            page.resize(1200, 740)
            page.show()
            for _ in range(4):
                self.app.sendPostedEvents()
                self.app.processEvents()
            height_740 = page.live_card.height()

            page.resize(1200, 960)
            for _ in range(6):
                self.app.sendPostedEvents()
                self.app.processEvents()
            height_960 = page.live_card.height()
            self.assertGreater(height_960, height_740 + 150)
            self.assertGreater(page.board_scroll.height(), 520)

            # Customizing width via splitter persists and enables reset controls
            self.assertFalse(page.reset_width_button.isEnabled())
            page.run_splitter.set_custom_timeline_width(360)
            for _ in range(4):
                self.app.sendPostedEvents()
                self.app.processEvents()
            self.assertEqual(360, theme.run_timeline_width())
            self.assertEqual(360, page.run_timeline.width())
            self.assertTrue(page.reset_width_button.isEnabled())

            # Reset button on Home restores default width
            page.reset_width_button.click()
            for _ in range(4):
                self.app.sendPostedEvents()
                self.app.processEvents()
            self.assertIsNone(theme.run_timeline_width())
            self.assertEqual(home.Timeline.target_width(), page.run_timeline.width())
            self.assertFalse(page.reset_width_button.isEnabled())

            # Settings page also exposes reset and syncs HomePage
            page.run_splitter.set_custom_timeline_width(340)
            spage = settings.SettingsPage(SimpleNamespace())
            self.addCleanup(spage.close)
            spage.refresh()
            self.assertTrue(spage.reset_split_button.isEnabled())
            spage.reset_split_button.click()
            self.assertIsNone(theme.run_timeline_width())
            self.assertFalse(spage.reset_split_button.isEnabled())
            page.run_splitter.sync_from_prefs()
            self.assertEqual(home.Timeline.target_width(), page.run_timeline.width())

        # Persistence round-trip with isolated app_dir
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertIsNone(theme.run_timeline_width(root))
            theme.set_run_timeline_width(310, app_dir=root)
            self.assertEqual(310, theme.run_timeline_width(root))
            theme.set_run_timeline_width(None, app_dir=root)
            self.assertIsNone(theme.run_timeline_width(root))

    def test_home_board_bottom_aligns_with_sidebar_border(self):
        from qfluentwidgets import FluentWindow

        from src.tasks import run_report
        from src.ui.shell import home, sidebar, theme
        from src.ui.shell import page as page_mod
        from src.ui.shell.widgets import SHADOW_MARGINS

        self.addCleanup(theme.set_font_scale, theme.font_scale())
        theme.set_font_scale(theme.DEFAULT_FONT_SCALE)
        active_report = {
            "label": "单独运行",
            "started": 0,
            "current": "story",
            "rows": [{"key": "story", "name": "推剧情", "state": "run", "started": 0}],
        }

        win = FluentWindow()
        self.addCleanup(win.close)
        sb = sidebar.Sidebar()
        hp = home.HomePage(open_task=lambda *_: None, navigate=lambda *_: None)
        win.stackedWidget.addWidget(hp)
        win.hBoxLayout.insertWidget(0, sb)
        win.switchTo(hp)

        with mock.patch.object(run_report, "active", return_value=active_report):
            win.show()
            for width, height in ((1040, 760), (940, 600)):
                with self.subTest(size=(width, height)):
                    win.resize(width, height)
                    hp.refresh()
                    for _ in range(6):
                        self.app.sendPostedEvents()
                        self.app.processEvents()
                    self.assertEqual((width, height), (win.width(), win.height()))
                    self.assertEqual(0, hp.verticalScrollBar().maximum())
                    sb_bottom = sb.mapTo(win, sb.rect().bottomLeft()).y() - int(
                        theme.shape("side_inset")
                    )
                    card_bottom = (
                        hp.live_card.mapTo(win, hp.live_card.rect().bottomLeft()).y()
                        - SHADOW_MARGINS[3]
                    )
                    self.assertEqual(sb_bottom, card_bottom)
        with mock.patch.object(run_report, "active", return_value=None):
            hp.refresh()
            for _ in range(4):
                self.app.sendPostedEvents()
                self.app.processEvents()
            self.assertEqual(page_mod.PAGE_MARGINS[3], hp.body.contentsMargins().bottom())

    def test_story_start_reminder_fits_each_note_on_one_line(self):
        from PySide6.QtGui import QFontMetrics
        from PySide6.QtWidgets import QWidget

        from src.ui.shell import story_page, theme

        original_scale = theme.font_scale()
        self.addCleanup(lambda: theme.set_font_scale(original_scale))

        parent = QWidget()
        parent.resize(1200, 740)
        parent.show()
        self.addCleanup(parent.close)

        for scale in theme.FONT_SCALES:
            theme.set_font_scale(scale)
            dialog = story_page.StartReminder(parent)
            self.addCleanup(dialog.close)
            dialog.show()
            for _ in range(4):
                self.app.sendPostedEvents()
                self.app.processEvents()
            self.assertLessEqual(dialog.panel.width(), parent.width() - dialog.MARGIN, scale)
            for label in dialog.note_labels:
                fm = QFontMetrics(label.font())
                self.assertGreaterEqual(
                    label.width(),
                    fm.horizontalAdvance(label.text()),
                    (scale, label.text()),
                )
                self.assertLessEqual(
                    label.height(),
                    fm.lineSpacing() * 1.6,
                    (scale, label.text()),
                )
            dialog.close()


if __name__ == "__main__":
    unittest.main()
