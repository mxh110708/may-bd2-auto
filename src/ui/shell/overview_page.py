"""运行调度、队列与统一实时日志。"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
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
    StateIcon,
    Text,
    clear_layout,
    hbox,
    t,
    tf,
    vbox,
)
from src.tasks import run_report
from src.utils import clone_desktop, unified_log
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


_SPECIAL = {
    "story": ("推剧情", "MainStoryTask"),
    "talos": ("塔洛斯教材", "TalosTask"),
    "gacha": ("无限抽抽乐", "InfiniteGachaTask"),
    "skill_practice": ("技能练习", "SkillPracticeTask"),
}


@dataclass(frozen=True)
class _RunRow:
    title: str
    page: str
    remote: bool = False
    detail: str = ""
    paused: bool = False

    def state(self, *, queued: bool = False) -> str:
        if queued:
            return "排队中（桌面分身）" if self.remote else "排队中"
        if self.paused:
            return "分身已暂停" if self.remote else "已暂停"
        return "分身运行中" if self.remote else "运行中"


def _task_page(name: str, task=None) -> str:
    task = task or data.task_by_name(name)
    for key, (title, class_name) in _SPECIAL.items():
        if name == title or type(task).__name__ == class_name:
            return key
    if name == "塔洛斯战术教材":
        return "talos"
    if name in ("跑商", "循环砍价"):
        return "trade"
    if name == "每周跑图":
        return "map"
    if name in (data.DAILY_BATCH, data.WEEKLY_BATCH):
        return "daily"
    return f"task:{name}" if name else "home"


def _plugin_page(feature: str) -> str:
    return "skill_practice" if feature == "practice" else feature


def _plugin_status(snapshot: dict) -> dict:
    return snapshot.get("status") or {}


def _plugin_running(snapshot: dict) -> bool:
    status = _plugin_status(snapshot)
    return bool(snapshot.get("running") or snapshot.get("busy")
                or status.get("running") or status.get("busy") or status.get("busyOp"))


def _remote_plugins(state: dict) -> set[str]:
    features = state.get("features") or {}
    keys = {key for key, snapshot in features.items() if _plugin_running(snapshot)}
    if state.get("busy") and state.get("active_feature"):
        keys.add(state["active_feature"])
    return keys.intersection(FEATURE_TITLES)


def _local_pending(current) -> list:
    return [
        task for task in data.onetime_tasks() if task is not current
        and (getattr(task, "enabled", False) or getattr(task, "_start_after_login", False))
    ]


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

        left_scroll = QScrollArea(self.view)
        left_scroll.setFrameShape(QFrame.NoFrame)
        left_scroll.setWidgetResizable(True)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left_scroll.setFixedWidth(322)
        left_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        left_col = QWidget(left_scroll)
        left_col.setStyleSheet("background: transparent;")
        left_scroll.setWidget(left_col)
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

        queue_card = Card(left_col)
        queue_box = vbox(queue_card, (16, 14, 16, 14), 8)
        q_head = hbox(None, (0, 0, 0, 0), 8)
        q_head.addWidget(Text("运行队列", "h2", queue_card), 1)
        self.queue_count = Text("空闲", "muted", queue_card)
        q_head.addWidget(self.queue_count)
        queue_box.addLayout(q_head)
        self.queue_rows = vbox(None, (0, 0, 0, 0), 4)
        queue_box.addLayout(self.queue_rows)
        left_layout.addWidget(queue_card)

        features_card = Card(left_col)
        features_box = vbox(features_card, (16, 14, 16, 14), 8)
        features_box.addWidget(Text("专项玩法与扩展插件", "h2", features_card))
        self.feature_rows = vbox(None, (0, 0, 0, 0), 4)
        features_box.addLayout(self.feature_rows)
        left_layout.addWidget(features_card)
        left_layout.addStretch(1)
        columns.addWidget(left_scroll)

        self._queue_view = None
        self._feature_view = None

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
        self.log_view.setMinimumHeight(180)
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
        queued = _local_pending(current)
        pending_clone = None if clone_desktop.in_clone() else clone_desktop.read_job()
        remote_plugins = clone_flow.remote_sidecar_status() or {}
        if current is not None:
            actions.stop(current)
        for task in queued:
            if getattr(task, "enabled", False) or getattr(task, "_start_after_login", False):
                actions.stop(task)
        if data.waiting_for_login():
            actions.cancel_login_wait()

        if pending_clone is not None:
            clone_desktop.clear_job()
        if pending_clone is not None or clone_flow.remote_task() is not None or clone_flow.busy_in_clone():
            clone_flow.log_remote_press("stop", "总览")
            clone_flow.remote_control("stop")

        for feature in sorted(_remote_plugins(remote_plugins)):
            clone_flow.send_sidecar_in_clone(feature, "pause" if feature == "soul" else "stop")

        client = get_sidecar_client()
        active = client.active_feature()
        if active:
            threading.Thread(
                target=self._stop_local_plugin, args=(client, active),
                name=f"overview-stop-{active}", daemon=True,
            ).start()
        self.refresh()

    @staticmethod
    def _stop_local_plugin(client, feature: str) -> None:
        try:
            if feature == "soul":
                client.pause_soul()
            else:
                client.send_command(f"{feature}.stop")
        except Exception as exc:
            unified_log.emit(str(exc), level=logging.WARNING, source="总览", category="plugin")

    @staticmethod
    def _batch_queue(report: dict, remote: bool) -> list[_RunRow]:
        label = report.get("label")
        if label not in (data.DAILY_BATCH, data.WEEKLY_BATCH):
            return []
        already_done = set()
        if report.get("mode") == "仅执行今日未完成":
            batch = data.task_by_name(label)
            already_done = {child.key for child in data.batch_children(batch) if data.child_done(child)}
        return [
            _RunRow(row.get("name") or row["key"], _task_page(row["key"]), remote)
            for row in report.get("rows", ())
            if row.get("state") == run_report.WAIT
            and row.get("key") != report.get("current") and row["key"] not in already_done
        ]

    @staticmethod
    def _practice_queue(snapshot: dict, remote: bool) -> list[_RunRow]:
        return [
            _RunRow(str(job.get("skillName") or job.get("name") or f"技能 {job.get('kind', '')}"),
                    "skill_practice", remote)
            for job in _plugin_status(snapshot).get("queue") or snapshot.get("queue") or ()
            if isinstance(job, dict) and job.get("state", "pending") in ("pending", "queued", "waiting")
        ]

    def refresh(self) -> None:
        current = data.current_task()
        local_report = run_report.active() or {}
        remote = clone_flow.remote_task()
        remote_status = remote.status if remote else {}
        remote_report = remote_status.get("report") or {}
        running: list[_RunRow] = []
        queued: list[_RunRow] = []
        if local_report or (current is not None and not any(current is item for item in data.trigger_tasks())):
            from src.tasks.BaseBD2Task import task_info_snapshot

            name = local_report.get("label") or getattr(current, "name", "") or "日常任务"
            info = task_info_snapshot(current) if current is not None else {}
            stage = local_report.get("current") or info.get("当前阶段") or info.get("状态")
            running.append(_RunRow(name, _task_page(name, current), detail=str(stage or "视觉自动化执行中"),
                                   paused=bool(getattr(current, "paused", False))))
        queued.extend(self._batch_queue(local_report, False))
        local_pending = _local_pending(current)
        queued.extend(
            _RunRow(task.name, _task_page(task.name, task),
                    detail="等待自动登录完成" if getattr(task, "_start_after_login", False) else "")
            for task in local_pending
        )

        if remote is not None:
            name = remote_report.get("label") or remote.name
            row = _RunRow(name, _task_page(name), True, str(
                remote_report.get("current") or remote_status.get("stage") or "视觉自动化执行中"
            ), remote.paused)
            (queued if remote_status.get("visual_pending") else running).append(row)
            queued.extend(self._batch_queue(remote_report, True))
            queued.extend(_RunRow(name, _task_page(name), True) for name in remote_status.get("queued", ())
                          if name != row.title)

        remote_plugins = clone_flow.remote_sidecar_status() or {}
        pending_feature = remote_plugins.get("pending")
        if pending_feature in FEATURE_TITLES:
            queued.append(_RunRow(FEATURE_TITLES[pending_feature], _plugin_page(pending_feature),
                                  True, "等待自动登录完成"))

        job = None if clone_desktop.in_clone() else clone_desktop.read_job()
        if job:
            feature = (job.get("sidecar") or {}).get("feature")
            if feature in FEATURE_TITLES:
                queued.append(_RunRow(FEATURE_TITLES[feature], _plugin_page(feature), True))
            elif name := job.get("task"):
                queued.append(_RunRow(name, _task_page(name), True))

        client = get_sidecar_client()
        active = client.active_feature()
        remote_active = _remote_plugins(remote_plugins)
        connections = {}
        for key, title in FEATURE_TITLES.items():
            local = client.feature_snapshot(key)
            remote_snap = (remote_plugins.get("features") or {}).get(key) or {}
            for is_remote, snapshot, busy in (
                (False, local, active == key),
                (True, remote_snap, key in remote_active),
            ):
                status = _plugin_status(snapshot)
                if status.get("connected"):
                    connections[_plugin_page(key)] = ("分身已连接" if is_remote else "已连接", "done")
                if busy or _plugin_running(snapshot):
                    detail = status.get("message") or status.get("reason") or status.get("busyOp") or status.get("state")
                    running.append(_RunRow(title, _plugin_page(key), is_remote, str(detail or "扩展引擎运行中")))
                if key == "practice":
                    queued.extend(self._practice_queue(snapshot, is_remote))

        self._refresh_scheduler(running, queued, stop_enabled=bool(
            running or data.waiting_for_login() or local_pending
            or remote is not None or job or pending_feature or clone_flow.busy_in_clone()
        ))
        self._refresh_queue(running, queued)
        self._refresh_features(running, queued, connections)

    def _refresh_scheduler(self, running, queued, *, stop_enabled: bool) -> None:
        self.stop_button.setEnabled(stop_enabled)
        if running or queued:
            row = (running or queued)[0]
            state = ("桌面分身运行中" if running and row.remote and not row.paused
                     else row.state(queued=not running))
            set_pill(self.sched_pill, state, "warn" if row.paused or not running else "run")
            self.active_name.set_text(row.title)
            self.active_detail.set_text(row.detail or "等待启动")
            return

        set_pill(self.sched_pill, "待机", "")
        self.active_name.set_text("当前无运行中任务")
        window = data.game_window()
        self.active_detail.set_text(
            tf("已连接游戏 · {size}", size=window["size"] or "BrownDust II")
            if window["connected"] else "未连接游戏，启动视觉任务时会自动连接"
        )

    def _add_run_row(self, layout, row: _RunRow, label: str, state: str, button: str) -> None:
        widget = QWidget()
        line = hbox(widget, (0, 2, 0, 2), 6)
        line.addWidget(StateIcon(state, 11))
        body = vbox(None, (0, 0, 0, 0), 1)
        title = Text(row.title, "body", widget, elide=True)
        title.setToolTip(row.title)
        body.addWidget(title)
        body.addWidget(Text(label, "muted", widget))
        line.addLayout(body, 1)
        line.addWidget(Button(button, "flat", size="sm", parent=widget, on_click=lambda: self._go(row.page)))
        layout.addWidget(widget)

    def _refresh_queue(self, running, queued) -> None:
        view = tuple(running), tuple(queued)
        if view == self._queue_view:
            return
        self._queue_view = view
        clear_layout(self.queue_rows)
        self.queue_count.set_text(
            tf("进行中 {running} · 排队 {queued}", running=len(running), queued=len(queued))
            if running or queued else "空闲"
        )
        for row in running:
            self._add_run_row(self.queue_rows, row, row.state(), "run", "打开")
        for row in queued:
            self._add_run_row(self.queue_rows, row, row.state(queued=True), "off", "设置")
        if not running and not queued:
            self.queue_rows.addWidget(Text("当前无运行中或排队任务", "muted", wrap=True))

    def _refresh_features(self, running, queued, states) -> None:
        for row in queued:
            states[row.page] = (row.state(queued=True), "off")
        for row in sorted(running, key=lambda row: row.remote):
            states[row.page] = (row.state(), "run")
        if states == self._feature_view:
            return
        self._feature_view = states
        clear_layout(self.feature_rows)
        groups = {
            "专项玩法": [(key, title) for key, (title, _) in _SPECIAL.items()],
            "扩展插件": [(key, title) for key, title in FEATURE_TITLES.items() if key != "practice"],
        }
        for group, features in groups.items():
            self.feature_rows.addWidget(Text(group, "h3"))
            for key, title in features:
                label, tone = states.get(key, ("待机", "off"))
                self._add_run_row(self.feature_rows, _RunRow(title, key), label, tone, "打开")
