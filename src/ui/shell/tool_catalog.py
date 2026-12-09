"""Shared metadata and live-state helpers for standalone pure-vision tools and extension plugins."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from src.ui.shell import clone_flow, data
from src.utils import plugin_manager, sidecar_client


@dataclass(frozen=True)
class ToolEntry:
    key: str
    title: str
    icon: str
    description: str
    source: str  # "vision" or "plugin"
    kind: str = "plain"


VISION_TOOLS: tuple[ToolEntry, ...] = (
    ToolEntry("story", "推剧情", "scroll-text", "自动跳过剧情、快速探索与寻路推进主线", "vision", "fight"),
    ToolEntry("talos", "塔洛斯教材", "sword", "按勾选顺序自动挑战本月塔洛斯关卡并领奖", "vision", "fight"),
    ToolEntry("gacha", "无限抽抽乐", "roulette", "按目标服装或 UR 条件自动重抽，绝不自动购买", "vision", "claim"),
    ToolEntry(
        "skill_practice", "天赋技能练习", "flame",
        "纯视觉练习 6 类天赋技能，可选使用背包天赋书", "vision", "grow",
    ),
)

_PLUGIN_KINDS = {
    "soul": "fight",
    "lastnight": "week",
    "fishing": "trade",
    "territory": "grow",
    "territorydefense": "fight",
}


def all_tool_entries(root: Path | None = None) -> list[ToolEntry]:
    entries = list(VISION_TOOLS)
    for feature in plugin_manager.active_features(root):
        entries.append(
            ToolEntry(
                key=feature.key,
                title=feature.title,
                icon=feature.icon,
                description=feature.description,
                source="plugin",
                kind=_PLUGIN_KINDS.get(feature.key, "plain"),
            )
        )
    return entries


def tool_live_state(entry: ToolEntry) -> tuple[str, str]:
    """Return (label, tone) for a standalone tool or plugin feature."""
    if entry.source == "plugin":
        if clone_flow.remote_sidecar_busy(entry.key):
            return "分身运行中", "ok"
        if sidecar_client.is_feature_busy(entry.key):
            return "运行中", "ok"
        return "待机", ""
    report, current = clone_flow.active_run()
    task_map = {
        "story": ("", "MainStoryTask"),
        "talos": ("", "TalosTask"),
        "gacha": ("", "InfiniteGachaTask"),
        "skill_practice": ("天赋技能练习", "SkillPracticeTask"),
    }
    name, cls_name = task_map.get(entry.key, ("", ""))
    task = data.task_by_name(name) if name else None
    if task is None and cls_name:
        task = data.task_by_class_name(cls_name)
    if current is not None and (
        current is task
        or (
            getattr(current, "remote", False)
            and getattr(current, "name", "") in (name, getattr(task, "name", ""))
        )
    ):
        return ("分身运行中" if getattr(current, "remote", False) else "运行中"), "ok"
    if report is not None and name and report.get("current") == name:
        return "运行中", "ok"
    return "待机", ""
