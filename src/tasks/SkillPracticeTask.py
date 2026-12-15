"""纯视觉天赋技能练习：野外 5 项天赋技能同图批放（1/2 章切图重置）与第 1 章商人循环砍价。"""

from __future__ import annotations

import time

from qfluentwidgets import FluentIcon

from src.tasks.BaseBD2Task import stuck_reason
from src.tasks.map_trade.navigator import Navigator
from src.tasks.map_trade.vision import Vision
from src.tasks.MapTradeTask import (
    MAP_OCR_THRESHOLD_KEY,
    MAP_VISION_THRESHOLD_KEY,
    MapAutomationTaskBase,
)
from src.tasks.skill_practice.models import (
    AUTO_USE_BOOK_KEY,
    CUSTOM_COUNT_MODE,
    MAX_LEVEL_MODE,
    MAX_SKILL_ROUNDS,
    PRACTICE_MODE_KEY,
    PRACTICE_SKILLS,
    SKILL_INTERVAL_DEFAULT,
    SKILL_INTERVAL_KEY,
    SKILL_INTERVAL_RANGE,
    build_plan,
    build_selected_skills,
    clamp_interval,
    practice_mode,
)
from src.tasks.skill_practice.runner import SkillPracticeRunner
from src.utils.frozen_screen import FrozenScreen
from src.utils.wait_limits import LOADING_MAX_SECONDS


