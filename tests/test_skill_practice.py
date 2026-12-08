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
from ok.task.exceptions import TaskDisabledException
from PySide6.QtWidgets import QApplication

from src.tasks.BaseBD2Task import BaseBD2Task
from src.tasks.SkillPracticeTask import SkillPracticeTask
from src.tasks.map_trade.models import NavigationResult, ScreenState
from src.tasks.map_trade.navigator_trade import (
    BARGAIN_CONFIRM_POINT,
    BARGAIN_LEGEND_MESSAGE,
    BARGAIN_PAID_MESSAGE,
    BARGAIN_PILLS_MESSAGE,
    BARGAIN_POINT,
    TradeNavigationMixin,
)
from src.tasks.skill_practice import detector, models
from src.tasks.skill_practice.runner import SkillPracticeRunner
from src.ui.shell.skill_practice_page import SkillPracticePage
from src.utils import mouse_guard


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
    def test_max_level_default_requires_only_skill_selection(self):
        config = {spec.enable_key: True for spec in models.PRACTICE_SKILLS}
        self.assertEqual(models.practice_mode(config), "max_level")
        self.assertEqual(models.build_plan(config), {})
        self.assertEqual(
            models.build_selected_skills(config),
            ["search", "sprint", "swift", "danger", "stealth", "bargain"],
        )
        config[models.PRACTICE_MODE_KEY] = "custom_count"
        self.assertEqual(models.practice_mode(config), "custom_count")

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
        for text in ("探查达到传说", "等級提升為傳說", "天赋 Lv. 5", "探查Lv5"):
            with self.subTest(text=text):
                self.assertEqual(detector.classify_feedback_text(text).kind, "max_rank")
        self.assertEqual(detector.classify_feedback_text("Lv50").kind, "")


