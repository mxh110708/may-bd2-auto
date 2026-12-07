"""Unified hub page for standalone pure-vision tools and enabled extension plugins."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from src.ui.shell import clone_flow, data
from src.ui.shell.home import ClickableCard
from src.ui.shell.page import Page, pill, set_pill
from src.ui.shell.widgets import (
    Button,
    IconTile,
    Inset,
    Segmented,
    Text,
    clear_layout,
    grid_container,
    hbox,
    t,
    vbox,
)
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
    ToolEntry("talos", "塔洛斯教材", "swords", "按勾选顺序自动挑战本月塔洛斯关卡并领奖", "vision", "fight"),
    ToolEntry("gacha", "无限抽抽乐", "roulette", "按目标服装或 UR 条件自动重抽，绝不自动购买", "vision", "claim"),
    ToolEntry("skill_practice", "技能练习", "zap", "纯视觉练习 6 类天赋技能，可选自动吃背包天赋书", "vision", "grow"),
)

_PLUGIN_KINDS = {
    "soul": "fight",
    "lastnight": "week",
    "fishing": "trade",
    "territory": "grow",
    "territorydefense": "fight",
}

_FILTER_LABELS = {
    "all": "全部",
    "vision": "纯视觉工具",
    "plugin": "扩展插件",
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
        "skill_practice": ("技能练习", "SkillPracticeTask"),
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


class _ToolCard(ClickableCard):
    def __init__(self, entry: ToolEntry, on_open: Callable[[str], None], parent=None):
        super().__init__(parent, on_click=lambda k=entry.key: on_open(k))
        self.entry = entry
        layout = vbox(self, (16, 14, 16, 14), 8)
        top = hbox(None, (0, 0, 0, 0), 10)
        tile = IconTile(entry.icon, 34, 18, kind=entry.kind, parent=self)
        tile.follow_hover(self)
        top.addWidget(tile, 0, Qt.AlignVCenter)
        top.addWidget(Text(entry.title, "h3", self, elide=True), 1, Qt.AlignVCenter)
        self.state_pill = pill("待机")
        top.addWidget(self.state_pill, 0, Qt.AlignVCenter)
        layout.addLayout(top)
        layout.addWidget(Text(entry.description, "muted", self, wrap=True), 1)
        foot = hbox(None, (0, 0, 0, 0), 8)
        source_label = "扩展插件" if entry.source == "plugin" else "纯视觉"
        foot.addWidget(Text(source_label, "tag", self))
        foot.addStretch(1)
        foot.addWidget(Text("点击打开 →", "muted", self))
        layout.addLayout(foot)

    def refresh_state(self) -> None:
        label, tone = tool_live_state(self.entry)
        set_pill(self.state_pill, label, tone or None)


class ToolsPage(Page):
    interval = 1500

    def __init__(
        self,
        navigate: Callable[[str], None],
        root: Path | None = None,
        parent=None,
    ):
        super().__init__(
            "shellTools",
            "工具总览",
            "独立纯视觉工具与按需启用的扩展插件集中入口",
            parent,
        )
        self._navigate = navigate
        self.root = root
        self._filter = "all"
        self._cards: dict[str, _ToolCard] = {}
        self._signature: tuple[str, tuple[str, ...]] | None = None

        self.manage_button = self.add_action(
            Button("管理扩展插件", "secondary", "plug", on_click=lambda: self._navigate("plugins"))
        )

        filter_row = hbox(None, (0, 0, 0, 0), 10)
        self.filter_switch = Segmented(
            _FILTER_LABELS, "all", self.view, labels=_FILTER_LABELS
        )
        self.filter_switch.changed.connect(self._set_filter)
        filter_row.addWidget(self.filter_switch)
        filter_row.addStretch(1)
        self.count_label = Text("", "muted", self.view)
        filter_row.addWidget(self.count_label)
        self.body.addLayout(filter_row)

        self.grid_box, self.grid = grid_container(240, 12, None, 132)
        self.body.addWidget(self.grid_box)

        self.empty_plugin_banner = Inset(self.view)
        banner_row = hbox(self.empty_plugin_banner, (16, 12, 16, 12), 12)
        banner_texts = vbox(None, (0, 0, 0, 0), 2)
        banner_texts.addWidget(Text("尚未启用任何扩展插件", "h3", self.empty_plugin_banner))
        banner_texts.addWidget(
            Text(
                "可前往「扩展插件」按需勾选安装魂之盘、末日配装、自动钓鱼、领地助手或领地保卫战。",
                "muted",
                self.empty_plugin_banner,
                wrap=True,
            )
        )
        banner_row.addLayout(banner_texts, 1)
        banner_row.addWidget(
            Button(
                "前往扩展插件",
                "primary",
                "plug",
                size="sm",
                parent=self.empty_plugin_banner,
                on_click=lambda: self._navigate("plugins"),
            )
        )
        self.empty_plugin_banner.hide()
        self.body.addWidget(self.empty_plugin_banner)
        self.body.addStretch(1)

        self.refresh_tools()

    def _set_filter(self, value: str) -> None:
        self._filter = value
        self.refresh_tools()

    def refresh_tools(self) -> None:
        entries = all_tool_entries(self.root)
        plugin_count = sum(1 for entry in entries if entry.source == "plugin")
        if self._filter == "vision":
            shown = [entry for entry in entries if entry.source == "vision"]
        elif self._filter == "plugin":
            shown = [entry for entry in entries if entry.source == "plugin"]
        else:
            shown = entries

        sig = (self._filter, tuple(entry.key for entry in shown))
        if sig != self._signature:
            clear_layout(self.grid)
            self._cards = {}
            for entry in shown:
                card = _ToolCard(entry, self._navigate, self.grid_box)
                self.grid.addWidget(card)
                self._cards[entry.key] = card
            self._signature = sig

        self.count_label.set_text(
            f"{len(shown)} {t('项')}" if shown else t("暂无已启用项目")
        )
        self.empty_plugin_banner.setVisible(
            plugin_count == 0 and self._filter in ("all", "plugin")
        )
        self.refresh()

    def refresh(self) -> None:
        for card in self._cards.values():
            card.refresh_state()
