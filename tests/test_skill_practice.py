"""Unit tests for pure-vision Skill Practice models, detector, runner, and page."""

from __future__ import annotations

import os
import re
import unittest
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
from ok.task.exceptions import TaskDisabledException
from PySide6.QtWidgets import QApplication

from src.tasks.BaseBD2Task import BaseBD2Task
from src.tasks.map_trade import other_skills
from src.tasks.map_trade.action_icons import ACTION_SLOT_CENTERS_REFERENCE, SEARCH_ICON
from src.tasks.map_trade.models import NavigationResult, ScreenState
from src.tasks.map_trade.navigator_trade import (
    BARGAIN_CONFIRM_POINT,
    BARGAIN_LEGEND_MESSAGE,
    BARGAIN_PAID_MESSAGE,
    BARGAIN_PILLS_MESSAGE,
    BARGAIN_POINT,
    NO_BARGAIN_TALENT_MESSAGE,
    TradeNavigationMixin,
)
from src.tasks.map_trade.vision import TEMPLATE_DIR, Vision
from src.tasks.skill_practice import detector, models
from src.tasks.skill_practice.runner import SkillPracticeRunner
from src.tasks.SkillPracticeTask import SkillPracticeTask
from src.ui.shell.skill_practice_page import SkillPracticePage
from src.utils import image_io, mouse_guard
from src.utils.image_utils import green_mask_from_template


class _FakeTask:
    def __init__(self, frame=None):
        self.frame = frame if frame is not None else np.full((1080, 1920, 3), 200, dtype=np.uint8)
        self.info: dict[str, str] = {}
        self.clicks: list[tuple[float, float]] = []
        self.sleeps: list[float] = []
        self.keys: list[str] = []
        self.logs: list[str] = []
        self.warnings: list[str] = []

    def info_set(self, key: str, value) -> None:
        self.info[key] = str(value)

    def log_info(self, message: str, notify: bool = False) -> None:
        self.logs.append(message)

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

    def enter_q_sp6_buy_flow(
        self, *, bargain=True, refuse_paid=True, stop_at_legend=False, guard_practice=False
    ):
        self.bargains.append("enter")
        if self.fail_paid:
            return NavigationResult(False, ScreenState.UNKNOWN, BARGAIN_PAID_MESSAGE)
        return NavigationResult(True, ScreenState.SHOP, "ok")

    def bargain_in_menu(self, *, refuse_paid=True, stop_at_legend=False, guard_practice=False):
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

    def test_each_skill_has_one_key_in_both_modes(self):
        config = {spec.enable_key: True for spec in models.PRACTICE_SKILLS}
        config.update({spec.config_key: 1 for spec in models.PRACTICE_SKILLS})
        selected = models.build_selected_skills(config)
        self.assertEqual(list(models.build_plan(config)), selected)
        self.assertEqual(list(models.PRACTICE_SKILLS_BY_KEY), selected)

    def test_build_plan_and_clamping(self):
        plan = models.build_plan(
            {
                "练习_探查次数": 10,
                "练习_飞奔次数": -3,
                "练习_隐身次数": 9999,
                "练习_砍价次数": "25",
            }
        )
        self.assertEqual(plan, {"search": 10, "stealth": models.MAX_SKILL_ROUNDS, "bargain": 25})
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
        for text in (
            "在30秒内确认隐藏物品的位置", "在30秒內確認隱藏物品的位置",
            "移动速度提升", "移動速度提升", "侦测危险", "偵測危險",
            "隐身", "隱身", "飞奔发动", "飛奔發動", "藏身", "迅速生效",
        ):
            with self.subTest(text=text):
                self.assertEqual(detector.classify_feedback_text(text).kind, "activated")
        for text in ("探查达到传说", "等級提升為傳說", "天赋 Lv. 5", "探查Lv5"):
            with self.subTest(text=text):
                self.assertEqual(detector.classify_feedback_text(text).kind, "max_rank")
        self.assertEqual(detector.classify_feedback_text("Lv50").kind, "")

    def test_read_slot_countdown_accepts_only_one_to_three_digits(self):
        task = _FakeTask()
        for text, expected in (
            (" 29 ", 29),
            ("0", 0),
            ("240", 240),
            ("29秒", None),
            ("1000", None),
        ):
            with self.subTest(text=text):
                task.ocr = mock.Mock(return_value=[SimpleNamespace(name=text)])
                self.assertEqual(
                    detector.read_slot_countdown(task, task.frame, "teleport"), expected
                )
                task.ocr.assert_called_once_with(
                    box=(1754 / 1920, 758 / 1080, 1836 / 1920, 818 / 1080), frame=task.frame,
                )

    def test_read_slot_countdown_handles_ocr_failure_and_propagates_stop(self):
        task = _FakeTask()
        task.ocr = mock.Mock(side_effect=RuntimeError)
        self.assertIsNone(detector.read_slot_countdown(task, task.frame, "search"))
        task.ocr.side_effect = TaskDisabledException
        with self.assertRaises(TaskDisabledException):
            detector.read_slot_countdown(task, task.frame, "search")


