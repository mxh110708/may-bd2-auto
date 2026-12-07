"""Unit tests for pure-vision Skill Practice models, detector, runner, and page."""

from __future__ import annotations

import os
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication

from src.tasks.map_trade.models import NavigationResult, ScreenState
from src.tasks.map_trade.navigator_trade import BARGAIN_PAID_MESSAGE
from src.tasks.skill_practice import detector, models
from src.tasks.skill_practice.runner import SkillPracticeRunner
from src.ui.shell.skill_practice_page import SkillPracticePage


class _FakeTask:
    def __init__(self, frame=None):
        self.frame = frame if frame is not None else np.full((1080, 1920, 3), 200, dtype=np.uint8)
        self.info: dict[str, str] = {}
        self.clicks: list[tuple[float, float]] = []
        self.sleeps: list[float] = []
        self.keys: list[str] = []
        self.warnings: list[str] = []

    def info_set(self, key: str, value) -> None:
        self.info[key] = str(value)

    def log_warning(self, message: str, notify: bool = False) -> None:
        self.warnings.append(message)

    def click_relative(self, rx: float, ry: float) -> None:
        self.clicks.append((rx, ry))

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    def tap_escape(self, after_sleep: float = 0.0) -> bool:
        self.keys.append("esc")
        return True

    def next_frame(self):
        return self.frame

    def box_of_screen(self, x1, y1, x2, y2):
        return (x1, y1, x2, y2)

    def ocr(self, box=None, frame=None):
        return []


class _FakeNavigator:
    def __init__(self):
        self.cards: list[str] = []
        self.bargains: list[str] = []
        self.fail_paid = False

    def select_card(self, card_id: str) -> NavigationResult:
        self.cards.append(card_id)
        return NavigationResult(True, ScreenState.SANDBOX, "ok")

    def enter_q_sp6_buy_flow(self, *, bargain=True, refuse_paid=True, stop_at_legend=False):
        self.bargains.append("enter")
        if self.fail_paid:
            return NavigationResult(False, ScreenState.UNKNOWN, BARGAIN_PAID_MESSAGE)
        return NavigationResult(True, ScreenState.SHOP, "ok")

    def bargain_in_menu(self, *, refuse_paid=True, stop_at_legend=False):
        self.bargains.append("menu")
        if self.fail_paid:
            return NavigationResult(False, ScreenState.UNKNOWN, BARGAIN_PAID_MESSAGE)
        return NavigationResult(True, ScreenState.SHOP, "ok")

    def close_discount_shop_to_menu(self):
        return NavigationResult(True, ScreenState.SANDBOX, "ok")


class SkillPracticeModelAndDetectorTests(unittest.TestCase):
    def test_build_plan_and_clamping(self):
        plan = models.build_plan(
            {
                "练习_探查次数": 10,
                "练习_飞奔次数": -3,
                "练习_隐身次数": 9999,
                "练习_砍价次数": "25",
            }
        )
        self.assertEqual(plan, {"search": 10, "hide": models.MAX_SKILL_ROUNDS, "bargain": 25})
        self.assertEqual(models.clamp_interval(0.1), 0.5)
        self.assertEqual(models.clamp_interval(5.0), 2.0)
        self.assertEqual(models.clamp_interval("invalid"), models.SKILL_INTERVAL_DEFAULT)

    def test_feedback_classification_safety_guards(self):
        self.assertEqual(
            detector.classify_feedback_text("天赋特效药不足，无法施放").kind, "out_of_pills"
        )
        self.assertEqual(
            detector.classify_feedback_text("是否消耗钻石购买天赋特效药").kind, "paid_blocked"
        )
        self.assertEqual(
            detector.classify_feedback_text("该技能目前无法使用").kind, "unusable"
        )
        self.assertEqual(
            detector.classify_feedback_text("在30秒内确认隐藏物品的位置").kind, "activated"
        )


