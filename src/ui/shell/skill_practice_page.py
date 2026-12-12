"""天赋技能练习：按次数或练至满级，支持使用背包内已有的天赋书。"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from src.tasks.skill_practice.models import (
    AUTO_USE_BOOK_KEY,
    BARGAIN_SKILL_KEY,
    CUSTOM_COUNT_MODE,
    FIELD_SKILL_KEYS,
    MAX_LEVEL_MODE,
    MAX_SKILL_ROUNDS,
    PRACTICE_MODE_KEY,
    PRACTICE_SKILLS,
    PRACTICE_SKILLS_BY_KEY,
    SKILL_INTERVAL_DEFAULT,
    SKILL_INTERVAL_KEY,
    clamp_count,
    clamp_interval,
    practice_mode,
)
from src.ui.shell import actions, clone_flow, data
from src.ui.shell.page import Page, pill, set_pill
from src.ui.shell.widgets import (
    Button,
    Card,
    Inset,
    Segmented,
    Separator,
    Stepper,
    Text,
    Toggle,
    hbox,
    t,
    tf,
    vbox,
)

TASK_NAME = "天赋技能练习"
PRESET_COUNTS = (0, 10, 30, 50, 100)
INTERVAL_CHOICES = ("0.5", "0.8", "1.2", "1.5", "2.0")


class SkillPracticePage(Page):
    """纯视觉练习控制与进度。"""

    interval = 1200

    def __init__(
        self,
        parent=None,
        *,
        navigate: Callable[[str], None] | None = None,
    ):
        super().__init__(
            "shellSkillPractice",
            "天赋技能练习",
            "通过画面识别练习天赋技能，可指定练习次数或练至满级。",
            parent,
        )
        self._navigate = navigate
        self._steppers: dict[str, Stepper] = {}
        self._skill_toggles: dict[str, Toggle] = {}
        self._count_controls: list = []
        self._loading = False
        self.overview_log_button = Button(
            "运行日志",
            "flat",
            "file-text",
            size="sm",
            on_click=lambda: self._go("overview"),
        )
        self.overview_log_button.setVisible(callable(navigate))
        self.add_action(self.overview_log_button)
        self.vision_panel = QWidget(self.view)
        self._build_vision_panel()
        self.body.addWidget(self.vision_panel)
        self.body.addStretch(1)

        self._load_config()
        self.refresh()

    def _go(self, key: str) -> None:
        if callable(self._navigate):
            self._navigate(key)

    def _build_vision_panel(self) -> None:
        layout = vbox(self.vision_panel, (0, 0, 0, 0), 12)

        # Top control & live status card
        controls_card = Card(self.vision_panel)
        controls = vbox(controls_card, (18, 16, 18, 16), 10)
        head = hbox(spacing=8)
        head.addWidget(Text("运行控制", "h2", controls_card), 1)
        self.state_pill = pill("待机")
        head.addWidget(self.state_pill)
        controls.addLayout(head)

        mode_labels = {MAX_LEVEL_MODE: "满级目标（推荐）", CUSTOM_COUNT_MODE: "自定义次数"}
        self.mode_switch = Segmented(mode_labels, MAX_LEVEL_MODE, controls_card, labels=mode_labels)
        self.mode_switch.changed.connect(self._mode_changed)
        controls.addWidget(self.mode_switch, 0, Qt.AlignLeft)

        self.summary_text = Text("", "body", controls_card, wrap=True)
        controls.addWidget(self.summary_text)
        self.progress_text = Text("", "muted", controls_card, wrap=True)
        self.progress_text.hide()
        controls.addWidget(self.progress_text)

        button_row = hbox(spacing=8)
        self.start_button = Button(
            "开始练习", "primary", "play", parent=controls_card, on_click=self._start
        )
        self.clone_button = Button(
            "桌面分身运行",
            "secondary",
            "monitor",
            parent=controls_card,
            on_click=self._start_in_clone,
        )
        self.clone_button.setToolTip(
            t("纯后台执行：游戏在独立分身窗口中运行，最小化也不中断，不占用当前键鼠")
        )
        self.clone_button.setVisible(clone_flow.available())
        self.stop_button = Button(
            "停止", "secondary", "square", parent=controls_card, on_click=self._stop
        )
        self.reset_button = Button(
            "全部清零", "secondary", "rotate-ccw", parent=controls_card, on_click=self._clear_all
        )
        button_row.addWidget(self.start_button)
        button_row.addWidget(self.clone_button)
        button_row.addWidget(self.stop_button)
        button_row.addWidget(self.reset_button)
        button_row.addStretch(1)
        controls.addLayout(button_row)
        layout.addWidget(controls_card)

        # Card 1: Field skills (Ch1 <-> Ch2 safe zone batching)
        field_card = Card(self.vision_panel)
        field_layout = vbox(field_card, (18, 16, 18, 16), 10)
        field_layout.addWidget(
            Text("野外天赋技能（第 1、2 章安全区切图同图批放）", "h2", field_card)
        )
        field_layout.addWidget(
            Text(
                "勾选多项野外技能时，会在同一张安全区地图内依次施放后再切图重置，减少切图次数。",
                "muted",
                field_card,
                wrap=True,
            )
        )
        for index, key in enumerate(FIELD_SKILL_KEYS):
            if index > 0:
                field_layout.addWidget(Separator(field_card))
            self._add_skill_row(field_layout, field_card, key)
        layout.addWidget(field_card)

        # Card 2: Merchant bargain skill
        bargain_card = Card(self.vision_panel)
        bargain_layout = vbox(bargain_card, (18, 16, 18, 16), 10)
        bargain_layout.addWidget(Text("商人天赋技能（第 1 章商人循环砍价）", "h2", bargain_card))
        self._add_skill_row(bargain_layout, bargain_card, BARGAIN_SKILL_KEY)
        layout.addWidget(bargain_card)

        # Card 3: Parameters & safety notice (unified semantic typography)
        options_card = Card(self.vision_panel)
        options_layout = vbox(options_card, (18, 16, 18, 16), 10)
        options_layout.addWidget(Text("运行参数与安全说明", "h2", options_card))

        interval_row = hbox(spacing=12)
        interval_row.addWidget(Text("野外技能施放间隔", "h3", options_card), 1)
        interval_labels = {value: f"{value}s" for value in INTERVAL_CHOICES}
        self.interval_switch = Segmented(
            interval_labels,
            f"{SKILL_INTERVAL_DEFAULT:.1f}",
            options_card,
            labels=interval_labels,
        )
        self.interval_switch.changed.connect(self._interval_changed)
        interval_row.addWidget(self.interval_switch)
        options_layout.addLayout(interval_row)

        options_layout.addWidget(Separator(options_card))
        book_row = hbox(spacing=12)
        book_texts = vbox(None, (0, 0, 0, 0), 3)
        book_texts.addWidget(Text("自动使用背包天赋书升星", "h3", options_card))
        book_texts.addWidget(
            Text(
                "满级目标下开启后，经验满时自动消耗背包已有天赋书升星并继续练满最高等级；书不足或出现购买/钻石提示立即取消，绝不自动购买。",
                "sub",
                options_card,
                wrap=True,
            )
        )
        book_row.addLayout(book_texts, 1)
        self.auto_book_toggle = Toggle(False, options_card)
        self.auto_book_toggle.setAccessibleName(t("自动使用背包天赋书升星"))
        self.auto_book_toggle.toggled.connect(self._auto_book_changed)
        book_row.addWidget(self.auto_book_toggle, 0, Qt.AlignVCenter)
        options_layout.addLayout(book_row)

        notice = Inset(options_card)
        notice_layout = vbox(notice, (14, 12, 14, 12), 6)
        notice_layout.addWidget(
            Text(
                "使用前提：请提前解锁剧情第 1、2 章，"
                "并将待练野外技能放入右下角快捷技能栏（第 1–3 组任意格）。",
                "body",
                notice,
                wrap=True,
            )
        )
        notice_layout.addWidget(
            Text(
                "仅使用已有道具，不会自动购买天赋特效药或天赋书。药水不足或出现购买提示时停止练习。",
                "body",
                notice,
                wrap=True,
            )
        )
        options_layout.addWidget(notice)
        layout.addWidget(options_card)

    def _add_skill_row(self, parent_layout, parent_card, key: str) -> None:
        spec = PRACTICE_SKILLS_BY_KEY[key]
        row = hbox(spacing=10)
        info = vbox(None, (0, 0, 0, 0), 2)
        info.addWidget(Text(spec.label, "h3", parent_card))
        info.addWidget(Text(spec.description, "muted", parent_card, wrap=True))
        row.addLayout(info, 1)

        toggle = Toggle(False, parent_card)
        toggle.setAccessibleName(t(spec.enable_key))
        toggle.toggled.connect(lambda enabled, k=key: self._selection_changed(k, enabled))
        self._skill_toggles[key] = toggle
        row.addWidget(toggle)

        preset_row = hbox(spacing=4)
        stepper = Stepper(parent_card)
        stepper.setRange(0, MAX_SKILL_ROUNDS)
        stepper.setSingleStep(5)
        stepper.setSpecialValueText(t("不练"))
        stepper.valueChanged.connect(lambda value, k=key: self._count_changed(k, value))
        self._steppers[key] = stepper

        for count in PRESET_COUNTS:
            label = "清零" if count == 0 else str(count)
            button = Button(
                label,
                "secondary",
                size="sm",
                parent=parent_card,
                on_click=lambda _checked=False, k=key, c=count: self._set_count(k, c),
            )
            self._count_controls.append(button)
            preset_row.addWidget(button)
        preset_row.addSpacing(4)
        preset_row.addWidget(stepper)
        self._count_controls.append(stepper)
        row.addLayout(preset_row)
        parent_layout.addLayout(row)

    def _task(self):
        return data.task_by_name(TASK_NAME)

    def _load_config(self) -> None:
        task = self._task()
        config = getattr(task, "config", None) or {}
        self._loading = True
        try:
            self.mode_switch.set_value(practice_mode(config))
            for spec in PRACTICE_SKILLS:
                count = clamp_count(config.get(spec.config_key, 0))
                self._steppers[spec.key].setValue(count)
                self._skill_toggles[spec.key].set_checked_quietly(
                    config.get(spec.enable_key) is True
                )
            interval = clamp_interval(config.get(SKILL_INTERVAL_KEY, SKILL_INTERVAL_DEFAULT))
            closest = min(INTERVAL_CHOICES, key=lambda item: abs(float(item) - interval))
            self.interval_switch.set_value(closest)
            self.auto_book_toggle.set_checked_quietly(bool(config.get(AUTO_USE_BOOK_KEY, False)))
        finally:
            self._loading = False
        self._update_summary()

    def _set_count(self, key: str, value: int) -> None:
        self._steppers[key].setValue(value)

    def _count_changed(self, key: str, value: int) -> None:
        if self._loading:
            return
        task = self._task()
        spec = PRACTICE_SKILLS_BY_KEY[key]
        if task is not None and getattr(task, "config", None) is not None:
            task.config[spec.config_key] = clamp_count(value)
        self._update_summary()

    def _mode_changed(self, mode: str) -> None:
        if self._loading:
            return
        task = self._task()
        if task is not None and getattr(task, "config", None) is not None:
            task.config[PRACTICE_MODE_KEY] = mode
        self.refresh()

    def _selection_changed(self, key: str, enabled: bool) -> None:
        if self._loading:
            return
        task = self._task()
        if task is not None and getattr(task, "config", None) is not None:
            task.config[PRACTICE_SKILLS_BY_KEY[key].enable_key] = enabled
        self.refresh()

    def _interval_changed(self, value: str) -> None:
        if self._loading:
            return
        task = self._task()
        if task is not None and getattr(task, "config", None) is not None:
            task.config[SKILL_INTERVAL_KEY] = clamp_interval(value)

    def _auto_book_changed(self, enabled: bool) -> None:
        if self._loading:
            return
        task = self._task()
        if task is not None and getattr(task, "config", None) is not None:
            task.config[AUTO_USE_BOOK_KEY] = bool(enabled)

    def _clear_all(self) -> None:
        if self.mode_switch.value() == MAX_LEVEL_MODE:
            for toggle in self._skill_toggles.values():
                toggle.setChecked(False)
        else:
            for stepper in self._steppers.values():
                stepper.setValue(0)
        self.refresh()

    def _plan_from_ui(self) -> dict[str, int]:
        return {
            spec.key: self._steppers[spec.key].value()
            for spec in PRACTICE_SKILLS
            if self._steppers[spec.key].value() > 0
        }

    def _selected_skills(self) -> list[str]:
        return [key for key, toggle in self._skill_toggles.items() if toggle.isChecked()]

    def _has_selection(self) -> bool:
        if self.mode_switch.value() == MAX_LEVEL_MODE:
            return bool(self._selected_skills())
        return bool(self._plan_from_ui())

    def _update_summary(self) -> None:
        if self.mode_switch.value() == MAX_LEVEL_MODE:
            skills = "、".join(
                t(PRACTICE_SKILLS_BY_KEY[key].label) for key in self._selected_skills()
            )
            self.summary_text.set_text(
                tf("本次练习技能：{skills}", skills=skills) if skills else "请勾选要练习的技能。"
            )
            return
        plan = self._plan_from_ui()
        if not plan:
            self.summary_text.set_text("尚未设置练习次数，请为至少一项技能设置目标次数后开始。")
            return
        total = sum(plan.values())
        detail = "、".join(
            f"{t(PRACTICE_SKILLS_BY_KEY[key].label)} {count}" for key, count in plan.items()
        )
        self.summary_text.set_text(
            tf("本次计划练习共 {total} 次：{detail}", total=total, detail=detail)
        )

    def _remote(self):
        task = self._task()
        if task is None or data.busy():
            return None
        remote = clone_flow.remote_task()
        if remote is None or remote.name != task.name:
            return None
        return remote

    def _start(self) -> None:
        task = self._task()
        if task is None:
            actions.start(None, self.window())
            return
        if not self._has_selection():
            self._update_summary()
            return
        actions.start(task, self.window())
        self.refresh()

    def _start_in_clone(self) -> None:
        task = self._task()
        if task is None or not self._has_selection() or data.busy() or clone_flow.busy_in_clone():
            return
        if not clone_flow.ready_to_go():
            clone_flow.ask_and_start(self.window(), task)
        else:
            clone_flow.open_clone(self.window(), task)
        self.refresh()

    def _stop(self) -> None:
        if self._remote() is not None:
            clone_flow.log_remote_press("stop", "天赋技能练习页")
            clone_flow.remote_control("stop")
            self.refresh()
            return
        task = self._task()
        if task is not None:
            actions.stop(task)
        self.refresh()

    def refresh(self) -> None:
        task = self._task()
        remote = self._remote()
        report, current = clone_flow.active_run()
        running = (
            remote is not None
            or (
                task is not None
                and (
                    current is task
                    or bool(getattr(task, "enabled", False) and not getattr(task, "paused", False))
                )
            )
            or (report is not None and report.get("current") == TASK_NAME)
        )
        has_selection = self._has_selection()
        max_level = self.mode_switch.value() == MAX_LEVEL_MODE
        if remote is not None:
            set_pill(self.state_pill, "分身练习中", "ok")
        elif running:
            set_pill(self.state_pill, "练习中", "ok")
        elif has_selection:
            set_pill(self.state_pill, "已就绪", "")
        else:
            set_pill(self.state_pill, "待机", "")

        self.start_button.setEnabled(not running and has_selection and actions.can_start())
        self.clone_button.setVisible(clone_flow.available() and not running)
        self.clone_button.setEnabled(
            task is not None
            and has_selection
            and actions.can_start()
            and not clone_flow.busy_in_clone()
        )
        self.stop_button.setEnabled(running)
        self.reset_button.setEnabled(not running)
        self.mode_switch.setEnabled(not running)
        for toggle in self._skill_toggles.values():
            toggle.setVisible(max_level)
            toggle.setEnabled(not running)
        for control in self._count_controls:
            control.setVisible(not max_level)
            control.setEnabled(not running)
        self.interval_switch.setEnabled(not running)
        self.auto_book_toggle.setEnabled(not running)

        info = (remote.info if remote is not None else getattr(task, "info", None)) or {}
        stage = info.get("当前阶段", "") or info.get("状态", "")
        progress = info.get("技能进度", "")
        switches = info.get("切图次数", "")
        parts = [part for part in (stage, progress) if part]
        if switches and switches != "0":
            parts.append(tf("已切图 {count} 次", count=switches))
        if parts:
            self.progress_text.set_text(" · ".join(parts))
            self.progress_text.show()
        else:
            self.progress_text.hide()
        self._update_summary()