class SkillPracticeTask(MapAutomationTaskBase):
    """Pure-vision talent skill practice launched from the 天赋技能练习 page."""

    recover_home_on_failure = True
    start_from_home = True
    frozen_retry = True
    failure_retry = False

    vision_threshold_key = MAP_VISION_THRESHOLD_KEY
    ocr_threshold_key = MAP_OCR_THRESHOLD_KEY
    task_log_name = "天赋技能练习"
    diagnostic_prefix = "skill_practice"
    status_keys = [
        "状态",
        "当前阶段",
        "技能进度",
        "切图次数",
        "Log",
        "Warning",
        "Error",
    ]

    _click_jitter_exact = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "天赋技能练习"
        self.description = (
            "纯视觉自动练习 6 类天赋技能：探查、飞奔、疾速、危险侦测、隐身在第 1/2 章安全区"
            "同图批量施放并切图重置；砍价前往第 1 章商人循环执行且不购买商品。"
        )
        self.icon = FluentIcon.SPEED_HIGH
        self.group_name = "日常/周常"
        self.group_icon = FluentIcon.CALENDAR
        self.visible = False  # launched from the dedicated 天赋技能练习 page

        defaults: dict = {
            MAP_VISION_THRESHOLD_KEY: 0.72,
            MAP_OCR_THRESHOLD_KEY: 0.20,
            "加载页面等待秒数": LOADING_MAX_SECONDS,
            SKILL_INTERVAL_KEY: SKILL_INTERVAL_DEFAULT,
            AUTO_USE_BOOK_KEY: False,
            PRACTICE_MODE_KEY: MAX_LEVEL_MODE,
        }
        descriptions: dict[str, str] = {
            SKILL_INTERVAL_KEY: "连续施放不同野外天赋技能之间的等待间隔（0.5–2.0 秒）。",
            "加载页面等待秒数": "切图或进入安全区时画面停滞超过该时长即判定失败。",
            AUTO_USE_BOOK_KEY: (
                "天赋经验满时自动消耗背包内已有天赋书升星继续练习；"
                "书不足或出现购买/钻石提示立即取消，绝不自动购买。"
            ),
            PRACTICE_MODE_KEY: "满级目标仅需勾选技能；自定义次数按各技能的设定次数练习。",
        }
        types: dict[str, dict] = {
            SKILL_INTERVAL_KEY: {
                "min": SKILL_INTERVAL_RANGE[0],
                "max": SKILL_INTERVAL_RANGE[1],
                "step": 0.1,
            },
            "加载页面等待秒数": {"min": 10.0, "max": 120.0, "step": 1.0},
        }
        for spec in PRACTICE_SKILLS:
            defaults[spec.config_key] = 0
            defaults[spec.enable_key] = False
            descriptions[spec.config_key] = spec.description
            descriptions[spec.enable_key] = spec.description
            types[spec.config_key] = {"min": 0, "max": MAX_SKILL_ROUNDS, "step": 1}

        self.default_config.update(defaults)
        self.config_description.update(descriptions)
        self.config_type.update(types)

    def ensure_practice_window(self) -> bool:
        """Make the game ready for visual navigation after a non-activating resize."""
        window = getattr(getattr(self.executor, "device_manager", None), "hwnd_window", None)
        is_foreground = getattr(window, "is_foreground", None)
        if callable(is_foreground) and is_foreground():
            return True
        import win32gui

        from src.tasks.game_window import bring_game_to_front

        self.info_set("当前阶段", "切换到游戏窗口")
        bring_game_to_front()
        if callable(is_foreground):
            deadline = time.monotonic() + 0.25  # 自己等：等待前台窗口切换
            while not is_foreground():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.sleep(min(0.05, remaining))
            else:
                return True
        window = getattr(getattr(self.executor, "device_manager", None), "hwnd_window", None)
        hwnd = getattr(window, "hwnd", 0) or 0
        return bool(hwnd and win32gui.IsWindow(hwnd) and not win32gui.IsIconic(hwnd))

    def _go_home_before_run(self) -> None:
        if self.ensure_practice_window():
            super()._go_home_before_run()

    def _leave_home_after_failed_run(self) -> None:
        if self.ensure_practice_window():
            super()._leave_home_after_failed_run()

    def run(self):
        mode = practice_mode(self.config)
        plan = build_plan(self.config) if mode == CUSTOM_COUNT_MODE else {}
        selected_skills = build_selected_skills(self.config) if mode == MAX_LEVEL_MODE else []
        if not (plan or selected_skills):
            message = (
                "请先在天赋技能练习页勾选至少一项技能。" if mode == MAX_LEVEL_MODE
                else "未设置任何练习次数，请先在天赋技能练习页为至少一项技能设定次数。"
            )
            self.info_set("状态", message)
            self.log_warning(f"天赋技能练习：{message}", notify=True)
            return False

        if not self.ensure_practice_window():
            message = "无法切换到游戏窗口，请将游戏切到前台后重试。"
            self.info_set("状态", message)
            self.log_warning(f"天赋技能练习：{message}", notify=True)
            return False

        interval = clamp_interval(self.config.get(SKILL_INTERVAL_KEY, SKILL_INTERVAL_DEFAULT))
        auto_use_book = bool(self.config.get(AUTO_USE_BOOK_KEY, False))
        vision = Vision(self)
        navigator = Navigator(self, vision)
        runner = SkillPracticeRunner(
            self, vision, navigator, plan, mode=mode, selected_skills=selected_skills,
            interval=interval, auto_use_book=auto_use_book,
        )
        self.info_set("状态", "天赋技能练习启动")
        self.info_set("切图次数", "0")
        ok = False
        try:
            ok, message = runner.run()
        except FrozenScreen as exc:
            message = stuck_reason(self, exc)
            self._save_diagnostic(f"{self.diagnostic_prefix}_frozen")
        if not ok:
            self._note_phase_problem("fail", message)
        home = self.ensure_practice_window() and self._return_home_after_phases(navigator)

        if not home:
            ok = False
            message = f"{message}；结束后未能返回主页" if message else "结束后未能返回主页"

        if ok:
            self.info_set("状态", f"天赋技能练习完成：{message}")
            self.log_completion(f"天赋技能练习完成：{message}")
            return True

        self.info_set("状态", f"天赋技能练习已停止：{message}")
        self.log_warning(f"天赋技能练习已停止：{message}", notify=True)
        return False