class SkillPracticeRunnerTests(unittest.TestCase):
    def test_same_map_batching_and_chapter_switching(self):
        task = _FakeTask()
        nav = _FakeNavigator()
        runner = SkillPracticeRunner(
            task,
            vision=None,
            navigator=nav,
            plan={"search": 2, "dash": 1, "bargain": 2},
            interval=0.8,
        )

        hits = {
            "search": detector.FieldSlotHit("search", "search", (0.82, 0.92), 0.95, 1.0),
            "dash": detector.FieldSlotHit("dash", "absorb", (0.80, 0.81), 0.94, 1.0),
        }
        with (
            mock.patch(
                "src.tasks.skill_practice.runner.selected_skill_group", return_value=1
            ),
            mock.patch(
                "src.tasks.skill_practice.runner.detect_field_skill_slots",
                side_effect=[hits],
            ),
            mock.patch(
                "src.tasks.skill_practice.runner.measure_slot_brightness",
                side_effect=[1.0, 0.65, 1.0, 0.65, 1.0, 0.65],
            ),
            mock.patch(
                "src.tasks.skill_practice.runner.read_practice_feedback",
                return_value=detector.PracticeFeedback("activated", "生效"),
            ),
        ):
            ok, summary = runner.run()

        self.assertTrue(ok)
        self.assertEqual(nav.cards, ["chapter1", "chapter2"])
        self.assertEqual(runner.progress.chapter_switches, 1)
        self.assertEqual(runner.progress.done, {"search": 2, "dash": 1, "bargain": 2})
        self.assertEqual(nav.bargains, ["enter", "menu"])
        self.assertIn("探查 2/2", summary)
        self.assertIn("飞奔 1/1", summary)
        self.assertIn("砍价 2/2", summary)

    def test_out_of_pills_stops_safely_without_buying(self):
        task = _FakeTask()
        nav = _FakeNavigator()
        runner = SkillPracticeRunner(
            task, vision=None, navigator=nav, plan={"dash": 5, "bargain": 3}, interval=0.8
        )
        hits = {"dash": detector.FieldSlotHit("dash", "absorb", (0.80, 0.81), 0.94, 1.0)}
        with (
            mock.patch("src.tasks.skill_practice.runner.selected_skill_group", return_value=1),
            mock.patch("src.tasks.skill_practice.runner.detect_field_skill_slots", return_value=hits),
            mock.patch("src.tasks.skill_practice.runner.measure_slot_brightness", return_value=1.0),
            mock.patch(
                "src.tasks.skill_practice.runner.read_practice_feedback",
                return_value=detector.PracticeFeedback("out_of_pills", "天赋特效药不足"),
            ),
        ):
            ok, message = runner.run()

        self.assertFalse(ok)
        self.assertIn("天赋特效药不足", message)
        self.assertEqual(nav.bargains, [])  # stopped before spending more pills

    def test_paid_popup_aborts_immediately_with_escape(self):
        task = _FakeTask()
        nav = _FakeNavigator()
        runner = SkillPracticeRunner(
            task, vision=None, navigator=nav, plan={"hide": 3}, interval=0.8
        )
        hits = {"hide": detector.FieldSlotHit("hide", "absorb", (0.80, 0.81), 0.94, 1.0)}
        with (
            mock.patch("src.tasks.skill_practice.runner.selected_skill_group", return_value=1),
            mock.patch("src.tasks.skill_practice.runner.detect_field_skill_slots", return_value=hits),
            mock.patch("src.tasks.skill_practice.runner.measure_slot_brightness", return_value=1.0),
            mock.patch(
                "src.tasks.skill_practice.runner.read_practice_feedback",
                return_value=detector.PracticeFeedback("paid_blocked", "消耗钻石购买"),
            ),
        ):
            ok, message = runner.run()

        self.assertFalse(ok)
        self.assertIn("付费", message)
        self.assertEqual(task.keys, ["esc"])


class SkillPracticePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_page_binds_counts_and_presets_to_task_config(self):
        fake_task = SimpleNamespace(
            name="技能练习",
            enabled=False,
            paused=False,
            config={spec.config_key: 0 for spec in models.PRACTICE_SKILLS},
            info={},
        )
        fake_task.config[models.SKILL_INTERVAL_KEY] = 1.2
        with (
            mock.patch("src.ui.shell.skill_practice_page.data.task_by_name", return_value=fake_task),
            mock.patch("src.ui.shell.skill_practice_page.clone_flow.active_run", return_value=(None, None)),
            mock.patch("src.ui.shell.skill_practice_page.actions.can_start", return_value=True),
        ):
            page = SkillPracticePage()
            self.addCleanup(page.close)

            self.assertFalse(page.start_button.isEnabled())
            page._set_count("search", 30)
            page._set_count("bargain", 10)
            page.refresh()

            self.assertEqual(fake_task.config["练习_探查次数"], 30)
            self.assertEqual(fake_task.config["练习_砍价次数"], 10)
            self.assertTrue(page.start_button.isEnabled())
            self.assertIn("40", page.summary_text.text())

            page._clear_all()
            page.refresh()
            self.assertEqual(fake_task.config["练习_探查次数"], 0)
            self.assertFalse(page.start_button.isEnabled())

    def test_no_hex_color_literals_in_skill_practice_page(self):
        src = (
            Path(__file__).resolve().parents[1]
            / "src"
            / "ui"
            / "shell"
            / "skill_practice_page.py"
        ).read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"#[0-9A-Fa-f]{6}\b", src), [])


class SkillPracticeTaskStartupTests(unittest.TestCase):
    def test_all_configured_onetime_tasks_initialize_cleanly(self):
        from ok.util.clazz import init_class_by_name
        from qfluentwidgets import FluentIcon

        from src.config import config

        executor = mock.MagicMock()
        executor.config = {}
        ok_app = mock.MagicMock()

        skill_task = None
        for mod, cls in config["onetime_tasks"]:
            with self.subTest(task=f"{mod}.{cls}"):
                task = init_class_by_name(mod, cls, executor=executor, app=ok_app)
                self.assertIsNotNone(task)
                if cls == "SkillPracticeTask":
                    skill_task = task

        self.assertIsNotNone(skill_task)
        self.assertEqual(skill_task.name, "技能练习")
        self.assertEqual(skill_task.icon, FluentIcon.SPEED_HIGH)
        self.assertFalse(skill_task.default_config[models.AUTO_USE_BOOK_KEY])


if __name__ == "__main__":
    unittest.main()
