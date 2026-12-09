"""Native controls for reading, optimizing and saving Last Night loadouts."""

from __future__ import annotations

from pathlib import Path

from src.ui.shell import clone_flow
from src.ui.shell.sidecar_page import SidecarPage
from src.ui.shell.widgets import Text, fmt_duration
from src.utils.sidecar_client import SidecarClient

_STATES = {
    "ready": ("待机", ""),
    "reading": ("读取中", ""),
    "optimizing": ("寻优中", ""),
    "saving": ("写回中", ""),
    "done": ("已完成", "ok"),
    "stopped": ("已停止", "warn"),
    "error": ("操作失败", "bad"),
}


class LastNightPage(SidecarPage):
    def __init__(self, client: SidecarClient | None = None, root: Path | None = None, parent=None):
        super().__init__(
            "lastnight",
            "shellLastNight",
            "末日配装",
            "读取末日之书角色与装备数据，离线寻优阵容与助威配装并一键回写",
            client,
            root,
            parent,
        )
        self.read_button = self._control(
            "读取游戏数据", "read", self.client.read_lastnight, "download", "primary"
        )
        self._add_clone_control("read")
        self.optimize_button = self._control(
            "开始寻优", "optimize", self.client.optimize_lastnight, "play"
        )
        self.stop_button = self._control("停止", "stop", self.client.stop_lastnight, "square")
        self.write_button = self._control("写回游戏", "write", self.client.save_lastnight, "check")
        self._build_metrics(
            "配装进度",
            {
                "state": "当前状态",
                "baselineDamage": "当前伤害",
                "bestDamage": "寻优最高伤害",
                "supportBonusHundredths": "助威加成",
                "evaluations": "已评估次数",
                "elapsedSeconds": "已用时间",
                "player": "账号/角色",
                "frontlineCount": "前排人数",
            },
        )
        settings = self.client.feature_snapshot(self.feature)["settings"]
        self._build_settings_card("寻优设置")
        self.minutes = self._segment(
            "寻优时长（分钟）",
            {value: value for value in ("1", "5", "15", "30", "60")},
            str(settings["minutes"]),
        )
        self.threads = self._segment(
            "线程数", {"0": "自动", "2": "2", "4": "4", "8": "8"}, str(settings["threads"])
        )
        self.intensity = self._segment(
            "算力强度", {"light": "轻量", "balanced": "均衡", "full": "全力"}, settings["intensity"]
        )
        self.apply_main_options = self._toggle(
            "写回时应用专武第一主词条的零成本切换", settings.get("applyMainOptions", False),
        )
        self._settings_save(self.client.configure_lastnight, self._values)
        self._finish_setup()

    def _values(self) -> dict:
        return {
            "minutes": int(self.minutes.value()),
            "threads": int(self.threads.value()),
            "intensity": self.intensity.value(),
            "applyMainOptions": self.apply_main_options.isChecked(),
        }

    def _render_feature(self, status: dict, busy: bool) -> None:
        state = status.get("state", "ready")
        pending_states = {"read": "reading", "optimize": "optimizing", "write": "saving"}
        if not busy:
            state = pending_states.get(self._pending, state)
        label, tone = _STATES.get(state, _STATES["ready"])
        if status.get("settling"):
            label = "结算助威中"
        if self._pending == "stop":
            label, tone = "停止中", "warn"
        if not (busy or self._pending) and status.get("hasCapture") and state == "ready":
            label, tone = "已读取", "ok"
        detail = status.get("message", "")
        if detail == "请读取当前游戏的末日配装。":
            detail = ""
        self._present(label, tone, detail, status.get("error", ""))
        bonus = status.get("supportBonusHundredths")
        self._set_metrics(
            {
                "state": label,
                "baselineDamage": _count(status, "baselineDamage"),
                "bestDamage": _count(status, "bestDamage"),
                "supportBonusHundredths": f"{bonus / 100:.2f}%" if bonus is not None else None,
                "evaluations": _count(status, "evaluations"),
                "elapsedSeconds": fmt_duration(status.get("elapsedSeconds")),
                "player": " / ".join(filter(None, (status.get("account"), status.get("player")))),
                "frontlineCount": status.get("frontlineCount"),
            }
        )
        idle = not (self._pending or busy)
        self.read_button.setEnabled(idle)
        if self.clone_button is not None:
            self.clone_button.setVisible(clone_flow.available())
            self.clone_button.setEnabled(idle and not clone_flow.busy_in_clone())
        self.optimize_button.setEnabled(idle and bool(status.get("hasCapture")))
        self.write_button.setEnabled(
            idle and bool(status.get("hasResult") and status.get("canSave"))
        )
        self.stop_button.setEnabled(not self._pending and busy)


def _count(status: dict, key: str) -> str | None:
    value = status.get(key)
    return f"{value:,}" if value is not None else None