class FieldSkillTemplateTests(unittest.TestCase):
    def _place_template(self, frame, slot, path, reference_scale=1.0):
        image = image_io.read(path)
        self.assertIsNotNone(image, f"Missing template {path}")
        frame_height, frame_width = frame.shape[:2]
        sx, sy = frame_width / 1920, frame_height / 1080
        height, width = image.shape[:2]
        size = (round(width * sx * reference_scale), round(height * sy * reference_scale))
        mask = (
            cv2.resize(green_mask_from_template(image), size, interpolation=cv2.INTER_NEAREST) != 0
        )
        interpolation = cv2.INTER_LINEAR if size[0] > width else cv2.INTER_AREA
        image = cv2.resize(image, size, interpolation=interpolation)
        x, y = ACTION_SLOT_CENTERS_REFERENCE[slot]
        width, height = size
        left, top = round(x * sx) - width // 2, round(y * sy) - height // 2
        frame[top:top + height, left:left + width][mask] = image[mask]

    def test_both_modes_locate_sprint_and_stealth_from_saved_chinese_settings(self):
        config = {"练习飞奔": True, "练习隐身": True, "练习_飞奔次数": 2, "练习_隐身次数": 1}
        original = config.copy()
        first, second, third = tuple(ACTION_SLOT_CENTERS_REFERENCE)[:3]
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        self._place_template(frame, first, other_skills.TEMPLATE_DIR / "dash.png")
        self._place_template(frame, second, other_skills.TEMPLATE_DIR / "hide.png")
        moved = np.zeros_like(frame)
        self._place_template(moved, third, other_skills.TEMPLATE_DIR / "dash.png")

        for mode in (models.MAX_LEVEL_MODE, models.CUSTOM_COUNT_MODE):
            with self.subTest(mode=mode):
                task, nav = _FakeTask(frame), _FakeNavigator()
                runner = SkillPracticeRunner(
                    task, Vision(None), nav, models.build_plan(config), mode=mode,
                    selected_skills=models.build_selected_skills(config),
                )
                casts = []

                def cast(item):
                    casts.append(item.slot)
                    if mode == models.MAX_LEVEL_MODE:
                        return "max_rank", "传说"
                    if len(casts) == 2:
                        task.frame = moved
                    return "cast", "已确认"

                with (
                    mock.patch(
                        "src.tasks.skill_practice.runner.selected_skill_group", return_value=1
                    ),
                    mock.patch.object(runner, "_cast_field_skill", side_effect=cast),
                ):
                    ok, summary = runner.run()
                self.assertTrue(ok, summary)
                self.assertEqual(runner.progress.skipped, {})
                self.assertEqual(casts[:2], sorted((first, second)))
                if mode == models.MAX_LEVEL_MODE:
                    self.assertEqual(casts[2:], [])
                    self.assertEqual(nav.cards, ["Q_sp1"])
                    self.assertEqual(
                        summary, "飞奔 已施放 0 次（已满级）、隐身 已施放 0 次（已满级）"
                    )
                else:
                    self.assertEqual(casts[2:], [third])
                    self.assertEqual(nav.cards, ["Q_sp1", "Q_sp2"])
                    self.assertEqual(summary, "飞奔 2/2、隐身 1/1")
                self.assertEqual(task.info["技能进度"], summary)
                self.assertEqual(config, original)

    def test_real_vision_detects_all_five_field_skills_with_real_templates(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        vision = Vision(None)
        templates = {"search": TEMPLATE_DIR / SEARCH_ICON.template.file_name}
        for skill, asset in (
            ("sprint", "dash"),
            ("swift", "swift"),
            ("danger", "danger"),
            ("stealth", "hide"),
        ):
            templates[skill] = other_skills.TEMPLATE_DIR / f"{asset}.png"
        self.assertEqual(
            detector.detect_field_skill_slots(frame, set(templates), vision=vision), {}
        )

        slots = ("search", *(slot for slot in ACTION_SLOT_CENTERS_REFERENCE if slot != "search"))
        expected = dict(zip(templates, slots, strict=True))
        for skill, slot in expected.items():
            self._place_template(frame, slot, templates[skill], 1.5 if skill == "search" else 1.0)

        hits = detector.detect_field_skill_slots(frame, set(templates), vision=vision)
        self.assertEqual({key: hit.slot for key, hit in hits.items()}, expected)
        self.assertEqual(
            detector.detect_field_skill_slots(frame, {"search"})["search"].slot, "search"
        )
        self.assertEqual(
            detector.detect_field_skill_slots(frame, {"sprint"}, vision=vision)["sprint"].slot,
            expected["sprint"],
        )

    def test_search_detection_in_every_slot_at_supported_resolutions(self):
        vision = Vision(None)
        path = TEMPLATE_DIR / SEARCH_ICON.template.file_name
        wanted = {"search", "sprint", "swift", "danger", "stealth"}
        for width, height in ((1280, 720), (1920, 1080), (2560, 1440), (3840, 2160)):
            frame = np.zeros((height, width, 3), dtype=np.uint8)
            for slot in ACTION_SLOT_CENTERS_REFERENCE:
                with self.subTest(width=width, height=height, slot=slot):
                    frame.fill(0)
                    self._place_template(frame, slot, path, reference_scale=1.5)
                    hits = detector.detect_field_skill_slots(frame, wanted, vision=vision)
                    self.assertEqual({key: hit.slot for key, hit in hits.items()}, {"search": slot})

    def test_other_skill_templates_do_not_match_search(self):
        vision = Vision(None)
        slots = tuple(ACTION_SLOT_CENTERS_REFERENCE)
        assets = tuple(other_skills.OTHER_SKILLS)
        for start in range(0, len(assets), len(slots)):
            frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
            for slot, asset in zip(slots, assets[start:start + len(slots)]):
                with self.subTest(slot=slot, asset=asset):
                    self._place_template(frame, slot, other_skills.TEMPLATE_DIR / f"{asset}.png")
                    self.assertLess(
                        detector._search_score_at(frame, slot, vision=vision),
                        detector._SEARCH_MATCH_MIN_SCORE,
                    )
            self.assertEqual(
                detector.detect_field_skill_slots(frame, {"search"}, vision=vision), {}
            )


class SkillPracticeRunnerTests(unittest.TestCase):
    def test_max_level_without_books_finishes_each_skill_at_full_experience_or_legend(self):
        task, nav = _FakeTask(), _FakeNavigator()
        runner = SkillPracticeRunner(
            task, None, nav, selected_skills=["search", "sprint", "bargain"]
        )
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

        log_text = "\n".join(task.logs)
        for text in (
            "满级目标",
            "进入第 1 章",
            "切换至第 2 章",
            "施放成功",
            "经验已满",
            "砍价结束",
        ):
            self.assertIn(text, log_text)
        self.assertTrue(ok)
        self.assertEqual(nav.cards, ["Q_sp1", "Q_sp2"])
        self.assertEqual(runner.progress.completed, {"search", "sprint", "bargain"})
        self.assertEqual(runner.progress.skipped, {})
        self.assertEqual(runner.progress.done, {"search": 1, "sprint": 0, "bargain": 1})
        self.assertIn("探查 已施放 1 次（经验已满）", summary)
        self.assertIn("飞奔 已施放 0 次（已满级）", summary)
        self.assertEqual(task.keys, [])
        runner._try_auto_upgrade_field_skill.assert_not_called()
        nav.enter_q_sp6_buy_flow.assert_called_once_with(
            bargain=True, refuse_paid=True, stop_at_legend=True
        )
        nav.bargain_in_menu.assert_called_once_with(refuse_paid=True, stop_at_legend=True)

    def test_safety_cap_counts_upgrade_prompts_even_if_no_cast_is_confirmed(self):
        task, nav = _FakeTask(), _FakeNavigator()
        runner = SkillPracticeRunner(
            task, None, nav, selected_skills=["search"], auto_use_book=True
        )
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
            plan={"search": 2, "sprint": 1, "bargain": 2},
            interval=0.8,
        )

        hits = {
            "search": detector.FieldSlotHit("search", "search", (0.82, 0.92), 0.95, 1.0),
            "sprint": detector.FieldSlotHit("sprint", "absorb", (0.80, 0.81), 0.94, 1.0),
        }
        next_chapter_hits = {
            "search": detector.FieldSlotHit("search", "search", (0.83, 0.90), 0.96, 1.0)
        }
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
        self.assertEqual(runner.progress.done, {"search": 2, "sprint": 1, "bargain": 2})
        self.assertEqual(nav.bargains, ["enter", "menu"])
        self.assertIn("探查 2/2", summary)
        self.assertIn("飞奔 1/1", summary)
        self.assertIn("砍价 2/2", summary)

    def test_out_of_pills_stops_safely_without_buying(self):
        task = _FakeTask()
        nav = _FakeNavigator()
        runner = SkillPracticeRunner(
            task, vision=None, navigator=nav, plan={"sprint": 5, "bargain": 3}, interval=0.8
        )
        hits = {"sprint": detector.FieldSlotHit("sprint", "absorb", (0.80, 0.81), 0.94, 1.0)}
        with (
            mock.patch("src.tasks.skill_practice.runner.selected_skill_group", return_value=1),
            mock.patch(
                "src.tasks.skill_practice.runner.detect_field_skill_slots", return_value=hits
            ),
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
            task, vision=None, navigator=nav, plan={"stealth": 3}, interval=0.8
        )
        hits = {"stealth": detector.FieldSlotHit("stealth", "absorb", (0.80, 0.81), 0.94, 1.0)}
        with (
            mock.patch("src.tasks.skill_practice.runner.selected_skill_group", return_value=1),
            mock.patch(
                "src.tasks.skill_practice.runner.detect_field_skill_slots", return_value=hits
            ),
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
                    [SimpleNamespace(name="是否购买天赋特效药")]
                    if box == detector.POPUP_RELATIVE_ROI
                    else []
                )
                runner = SkillPracticeRunner(
                    task,
                    None,
                    _FakeNavigator(),
                    {"search": 1},
                    mode=mode,
                    selected_skills=["search"],
                )
                item = SimpleNamespace(slot="search", center_relative=(0.82, 0.92))
                with mock.patch("src.tasks.skill_practice.runner.read_slot_countdown") as countdown:
                    self.assertEqual(runner._cast_field_skill(item)[0], "paid_blocked")
                countdown.assert_not_called()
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
        with mock.patch(
            "src.tasks.skill_practice.runner.measure_slot_brightness", return_value=0.6
        ):
            self.assertEqual(runner._cast_field_skill(item)[0], "miss")
        self.assertEqual(task.clicks, [(0.82, 0.92)])

    def test_field_cast_uses_a_new_or_refreshed_countdown_when_icon_stays_bright(self):
        task = _FakeTask()
        runner = SkillPracticeRunner(task, None, _FakeNavigator(), selected_skills=["search"])
        item = SimpleNamespace(skill_key="search", slot="absorb", center_relative=(0.80, 0.81))
        before, after = task.frame, task.frame.copy()
        countdown_roi = (1489 / 1920, 850 / 1080, 1571 / 1920, 910 / 1080)

        for old, new, expected in (
            ("", "29", ("cast", "倒计时 29s")),
            ("12", "29", ("cast", "倒计时 29s")),
            ("30", "29", ("miss", "")),
            ("29", "29", ("miss", "")),
            ("", "0", ("miss", "")),
            ("", "", ("miss", "")),
        ):
            with self.subTest(old=old, new=new):
                runner._frame = mock.Mock(side_effect=[before, after])

                def ocr(box, frame):
                    text = old if frame is before else new
                    return [SimpleNamespace(name=text)] if box == countdown_roi and text else []

                task.ocr = ocr
                self.assertEqual(runner._cast_field_skill(item), expected)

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
        runner = SkillPracticeRunner(
            task, None, _FakeNavigator(), selected_skills=["search"], auto_use_book=True
        )
        ok, reason = runner._confirm_upgrade_dialog("探查")
        self.assertFalse(ok)
        self.assertIn("已取消升星", reason)
        self.assertEqual(task.keys, ["esc"])
        self.assertEqual(task.clicks, [])

    def test_book_name_and_confirm_alone_are_not_enough_to_spend_a_book(self):
        task = _FakeTask()
        task.ocr = lambda **_: [
            SimpleNamespace(name="天赋技能书", x=800, y=350, width=160, height=40),
            SimpleNamespace(name="确认", x=1100, y=550, width=60, height=40),
        ]
        runner = SkillPracticeRunner(
            task, None, _FakeNavigator(), selected_skills=["search"], auto_use_book=True
        )
        self.assertFalse(runner._confirm_upgrade_dialog("探查")[0])
        self.assertEqual(task.clicks, [])
        self.assertEqual(task.keys, ["esc"])

    def test_missing_bargain_talent_stops_without_second_escape(self):
        nav = _FakeNavigator()
        nav.enter_q_sp6_buy_flow = mock.Mock(return_value=NavigationResult(
            False, ScreenState.SANDBOX, NO_BARGAIN_TALENT_MESSAGE,
        ))
        runner = SkillPracticeRunner(_FakeTask(), None, nav, selected_skills=["bargain"])
        runner._press_escape = mock.Mock()
        self.assertEqual(runner._run_bargain(), (False, NO_BARGAIN_TALENT_MESSAGE))
        nav.enter_q_sp6_buy_flow.assert_called_once()
        runner._press_escape.assert_not_called()

    def test_bargain_stops_on_purchase_or_shortage_before_retry(self):
        cases = (
            ("是否购买天赋特效药", BARGAIN_PAID_MESSAGE, False),
            ("天赋特效药不足", BARGAIN_PILLS_MESSAGE, False),
            ("是否使用钻石补足", BARGAIN_PAID_MESSAGE, True),
        )
        for (phrase, reason, after_confirm), mode in product(
            cases, (models.MAX_LEVEL_MODE, models.CUSTOM_COUNT_MODE)
        ):
            with self.subTest(phrase=phrase, mode=mode):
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
                runner = SkillPracticeRunner(
                    task, None, nav, {"bargain": 2}, mode=mode, selected_skills=["bargain"]
                )
                ok, message = runner.run()
                self.assertFalse(ok)
                self.assertIn(reason, message)
                self.assertEqual(task.keys, ["esc"])
                self.assertEqual(
                    task.operate_click.call_args_list,
                    [
                        mock.call(*BARGAIN_POINT, after_sleep=0.0),
                        *(
                            [mock.call(*BARGAIN_CONFIRM_POINT, after_sleep=0.0)]
                            if after_confirm
                            else []
                        ),
                    ],
                )

    def test_custom_count_cancels_purchase_prompt_after_book_confirmation(self):
        task = _FakeTask()
        runner = SkillPracticeRunner(
            task, None, _FakeNavigator(), {"search": 2}, auto_use_book=True
        )
        with (
            mock.patch(
                "src.tasks.skill_practice.runner.inspect_upgrade_dialog",
                return_value=("safe_confirm", (0.6, 0.5), ""),
            ),
            mock.patch(
                "src.tasks.skill_practice.runner.read_practice_feedback",
                return_value=detector.PracticeFeedback("paid_blocked", "钻石购买"),
            ),
        ):
            ok, reason = runner._confirm_upgrade_dialog("探查")
        self.assertFalse(ok)
        self.assertIn("已停止", reason)
        self.assertEqual(task.clicks, [(0.6, 0.5)])
        self.assertEqual(task.keys, ["esc"])
        self.assertEqual(runner.progress.books_used, 0)


class SkillPracticePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_page_binds_counts_and_presets_to_task_config(self):
        fake_task = SimpleNamespace(
            name="天赋技能练习",
            enabled=False,
            paused=False,
            config={spec.config_key: 0 for spec in models.PRACTICE_SKILLS},
            info={},
        )
        fake_task.config[models.SKILL_INTERVAL_KEY] = 1.2
        with (
            mock.patch(
                "src.ui.shell.skill_practice_page.data.task_by_name", return_value=fake_task
            ),
            mock.patch(
                "src.ui.shell.skill_practice_page.clone_flow.active_run", return_value=(None, None)
            ),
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
        task = SimpleNamespace(name="天赋技能练习", enabled=False, paused=False, config={}, info={})
        with (
            mock.patch("src.ui.shell.skill_practice_page.data.task_by_name", return_value=task),
            mock.patch(
                "src.ui.shell.skill_practice_page.clone_flow.active_run", return_value=(None, None)
            ),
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
            start.assert_called_once_with(task, page.window())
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
    def test_waits_briefly_for_foreground(self):
        window = SimpleNamespace(is_foreground=mock.Mock(side_effect=[False, False, True]))
        task = _FakeTask()
        task.executor = SimpleNamespace(device_manager=SimpleNamespace(hwnd_window=window))
        with mock.patch("src.tasks.game_window.bring_game_to_front", return_value=True) as front:
            self.assertTrue(SkillPracticeTask.ensure_practice_window(task))
        front.assert_called_once_with()
        self.assertEqual(task.sleeps, [0.05])

    def test_window_can_continue_in_background_only_when_valid_and_restored(self):
        for valid, minimized in ((True, False), (True, True), (False, False)):
            with self.subTest(valid=valid, minimized=minimized):
                window = SimpleNamespace(hwnd=42, is_foreground=lambda: False)
                task = _FakeTask()
                task.executor = SimpleNamespace(device_manager=SimpleNamespace(hwnd_window=window))
                with (
                    mock.patch("src.tasks.game_window.bring_game_to_front", return_value=False),
                    mock.patch(
                        "src.tasks.SkillPracticeTask.time.monotonic",
                        side_effect=[0.0, 0.01, 0.06, 0.25],
                    ),
                    mock.patch("win32gui.IsWindow", return_value=valid),
                    mock.patch("win32gui.IsIconic", return_value=minimized),
                ):
                    self.assertEqual(
                        SkillPracticeTask.ensure_practice_window(task), valid and not minimized
                    )
                self.assertEqual(task.sleeps, [0.05, 0.05])

    def test_background_window_is_brought_forward_before_home_navigation(self):
        window = SimpleNamespace(is_foreground=mock.Mock(side_effect=[False, True]))
        executor = SimpleNamespace(scene=None, device_manager=SimpleNamespace(hwnd_window=window))
        task = SkillPracticeTask(executor, SimpleNamespace(debug=False))
        self.assertFalse(task.visible)
        with (
            mock.patch("src.tasks.game_window.bring_game_to_front", return_value=True) as front,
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
        self.assertEqual(skill_task.name, "天赋技能练习")
        self.assertEqual(skill_task.icon, FluentIcon.SPEED_HIGH)
        self.assertFalse(skill_task.default_config[models.AUTO_USE_BOOK_KEY])


if __name__ == "__main__":
    unittest.main()
