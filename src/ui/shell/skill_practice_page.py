"""技能练习页面：支持「智能精准模式（扩展插件：天赋经验/成就次数队列）」与「纯视觉模式（无需插件 · 支持自动吃书直冲满级）」。"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QProgressBar, QWidget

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
from src.ui.shell import actions, clone_flow, data, theme
from src.ui.shell.page import Page, pill, set_pill
from src.ui.shell.widgets import (
    Button,
    Card,
    Inset,
    Segmented,
    Select,
    Separator,
    Stepper,
    Text,
    Toggle,
    hbox,
    t,
    tf,
    vbox,
)
from src.utils import plugin_manager
from src.utils.sidecar_client import SidecarClient, get_sidecar_client

TASK_NAME = "技能练习"
PRESET_COUNTS = (0, 10, 30, 50, 100)
INTERVAL_CHOICES = ("0.5", "0.8", "1.2", "1.5", "2.0")

ENGINE_SMART = "smart"
ENGINE_VISION = "vision"
_SMART_GOALS = {"xp": "天赋经验", "achievement": "成就次数"}


class _SmartBridge(QObject):
    status_received = Signal(dict)
    rpc_finished = Signal(str, str)


class SkillPracticePage(Page):
    """Unified talent skill practice page supporting both Sidecar smart queue and pure-vision modes."""

    interval = 1200

    def __init__(
        self,
        parent=None,
        *,
        navigate: Callable[[str], None] | None = None,
        client: SidecarClient | None = None,
    ):
        super().__init__(
            "shellSkillPractice",
            "技能练习",
            "支持扩展插件精准按天赋经验/成就次数队列练习，以及无需插件的纯视觉满级练习（支持自动吃背包天赋书升星）",
            parent,
        )
        self._navigate = navigate
        self.client = client if client is not None else get_sidecar_client()
        self._steppers: dict[str, Stepper] = {}
        self._skill_toggles: dict[str, Toggle] = {}
        self._count_controls: list = []
        self._loading = False
        self._smart_pending = ""
        self._smart_error = ""
        self._smart_status: dict[str, Any] = {}
        self._smart_queue: list[dict[str, Any]] = []
        self._remote_smart_snapshot: dict | None = None
        self._smart_unsubscribe: Callable[[], None] | None = None

        # ---- Top Engine Switcher ----
        engine_bar = hbox(None, (0, 0, 0, 0), 10)
        engine_labels = {
            ENGINE_SMART: "智能精准模式（扩展插件）",
            ENGINE_VISION: "纯视觉模式（支持自动吃书）",
        }
        default_engine = ENGINE_SMART if self._sidecar_ready() else ENGINE_VISION
        self.engine_switch = Segmented(engine_labels, default_engine, self.view, labels=engine_labels)
        self.engine_switch.changed.connect(self._engine_changed)
        engine_bar.addWidget(self.engine_switch, 0, Qt.AlignLeft)
        engine_bar.addStretch(1)
        self.overview_log_button = Button(
            "运行日志",
            "flat",
            "file-text",
            size="sm",
            parent=self.view,
            on_click=lambda: self._go("overview"),
        )
        self.overview_log_button.setVisible(callable(navigate))
        engine_bar.addWidget(self.overview_log_button, 0, Qt.AlignVCenter)
        self.body.addLayout(engine_bar)

        # ---- Panel A: Smart Sidecar Mode ----
        self.smart_panel = QWidget(self.view)
        self._build_smart_panel()
        self.body.addWidget(self.smart_panel)

        # ---- Panel B: Pure-Vision Mode ----
        self.vision_panel = QWidget(self.view)
        self._build_vision_panel()
        self.body.addWidget(self.vision_panel)
        self.body.addStretch(1)

        self._smart_bridge = _SmartBridge(self)
        self._smart_bridge.status_received.connect(self._on_smart_status, Qt.QueuedConnection)
        self._smart_bridge.rpc_finished.connect(self._on_smart_rpc_finished, Qt.QueuedConnection)
        self._subscribe_smart()

        self._load_config()
        self._apply_engine_visibility()
        self._on_smart_status(self.client.practice_snapshot())
        self.refresh()

    def _go(self, key: str) -> None:
        if callable(self._navigate):
            self._navigate(key)

    def _sidecar_ready(self) -> bool:
        try:
            info = plugin_manager.inspect_plugin(plugin_manager.DOTNET_SIDECAR_ID)
            return bool(info.installed and info.healthy and info.enabled)
        except Exception:
            return False

    def _subscribe_smart(self) -> None:
        if self._smart_unsubscribe is None:
            self._smart_unsubscribe = self.client.subscribe(
                on_status=self._smart_bridge.status_received.emit
            )
            self.destroyed.connect(self._drop_smart_sub)

    def _drop_smart_sub(self) -> None:
        if self._smart_unsubscribe is not None:
            self._smart_unsubscribe()
            self._smart_unsubscribe = None

    def closeEvent(self, event) -> None:
        self._drop_smart_sub()
        super().closeEvent(event)

    def _engine_changed(self, _value: str) -> None:
        self._apply_engine_visibility()

    def _apply_engine_visibility(self) -> None:
        is_smart = self.engine_switch.value() == ENGINE_SMART
        self.smart_panel.setVisible(is_smart)
        self.vision_panel.setVisible(not is_smart)
        if is_smart:
            ready = self._sidecar_ready()
            self.smart_install_banner.setVisible(not ready)
            self.smart_content.setVisible(ready)

    # ========================================================================
    # Panel A: Smart Sidecar Mode (Dustweave XP / Achievement Queue)
    # ========================================================================

    def _build_smart_panel(self) -> None:
        layout = vbox(self.smart_panel, (0, 0, 0, 0), 12)

        # Install prompt if Sidecar is not installed/enabled
        self.smart_install_banner = Card(self.smart_panel)
        banner_box = hbox(self.smart_install_banner, (18, 16, 18, 16), 12)
        b_texts = vbox(None, (0, 0, 0, 0), 4)
        b_texts.addWidget(Text("需要启用扩展插件以使用智能精准模式", "h2", self.smart_install_banner))
        b_texts.addWidget(
            Text(
                "智能精准模式可直接读取游戏内角色天赋等级、经验进度、成就次数与天赋神药余量，自动计算最优练习次数；若暂不安装插件，可切换到上方「纯视觉模式」。",
                "muted",
                self.smart_install_banner,
                wrap=True,
            )
        )
        banner_box.addLayout(b_texts, 1)
        banner_box.addWidget(
            Button(
                "前往扩展插件",
                "primary",
                "plug",
                parent=self.smart_install_banner,
                on_click=lambda: self._go("plugins"),
            ),
            0,
            Qt.AlignVCenter,
        )
        layout.addWidget(self.smart_install_banner)

        # Main smart content container
        self.smart_content = QWidget(self.smart_panel)
        sc = vbox(self.smart_content, (0, 0, 0, 0), 12)

        # Card 1: Smart Control & Account
        ctrl_card = Card(self.smart_content)
        ctrl = vbox(ctrl_card, (18, 16, 18, 16), 10)
        head = hbox(None, (0, 0, 0, 0), 8)
        head.addWidget(Text("运行控制", "h2", ctrl_card), 1)
        self.smart_account_pill = pill("未读取账号")
        self.smart_state_pill = pill("待机")
        head.addWidget(self.smart_account_pill)
        head.addWidget(self.smart_state_pill)
        ctrl.addLayout(head)

        self.smart_summary = Text(
            "点击「刷新进度」读取当前账号角色天赋等级、经验与成就次数，加入队列后点击「运行列表」自动执行（不自动买药或使用天赋书）。",
            "body",
            ctrl_card,
            wrap=True,
        )
        ctrl.addWidget(self.smart_summary)
        self.smart_error_text = Text("", "bad", ctrl_card, wrap=True)
        self.smart_error_text.hide()
        ctrl.addWidget(self.smart_error_text)

        btns = hbox(None, (0, 0, 0, 0), 8)
        self.smart_refresh_btn = Button(
            "刷新进度", "secondary", "refresh-cw", parent=ctrl_card, on_click=self._smart_refresh
        )
        self.smart_start_btn = Button(
            "运行列表", "primary", "play", parent=ctrl_card, on_click=self._smart_start
        )
        self.smart_clone_btn = Button(
            "桌面分身运行", "secondary", "monitor", parent=ctrl_card, on_click=self._smart_start_clone
        )
        self.smart_clone_btn.setVisible(clone_flow.available())
        self.smart_stop_btn = Button(
            "停止训练", "secondary", "square", parent=ctrl_card, on_click=self._smart_stop
        )
        btns.addWidget(self.smart_refresh_btn)
        btns.addWidget(self.smart_start_btn)
        btns.addWidget(self.smart_clone_btn)
        btns.addWidget(self.smart_stop_btn)
        btns.addStretch(1)
        ctrl.addLayout(btns)
        sc.addWidget(ctrl_card)

        # Card 2: Training Target Picker (XP vs Achievement)
        pick_card = Card(self.smart_content)
        pick = vbox(pick_card, (18, 16, 18, 16), 10)
        pick_head = hbox(None, (0, 0, 0, 0), 8)
        pick_head.addWidget(Text("添加训练项", "h2", pick_card), 1)
        self.smart_goal_switch = Segmented(_SMART_GOALS, "xp", pick_card, labels=_SMART_GOALS)
        self.smart_goal_switch.changed.connect(self._on_smart_goal_changed)
        pick_head.addWidget(self.smart_goal_switch)
        pick.addLayout(pick_head)

        self.smart_overflow_row = QWidget(pick_card)
        ov_line = hbox(self.smart_overflow_row, (0, 0, 0, 0), 10)
        ov_line.addWidget(Text("达到当前等级经验上限后继续训练（积累至满级所需经验）", "body", self.smart_overflow_row), 1)
        self.smart_overflow_toggle = Toggle(False, self.smart_overflow_row)
        self.smart_overflow_toggle.toggled.connect(self._update_smart_selection_preview)
        ov_line.addWidget(self.smart_overflow_toggle)
        pick.addWidget(self.smart_overflow_row)

        selectors = hbox(None, (0, 0, 0, 0), 12)
        skill_box = vbox(None, (0, 0, 0, 0), 4)
        skill_box.addWidget(Text("练习技能", "muted", pick_card))
        self.smart_skill_select = Select(pick_card)
        self.smart_skill_select.currentIndexChanged.connect(self._on_smart_skill_changed)
        skill_box.addWidget(self.smart_skill_select)
        selectors.addLayout(skill_box, 1)

        self.smart_char_wrap = QWidget(pick_card)
        char_box = vbox(self.smart_char_wrap, (0, 0, 0, 0), 4)
        char_box.addWidget(Text("训练角色", "muted", self.smart_char_wrap))
        self.smart_char_select = Select(self.smart_char_wrap)
        self.smart_char_select.currentIndexChanged.connect(self._update_smart_selection_preview)
        char_box.addWidget(self.smart_char_select)
        selectors.addWidget(self.smart_char_wrap, 1)
        pick.addLayout(selectors)

        self.smart_preview_text = Text("请先点击「刷新进度」读取角色与成就数据。", "body", pick_card, wrap=True)
        pick.addWidget(self.smart_preview_text)

        self.smart_xp_bar = QProgressBar(pick_card)
        self.smart_xp_bar.setTextVisible(False)
        self.smart_xp_bar.setFixedHeight(8)
        self.smart_xp_bar.setRange(0, 100)
        self.smart_xp_bar.setValue(0)
        pick.addWidget(self.smart_xp_bar)

        add_row = hbox(None, (0, 0, 0, 0), 8)
        add_row.addStretch(1)
        self.smart_add_btn = Button(
            "加入列表", "secondary", "plus", parent=pick_card, on_click=self._smart_add_job
        )
        add_row.addWidget(self.smart_add_btn)
        pick.addLayout(add_row)
        sc.addWidget(pick_card)

        # Card 3: Queue & Medicine Estimate
        queue_card = Card(self.smart_content)
        qbox = vbox(queue_card, (18, 16, 18, 16), 10)
        qhead = hbox(None, (0, 0, 0, 0), 8)
        qhead.addWidget(Text("练习列表", "h2", queue_card), 1)
        self.smart_budget_text = Text("预计耗药：0 个天赋神药 · 0 次使用", "sub", queue_card)
        qhead.addWidget(self.smart_budget_text)
        qbox.addLayout(qhead)

        self.smart_queue_list = QListWidget(queue_card)
        self.smart_queue_list.setMinimumHeight(110)
        self.smart_queue_list.setMaximumHeight(200)
        qbox.addWidget(self.smart_queue_list)

        qbtns = hbox(None, (0, 0, 0, 0), 8)
        self.smart_up_btn = Button("上移", "secondary", size="sm", parent=queue_card, on_click=lambda: self._smart_move_job(-1))
        self.smart_down_btn = Button("下移", "secondary", size="sm", parent=queue_card, on_click=lambda: self._smart_move_job(1))
        self.smart_remove_btn = Button("移除", "secondary", size="sm", parent=queue_card, on_click=self._smart_remove_job)
        self.smart_clear_btn = Button("清空列表", "flat", size="sm", parent=queue_card, on_click=self._smart_clear_queue)
        qbtns.addWidget(self.smart_up_btn)
        qbtns.addWidget(self.smart_down_btn)
        qbtns.addWidget(self.smart_remove_btn)
        qbtns.addWidget(self.smart_clear_btn)
        qbtns.addStretch(1)
        self.smart_potion_text = Text("当前持有 - 个天赋神药", "muted", queue_card)
        qbtns.addWidget(self.smart_potion_text)
        qbox.addLayout(qbtns)
        sc.addWidget(queue_card)

        layout.addWidget(self.smart_content)
        self._apply_smart_widget_styles()
        theme.on_theme_changed(self, self._apply_smart_widget_styles)

    def _apply_smart_widget_styles(self) -> None:
        tok = theme.tokens()
        self.smart_queue_list.setStyleSheet(
            f"QListWidget {{ background: {tok['well']}; color: {tok['ink']}; border: 1px solid {tok['line2']}; "
            f"border-radius: 10px; padding: 6px; font-size: {theme.font_px(theme.TYPOGRAPHY['body'])}px; }}"
            f"QListWidget::item {{ padding: 6px 8px; border-radius: 6px; }}"
            f"QListWidget::item:selected {{ background: {tok['accent_soft']}; color: {tok['ink']}; }}"
        )
        self.smart_xp_bar.setStyleSheet(
            f"QProgressBar {{ background: {tok['track']}; border: none; border-radius: 4px; }}"
            f"QProgressBar::chunk {{ background: {tok['ok']}; border-radius: 4px; }}"
        )

    def _run_smart_rpc(
        self, name: str, fn: Callable[[], object], payload: dict | None = None
    ) -> None:
        if self._smart_pending:
            return
        if clone_flow.route_sidecar_operation(self.window(), "practice", name, payload):
            return
        self._smart_pending = name
        self._smart_error = ""
        self._render_smart_controls()
        bridge = self._smart_bridge

        def worker():
            err = ""
            try:
                fn()
            except Exception as exc:
                err = str(exc) or "操作失败，请重试"
            try:
                bridge.rpc_finished.emit(name, err)
            except RuntimeError:
                pass

        threading.Thread(target=worker, name=f"practice-{name}", daemon=True).start()
        if name in clone_flow.SIDECAR_RUN_ACTIONS:
            self._go("overview")

    @Slot(str, str)
    def _on_smart_rpc_finished(self, name: str, error: str) -> None:
        self._smart_pending = ""
        if error:
            self._smart_error = error
        self._on_smart_status(self.client.practice_snapshot())

    @Slot(dict)
    def _on_smart_status(self, event: dict) -> None:
        if self._remote_smart_snapshot is None:
            self._apply_smart_status(event)

    def _apply_smart_status(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "ready":
            event = event.get("practice", {})
        elif kind not in ("practice.state", "practice.status"):
            return
        status = event.get("status")
        if not isinstance(status, dict):
            return
        self._smart_status = status
        if isinstance(status.get("queue"), list):
            self._smart_queue = list(status["queue"])
        self._sync_smart_selectors()
        self._render_smart_queue()
        self._render_smart_controls()

    def _sync_smart_selectors(self) -> None:
        talents = self._smart_status.get("talents") or []
        prev_skill = self.smart_skill_select.currentData()
        skill_opts = [(str(item.get("name") or f"技能 {item.get('kind')}"), int(item.get("kind", 0))) for item in talents]
        if skill_opts:
            target = prev_skill if any(v == prev_skill for _, v in skill_opts) else skill_opts[0][1]
            self.smart_skill_select.set_options(skill_opts, target)
        else:
            self.smart_skill_select.set_options([(t("请先刷新进度"), 0)], 0)
        self._on_smart_skill_changed()

    def _on_smart_goal_changed(self, _value: str) -> None:
        is_xp = self.smart_goal_switch.value() == "xp"
        self.smart_overflow_row.setVisible(is_xp)
        self.smart_char_wrap.setVisible(is_xp)
        self._update_smart_selection_preview()

    def _on_smart_skill_changed(self, *_args) -> None:
        kind = int(self.smart_skill_select.currentData() or 0)
        chars = [c for c in (self._smart_status.get("characters") or []) if int(c.get("kind", 0)) == kind]
        prev_char = self.smart_char_select.currentData()
        opts = [
            (f"{c.get('name', '')} (Lv{c.get('level', 0)})", int(c.get("character", 0)))
            for c in chars
        ]
        if opts:
            target = prev_char if any(v == prev_char for _, v in opts) else opts[0][1]
            self.smart_char_select.set_options(opts, target)
        else:
            self.smart_char_select.set_options([(t("无可用角色"), 0)], 0)
        self._update_smart_selection_preview()

    def _update_smart_selection_preview(self, *_args) -> None:
        kind = int(self.smart_skill_select.currentData() or 0)
        is_xp = self.smart_goal_switch.value() == "xp"
        if not kind:
            self.smart_preview_text.set_text("请先点击「刷新进度」读取游戏内的角色天赋与成就数据。")
            self.smart_xp_bar.setRange(0, 100)
            self.smart_xp_bar.setValue(0)
            return
        if is_xp:
            cid = int(self.smart_char_select.currentData() or 0)
            char = next(
                (c for c in (self._smart_status.get("characters") or []) if int(c.get("character", 0)) == cid and int(c.get("kind", 0)) == kind),
                None,
            )
            if not char:
                self.smart_preview_text.set_text("未找到对应角色数据。")
                return
            lv = int(char.get("level", 0))
            max_lv = int(char.get("maxLevel", 5))
            exp = int(char.get("experience", 0))
            prev = int(char.get("previous", 0))
            tier_target = int(char.get("target", char.get("experienceCap", 0)))
            max_exp = int(char.get("maximumExperience", char.get("experienceCap", tier_target)))
            per_use = int(char.get("perUse", 0))
            cost = int(char.get("cost", 0))
            overflow = self.smart_overflow_toggle.isChecked()
            if overflow:
                rem = int(char.get("remainingToCap", max(0, max_exp - exp)))
                bar_max = max(1, max_exp)
                bar_val = min(exp, bar_max) if max_exp > 0 else 1
                exp_part = f"累计满级经验 {exp} / {max_exp}"
            else:
                bar_max_raw = int(char.get("barMax", max(0, tier_target - prev)))
                bar_val_raw = int(char.get("barValue", max(0, exp - prev)))
                rem = int(char.get("remainingToTarget", char.get("remaining", max(0, tier_target - exp))))
                bar_max = max(1, bar_max_raw)
                bar_val = min(bar_val_raw, bar_max) if bar_max_raw > 0 else 1
                exp_part = f"当前等级经验 {bar_val_raw} / {bar_max_raw}" if bar_max_raw > 0 else "当前等级已满"
            uses = (rem + per_use - 1) // per_use if rem > 0 and per_use > 0 else 0
            potions = uses * cost
            if lv >= max_lv:
                summary = tf("天赋 Lv{lv} · 已达最高等级", lv=lv)
            elif rem <= 0:
                summary = tf("天赋 Lv{lv} · {exp_part} · 已达目标经验", lv=lv, exp_part=exp_part)
            elif uses > 0:
                summary = tf(
                    "天赋 Lv{lv} · {exp_part} · 需再练 {uses} 次（预计 {potions} 神药，每次 {cost}）",
                    lv=lv,
                    exp_part=exp_part,
                    uses=uses,
                    potions=potions,
                    cost=cost,
                )
            else:
                summary = tf(
                    "天赋 Lv{lv} · {exp_part} · 每次耗药 {cost}（剩余经验 {rem}）",
                    lv=lv,
                    exp_part=exp_part,
                    cost=cost,
                    rem=rem,
                )
            self.smart_preview_text.set_text(summary)
            self.smart_xp_bar.setRange(0, bar_max)
            self.smart_xp_bar.setValue(bar_val)
        else:
            ach = next(
                (a for a in (self._smart_status.get("achievements") or []) if int(a.get("kind", 0)) == kind),
                None,
            )
            if not ach:
                self.smart_preview_text.set_text("游戏中没有该技能的使用次数成就，可改用「天赋经验」模式。")
                self.smart_xp_bar.setRange(0, 100)
                self.smart_xp_bar.setValue(0)
                return
            cur = int(ach.get("current", 0))
            target = int(ach.get("target", 0))
            rem = int(ach.get("remaining", 0))
            self.smart_preview_text.set_text(
                tf("成就进度：{cur} / {target} · 还需使用 {rem} 次（自动选用耗药最省的角色）", cur=cur, target=target, rem=rem)
            )
            self.smart_xp_bar.setRange(0, max(1, target))
            self.smart_xp_bar.setValue(min(cur, max(1, target)))

    def _render_smart_queue(self) -> None:
        current_row = self.smart_queue_list.currentRow()
        self.smart_queue_list.clear()
        state_map = {"pending": "待执行", "running": "执行中", "completed": "已完成", "blocked": "已跳过"}
        for idx, job in enumerate(self._smart_queue, 1):
            skill = str(job.get("skillName") or f"技能 {job.get('kind', '')}")
            if job.get("achievement"):
                desc = f"{idx}. {skill} · 刷满成就次数 · {state_map.get(str(job.get('state', 'pending')), '待执行')}"
            else:
                cname = str(job.get("characterName") or f"角色 {job.get('character', '')}")
                goal = "练满至满级经验" if job.get("continuePastCap") else "练满当前等级经验"
                desc = f"{idx}. {skill} · {cname} · {goal} · {state_map.get(str(job.get('state', 'pending')), '待执行')}"
            self.smart_queue_list.addItem(QListWidgetItem(desc))
        if 0 <= current_row < self.smart_queue_list.count():
            self.smart_queue_list.setCurrentRow(current_row)

        budget = self._smart_status.get("budget") or {}
        potions_need = int(budget.get("potions", 0))
        uses_need = int(budget.get("uses", 0))
        self.smart_budget_text.set_text(
            tf("预计耗药：共 {potions} 个天赋神药 · {uses} 次使用", potions=potions_need, uses=uses_need)
        )
        stock = self._smart_status.get("potions")
        completed = int(self._smart_status.get("completedUses", 0))
        spent = int(self._smart_status.get("spentPotions", 0))
        if stock is not None:
            self.smart_potion_text.set_text(
                tf("当前持有 {stock} 个天赋神药 · 已完成 {done} 次（耗药 {spent}）", stock=stock, done=completed, spent=spent)
            )
        else:
            self.smart_potion_text.set_text("当前持有 - 个天赋神药")

    def _render_smart_controls(self) -> None:
        status = self._smart_status
        busy = bool(status.get("busy") or status.get("running") or self._smart_pending)
        connected = bool(status.get("connected"))
        err = self._smart_error or str(status.get("error") or "")
        player = str(status.get("player") or "")
        if player:
            shown_player = f"{player[:12]}…" if len(player) > 20 else player
            set_pill(self.smart_account_pill, tf("当前账号 · {player}", player=shown_player), "ok")
        else:
            set_pill(self.smart_account_pill, "未读取账号", "")

        if self._smart_pending:
            set_pill(self.smart_state_pill, "处理中", "run")
        elif err:
            set_pill(self.smart_state_pill, "操作失败", "bad")
        elif status.get("running"):
            set_pill(self.smart_state_pill, "训练中", "ok")
        elif connected:
            set_pill(self.smart_state_pill, "已连接", "ok")
        else:
            set_pill(self.smart_state_pill, "待机", "")

        msg = str(status.get("message") or "")
        if msg:
            self.smart_summary.set_text(msg)
        self.smart_error_text.set_text(err)
        self.smart_error_text.setVisible(bool(err))

        idle = not busy
        self.smart_refresh_btn.setEnabled(idle)
        self.smart_start_btn.setEnabled(idle and bool(self._smart_queue))
        self.smart_clone_btn.setVisible(clone_flow.available())
        self.smart_clone_btn.setEnabled(idle and bool(self._smart_queue) and not clone_flow.busy_in_clone())
        self.smart_stop_btn.setEnabled(bool(status.get("running") or status.get("busy")))
        self.smart_add_btn.setEnabled(idle and int(self.smart_skill_select.currentData() or 0) > 0)
        self.smart_up_btn.setEnabled(idle and bool(self._smart_queue))
        self.smart_down_btn.setEnabled(idle and bool(self._smart_queue))
        self.smart_remove_btn.setEnabled(idle and bool(self._smart_queue))
        self.smart_clear_btn.setEnabled(idle and bool(self._smart_queue))

    def _smart_refresh(self) -> None:
        self._run_smart_rpc("refresh", self.client.refresh_practice)

    def _smart_start(self) -> None:
        self._run_smart_rpc("start", self.client.start_practice, {"jobs": self._smart_queue})

    def _smart_start_clone(self) -> None:
        clone_flow.start_sidecar_in_clone(
            self.window(), "practice", "start", {"jobs": self._smart_queue}
        )

    def _smart_stop(self) -> None:
        self._run_smart_rpc("stop", self.client.stop_practice)

    def _smart_add_job(self) -> None:
        kind = int(self.smart_skill_select.currentData() or 0)
        if kind <= 0:
            return
        is_ach = self.smart_goal_switch.value() == "achievement"
        char_id = 0 if is_ach else int(self.smart_char_select.currentData() or 0)
        if not is_ach and char_id <= 0:
            return
        next_queue = [
            {
                "id": str(j.get("id") or uuid4().hex),
                "kind": int(j.get("kind", 0)),
                "character": int(j.get("character", 0)),
                "achievement": bool(j.get("achievement", False)),
                "continuePastCap": bool(j.get("continuePastCap", False)),
            }
            for j in self._smart_queue
        ]
        next_queue.append(
            {
                "id": uuid4().hex,
                "kind": kind,
                "character": char_id,
                "achievement": is_ach,
                "continuePastCap": (not is_ach) and self.smart_overflow_toggle.isChecked(),
            }
        )
        self._set_smart_queue(next_queue)

    def _smart_move_job(self, delta: int) -> None:
        row = self.smart_queue_list.currentRow()
        target = row + delta
        if row < 0 or target < 0 or target >= len(self._smart_queue):
            return
        reordered = list(self._smart_queue)
        reordered[row], reordered[target] = reordered[target], reordered[row]
        payload = [
            {
                "id": str(j.get("id") or uuid4().hex),
                "kind": int(j.get("kind", 0)),
                "character": int(j.get("character", 0)),
                "achievement": bool(j.get("achievement", False)),
                "continuePastCap": bool(j.get("continuePastCap", False)),
            }
            for j in reordered
        ]
        self.smart_queue_list.setCurrentRow(target)
        self._set_smart_queue(payload)

    def _smart_remove_job(self) -> None:
        row = self.smart_queue_list.currentRow()
        if row < 0 or row >= len(self._smart_queue):
            return
        remaining = [j for idx, j in enumerate(self._smart_queue) if idx != row]
        payload = [
            {
                "id": str(j.get("id") or uuid4().hex),
                "kind": int(j.get("kind", 0)),
                "character": int(j.get("character", 0)),
                "achievement": bool(j.get("achievement", False)),
                "continuePastCap": bool(j.get("continuePastCap", False)),
            }
            for j in remaining
        ]
        self._set_smart_queue(payload)

    def _smart_clear_queue(self) -> None:
        if not self._smart_queue:
            return
        self._set_smart_queue([])

    def _set_smart_queue(self, jobs: list[dict]) -> None:
        self._run_smart_rpc("queue", lambda: self.client.set_practice_queue(jobs), {"jobs": jobs})

    # ========================================================================
    # Panel B: Pure-Vision Mode (No Plugin Required + Auto Backpack Book)
    # ========================================================================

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
        field_layout.addWidget(Text("野外天赋技能（第 1、2 章安全区切图同图批放）", "h2", field_card))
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
                "使用前提：请提前解锁剧情第 1、2 章，并将待练野外技能放入右下角快捷技能栏（第 1–3 组任意格）。",
                "body",
                notice,
                wrap=True,
            )
        )
        notice_layout.addWidget(
            Text(
                "安全边界：本模式 100% 纯视觉执行，绝不自动购买天赋特效药或天赋书；药水不足或弹出付费/购买提示时立即停止。",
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
                self._skill_toggles[spec.key].set_checked_quietly(config.get(spec.enable_key) is True)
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
            skills = "、".join(t(PRACTICE_SKILLS_BY_KEY[key].label) for key in self._selected_skills())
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
            clone_flow.log_remote_press("stop", "技能练习页")
            clone_flow.remote_control("stop")
            self.refresh()
            return
        task = self._task()
        if task is not None:
            actions.stop(task)
        self.refresh()

    def refresh(self) -> None:
        self._apply_engine_visibility()
        remote_smart = clone_flow.remote_sidecar_snapshot("practice")
        if remote_smart != self._remote_smart_snapshot:
            self._remote_smart_snapshot = remote_smart
            self._apply_smart_status(remote_smart or self.client.practice_snapshot())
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
            task is not None and has_selection and actions.can_start() and not clone_flow.busy_in_clone()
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