class SkillPracticeRunnerTests(unittest.TestCase):
    def test_max_level_without_books_finishes_each_skill_at_full_experience_or_legend(self):
        task, nav = _FakeTask(), _FakeNavigator()
        runner = SkillPracticeRunner(task, None, nav, selected_skills=["search", "sprint", "bargain"])
        runner._locate_field_skills = mock.Mock(return_value={
            key: SimpleNamespace(skill_key=key, group=1, slot=slot)
            for key, slot in (("search", "a"), ("sprint", "b"))
        })
        runner._ensure_skill_group = mock.Mock(return_value=True)
        runner._cast_field_skill = mock.Mock(side_effect=[
            ("cast", ""), ("max_rank", "传说"), ("upgrade_prompt", "升星"),
        ])
        runner._try_auto_upgrade_field_skill = mock.Mock()
        nav.bargain_in_menu = mock.Mock(return_value=NavigationResult(
            False, ScreenState.MERCHANT_DIALOG, BARGAIN_LEGEND_MESSAGE,
        ))
        nav.enter_q_sp6_buy_flow = mock.Mock(wraps=nav.enter_q_sp6_buy_flow)

        ok, summary = runner.run()

        self.assertTrue(ok)
        self.assertEqual(nav.cards, ["Q_sp1", "Q_sp2"])
        self.assertEqual(runner.progress.completed, {"search", "sprint", "bargain"})
        self.assertEqual(runner.progress.skipped, {})
        self.assertEqual(runner.progress.done, {"search": 1, "sprint": 0, "bargain": 1})
        self.assertIn("探查 已施放 1 次（经验已满）", summary)
        self.assertIn("飞奔 已施放 0 次（已满级）", summary)
        self.assertEqual(task.keys, [])
        runner._try_auto_upgrade_field_skill.assert_not_called()
        nav.enter_q_sp6_buy_flow.assert_called_once_with(bargain=True, refuse_paid=True, stop_at_legend=True)
        nav.bargain_in_menu.assert_called_once_with(refuse_paid=True, stop_at_legend=True)

    def test_safety_cap_counts_upgrade_prompts_even_if_no_cast_is_confirmed(self):
        task, nav = _FakeTask(), _FakeNavigator()
        runner = SkillPracticeRunner(task, None, nav, selected_skills=["search"], auto_use_book=True)
        runner._locate_field_skills = mock.Mock(return_value={
            "search": SimpleNamespace(skill_key="search", group=1, slot="a"),
        })
        runner._ensure_skill_group = mock.Mock(return_value=True)
        runner._cast_field_skill = mock.Mock(return_value=("upgrade_prompt", "升星"))
        runner._try_auto_upgrade_field_skill = mock.Mock(return_value=(True, ""))
        with mock.patch("src.tasks.skill_practice.runner.selected_skill_group", return_value=1):
            ok, summary = runner.run()
        self.assertFalse(ok)
        self.assertIn("500 次安全上限", summary)
        self.assertEqual(runner._cast_field_skill.call_count, 500)
        self.assertEqual(runner.progress.completed, set())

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
        next_chapter_hits = {"search": detector.FieldSlotHit("search", "search", (0.83, 0.90), 0.96, 1.0)}
        with (
            mock.patch(
                "src.tasks.skill_practice.runner.selected_skill_group", return_value=1
            ),
            mock.patch(
                "src.tasks.skill_practice.runner.detect_field_skill_slots",
                side_effect=[hits, next_chapter_hits],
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
        self.assertEqual(nav.cards, ["Q_sp1", "Q_sp2"])
        self.assertEqual(task.clicks[-1], (0.83, 0.90))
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

    def test_field_purchase_dialog_is_read_outside_toast_region(self):
        for mode in (models.MAX_LEVEL_MODE, models.CUSTOM_COUNT_MODE):
            with self.subTest(mode=mode):
                task = _FakeTask()
                task.ocr = lambda box, frame: (
                    [SimpleNamespace(name="是否购买天赋特效药")] if box == detector.POPUP_RELATIVE_ROI else []
                )
                runner = SkillPracticeRunner(task, None, _FakeNavigator(), {"search": 1}, mode=mode, selected_skills=["search"])
                item = SimpleNamespace(slot="search", center_relative=(0.82, 0.92))
                self.assertEqual(runner._cast_field_skill(item)[0], "paid_blocked")
                self.assertEqual(task.clicks, [(0.82, 0.92)])

    def test_chapter_entry_requires_foreground_and_never_selects_on_failure(self):
        task = _FakeTask()
        task.ensure_practice_window = mock.Mock(return_value=False)
        nav = _FakeNavigator()
        runner = SkillPracticeRunner(task, None, nav, {"search": 1})
        ok, message = runner.run()
        self.assertFalse(ok)
        self.assertIn("无法切换到游戏窗口", message)
        self.assertEqual(nav.cards, [])
        self.assertEqual(task.clicks, [])

    def test_missing_or_already_dim_frame_does_not_count_as_a_cast(self):
        task = _FakeTask()
        runner = SkillPracticeRunner(task, None, _FakeNavigator(), selected_skills=["search"])
        item = SimpleNamespace(slot="search", center_relative=(0.82, 0.92))
        runner._frame = mock.Mock(side_effect=[None, task.frame, task.frame])
        self.assertEqual(runner._cast_field_skill(item)[0], "miss")
        self.assertEqual(task.clicks, [])
        with mock.patch("src.tasks.skill_practice.runner.measure_slot_brightness", return_value=0.6):
            self.assertEqual(runner._cast_field_skill(item)[0], "miss")
        self.assertEqual(task.clicks, [(0.82, 0.92)])

    def test_escape_does_not_swallow_stop(self):
        task = _FakeTask()
        task.tap_escape = mock.Mock(side_effect=TaskDisabledException)
        runner = SkillPracticeRunner(task, None, _FakeNavigator(), {"search": 1})
        with self.assertRaises(TaskDisabledException):
            runner._press_escape()

    def test_auto_use_book_refuses_purchase_confirmation(self):
        task = _FakeTask()
        task.ocr = lambda *_args, **_kwargs: [
            SimpleNamespace(name="购买天赋书", x=800, y=350, width=160, height=40),
            SimpleNamespace(name="确认", x=1100, y=550, width=60, height=40),
        ]
        runner = SkillPracticeRunner(task, None, _FakeNavigator(), selected_skills=["search"], auto_use_book=True)
        ok, reason = runner._confirm_upgrade_dialog("探查")
        self.assertFalse(ok)
        self.assertIn("已取消升星", reason)
        self.assertEqual(task.keys, ["esc"])
        self.assertEqual(task.clicks, [])

    def test_bargain_stops_on_purchase_or_shortage_before_retry(self):
        for phrase, reason, after_confirm in (
            ("是否购买天赋特效药", BARGAIN_PAID_MESSAGE, False),
            ("天赋特效药不足", BARGAIN_PILLS_MESSAGE, False),
            ("是否使用钻石补足", BARGAIN_PAID_MESSAGE, True),
        ):
            with self.subTest(phrase=phrase):
                task = _FakeTask()
                task.operate_click = mock.Mock()
                nav = TradeNavigationMixin()
                nav.task = task
                nav.vision = SimpleNamespace(capture=task.next_frame, simplify=lambda text: text)
                nav._bargain_card_is_legend = lambda: False
                nav._loading_timeout = lambda: 10
                nav.enter_q_sp6_buy_flow = lambda *, bargain, **opts: nav.bargain_in_menu(**opts)
                nav._ocr_keywords_in_frame = mock.Mock(side_effect=[
                    *([(True, "使用砍价技能后可享受商店折扣价")] if after_confirm else []),
                    (False, phrase),
                ])
                runner = SkillPracticeRunner(task, None, nav, selected_skills=["bargain"])
                ok, message = runner.run()
                self.assertFalse(ok)
                self.assertIn(reason, message)
                self.assertEqual(task.keys, ["esc"])
                self.assertEqual(task.operate_click.call_args_list, [
                    mock.call(*BARGAIN_POINT, after_sleep=0.0),
                    *([mock.call(*BARGAIN_CONFIRM_POINT, after_sleep=0.0)] if after_confirm else []),
                ])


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
            page.mode_switch._buttons[models.CUSTOM_COUNT_MODE].click()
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

    def test_page_starts_max_level_with_no_counts(self):
        task = SimpleNamespace(name="技能练习", enabled=False, paused=False, config={}, info={})
        with (
            mock.patch("src.ui.shell.skill_practice_page.data.task_by_name", return_value=task),
            mock.patch("src.ui.shell.skill_practice_page.clone_flow.active_run", return_value=(None, None)),
            mock.patch("src.ui.shell.skill_practice_page.actions.can_start", return_value=True),
            mock.patch("src.ui.shell.skill_practice_page.actions.start") as start,
        ):
            page = SkillPracticePage()
            self.addCleanup(page.close)
            self.assertFalse(page.start_button.isEnabled())
            page._skill_toggles["sprint"].click()
            self.assertTrue(page.start_button.isEnabled())
            self.assertEqual(task.config, {"练习飞奔": True})
            self.assertIn("飞奔", page.summary_text.text())
            page.start_button.click()
            start.assert_called_once_with(task, page.window(), here=True)
            page._clear_all()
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
    def test_background_window_is_brought_forward_before_home_navigation(self):
        window = SimpleNamespace(is_foreground=mock.Mock(side_effect=[False, True]))
        executor = SimpleNamespace(scene=None, device_manager=SimpleNamespace(hwnd_window=window))
        task = SkillPracticeTask(executor, SimpleNamespace(debug=False))
        self.assertFalse(task.visible)
        with (
            mock.patch("src.ui.shell.actions.bring_game_to_front", return_value=True) as front,
            mock.patch.object(BaseBD2Task, "_go_home_before_run") as home,
        ):
            order = mock.Mock()
            order.attach_mock(front, "front")
            order.attach_mock(home, "home")
            task._go_home_before_run()
        self.assertEqual(order.mock_calls, [mock.call.front(), mock.call.home()])

    def test_mouse_wait_is_logged_when_stop_interrupts_it(self):
        task = SimpleNamespace(
            _mouse_button_held=lambda: False, info_set=mock.Mock(),
            sleep=mock.Mock(side_effect=TaskDisabledException), log_info=mock.Mock(),
        )
        with (
            mock.patch.object(mouse_guard, "mouse_quiet", return_value=False),
            mock.patch.object(mouse_guard, "add_waited") as waited,
            mock.patch("src.tasks.BaseBD2Task.time.monotonic", side_effect=[100, 159]),
            self.assertRaises(TaskDisabledException),
        ):
            BaseBD2Task._wait_player_mouse(task)
        waited.assert_called_once_with(59)
        self.assertIn("59.0 秒", task.log_info.call_args.args[0])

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
