"""总览页面：参考 Alas 设计，左侧展示运行调度、插件状态与今日任务快捷入口，右侧作为统一运行日志显示区。"""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtGui import QFont, QFontMetricsF, QGuiApplication, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextOption
from PySide6.QtWidgets import QFrame, QScrollArea, QSizePolicy, QTextEdit, QWidget

from src.ui.shell import actions, clone_flow, data, theme
from src.ui.shell.page import Page, pill, set_pill
from src.ui.shell.widgets import (
    Button,
    Card,
    Segmented,
    Separator,
    StateIcon,
    Text,
    clear_layout,
    hbox,
    t,
    tf,
    vbox,
)
from src.utils import plugin_manager, unified_log
from src.utils.sidecar_client import FEATURE_TITLES, get_sidecar_client

_FILTER_ALL = "all"
_FILTER_VISION = "vision"
_FILTER_PLUGIN = "plugin"
_FILTER_WARN = "warn"
_FILTER_LABELS = {
    _FILTER_ALL: "全部",
    _FILTER_VISION: "视觉任务",
    _FILTER_PLUGIN: "扩展插件",
    _FILTER_WARN: "警告与错误",
}


class _LogBridge(QObject):
    entry_added = Signal(object)


class OverviewPage(Page):
    """Alas-style unified Overview page with left scheduler/status rail and right unified log console."""

    interval = 1200
    MAX_VISIBLE_LINES = 800

    def __init__(self, navigate: Callable[[str], None] | None = None, parent=None):
        super().__init__(
            "shellOverview",
            "总览",
            "统一查看运行状态与实时日志（涵盖日常任务、专项玩法与全部扩展插件）",
            parent,
        )
        self._navigate = navigate
        self._filter = _FILTER_ALL
        self._auto_scroll = True
        self._scrolling = False
        self._entries: deque[unified_log.LogEntry] = deque(maxlen=self.MAX_VISIBLE_LINES)
        self._last_seq = 0
        self._unsubscribe: Callable[[], None] | None = None

        # Keep overview full-height without double scrolling the log view.
        self.body.setSpacing(14)

        columns = hbox(None, (0, 0, 0, 0), 14)

        # ---- Left Column: Scheduler + Active Plugins + Today's Tasks ----
        left_col = QWidget(self.view)
        left_col.setFixedWidth(284)
        left_layout = vbox(left_col, (0, 0, 0, 0), 12)

        # Card 1: Scheduler / Current Active Run
        sched_card = Card(left_col)
        sched = vbox(sched_card, (16, 14, 16, 14), 10)
        sched_head = hbox(None, (0, 0, 0, 0), 8)
        sched_head.addWidget(Text("调度器", "h2", sched_card), 1)
        self.sched_pill = pill("待机")
        sched_head.addWidget(self.sched_pill)
        sched.addLayout(sched_head)

        self.active_name = Text("当前无运行中任务", "h3", sched_card, wrap=True)
        sched.addWidget(self.active_name)
        self.active_detail = Text("可在左侧任务树或首页启动日常与插件功能", "muted", sched_card, wrap=True)
        sched.addWidget(self.active_detail)

        sched_btns = hbox(None, (0, 0, 0, 0), 8)
        self.stop_button = Button("停止", "secondary", "square", size="sm", parent=sched_card, on_click=self._stop_active)
        self.stop_button.setEnabled(False)
        self.goto_home_button = Button(
            "前往首页", "ghost", "house", size="sm", parent=sched_card, on_click=lambda: self._go("home")
        )
        sched_btns.addWidget(self.stop_button)
        sched_btns.addWidget(self.goto_home_button)
        sched_btns.addStretch(1)
        sched.addLayout(sched_btns)
        left_layout.addWidget(sched_card)

        # Card 2: Active / Connected Plugins
        plugin_card = Card(left_col)
        plugin_box = vbox(plugin_card, (16, 14, 16, 14), 8)
        plugin_box.addWidget(Text("扩展插件状态", "h2", plugin_card))
        self.plugin_rows = vbox(None, (0, 0, 0, 0), 6)
        plugin_box.addLayout(self.plugin_rows)
        left_layout.addWidget(plugin_card)

        # Card 3: Today's Daily Task Queue
        queue_card = Card(left_col)
        queue_box = vbox(queue_card, (16, 14, 16, 14), 8)
        q_head = hbox(None, (0, 0, 0, 0), 8)
        q_head.addWidget(Text("今日任务", "h2", queue_card), 1)
        self.queue_count = Text("", "muted", queue_card)
        q_head.addWidget(self.queue_count)
        queue_box.addLayout(q_head)

        self.queue_scroll = QScrollArea(queue_card)
        self.queue_scroll.setFrameShape(QFrame.NoFrame)
        self.queue_scroll.setWidgetResizable(True)
        self.queue_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.queue_scroll.setMinimumHeight(180)
        self.queue_scroll.setMaximumHeight(320)
        self.queue_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.queue_host = QWidget(self.queue_scroll)
        self.queue_host.setStyleSheet("background: transparent;")
        self.queue_rows = vbox(self.queue_host, (0, 0, 4, 0), 4)
        self.queue_scroll.setWidget(self.queue_host)
        queue_box.addWidget(self.queue_scroll, 1)
        left_layout.addWidget(queue_card, 1)

        columns.addWidget(left_col, 0)

        # ---- Right Column: Unified Real-Time Log Console ----
        log_card = Card(self.view)
        log_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        log_layout = vbox(log_card, (18, 16, 18, 16), 10)

        log_head = hbox(None, (0, 0, 0, 0), 8)
        log_head.addWidget(Text("统一运行日志", "h2", log_card), 0, Qt.AlignVCenter)
        self.log_count = Text("0 条", "muted", log_card)
        log_head.addWidget(self.log_count, 0, Qt.AlignVCenter)
        log_head.addStretch(1)
        self.auto_button = Button(
            "自动滚动 开", "ghost", size="sm", parent=log_card, on_click=self.toggle_auto_scroll
        )
        self.copy_button = Button("复制", "flat", size="sm", parent=log_card, on_click=self._copy_logs)
        self.clear_button = Button("清空", "flat", size="sm", parent=log_card, on_click=self._clear_logs)
        log_head.addWidget(self.auto_button, 0, Qt.AlignVCenter)
        log_head.addWidget(self.copy_button, 0, Qt.AlignVCenter)
        log_head.addWidget(self.clear_button, 0, Qt.AlignVCenter)
        log_layout.addLayout(log_head)

        filter_row = hbox(None, (0, 0, 0, 0), 8)
        self.filter_switch = Segmented(
            _FILTER_LABELS, _FILTER_ALL, log_card, labels=_FILTER_LABELS
        )
        self.filter_switch.changed.connect(self._on_filter_changed)
        filter_row.addWidget(self.filter_switch, 0, Qt.AlignLeft)
        filter_row.addStretch(1)
        log_layout.addLayout(filter_row)

        self.log_view = QTextEdit(log_card)
        self.log_view.setObjectName("runLogView")
        self.log_view.setAccessibleName(t("统一运行日志"))
        self.log_view.setReadOnly(True)
        self.log_view.setAcceptRichText(False)
        self.log_view.document().setMaximumBlockCount(self.MAX_VISIBLE_LINES)
        self.log_view.setLineWrapMode(QTextEdit.WidgetWidth)
        self.log_view.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.log_view.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.log_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.log_view.setMinimumHeight(460)
        self.log_view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.log_view.setPlaceholderText(t("尚无运行日志；启动任意日常任务、专项玩法或扩展插件后，日志会实时汇总在此处。"))
        font = QFont()
        font.setFamilies(
            ["Cascadia Mono", "Consolas", "LXGW WenKai Screen", "LXGW WenKai", "Microsoft YaHei UI"]
        )
        font.setPixelSize(theme.font_px(theme.TYPOGRAPHY["log"]))
        self.log_view.setFont(font)
        self.log_view.verticalScrollBar().valueChanged.connect(self._on_scroll_changed)
        log_layout.addWidget(self.log_view, 1)

        columns.addWidget(log_card, 1)
        self.body.addLayout(columns, 1)

        self._bridge = _LogBridge(self)
        self._bridge.entry_added.connect(self._on_entry_added, Qt.QueuedConnection)
        theme.on_theme_changed(self, self._rerender_logs)

        self._load_existing_logs()
        self._subscribe()
        self.refresh()

    def _go(self, key: str) -> None:
        if callable(self._navigate):
            self._navigate(key)

    def _subscribe(self) -> None:
        if self._unsubscribe is None:
            self._unsubscribe = unified_log.subscribe(self._bridge.entry_added.emit)
            self.destroyed.connect(self._drop_subscription)

    def _drop_subscription(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None

    def closeEvent(self, event):
        self._drop_subscription()
        super().closeEvent(event)

    def _load_existing_logs(self) -> None:
        items = unified_log.entries(after_seq=self._last_seq, limit=self.MAX_VISIBLE_LINES)
        for entry in items:
            self._entries.append(entry)
            self._last_seq = max(self._last_seq, entry.seq)
        self._rerender_logs()

    @Slot(object)
    def _on_entry_added(self, entry: unified_log.LogEntry) -> None:
        if entry.seq <= self._last_seq:
            return
        self._last_seq = entry.seq
        self._entries.append(entry)
        if self._matches_filter(entry):
            self._append_formatted(entry)
            self._update_log_count()
            if self._auto_scroll:
                self._scroll_to_bottom()

    def _matches_filter(self, entry: unified_log.LogEntry) -> bool:
        if self._filter == _FILTER_VISION:
            return entry.category == "vision"
        if self._filter == _FILTER_PLUGIN:
            return entry.category == "plugin"
        if self._filter == _FILTER_WARN:
            return entry.level >= logging.WARNING
        return True

    def _on_filter_changed(self, value: str) -> None:
        self._filter = value
        self._rerender_logs()

    def toggle_auto_scroll(self) -> None:
        self.set_auto_scroll(not self._auto_scroll)

    def set_auto_scroll(self, on: bool) -> None:
        self._auto_scroll = bool(on)
        self.auto_button.set_label("自动滚动 开" if self._auto_scroll else "自动滚动 关")
        self.auto_button.set_kind("ghost" if self._auto_scroll else "secondary")
        if self._auto_scroll:
            self._scroll_to_bottom()

    def _scroll_to_bottom(self) -> None:
        bar = self.log_view.verticalScrollBar()
        self._scrolling = True
        try:
            bar.setValue(bar.maximum())
        finally:
            self._scrolling = False

    def _on_scroll_changed(self, value: int) -> None:
        if self._scrolling:
            return
        bar = self.log_view.verticalScrollBar()
        maximum = bar.maximum()
        if maximum <= 0:
            return
        if self._auto_scroll and value < maximum - 4:
            self.set_auto_scroll(False)
        elif not self._auto_scroll and value >= maximum - 2:
            self.set_auto_scroll(True)

    def _copy_logs(self) -> None:
        text = self.log_view.toPlainText().strip()
        if text:
            QGuiApplication.clipboard().setText(text)

    def _clear_logs(self) -> None:
        unified_log.clear()
        self._entries.clear()
        self.log_view.clear()
        self._update_log_count()

    @staticmethod
    def _level_meta(level: int) -> tuple[str, str, str]:
        if level >= logging.ERROR:
            return "ERR ", "bad", "bad"
        if level >= logging.WARNING:
            return "WARN", "warn", "warn"
        return "INFO", "run", "ink"

    def _content_indent(self) -> float:
        return float(QFontMetricsF(self.log_view.font()).horizontalAdvance("WARN  00:00:00 │ "))

    def _append_formatted(self, entry: unified_log.LogEntry) -> None:
        cursor = self.log_view.textCursor()
        cursor.movePosition(QTextCursor.End)
        indent = self._content_indent()
        block_fmt = QTextBlockFormat()
        block_fmt.setLeftMargin(indent)
        block_fmt.setTextIndent(-indent)
        block_fmt.setBottomMargin(2)
        if self.log_view.document().isEmpty():
            cursor.setBlockFormat(block_fmt)
        else:
            cursor.insertBlock(block_fmt)

        tag, tag_token, body_token = self._level_meta(entry.level)
        stamp = datetime.fromtimestamp(entry.at).strftime("%H:%M:%S")

        tag_fmt = QTextCharFormat()
        tag_fmt.setForeground(theme.color(tag_token))
        cursor.insertText(f"{tag}  ", tag_fmt)

        meta_fmt = QTextCharFormat()
        meta_fmt.setForeground(theme.color("ink3"))
        cursor.insertText(f"{stamp} │ ", meta_fmt)

        src_fmt = QTextCharFormat()
        src_fmt.setForeground(theme.color("primary"))
        cursor.insertText(f"[{t(entry.source)}] ", src_fmt)

        body_fmt = QTextCharFormat()
        body_fmt.setForeground(theme.color(body_token))
        body = entry.text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\u2028")
        cursor.insertText(body, body_fmt)

    def _update_log_count(self) -> None:
        shown = sum(1 for item in self._entries if self._matches_filter(item))
        self.log_count.set_text(tf("{count} 条", count=shown))

    def _rerender_logs(self) -> None:
        font = self.log_view.font()
        font.setPixelSize(theme.font_px(theme.TYPOGRAPHY["log"]))
        self.log_view.setFont(font)
        bar = self.log_view.verticalScrollBar()
        old_val = bar.value()
        was_auto = self._auto_scroll
        self._scrolling = True
        try:
            self.log_view.clear()
            for entry in self._entries:
                if self._matches_filter(entry):
                    self._append_formatted(entry)
            self._update_log_count()
            bar.setValue(bar.maximum() if was_auto else min(old_val, bar.maximum()))
        finally:
            self._scrolling = False

    def _stop_active(self) -> None:
        current = data.current_task()
        if current is not None:
            actions.stop(current)
            return
        client = get_sidecar_client()
        active = client.active_feature()
        stop_map = {
            "soul": client.pause_soul,
            "lastnight": client.stop_lastnight,
            "fishing": client.stop_fishing,
            "territory": client.stop_territory,
            "territorydefense": client.stop_territorydefense,
            "practice": client.stop_practice,
        }
        stopper = stop_map.get(active or "")
        if stopper is not None:
            try:
                stopper()
            except Exception:
                pass

    def refresh(self) -> None:
        self._refresh_scheduler()
        self._refresh_plugins()
        self._refresh_daily_queue()

    def _refresh_scheduler(self) -> None:
        report, current = clone_flow.active_run()
        client = get_sidecar_client()
        sidecar_active = client.active_feature()

        if current is not None:
            paused = bool(getattr(current, "paused", False))
            set_pill(self.sched_pill, "已暂停" if paused else "运行中", "warn" if paused else "run")
            name = data.tr(str(getattr(current, "name", "")))
            self.active_name.set_text(name or "日常任务")
            stage = ""
            if report and report.get("current"):
                stage = str(report.get("current"))
            self.active_detail.set_text(stage or "视觉自动化执行中")
            self.stop_button.setEnabled(True)
            return

        if sidecar_active is not None:
            title = FEATURE_TITLES.get(sidecar_active, sidecar_active)
            set_pill(self.sched_pill, "插件运行中", "ok")
            self.active_name.set_text(title)
            snap = client.feature_snapshot(sidecar_active).get("status") or {}
            detail = snap.get("message") or snap.get("reason") or snap.get("state") or "扩展引擎运行中"
            self.active_detail.set_text(str(detail))
            self.stop_button.setEnabled(True)
            return

        set_pill(self.sched_pill, "待机", "")
        self.active_name.set_text("当前无运行中任务")
        window = data.game_window()
        if window["connected"]:
            self.active_detail.set_text(
                tf("已连接游戏 · {size}", size=window["size"] or "BrownDust II")
            )
        else:
            self.active_detail.set_text("未连接游戏，启动任意任务时会自动连接")
        self.stop_button.setEnabled(False)

    def _refresh_plugins(self) -> None:
        clear_layout(self.plugin_rows)
        features = plugin_manager.active_features()
        if not features:
            self.plugin_rows.addWidget(Text("尚未安装或启用扩展插件", "muted"))
            return
        client = get_sidecar_client()
        for feat in features:
            snap = client.feature_snapshot(feat.key)
            status = snap.get("status") or {}
            busy = bool(
                snap.get("running")
                or status.get("busy")
                or status.get("busyOp")
                or status.get("running")
            )
            connected = bool(status.get("connected"))
            row = QWidget()
            line = hbox(row, (0, 2, 0, 2), 6)
            state_name = "run" if busy else ("done" if connected else "off")
            line.addWidget(StateIcon(state_name, 11))
            line.addWidget(Text(feat.title, "body", elide=True), 1)
            btn = Button("打开", "flat", size="sm", parent=row, on_click=lambda k=feat.key: self._go(k))
            line.addWidget(btn)
            self.plugin_rows.addWidget(row)

    def _refresh_daily_queue(self) -> None:
        clear_layout(self.queue_rows)
        batch = data.task_by_name(data.DAILY_BATCH)
        if batch is None:
            self.queue_count.set_text("0/0")
            self.queue_rows.addStretch(1)
            return
        children = data.batch_children(batch)
        enabled = [c for c in children if c.included]
        done_count = sum(1 for c in enabled if data.child_done(c))
        self.queue_count.set_text(f"{done_count}/{len(enabled)}")
        report, _current = clone_flow.active_run()
        active_key = (report or {}).get("current") or ""
        for item in enabled:
            row = QWidget(self.queue_host)
            line = hbox(row, (0, 2, 0, 2), 6)
            if item.key == active_key:
                state_name = "run"
            elif data.child_done(item):
                state_name = "done"
            else:
                state_name = "off"
            line.addWidget(StateIcon(state_name, 11))
            line.addWidget(Text(item.name, "body", elide=True), 1)
            target = (
                "trade"
                if item.key == "跑商"
                else ("map" if item.key == "每周跑图" else f"task:{item.key}")
            )
            btn = Button("设置", "flat", size="sm", parent=row, on_click=lambda k=target: self._go(k))
            line.addWidget(btn)
            self.queue_rows.addWidget(row)
        self.queue_rows.addStretch(1)
