"""Native controls and live metrics for Territory Defense (领地保卫战)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from src.ui.shell.sidecar_page import SidecarPage
from src.ui.shell.widgets import Inset, Segmented, Select, Separator, Text, Toggle, hbox, t, tf, vbox
from src.utils.sidecar_client import SidecarClient

_MODE_LABELS = {
    "Progression": "自动推图",
    "BossRush": "速刷首领",
    "FullClear": "全图清野",
    "FieldFarm": "刷野扫荡",
    "Boss5Farm": "地狱5首领",
}
_MODE_DESCRIPTIONS = {
    "Progression": "自动升技能、换装强化并一路推至极难 3-5；暂未通关当前关时自动回刷安全关提升练度并阶段性复战。",
    "BossRush": "直奔首领房间速刷首领，适合快速获取结晶与首领掉落。",
    "FullClear": "先清理地图野怪再击败首领，兼顾图鉴、圣物与首领奖励。",
    "FieldFarm": "清理野外怪物并循环重开，支持开启自动寻宝按关卡补全圣物图鉴。",
    "Boss5Farm": "专攻地狱第 5 关首领（含八段冲锋轨迹预判与反卡顿走位），高效率刷取后期圣物。",
}
_DIFFICULTY_LABELS = {1: "普通", 2: "困难", 3: "地狱"}
_CHARACTER_CHOICES = (
    ("保持当前角色", 0),
    ("角色 101", 101),
    ("角色 102", 102),
)
_LOOTING_CHOICES = (
    ("保持游戏设置", -1),
    ("全部拾取", 0),
    ("仅拾取 1 星以上", 1),
    ("仅拾取 2 星以上", 2),
)
_ROUND_LABELS = {"0": "不限", "5": "5轮", "10": "10轮", "20": "20轮", "50": "50轮", "100": "100轮"}
_PROG_CLEAR_LABELS = {"0": "回刷安全关时清图", "1": "总是清野", "2": "不清野"}
_EXCESS_ACTION_LABELS = {"0": "自动分解", "1": "自动合成"}

_STATE_LABELS = {
    "ready": "已就绪",
    "connecting": "正在连接游戏",
    "disconnected": "未连接",
    "observation-wait": "等待游戏状态同步",
    "paused": "已暂停",
    "starting": "正在启动",
    "needs-entry": "请先进入领地保卫战界面",
    "tutorial-active": "请先完成领地保卫战引导教程",
    "bag-full": "圣物背包已满",
    "bag-full-protected": "背包已满（剩余均为受保护圣物）",
    "bag-full-no-crystals": "背包已满且结晶不足，无法继续合成",
    "dismantle-none-selected": "开启自动清理后请至少勾选 1 星或 2 星",
    "preparing": "正在准备进场",
    "selecting-character": "正在选择角色",
    "selecting-stage": "正在选择关卡",
    "entering-battle": "正在进入战斗",
    "loading": "关卡加载中",
    "upgrading-skill": "正在升级技能",
    "equipping-gear": "正在装配圣物",
    "upgrading-gear": "正在强化圣物",
    "farming-stamina-set": "备战第五关：正在第 3 关刷取耐力装",
    "farming-boss5-gear": "开荒回刷：正在安全关刷宝提升练度",
    "fighting": "战斗中",
    "rush-boss": "直奔首领中",
    "fight-boss": "首领战中",
    "fight-mob": "清理野怪中",
    "dodge": "闪避中",
    "dash-dodge": "冲刺闪避",
    "dash-lunge-counter": "冲刺反击",
    "dash-iframe": "无敌帧躲避",
    "dash-sprint": "冲刺赶路",
    "dash-uncrowd": "脱离包围",
    "unstick": "脱困调整中",
    "skill-1": "施放技能 1",
    "skill-2": "施放技能 2",
    "skill-3": "施放技能 3",
    "move": "移动中",
    "looting": "拾取战利品",
    "boss-cutscene": "等待首领演出",
    "collecting-drops": "收集掉落中",
    "settling": "结算中",
    "retrying": "重试关卡中",
    "next-stage": "前往下一关",
    "returning-prep": "返回准备界面",
    "switching-stage": "切换关卡中",
    "restarting-farm": "重新开始扫荡",
    "restarting-stage": "清野折返无伤害超时，正在自动重开本关",
    "field-cleared": "野怪已清完",
    "bag-full-exit": "背包已满，退出清理",
    "dismantling": "自动分解圣物中",
    "merging": "自动合成圣物中",
    "claiming": "领取奖励中",
    "resuming": "清理完成，继续续刷",
    "round-limit": "已达到设定轮次上限",
    "progression-complete": "全部关卡已通关",
    "progression-blocked": "当前战力受阻，已停止推图",
    "treasure-complete": "当前已解锁关卡的图鉴圣物已集齐",
    "treasure-needs-diff2": "自动寻宝需先解锁困难难度（2-1）",
    "defeat-limit": "连续战败次数达到上限，已停止",
    "stage-locked": "目标关卡尚未解锁",
    "enter-timeout": "进入战斗超时",
    "dismantle-timeout": "自动清理超时",
    "invalid-mode": "模式设置无效",
    "runtime-error": "运行出现异常",
    "lease-expired": "游戏控制权已释放",
}


def _stage_label(mode: int, stage: int, unlocked: bool) -> str:
    diff = t(_DIFFICULTY_LABELS.get(mode, f"难度{mode}"))
    base = f"{diff} {mode}-{stage}"
    return base if unlocked else tf("{stage}（未解锁）", stage=base)


def _is_boss5_stage(stage_id: int) -> bool:
    return stage_id in (5, 10, 15)


class TerritoryDefensePage(SidecarPage):
    def __init__(self, client: SidecarClient | None = None, root: Path | None = None, parent=None):
        super().__init__(
            "territorydefense",
            "shellTerritoryDefense",
            "领地保卫战",
            "自动推图、速刷首领、清野扫荡，支持满包自动分解或合成续刷",
            client,
            root,
            parent,
        )
        self.connect_button = self._control(
            "读取游戏状态", "connect", self.client.connect_territorydefense, "refresh-cw"
        )
        self.connect_button.setToolTip(
            t("仅预连接游戏以读取已解锁关卡列表、图鉴寻宝与圣物背包状态，不会开始战斗；直接点击「开始战斗」也会自动连接。")
        )
        self.start_button = self._control(
            "开始战斗", "start", self.client.start_territorydefense, "play", "primary"
        )
        self._add_clone_control("start")
        self.stop_button = self._control(
            "暂停", "stop", self.client.stop_territorydefense, "pause"
        )
        self._build_metrics(
            "战斗进度",
            {
                "state": "运行状态",
                "rounds": "完成轮次",
                "crystals": "本次结晶",
                "bag": "圣物背包",
                "vitals": "生命/首领血量",
                "detail": "当前提示",
            },
        )

        settings = self.client.feature_snapshot(self.feature)["settings"]
        self._stage_signature = ""
        self._preferred_stage_id = int(settings.get("stageId", 0))

        self._build_settings_card("保卫战设置")
        self.mode_switch = self._segment("运行模式", _MODE_LABELS, settings["mode"])
        self.mode_description = Text(
            _MODE_DESCRIPTIONS.get(settings["mode"], ""), "muted", self.settings_card, wrap=True
        )
        self.settings_layout.addWidget(self.mode_description)
        self.mode_switch.changed.connect(self._sync_conditional_visibility)

        # Conditional FieldFarm treasure hunt panel
        self.treasure_panel = QWidget(self.settings_card)
        treasure_layout = vbox(self.treasure_panel, (0, 2, 0, 2), 4)
        treasure_row = hbox(spacing=8)
        treasure_row.addWidget(Text("自动寻宝（按 2-1 起补全圣物图鉴）", "body", self.treasure_panel), 1)
        self.field_treasure_hunt = Toggle(bool(settings["fieldTreasureHunt"]), self.treasure_panel)
        self.field_treasure_hunt.setAccessibleName(t("自动寻宝（按 2-1 起补全圣物图鉴）"))
        self.field_treasure_hunt.toggled.connect(self._sync_conditional_visibility)
        treasure_row.addWidget(self.field_treasure_hunt)
        treasure_layout.addLayout(treasure_row)
        self.treasure_progress_text = Text("", "muted", self.treasure_panel, wrap=True)
        self.treasure_progress_text.hide()
        treasure_layout.addWidget(self.treasure_progress_text)
        self.settings_layout.addWidget(self.treasure_panel)

        # Conditional pre-clear advice banner
        self.pre_clear_banner = Inset(self.settings_card)
        pre_clear_layout = vbox(self.pre_clear_banner, (12, 8, 12, 8), 2)
        pre_clear_layout.addWidget(
            Text(
                "检测到尚未通关全部关卡，建议先使用「自动推图」通关后再进行速刷或扫荡。",
                "muted",
                self.pre_clear_banner,
                wrap=True,
            )
        )
        self.pre_clear_banner.hide()
        self.settings_layout.addWidget(self.pre_clear_banner)

        # Stage & Character selectors
        self.stage_label = Text("目标关卡", "body", self.settings_card)
        self.stage_select = Select(self.settings_card)
        self.stage_select.setMinimumWidth(220)
        self.stage_select.setAccessibleName(t("目标关卡"))
        self.stage_select.currentIndexChanged.connect(self._stage_changed)
        self.settings_layout.addWidget(self.stage_label)
        self.settings_layout.addWidget(self.stage_select, alignment=Qt.AlignLeft)

        self.settings_layout.addWidget(Text("出战角色", "body", self.settings_card))
        self.character_select = Select(self.settings_card)
        self.character_select.setMinimumWidth(220)
        self.character_select.setAccessibleName(t("出战角色"))
        self.character_select.set_options(
            [(t(label), value) for label, value in _CHARACTER_CHOICES],
            int(settings["characterId"]),
        )
        self.settings_layout.addWidget(self.character_select, alignment=Qt.AlignLeft)

        # Conditional MaxRounds (non-Progression) vs ProgressionFieldClear (Progression)
        self.rounds_panel = QWidget(self.settings_card)
        rounds_layout = vbox(self.rounds_panel, (0, 0, 0, 0), 4)
        rounds_layout.addWidget(Text("最大轮次", "body", self.rounds_panel))
        max_rounds = str(settings["maxRounds"])
        round_labels = dict(_ROUND_LABELS)
        if max_rounds not in round_labels:
            round_labels[max_rounds] = f"{max_rounds}轮"
        self.max_rounds = Segmented(round_labels, max_rounds, self.rounds_panel, labels=round_labels)
        rounds_layout.addWidget(self.max_rounds, alignment=Qt.AlignLeft)
        self.settings_layout.addWidget(self.rounds_panel)

        self.prog_clear_panel = QWidget(self.settings_card)
        prog_layout = vbox(self.prog_clear_panel, (0, 0, 0, 0), 4)
        prog_layout.addWidget(Text("推图清野策略", "body", self.prog_clear_panel))
        self.prog_clear = Segmented(
            _PROG_CLEAR_LABELS,
            str(settings["progressionFieldClear"]),
            self.prog_clear_panel,
            labels=_PROG_CLEAR_LABELS,
        )
        prog_layout.addWidget(self.prog_clear, alignment=Qt.AlignLeft)
        self.settings_layout.addWidget(self.prog_clear_panel)

        self.settings_layout.addWidget(Separator(self.settings_card))
        self.settings_layout.addWidget(Text("拾取与背包管理", "h3", self.settings_card))

        self.settings_layout.addWidget(Text("拾取过滤", "body", self.settings_card))
        self.looting_select = Select(self.settings_card)
        self.looting_select.setMinimumWidth(220)
        self.looting_select.setAccessibleName(t("拾取过滤"))
        self.looting_select.set_options(
            [(t(label), value) for label, value in _LOOTING_CHOICES],
            int(settings["lootingType"]),
        )
        self.settings_layout.addWidget(self.looting_select, alignment=Qt.AlignLeft)

        self.auto_dismantle = self._toggle("满包自动清理并续刷", bool(settings["autoDismantle"]))
        self.auto_dismantle.toggled.connect(self._sync_conditional_visibility)

        self.dismantle_panel = QWidget(self.settings_card)
        dismantle_layout = vbox(self.dismantle_panel, (12, 4, 0, 4), 8)
        dismantle_layout.addWidget(Text("清理方式", "body", self.dismantle_panel))
        self.excess_action = Segmented(
            _EXCESS_ACTION_LABELS,
            str(settings["excessAction"]),
            self.dismantle_panel,
            labels=_EXCESS_ACTION_LABELS,
        )
        self.excess_action.changed.connect(self._sync_conditional_visibility)
        dismantle_layout.addWidget(self.excess_action, alignment=Qt.AlignLeft)

        grade1_row = hbox(spacing=8)
        self.grade1_label = Text("处理 1 星圣物", "body", self.dismantle_panel)
        self.dismantle_grade1 = Toggle(bool(settings["dismantleGrade1"]), self.dismantle_panel)
        self.dismantle_grade1.setAccessibleName(t("处理 1 星圣物"))
        self.dismantle_grade1.toggled.connect(self._sync_conditional_visibility)
        grade1_row.addWidget(self.grade1_label, 1)
        grade1_row.addWidget(self.dismantle_grade1)
        dismantle_layout.addLayout(grade1_row)

        grade2_row = hbox(spacing=8)
        self.grade2_label = Text("处理 2 星圣物", "body", self.dismantle_panel)
        self.dismantle_grade2 = Toggle(bool(settings["dismantleGrade2"]), self.dismantle_panel)
        self.dismantle_grade2.setAccessibleName(t("处理 2 星圣物"))
        self.dismantle_grade2.toggled.connect(self._sync_conditional_visibility)
        grade2_row.addWidget(self.grade2_label, 1)
        grade2_row.addWidget(self.dismantle_grade2)
        dismantle_layout.addLayout(grade2_row)

        self.auto_excess_hint = Text("", "muted", self.dismantle_panel, wrap=True)
        dismantle_layout.addWidget(self.auto_excess_hint)
        self.settings_layout.addWidget(self.dismantle_panel)

        self.bag_stop_hint = Text(
            "未开启自动清理时，圣物背包满将自动停止战斗以保护已有圣物。",
            "muted",
            self.settings_card,
            wrap=True,
        )
        self.settings_layout.addWidget(self.bag_stop_hint)

        self._rebuild_stages([])
        self._sync_conditional_visibility()
        self._settings_save(self.client.configure_territorydefense, self._values)
        self._finish_setup()

    def _stage_changed(self, _index: int = -1) -> None:
        value = self.stage_select.currentData()
        if isinstance(value, int):
            self._preferred_stage_id = value

    def _rebuild_stages(self, stages: list[dict]) -> None:
        mode = self.mode_switch.value()
        boss5_only = mode == "Boss5Farm"
        signature = f"{boss5_only}|{stages}"
        if signature == self._stage_signature:
            return
        self._stage_signature = signature
        auto_label = t("自动选择最高地狱5关卡") if boss5_only else t("自动选择合适关卡")
        options: list[tuple[str, int]] = [(auto_label, 0)]
        valid_ids = {0}
        if stages:
            for item in stages:
                stage_id = int(item.get("id", 0))
                if boss5_only and not _is_boss5_stage(stage_id):
                    continue
                unlocked = bool(item.get("unlocked", True))
                label = _stage_label(int(item.get("mode", 1)), int(item.get("stage", 1)), unlocked)
                options.append((label, stage_id))
                if unlocked:
                    valid_ids.add(stage_id)
        else:
            for stage_id in range(1, 16):
                if boss5_only and not _is_boss5_stage(stage_id):
                    continue
                diff = (stage_id - 1) // 5 + 1
                num = (stage_id - 1) % 5 + 1
                options.append((_stage_label(diff, num, True), stage_id))
                valid_ids.add(stage_id)

        selected = self._preferred_stage_id if self._preferred_stage_id in valid_ids else 0
        self.stage_select.set_options(options, selected)

    def _sync_conditional_visibility(self, *_args) -> None:
        mode = self.mode_switch.value()
        is_progression = mode == "Progression"
        is_field_farm = mode == "FieldFarm"
        is_boss5 = mode == "Boss5Farm"
        is_treasure = is_field_farm and self.field_treasure_hunt.isChecked()
        auto_clean = self.auto_dismantle.isChecked()
        is_merge = self.excess_action.value() == "1"

        self.mode_description.set_text(_MODE_DESCRIPTIONS.get(mode, ""))
        self.treasure_panel.setVisible(is_field_farm)
        self.stage_label.set_text(
            "起始推图关卡" if is_progression else ("地狱5目标关卡" if is_boss5 else "目标关卡")
        )
        self.stage_select.setEnabled(not is_treasure)
        self.rounds_panel.setVisible(not is_progression)
        self.prog_clear_panel.setVisible(is_progression)

        self.dismantle_panel.setVisible(auto_clean)
        self.bag_stop_hint.setVisible(not auto_clean)
        self.grade1_label.set_text("合成 1 星圣物" if is_merge else "分解 1 星圣物")
        self.grade2_label.set_text("合成 2 星圣物" if is_merge else "分解 2 星圣物")
        if auto_clean and not (self.dismantle_grade1.isChecked() or self.dismantle_grade2.isChecked()):
            self.auto_excess_hint.set_text("请至少勾选 1 星或 2 星圣物，否则满包时无法自动清理。")
        elif is_merge:
            self.auto_excess_hint.set_text("满包后优先按所选星级自动合成升星，保留已装备与受保护圣物。")
        else:
            self.auto_excess_hint.set_text("满包后按所选星级自动分解为结晶并续刷，保留已装备与受保护圣物。")

        self._rebuild_stages(self._current_status.get("stages") or [])

    def _values(self) -> dict:
        stage_data = self.stage_select.currentData()
        char_data = self.character_select.currentData()
        loot_data = self.looting_select.currentData()
        return {
            "mode": self.mode_switch.value(),
            "stageId": int(stage_data) if stage_data is not None else 0,
            "characterId": int(char_data) if char_data is not None else 0,
            "maxRounds": int(self.max_rounds.value()),
            "lootingType": int(loot_data) if loot_data is not None else -1,
            "fieldTreasureHunt": self.field_treasure_hunt.isChecked(),
            "progressionFieldClear": int(self.prog_clear.value()),
            "autoDismantle": self.auto_dismantle.isChecked(),
            "excessAction": int(self.excess_action.value()),
            "dismantleGrade1": self.dismantle_grade1.isChecked(),
            "dismantleGrade2": self.dismantle_grade2.isChecked(),
        }

    def _start_block_reason(self, status: dict) -> str:
        entry_state = status.get("entryState", "")
        art_count = int(status.get("artifactCount", 0) or 0)
        slot_cap = int(status.get("slotCap", 500) or 500)
        highest_unlocked = int(status.get("highestUnlockedStage", 1) or 1)
        mode = self.mode_switch.value()
        auto_clean = self.auto_dismantle.isChecked()
        clean_valid = (
            not auto_clean
            or self.dismantle_grade1.isChecked()
            or self.dismantle_grade2.isChecked()
        )
        if entry_state == "tutorial-active":
            return _STATE_LABELS["tutorial-active"]
        if entry_state == "needs-entry":
            return _STATE_LABELS["needs-entry"]
        if auto_clean and not clean_valid:
            return _STATE_LABELS["dismantle-none-selected"]
        if status.get("connected") and slot_cap > 0 and art_count >= slot_cap and not auto_clean:
            return _STATE_LABELS["bag-full"]
        if status.get("connected") and mode == "Boss5Farm" and highest_unlocked < 5:
            return _STATE_LABELS["stage-locked"]
        if (
            status.get("connected")
            and mode == "FieldFarm"
            and self.field_treasure_hunt.isChecked()
            and highest_unlocked < 6
        ):
            return _STATE_LABELS["treasure-needs-diff2"]
        return ""

    def _render_feature(self, status: dict, busy: bool) -> None:
        raw_reason = status.get("reason", "")
        reason_zh = _STATE_LABELS.get(raw_reason, raw_reason)
        localized_status = dict(status)
        if reason_zh:
            localized_status["reason"] = reason_zh
        label = self._present_live(localized_status, busy, "战斗中", "暂停中", "已暂停")

        self._rebuild_stages(status.get("stages") or [])
        connected = bool(status.get("connected", False))
        mode = self.mode_switch.value()
        all_cleared = bool(status.get("allStagesCleared", True))
        self.pre_clear_banner.setVisible(connected and not all_cleared and mode != "Progression")

        tp = status.get("treasureProgress")
        if (
            mode == "FieldFarm"
            and self.field_treasure_hunt.isChecked()
            and isinstance(tp, dict)
            and tp.get("status")
        ):
            tp_status = tp.get("status")
            if tp_status == "needs-difficulty-2":
                self.treasure_progress_text.set_text(_STATE_LABELS["treasure-needs-diff2"])
                self.treasure_progress_text.show()
            elif tp_status == "complete":
                self.treasure_progress_text.set_text(
                    tf(
                        "已解锁关卡圣物已集齐：{owned}/{expected}（总图鉴 {total}）",
                        owned=tp.get("totalOwnedUnlocked", 0),
                        expected=tp.get("totalExpectedUnlocked", 0),
                        total=tp.get("totalExpectedAll", 24),
                    )
                )
                self.treasure_progress_text.show()
            elif tp_status == "active":
                next_id = int(tp.get("nextStageId", 6) or 6)
                diff = (next_id - 1) // 5 + 1
                num = (next_id - 1) % 5 + 1
                self.treasure_progress_text.set_text(
                    tf(
                        "寻宝目标：{stage}（当前格 {have}/{tot}，总进度 {owned}/{all_tot}）",
                        stage=_stage_label(diff, num, True),
                        have=tp.get("currentSlotHave", 0),
                        tot=tp.get("currentSlotTotal", 0),
                        owned=tp.get("totalOwnedAll", 0),
                        all_tot=tp.get("totalExpectedAll", 24),
                    )
                )
                self.treasure_progress_text.show()
            else:
                self.treasure_progress_text.hide()
        else:
            self.treasure_progress_text.hide()

        block_reason = self._start_block_reason(status)
        if connected and block_reason and not busy and not self._pending:
            self.start_button.setEnabled(False)
            self.start_button.setToolTip(t(block_reason))
        else:
            self.start_button.setToolTip("")

        rounds = int(status.get("completedRounds", 0) or 0)
        dismantles = int(status.get("dismantleCount", 0) or 0)
        rounds_text = f"{rounds} ({dismantles})" if dismantles > 0 else (str(rounds) if connected else "-")
        crystals = int(status.get("sessionCrystals", 0) or 0)
        art_count = int(status.get("artifactCount", 0) or 0)
        slot_cap = int(status.get("slotCap", 500) or 500)

        boss_max = int(status.get("bossMaxHp", 0) or 0)
        boss_hp = int(status.get("bossHp", 0) or 0)
        hp = int(status.get("hp", 0) or 0)
        max_hp = int(status.get("maxHp", 0) or 0)
        if boss_max > 0 and boss_hp > 0:
            vitals = tf("首领 {pct}%", pct=round(100.0 * boss_hp / boss_max))
        elif max_hp > 0:
            vitals = tf("角色 {pct}%", pct=round(100.0 * hp / max_hp))
        else:
            vitals = "-"

        detail = block_reason or status.get("detail") or (reason_zh if connected else "")
        self._set_metrics(
            {
                "state": label,
                "rounds": rounds_text,
                "crystals": f"{crystals:,}" if connected else "-",
                "bag": f"{art_count} / {slot_cap}" if connected else "-",
                "vitals": vitals,
                "detail": detail or "-",
            }
        )
