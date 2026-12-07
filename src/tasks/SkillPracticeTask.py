"""纯视觉技能练习：野外 5 项天赋技能同图批放（1/2 章切图重置）与第 1 章商人循环砍价。"""

from __future__ import annotations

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
    MAX_SKILL_ROUNDS,
    PRACTICE_SKILLS,
    SKILL_INTERVAL_DEFAULT,
    SKILL_INTERVAL_KEY,
    SKILL_INTERVAL_RANGE,
    build_plan,
    clamp_interval,
)
from src.tasks.skill_practice.runner import SkillPracticeRunner
from src.utils.frozen_screen import FrozenScreen
from src.utils.wait_limits import LOADING_MAX_SECONDS


class SkillPracticeTask(MapAutomationTaskBase):
    """Pure-vision talent skill practice launched from the 技能练习 page."""

    recover_home_on_failure = True
    start_from_home = True
    frozen_retry = True
    failure_retry = False

    vision_threshold_key = MAP_VISION_THRESHOLD_KEY
    ocr_threshold_key = MAP_OCR_THRESHOLD_KEY
    task_log_name = "技能练习"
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

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "技能练习"
        self.description = (
            "纯视觉自动练习 6 类天赋技能：探查、飞奔、疾速、危险侦测、隐身在第 1/2 章安全区"
            "同图批量施放并切图重置；砍价前往第 1 章商人循环执行且不购买商品。"
        )
        self.icon = FluentIcon.SPEED_HIGH
        self.group_name = "日常/周常"
        self.group_icon = FluentIcon.CALENDAR
        self.visible = False  # launched from the dedicated 技能练习 page

        defaults: dict = {
            MAP_VISION_THRESHOLD_KEY: 0.72,
            MAP_OCR_THRESHOLD_KEY: 0.20,
            "加载页面等待秒数": LOADING_MAX_SECONDS,
            SKILL_INTERVAL_KEY: SKILL_INTERVAL_DEFAULT,
            AUTO_USE_BOOK_KEY: False,
        }
        descriptions: dict[str, str] = {
            SKILL_INTERVAL_KEY: "连续施放不同野外天赋技能之间的等待间隔（0.5–2.0 秒）。",
            "加载页面等待秒数": "切图或进入安全区时画面停滞超过该时长即判定失败。",
            AUTO_USE_BOOK_KEY: "天赋经验满时自动消耗背包内已有天赋书升星继续练习；书不足或出现购买/钻石提示立即取消，绝不自动购买。",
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
            descriptions[spec.config_key] = spec.description
            types[spec.config_key] = {"min": 0, "max": MAX_SKILL_ROUNDS, "step": 1}

        self.default_config.update(defaults)
        self.config_description.update(descriptions)
        self.config_type.update(types)

    def run(self):
        plan = build_plan(self.config)
        if not plan:
            message = "未设置任何练习次数，请先在技能练习页为至少一项技能设定次数。"
            self.info_set("状态", message)
            self.log_warning(f"技能练习：{message}", notify=True)
            return False

        interval = clamp_interval(self.config.get(SKILL_INTERVAL_KEY, SKILL_INTERVAL_DEFAULT))
        auto_use_book = bool(self.config.get(AUTO_USE_BOOK_KEY, False))
        vision = Vision(self)
        navigator = Navigator(self, vision)
        runner = SkillPracticeRunner(
            self, vision, navigator, plan, interval=interval, auto_use_book=auto_use_book
        )
        self.info_set("状态", "技能练习启动")
        self.info_set("切图次数", "0")
        ok = False
        message = ""
        home = False
        try:
            ok, message = runner.run()
        except FrozenScreen as exc:
            message = stuck_reason(self, exc)
            self._note_phase_problem("fail", message)
            self._save_diagnostic(f"{self.diagnostic_prefix}_frozen")
        finally:
            home = self._return_home_after_phases(navigator)

        if not home:
            ok = False
            message = f"{message}；结束后未能返回主页" if message else "结束后未能返回主页"

        if ok:
            self.info_set("状态", f"技能练习完成：{message}")
            self.log_completion(f"技能练习完成：{message}")
            return True

        self.info_set("状态", f"技能练习已停止：{message}")
        self.log_warning(f"技能练习已停止：{message}", notify=True)
        return False
