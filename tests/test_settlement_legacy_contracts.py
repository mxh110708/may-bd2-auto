"""Offline contracts for retired legacy clone requests and historical report pictures (Task 3F-2A).

Verifies that:
1. Retired standalone task names (免费抽抽乐, 领取常客圣石) in clone job requests are consumed
   with a warning and never launch 一键完成日常, 无限抽抽乐, or any other task.
2. Active names (快速狩猎, 一键完成日常) still resolve via real data.task_by_name and invoke
   actions.start once with run_mode and by_player.
3. Historical report pictures (settle, gacha, mail) remain separated, day-isolated, sorted, and
   resilient to missing or unreadable images without requiring legacy task registration.
"""

from __future__ import annotations

import importlib
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from src.config import config
from src.tasks import run_report
from src.ui.shell import actions, clone_flow, data, report_page
from src.utils import clone_desktop, scheduled_start

REPO_ROOT = Path(__file__).resolve().parents[1]
VENV_DIR = REPO_ROOT / ".venv"


def _temp_dir(prefix: str) -> tempfile.TemporaryDirectory[str]:
    return tempfile.TemporaryDirectory(prefix=prefix, dir=VENV_DIR if VENV_DIR.is_dir() else None)


def _save_png(folder: Path, name: str, width: int, height: int, color: QColor) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    image = QImage(width, height, QImage.Format_ARGB32)
    image.fill(color)
    if not image.save(str(path), "PNG"):
        raise OSError(f"Failed to save synthetic PNG: {path}")
    return path


def _make_task(name: str) -> SimpleNamespace:
    return SimpleNamespace(name=name, enabled=False, _start_after_login=False, config=None)


