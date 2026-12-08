"""Native controls and live metrics for territory automation."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt

from src.ui.shell.sidecar_page import SidecarPage, update_choices
from src.ui.shell.widgets import Button, Select, Separator, Text, t, tf
from src.utils.sidecar_client import SidecarClient

_PHASES = {
    "Idle": "待机",
    "Harvesting": "收获",
    "Planting": "播种",
    "Gathering": "采集",
    "Processing": "加工",
}
_COOKING_STATES = {
    "pending": "等待确认",
    "confirmed": "已确认",
    "rejected": "未成功",
    "reconciled": "已核对",
}


class TerritoryPage(SidecarPage):
    def __init__(self, client: SidecarClient | None = None, root: Path | None = None, parent=None):
        super().__init__(
            "territory",
            "shellTerritory",
            "领地助手",
            "自动采矿、砍树、按配方或固定作物种植与收获，支持自动料理与库存余量售卖",
            client,
            root,
            parent,
        )
        self.connect_button = self._control(
            "读取游戏状态", "connect", self.client.connect_territory, "refresh-cw"
        )
        self.connect_button.setToolTip(
            t("仅预连接游戏以读取已解锁料理配方、固定作物列表与领地资源状态，不会开始自动化；直接点击「开始自动化」也会自动连接。")
        )
        self.start_button = self._control(
            "开始自动化", "start", self.client.start_territory, "play", "primary"
        )
        self._add_clone_control("start")
        self.stop_button = self._control("暂停", "stop", self.client.stop_territory, "pause")
        self.layout_button = Button(
            "布局工具",
            "secondary",
            "map",
            parent=self.controls_card,
            on_click=self._open_layout_tool,
        )
        self.layout_button.setToolTip(
            t("打开领地布局工具：支持极简资源预设、BD2L1 分享码、占地与费用预检及一键导入（需先暂停自动化）")
        )
        self.buttons.insertWidget(self.buttons.count() - 1, self.layout_button)
        self._build_metrics(
            "领地进度",
            {
                "state": "运行状态",
                "workPhase": "当前阶段/剩余",
                "resources": "树木/矿石/成熟",
                "fields": "农田/空田",
                "receivedItems": "累计收获",
                "sales": "已售出/领地币",
                "cooking": "料理进度",
                "target": "当前目标",
            },
        )
        settings = self.client.feature_snapshot(self.feature)["settings"]
        self._build_settings_card("领地设置")
        self.toggles = {}
        self.settings_layout.addWidget(Text("采集与移动", "h3", self.settings_card))
        self.toggles["mining"] = self._toggle("自动采矿", settings["mining"])
        self.toggles["logging"] = self._toggle("自动砍树", settings["logging"])
        self.minimum_tree_stage = self._segment(
            "最低砍伐阶段",
            {"0": "仅完全成熟", "1": "1阶段+", "2": "2阶段+", "3": "3阶段+"},
            str(settings["minimumTreeStage"]),
        )
        self.toggles["useVehicle"] = self._toggle("允许使用载具", settings["useVehicle"])
        self.toggles["dashRecovery"] = self._toggle("允许短距冲刺脱困", settings["dashRecovery"])
        interval = settings["intervalMs"]
        self.interval_ms = self._segment(
            "操作间隔",
            {str(ms): f"{ms}ms" for ms in sorted({200, 500, 1000, 2000, interval})},
            str(interval),
        )

        self.settings_layout.addWidget(Separator(self.settings_card))
        self.settings_layout.addWidget(Text("种植与预算", "h3", self.settings_card))
        self.toggles["farming"] = self._toggle("自动种植与收获", settings["farming"])
        self.crop_mode = self._segment(
            "种植模式",
            {"recipe": "按料理配比", "fixed": "固定作物"},
            "fixed" if settings["fixedCrop"] else "recipe",
        )
        self.recipe_label, self.recipe = self._choice("料理配方", settings["recipeId"])
        self.seed_label, self.seed = self._choice("固定作物", settings["fixedSeedId"], "未选择")
        self.crop_mode.changed.connect(self._show_crop_options)
        self.planting_budget = self._segment(
            "播种预算",
            {"0": "不限", "1000": "1000", "5000": "5000", "10000": "10000"},
            str(settings["plantingBudget"]),
        )

        self.settings_layout.addWidget(Separator(self.settings_card))
        self.settings_layout.addWidget(Text("料理与售卖", "h3", self.settings_card))
        self.toggles["cooking"] = self._toggle("自动制作料理", settings["cooking"])
        self.toggles["cooking"].toggled.connect(self._show_crop_options)
        self._show_crop_options()
        self.cooking_batch = self._segment(
            "每批料理数量",
            {value: value for value in ("20", "50", "100", "200")},
            str(settings["cookingBatch"]),
        )
        self.toggles["sellCookingBatches"] = self._toggle(
            "成品满批自动售卖", settings["sellCookingBatches"]
        )
        self.toggles["sellCookingForPlanting"] = self._toggle(
            "领地币不足时卖料理补种", settings["sellCookingForPlanting"]
        )
        self.sell_threshold = self._segment(
            "余量售卖保留阈值",
            {value: value for value in ("1000", "5000", "9000", "9900")},
            str(settings["sellThreshold"]),
        )
        self._settings_save(self.client.configure_territory, self._values)
        self._finish_setup()

    def _choice(
        self, title: str, current: int, empty_label: str | None = None
    ) -> tuple[Text, Select]:
        label = Text(title, "body", self.settings_card)
        select = Select(self.settings_card)
        select.setMinimumWidth(200)
        select.setAccessibleName(t(title))
        self.settings_layout.addWidget(label)
        self.settings_layout.addWidget(select, alignment=Qt.AlignLeft)
        update_choices(select, current, [], empty_label)
        return label, select

    def _show_crop_options(self) -> None:
        fixed = self.crop_mode.value() == "fixed"
        recipe = not fixed or self.toggles["cooking"].isChecked()
        self.recipe_label.setVisible(recipe)
        self.recipe.setVisible(recipe)
        self.seed_label.setVisible(fixed)
        self.seed.setVisible(fixed)

    def _values(self) -> dict:
        return {
            "minimumTreeStage": int(self.minimum_tree_stage.value()),
            "intervalMs": int(self.interval_ms.value()),
            "fixedCrop": self.crop_mode.value() == "fixed",
            "recipeId": self.recipe.currentData(),
            "fixedSeedId": self.seed.currentData(),
            "plantingBudget": int(self.planting_budget.value()),
            "cookingBatch": int(self.cooking_batch.value()),
            "sellThreshold": int(self.sell_threshold.value()),
            **{key: toggle.isChecked() for key, toggle in self.toggles.items()},
        }

    def _open_layout_tool(self) -> None:
        from src.ui.shell.territory_layout_dialog import TerritoryLayoutDialog

        dialog = TerritoryLayoutDialog(self.client, self.window())
        dialog.exec()

    def _render_feature(self, status: dict, busy: bool) -> None:
        label = self._present_live(status, busy, "运行中", "暂停中", "已暂停")
        self.layout_button.setEnabled(not busy and not self._pending)
        phase = _PHASES.get(status.get("workPhase"))
        cooking = _COOKING_STATES.get(status.get("cookingState"))
        cooked = status.get("cooked")
        cookable = status.get("cookable", 0)
        self._set_metrics(
            {
                "state": label,
                "workPhase": f"{t(phase)} / {status.get('workRemaining', 0)}" if phase else None,
                "resources": _counts(status, "trees", "ores", "mature"),
                "fields": _counts(status, "fields", "emptyFields"),
                "receivedItems": status.get("receivedItems"),
                "sales": _counts(status, "soldItems", "saleCurrency"),
                "cooking": " · ".join(
                    filter(
                        None,
                        (
                            t(cooking) if cooking else None,
                            tf("已做 {cooked} / 可做 {cookable}", cooked=cooked, cookable=cookable)
                            if cooked is not None
                            else None,
                        ),
                    )
                ),
                "target": status.get("target"),
            }
        )
        connected = status.get("connected", False)
        recipes = status.get("recipes", []) if connected else []
        seeds = status.get("seeds", []) if connected else []
        update_choices(self.recipe, self.recipe.currentData(), recipes)
        update_choices(self.seed, self.seed.currentData(), seeds, "未选择")


def _counts(status: dict, *keys: str) -> str | None:
    return " / ".join(str(status.get(key, 0)) for key in keys) if keys[0] in status else None
