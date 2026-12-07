"""Native controls and live metrics for fishing."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt

from src.ui.shell.sidecar_page import SidecarPage, update_choices
from src.ui.shell.widgets import Select, Separator, Text, t, tf
from src.utils.sidecar_client import SidecarClient

_STATES = {
    "None": "等待抛竿",
    "Casting": "抛竿中",
    "WaitingForBite": "等待咬钩",
    "BiteDetected": "鱼已咬钩",
    "Pause": "等待收线",
    "Caught": "结算钓获",
    "Auto": "游戏内自动钓鱼",
    "Fighting": "收线中",
}
_ACTIONS = {
    "CastPress": "抛竿蓄力",
    "CastRelease": "放竿",
    "Hook": "提竿",
    "FightClick": "收线",
    "HoldPress": "长按收线",
    "HoldRelease": "结束长按",
    "ClosePopup": "关闭弹窗",
    "SellFish": "售鱼",
    "UseBait": "使用鱼饵",
    "TravelLobby": "返回大厅",
    "TravelReturn": "返回海域",
    "TravelTarget": "前往目标海域",
    "ApproachWater": "靠近钓区",
}


class FishingPage(SidecarPage):
    def __init__(self, client: SidecarClient | None = None, root: Path | None = None, parent=None):
        super().__init__(
            "fishing",
            "shellFishing",
            "自动钓鱼",
            "通过游戏原生钓鱼入口自动抛竿、收线判弱、用饵、售鱼与到期换图",
            client,
            root,
            parent,
        )
        self.connect_button = self._control(
            "读取游戏状态", "connect", self.client.connect_fishing, "refresh-cw"
        )
        self.connect_button.setToolTip(
            t("仅预连接游戏以读取已解锁海域列表、鱼饵与背包状态，不会开始钓鱼；直接点击「开始钓鱼」也会自动连接。")
        )
        self.start_button = self._control(
            "开始钓鱼", "start", self.client.start_fishing, "play", "primary"
        )
        self._add_clone_control("start")
        self.stop_button = self._control("停止钓鱼", "stop", self.client.stop_fishing, "square")
        self._build_metrics(
            "钓鱼进度",
            {
                "state": "当前状态",
                "scene": "所在场景",
                "catches": "累计钓获",
                "bagCount": "背包鱼量",
                "soldCount": "已售出",
                "baitStatus": "鱼饵状态",
                "mapRenewalStatus": "到期换图",
                "lastAction": "最近操作",
            },
        )
        settings = self.client.feature_snapshot(self.feature)["settings"]
        self._build_settings_card("钓鱼设置")
        self.settings_layout.addWidget(Text("基础参数", "h3", self.settings_card))
        interval = settings["nextCastMilliseconds"]
        self.next_cast = self._segment(
            "下一竿间隔",
            {str(ms): f"{ms}ms" for ms in sorted({500, 1000, 2000, 3000, interval})},
            str(interval),
        )
        gauge = settings["castGauge"]
        self.cast_gauge = self._segment(
            "抛竿蓄力",
            {str(power): f"{power * 100:g}%" for power in sorted({0.7, 0.8, 0.9, 0.95, gauge})},
            str(gauge),
        )
        self.settings_layout.addWidget(Text("目标海域", "body", self.settings_card))
        self.target_map = Select(self.settings_card)
        self.target_map.setMinimumWidth(200)
        self.target_map.setAccessibleName(t("目标海域"))
        self.settings_layout.addWidget(self.target_map, alignment=Qt.AlignLeft)
        update_choices(self.target_map, settings["targetMapGroupId"], [], "当前海域")
        self.toggles = {}
        for title, switches in (
            (
                "行为开关",
                {
                    "preferWeak": "优先命中弱点",
                    "autoApproach": "自动靠近钓区",
                    "autoBait": "自动使用鱼饵",
                    "autoMapRenewal": "到期自动往返换图",
                    "autoSell": "背包满自动售鱼",
                },
            ),
            (
                "保留规则",
                {
                    "keepLegendary": "保留全部传说鱼",
                    "keepLocked": "保留全部锁定鱼",
                    "keepUnknown": "保留资料不明的鱼",
                },
            ),
        ):
            self.settings_layout.addWidget(Separator(self.settings_card))
            self.settings_layout.addWidget(Text(title, "h3", self.settings_card))
            for key, label in switches.items():
                self.toggles[key] = self._toggle(label, settings[key])
        self._settings_save(self.client.configure_fishing, self._values)
        self._finish_setup()

    def _values(self) -> dict:
        return {
            "nextCastMilliseconds": int(self.next_cast.value()),
            "castGauge": float(self.cast_gauge.value()),
            "targetMapGroupId": self.target_map.currentData(),
            **{key: toggle.isChecked() for key, toggle in self.toggles.items()},
        }

    def _render_feature(self, status: dict, busy: bool) -> None:
        connected = status.get("connected", False)
        action = _ACTIONS.get(status.get("lastAction"), "")
        label = self._present_live(
            status, busy, _STATES.get(status.get("state"), "钓鱼中"), "停止中", "已停止", action
        )
        bag = status.get("bagCount")
        capacity = status.get("bagCapacity")
        bait = status.get("baitStatus")
        if not bait and connected:
            bait = (
                t("增益生效中")
                if status.get("baitActive")
                else tf("库存 {count}", count=status.get("baitCount", 0))
            )
        self._set_metrics(
            {
                "state": label,
                "scene": status.get("scene"),
                "catches": status.get("catches"),
                "bagCount": f"{bag} / {capacity}" if capacity and bag is not None else bag,
                "soldCount": status.get("soldCount"),
                "baitStatus": bait,
                "mapRenewalStatus": status.get("mapRenewalStatus"),
                "lastAction": action,
            }
        )
        maps = status.get("maps", []) if connected else []
        update_choices(self.target_map, self.target_map.currentData(), maps, "当前海域")