class CloneLegacyJobRoutingTest(unittest.TestCase):
    """Clone pending-job routing with retired standalone task names absent from executor."""

    def setUp(self):
        tmp = _temp_dir("clone_legacy_")
        self.addCleanup(tmp.cleanup)
        self.tmp_dir = Path(tmp.name).resolve()
        self.job_file = self.tmp_dir / "clone_job.json"

        self.quick_hunt = _make_task("快速狩猎")
        self.mission_reward = _make_task("领取任务奖励")
        self.daily_batch = _make_task("一键完成日常")
        self.infinite_gacha = _make_task("无限抽抽乐")
        self.fake_executor = SimpleNamespace(
            onetime_tasks=[
                self.quick_hunt,
                self.mission_reward,
                self.daily_batch,
                self.infinite_gacha,
            ],
            trigger_tasks=[],
            current_task=None,
            global_config=None,
        )

        self.enterContext(mock.patch.object(clone_desktop, "DATA_DIR", self.tmp_dir))
        target = SimpleNamespace(token="test-viewer")
        self.enterContext(mock.patch("src.utils.clone_guard.endpoint", return_value=target))
        self.enterContext(mock.patch("src.utils.clone_guard.bound", return_value=target))
        self.take_job = mock.Mock(wraps=clone_desktop.take_job)
        self.waiting_job: dict = {}
        self.started_job: dict = {}
        self.pending_pause: dict = {"on": False}
        self.cancelled_start: dict = {}

        self.enterContext(mock.patch.object(data, "executor", return_value=self.fake_executor))
        self.enterContext(mock.patch.object(clone_desktop, "JOB_FILE", self.job_file))
        self.enterContext(mock.patch.object(clone_desktop, "take_job", self.take_job))
        self.enterContext(mock.patch.object(clone_flow, "_check_started_job", return_value=False))
        self.enterContext(mock.patch.object(clone_flow, "_waiting_job", self.waiting_job))
        self.enterContext(mock.patch.object(clone_flow, "_started_job", self.started_job))
        self.enterContext(mock.patch.object(clone_flow, "_pending_pause", self.pending_pause))
        self.enterContext(mock.patch.object(clone_flow, "_cancelled_start", self.cancelled_start))
        self.reload_settings = self.enterContext(mock.patch.object(clone_flow, "_reload_settings"))
        self.take_scheduled = self.enterContext(mock.patch.object(clone_flow, "_take_scheduled"))
        self.log_in_this_run = self.enterContext(mock.patch.object(clone_flow, "log_in_this_run"))
        self.enterContext(mock.patch.object(clone_flow, "_login_pending", return_value=False))
        self.open_game_only = self.enterContext(mock.patch.object(clone_flow, "_open_game_only"))
        self.get_out_of_the_way = self.enterContext(
            mock.patch.object(clone_flow, "_get_out_of_the_way")
        )
        self.enterContext(mock.patch.object(actions, "game_running", return_value=True))
        self.rearm_login = self.enterContext(
            mock.patch.object(actions, "rearm_login_for_closed_game")
        )
        self.wake_login = self.enterContext(mock.patch.object(actions, "wake_login"))
        self.start_action = self.enterContext(mock.patch.object(actions, "start"))
        self.set_run_tasks = self.enterContext(mock.patch.object(scheduled_start, "set_run_tasks"))
        self.mark_run_pending = self.enterContext(
            mock.patch.object(scheduled_start, "mark_run_pending")
        )
        self.warn_log = self.enterContext(mock.patch.object(clone_flow.logger, "warning"))

    def _reset_state(self) -> None:
        if self.job_file.exists():
            self.job_file.unlink()
        self.waiting_job.clear()
        self.started_job.clear()
        self.pending_pause["on"] = False
        self.cancelled_start.clear()
        for mock_obj in (
            self.take_job,
            self.reload_settings,
            self.take_scheduled,
            self.log_in_this_run,
            self.open_game_only,
            self.get_out_of_the_way,
            self.rearm_login,
            self.wake_login,
            self.start_action,
            self.set_run_tasks,
            self.mark_run_pending,
            self.warn_log,
        ):
            mock_obj.reset_mock()

    def _enqueue_job(self, payload: dict) -> None:
        clone_desktop.request_job(**payload)

    def test_registered_tasks_keep_challenges_separate_and_exclude_retired_jobs(self):
        executor = SimpleNamespace(scene=None, current_task=None)
        for group in ("onetime_tasks", "trigger_tasks"):
            tasks = [
                getattr(importlib.import_module(module), cls)(
                    executor=executor, app=SimpleNamespace()
                )
                for module, cls in config[group]
            ]
            setattr(executor, group, tasks)
        with mock.patch.object(data, "executor", return_value=executor):
            for name in (
                "镜中之战",
                "救赎之塔",
                "塔洛斯战术教材",
                "无限抽抽乐",
                "快速狩猎",
                "领取任务奖励",
                "一键完成日常",
            ):
                with self.subTest(active=name):
                    self.assertIsNotNone(data.task_by_name(name))
            for name in ("免费抽抽乐", "领取常客圣石"):
                with self.subTest(retired=name):
                    self._reset_state()
                    self._enqueue_job({"task": name})
                    clone_flow._run_pending_job()
                    self.start_action.assert_not_called()
                    self.warn_log.assert_called_once()
                    self.assertIn(name, self.warn_log.call_args.args[0])
                    self.assertFalse(self.job_file.exists())
                    self.assertIsNone(data.task_by_name(name))

    def test_retired_legacy_job_requests_are_consumed_warned_and_never_start_other_tasks(self):
        for legacy_name in ("免费抽抽乐", "领取常客圣石"):
            with self.subTest(legacy_task=legacy_name):
                self._reset_state()
                self.assertIsNone(data.task_by_name(legacy_name))

                self._enqueue_job(
                    {
                        "task": legacy_name,
                        "run_mode": "all",
                        "by_player": False,
                        "scheduled": {"tasks": ["快速狩猎"]},
                        "tasks": ["快速狩猎"],
                    }
                )
                clone_flow._run_pending_job()

                self.assertEqual(1, self.take_job.call_count)
                self.assertFalse(self.job_file.exists())
                self.assertFalse(self.job_file.with_suffix(".claimed").exists())

                self.assertEqual(1, self.warn_log.call_count)
                warning_msg = str(self.warn_log.call_args.args[0])
                self.assertIn(legacy_name, warning_msg)
                self.assertIn("已并入每日结算", warning_msg)

                self.start_action.assert_not_called()
                self.take_scheduled.assert_not_called()
                self.set_run_tasks.assert_not_called()
                self.mark_run_pending.assert_not_called()
                self.reload_settings.assert_not_called()
                self.log_in_this_run.assert_not_called()
                self.rearm_login.assert_not_called()
                self.wake_login.assert_not_called()
                self.open_game_only.assert_not_called()
                self.get_out_of_the_way.assert_not_called()
                self.assertEqual({}, self.waiting_job)
                self.assertEqual({}, self.started_job)

                # Re-running after consumption must stay idle.
                clone_flow._run_pending_job()
                self.assertEqual(1, self.take_job.call_count)
                self.start_action.assert_not_called()

    def test_active_quick_hunt_and_daily_batch_requests_resolve_and_start_once(self):
        cases = (
            ("快速狩猎", self.quick_hunt, "manual", True),
            ("一键完成日常", self.daily_batch, "incomplete", False),
        )
        for task_name, expected_task, run_mode, by_player in cases:
            with self.subTest(task=task_name, run_mode=run_mode, by_player=by_player):
                self._reset_state()
                self.assertIs(expected_task, data.task_by_name(task_name))

                self._enqueue_job(
                    {
                        "task": task_name,
                        "run_mode": run_mode,
                        "by_player": by_player,
                    }
                )
                clone_flow._run_pending_job()

                self.assertEqual(1, self.take_job.call_count)
                self.assertFalse(self.job_file.exists())
                self.start_action.assert_called_once_with(
                    expected_task, None, run_mode, by_player=by_player
                )
                self.assertIs(expected_task, self.start_action.call_args.args[0])
                self.assertEqual({}, self.waiting_job)
                self.assertIs(expected_task, self.started_job.get("task"))
                self.assertEqual(run_mode, self.started_job.get("run_mode"))
                self.assertIs(by_player, self.started_job.get("by_player"))

                self.reload_settings.assert_called_once_with()
                self.log_in_this_run.assert_called_once_with()
                self.rearm_login.assert_called_once_with()
                self.wake_login.assert_called_once_with()
                self.get_out_of_the_way.assert_called_once_with()
                self.open_game_only.assert_not_called()
                self.warn_log.assert_not_called()


class ReportHistoricalPicturesTest(unittest.TestCase):
    """Historical report picture grouping, cross-day isolation, sorting, and resilience."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = _temp_dir("report_pics_")
        self.addCleanup(tmp.cleanup)
        self.image_root = Path(tmp.name).resolve() / "run_report"
        self.day_a = "2026-12-14"
        self.day_b = "2026-12-13"
        day_a_dir = self.image_root / self.day_a
        day_b_dir = self.image_root / self.day_b

        self.settle_late = _save_png(
            day_a_dir, "settle-090500-200.png", 80, 40, QColor(200, 60, 60)
        )
        self.settle_early = _save_png(
            day_a_dir, "settle-090100-100.png", 80, 40, QColor(180, 40, 40)
        )
        self.gacha_late = _save_png(day_a_dir, "gacha-091200-300.png", 80, 40, QColor(40, 140, 220))
        self.gacha_early = _save_png(
            day_a_dir, "gacha-090800-050.png", 80, 40, QColor(20, 110, 200)
        )
        self.mail_a = _save_png(day_a_dir, "mail-091500-400.png", 80, 40, QColor(40, 180, 90))

        self.settle_b = _save_png(day_b_dir, "settle-090100-100.png", 80, 40, QColor(120, 120, 120))
        self.gacha_b = _save_png(day_b_dir, "gacha-090800-050.png", 80, 40, QColor(100, 100, 100))
        self.mail_b = _save_png(day_b_dir, "mail-091500-400.png", 80, 40, QColor(80, 80, 80))

        self.enterContext(
            mock.patch.object(run_report, "_image_root", return_value=self.image_root)
        )
        minimal_executor = SimpleNamespace(
            onetime_tasks=[
                _make_task("快速狩猎"),
                _make_task("领取任务奖励"),
                _make_task("一键完成日常"),
                _make_task("无限抽抽乐"),
            ],
            trigger_tasks=[],
            current_task=None,
        )
        self.enterContext(mock.patch.object(data, "executor", return_value=minimal_executor))

    def _cleanup_page(self, page: report_page.ReportPage) -> None:
        page._timer.stop()
        page.close()
        page.deleteLater()
        self.app.processEvents()

    def test_today_pictures_separates_kinds_isolates_days_sorts_multi_and_handles_missing_day(
        self,
    ):
        pics_a = report_page.today_pictures(self.day_a)
        self.assertEqual({"settle", "gacha", "mail"}, set(pics_a.keys()))
        self.assertEqual([str(self.settle_early), str(self.settle_late)], pics_a["settle"])
        self.assertEqual([str(self.gacha_early), str(self.gacha_late)], pics_a["gacha"])
        self.assertEqual([str(self.mail_a)], pics_a["mail"])
        for paths in pics_a.values():
            for raw_path in paths:
                self.assertEqual(self.image_root / self.day_a, Path(raw_path).parent)

        pics_b = report_page.today_pictures(self.day_b)
        self.assertEqual(
            {
                "settle": [str(self.settle_b)],
                "gacha": [str(self.gacha_b)],
                "mail": [str(self.mail_b)],
            },
            pics_b,
        )
        self.assertEqual({}, report_page.today_pictures("2026-12-01"))

    def test_report_page_displays_three_groups_sorted_and_handles_missing_or_corrupt_images(self):
        page = report_page.ReportPage()
        self.addCleanup(self._cleanup_page, page)

        active_day = [self.day_a]
        dialog_cls = self.enterContext(mock.patch.object(report_page, "PictureDialog"))
        self.enterContext(
            mock.patch.object(report_page.run_log, "day_key", side_effect=lambda: active_day[0])
        )
        self.enterContext(mock.patch.object(report_page.run_log, "entries", return_value=[]))
        self.enterContext(mock.patch.object(report_page.run_log, "week_seconds", return_value=0.0))
        self.enterContext(
            mock.patch.object(report_page.accounts, "current_id", return_value="test-account")
        )
        self.enterContext(
            mock.patch.object(report_page.data, "today_title", return_value="12月14日 周一")
        )
        self.enterContext(
            mock.patch.object(report_page.data, "daily_reset_clock", return_value="08:00")
        )

        page.refresh()
        self.assertFalse(page.side.isHidden())

        expected_groups = (
            ("settle", [str(self.settle_early), str(self.settle_late)]),
            ("gacha", [str(self.gacha_early), str(self.gacha_late)]),
            ("mail", [str(self.mail_a)]),
        )
        for kind, expected_paths in expected_groups:
            with self.subTest(kind=kind):
                card, grid = page.picture_cards[kind]
                self.assertFalse(card.isHidden())
                self.assertEqual(len(expected_paths), grid.count())
                for index, expected_path in enumerate(expected_paths):
                    dialog_cls.reset_mock()
                    widget = grid.itemAt(index).widget()
                    widget.clicked.emit()
                    dialog_cls.assert_called_once_with(expected_path, page)
                    dialog_cls.return_value.exec.assert_called_once_with()

        # Missing day must hide all picture cards without crashing.
        active_day[0] = "2026-12-01"
        page.refresh()
        self.assertTrue(page.side.isHidden())
        for kind, (card, grid) in page.picture_cards.items():
            with self.subTest(missing_day_kind=kind):
                self.assertTrue(card.isHidden())
                self.assertEqual(0, grid.count())

        # Missing and corrupt PNG paths must be skipped safely without crashing.
        missing_path = self.image_root / self.day_a / "missing.png"
        corrupt_path = self.image_root / self.day_a / "corrupt.png"
        corrupt_path.write_bytes(b"not-a-valid-png")
        _card, gacha_grid = page.picture_cards["gacha"]

        dialog_cls.reset_mock()
        shown_mixed = page._fill_pictures(
            gacha_grid, [str(missing_path), str(corrupt_path), str(self.mail_a)]
        )
        self.assertTrue(shown_mixed)
        self.assertEqual(1, gacha_grid.count())
        gacha_grid.itemAt(0).widget().clicked.emit()
        dialog_cls.assert_called_once_with(str(self.mail_a), page)
        dialog_cls.return_value.exec.assert_called_once_with()

        shown_none = page._fill_pictures(gacha_grid, [str(missing_path), str(corrupt_path)])
        self.assertFalse(shown_none)
        self.assertEqual(0, gacha_grid.count())


if __name__ == "__main__":
    unittest.main()
