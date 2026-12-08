"""Shared cards and event handling for the native sidecar tools."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import QFrame, QGridLayout

from src.ui.shell import clone_flow
from src.ui.shell.page import Page, pill, set_pill
from src.ui.shell.widgets import Button, Card, Segmented, Select, Text, Toggle, hbox, t, tf, vbox
from src.utils import unified_log
from src.utils.sidecar_client import FEATURE_TITLES, SidecarClient, get_sidecar_client


class _Bridge(QObject):
    status_received = Signal(dict)
    exited = Signal(int)
    operation_finished = Signal(str, str)


class SidecarPage(Page):
    interval = 0

    def __init__(
        self,
        feature: str,
        object_name: str,
        title: str,
        subtitle: str,
        client: SidecarClient | None,
        root: Path | None,
        parent,
    ):
        super().__init__(object_name, title, subtitle, parent)
        self.feature = feature
        self.client = client if client is not None else get_sidecar_client(root)
        self._pending = ""
        self._rpc_error = ""
        self._last_log = ("", "")
        self._unsubscribe: Callable[[], None] | None = None
        self._current_status: dict = {}
        self._running = False
        self._remote_active = False
        self.clone_button: Button | None = None
        self._clone_timer: QTimer | None = None
        self._navigate: Callable[[str], None] | None = None
        self._configure_cb: Callable[[dict], object] | None = None
        self._values_cb: Callable[[], dict] | None = None
        self.metrics: dict[str, Text] = {}

        self.controls_card = Card(self.view)
        self.controls_layout = vbox(self.controls_card, (18, 16, 18, 16), 10)
        heading = hbox(spacing=8)
        heading.addWidget(Text("运行控制", "h2", self.controls_card), 1)
        self.overview_log_button = Button(
            "运行日志",
            "flat",
            "file-text",
            size="sm",
            parent=self.controls_card,
            on_click=self._open_overview_log,
        )
        self.overview_log_button.setToolTip(t("前往「总览」查看统一实时运行日志"))
        self.overview_log_button.hide()
        heading.addWidget(self.overview_log_button)
        self.state = pill("待机")
        heading.addWidget(self.state)
        self.controls_layout.addLayout(heading)
        self.summary = Text("", "body", self.controls_card, wrap=True)
        self.summary.hide()
        self.controls_layout.addWidget(self.summary)
        self.buttons = hbox(spacing=8)
        self.buttons.addStretch(1)
        self.controls_layout.addLayout(self.buttons)
        self.control_feedback = Text("", "bad", self.controls_card, wrap=True)
        self.control_feedback.hide()
        self.controls_layout.addWidget(self.control_feedback)
        self.body.addWidget(self.controls_card)

    def _control(
        self, label: str, name: str, callback: Callable, icon: str, kind: str = "secondary"
    ) -> Button:
        button = Button(
            label, kind, icon, parent=self.controls_card, on_click=lambda: self._run(name, callback)
        )
        self.buttons.insertWidget(self.buttons.count() - 1, button)
        return button

    def _add_clone_control(self, action: str = "start", payload: dict | None = None) -> Button:
        def start_in_clone():
            clone_flow.start_sidecar_in_clone(
                self.window(), self.feature, action, self._operation_payload(action, payload)
            )
            self._poll_remote_clone()

        button = Button(
            "桌面分身运行",
            "secondary",
            "monitor",
            parent=self.controls_card,
            on_click=start_in_clone,
        )
        button.setToolTip(
            t("在桌面分身中启动并运行此扩展功能，实时进度与操作会同步回主桌面窗口")
        )
        button.setVisible(clone_flow.available())
        self.buttons.insertWidget(self.buttons.count() - 1, button)
        self.clone_button = button
        return button

    def _build_metrics(self, title: str, labels: dict[str, str]) -> None:
        card = Card(self.view)
        layout = vbox(card, (18, 16, 18, 16), 12)
        layout.addWidget(Text(title, "h2", card))
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        for index, (key, label) in enumerate(labels.items()):
            row, column = divmod(index, 4)
            cell = QFrame(card)
            cell.setProperty("box", True)
            cell.setAttribute(Qt.WA_StyledBackground, True)
            cell_layout = vbox(cell, (12, 9, 12, 9), 3)
            cell_layout.addWidget(Text(label, "meta", cell, wrap=True))
            self.metrics[key] = Text("-", "h3", cell, wrap=True)
            cell_layout.addWidget(self.metrics[key])
            grid.addWidget(cell, row, column)
            grid.setColumnStretch(column, 1)
        layout.addLayout(grid)
        self.body.addWidget(card)

    def _build_settings_card(self, title: str) -> None:
        self.settings_card = Card(self.view)
        self.settings_layout = vbox(self.settings_card, (18, 16, 18, 16), 8)
        self.settings_layout.addWidget(Text(title, "h2", self.settings_card))
        self.body.addWidget(self.settings_card)

    def _segment(self, title: str, labels: dict[str, str], current: str) -> Segmented:
        labels = dict(labels)
        if current not in labels:
            labels[current] = current
        self.settings_layout.addWidget(Text(title, "body", self.settings_card))
        switch = Segmented(labels, current, self.settings_card, labels=labels)
        self.settings_layout.addWidget(switch, alignment=Qt.AlignLeft)
        return switch

    def _toggle(self, title: str, checked: bool) -> Toggle:
        row = hbox(spacing=8)
        row.addWidget(Text(title, "body", self.settings_card), 1)
        toggle = Toggle(checked, self.settings_card)
        toggle.setAccessibleName(t(title))
        row.addWidget(toggle)
        self.settings_layout.addLayout(row)
        return toggle

    def _settings_save(self, configure: Callable, values: Callable[[], dict]) -> None:
        self._configure_cb = configure
        self._values_cb = values

        def save():
            settings = values()
            self._run("settings", lambda: configure(settings))

        row = hbox(spacing=8)
        self.save_button = Button(
            "保存设置", icon_name="check", parent=self.settings_card, on_click=save
        )
        self.settings_feedback = Text("", "meta", self.settings_card, wrap=True)
        row.addWidget(self.save_button)
        row.addWidget(self.settings_feedback, 1)
        self.settings_layout.addSpacing(4)
        self.settings_layout.addLayout(row)

    def set_navigate(self, navigate: Callable[[str], None] | None) -> None:
        self._navigate = navigate
        self.overview_log_button.setVisible(callable(navigate))

    def _open_overview_log(self) -> None:
        if callable(self._navigate):
            self._navigate("overview")

    def _finish_setup(self) -> None:
        self.body.addStretch(1)

        self._bridge = _Bridge(self)
        self._bridge.status_received.connect(self._render_status, Qt.QueuedConnection)
        self._bridge.exited.connect(self._on_exit, Qt.QueuedConnection)
        self._bridge.operation_finished.connect(self._operation_finished, Qt.QueuedConnection)
        self._subscribe()
        self._clone_timer = QTimer(self)
        self._clone_timer.setInterval(1200)
        self._clone_timer.timeout.connect(self._poll_remote_clone)
        self._render_status(self.client.feature_snapshot(self.feature))

    def _poll_remote_clone(self) -> None:
        if not clone_flow.available():
            return
        remote = clone_flow.remote_sidecar_snapshot(self.feature)
        if remote is not None and isinstance(remote.get("status"), dict):
            status = remote["status"]
            remote_busy = bool(
                remote.get("running")
                or status.get("busy")
                or status.get("busyOp")
                or status.get("running")
            )
            if remote_busy or status.get("connected"):
                self._remote_active = True
                self._current_status = status
                self._running = remote_busy
                self._render_feature(status, remote_busy)
                return
        if self._remote_active:
            self._remote_active = False
            self._render_status(self.client.feature_snapshot(self.feature))

    def _subscribe(self) -> None:
        self._unsubscribe = self.client.subscribe(
            on_status=self._bridge.status_received.emit, on_exit=self._bridge.exited.emit
        )
        self.destroyed.connect(self._unsubscribe)

    def closeEvent(self, event):
        if self._clone_timer is not None:
            self._clone_timer.stop()
        if self._unsubscribe is not None:
            self.destroyed.disconnect(self._unsubscribe)
            self._unsubscribe()
            self._unsubscribe = None
        super().closeEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if self._unsubscribe is None:
            self._subscribe()
            self._render_status(self.client.feature_snapshot(self.feature))
        if self._clone_timer is not None and clone_flow.available():
            self._clone_timer.start()
            self._poll_remote_clone()

    def hideEvent(self, event):
        if self._clone_timer is not None:
            self._clone_timer.stop()
        super().hideEvent(event)

    def _operation_payload(self, action: str, payload: dict | None = None) -> dict:
        values = dict(payload or {})
        if action in clone_flow.SIDECAR_RUN_ACTIONS and self._values_cb is not None:
            values["settings"] = self._values_cb()
        return values

    def _run(self, name: str, operation: Callable[[], object]) -> None:
        if self._pending:
            return
        if name != "settings" and clone_flow.route_sidecar_operation(
            self.window(), self.feature, name, self._operation_payload(name)
        ):
            self._poll_remote_clone()
            return
        self._pending = name
        if name == "settings":
            self.settings_feedback.set_text("正在保存设置…")
        else:
            self._rpc_error = ""
        sync_settings: tuple[Callable[[dict], object], dict] | None = None
        if name in ("start", "optimize") and self._configure_cb is not None and self._values_cb is not None:
            sync_settings = (self._configure_cb, self._values_cb())
        self._render_feature(self._current_status, self._running)
        bridge = self._bridge

        def run():
            error = ""
            try:
                if sync_settings is not None:
                    configure, current_values = sync_settings
                    configure(current_values)
                operation()
            except Exception as exc:
                error = str(exc) or "操作失败，请重试"
            try:
                bridge.operation_finished.emit(name, error)
            except RuntimeError:
                pass  # The page can be removed while the command is in flight.

        threading.Thread(target=run, name=f"{self.feature}-{name}", daemon=True).start()
        if name in clone_flow.SIDECAR_RUN_ACTIONS:
            self._open_overview_log()

    @Slot(str, str)
    def _operation_finished(self, name: str, error: str) -> None:
        self._pending = ""
        if name == "settings":
            self.settings_feedback.set_text(
                tf("保存设置失败：{error}", error=t(error)) if error else "设置已保存"
            )
        else:
            self._rpc_error = error
        self._render_status(self.client.feature_snapshot(self.feature))

    @Slot(int)
    def _on_exit(self, code: int) -> None:
        if code and self._running:
            self._rpc_error = tf("扩展引擎异常退出（退出代码 {code}）", code=code)
        self._render_status(self.client.feature_snapshot(self.feature))

    @Slot(dict)
    def _render_status(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "ready":
            event = event.get(self.feature, {})
        elif kind not in (f"{self.feature}.state", f"{self.feature}.status"):
            return
        if "status" not in event:
            return
        status = self._current_status = event["status"]
        self._running = bool(
            event.get("running")
            or status.get("busy")
            or status.get("busyOp")
            or status.get("running")
        )
        self._render_feature(status, self._running)

    def _render_feature(self, status: dict, busy: bool) -> None:
        raise NotImplementedError

    def _present(self, label: str, tone: str, detail: str, error: str, action: str = "") -> None:
        set_pill(self.state, label, tone)
        self.summary.set_text(detail)
        self.summary.setVisible(bool(detail))
        error = self._rpc_error or error
        self.control_feedback.set_text(error)
        self.control_feedback.setVisible(bool(error))
        self.save_button.setEnabled(not self._pending)

        activity = " · ".join(dict.fromkeys(t(part) for part in (detail, action) if part))
        level, message = ("出错", t(error)) if error else ("信息", activity)
        if message and (level, message) != self._last_log:
            source = FEATURE_TITLES.get(self.feature, self.feature)
            lvl = logging.ERROR if level == "出错" else logging.INFO
            recent = unified_log.entries(category="plugin", limit=4)
            if not any(item.source == source and item.text == message for item in recent):
                unified_log.emit(message, level=lvl, source=source, category="plugin")
        self._last_log = level, message

    def _present_live(
        self,
        status: dict,
        busy: bool,
        running_label: str,
        stopping_label: str,
        stopped_label: str,
        action: str = "",
    ) -> str:
        connected = status.get("connected", False)
        reason = status.get("reason", "")
        error = status.get("error", "")
        label, tone = "未连接", ""
        if self._pending in ("connect", "start", "stop"):
            label = {"connect": "连接中", "start": "启动中", "stop": stopping_label}[
                self._pending
            ]
        elif error or self._rpc_error:
            label, tone = "操作失败", "bad"
        elif busy and status.get("running") is False:
            label = "启动中" if reason == "正在启动…" else "连接中"
        elif busy:
            label, tone = (f"分身·{running_label}" if self._remote_active else running_label), "ok"
        elif connected:
            label, tone = ("分身已连接" if self._remote_active else "已连接"), "ok"
        elif reason == "已停止":
            label = stopped_label
        self._present(label, tone, reason if reason != "等待连接" else "", error, action)
        idle = not (self._pending or busy)
        self.connect_button.setEnabled(idle)
        self.start_button.setEnabled(idle)
        if self.clone_button is not None:
            self.clone_button.setVisible(clone_flow.available())
            self.clone_button.setEnabled(idle and not clone_flow.busy_in_clone())
        self.stop_button.setEnabled(not self._pending and busy)
        return label

    def _set_metrics(self, values: dict) -> None:
        for key, value in values.items():
            self.metrics[key].set_text("-" if value in (None, "") else value)


def update_choices(
    select: Select, current: int, options: list[dict], empty_label: str | None = None
) -> None:
    choices = {0: t(empty_label)} if empty_label is not None else {}
    for option in options:
        option_id = option["id"]
        if option["unlocked"] or option_id == current:
            name = option["name"] or tf("编号 {id}", id=option_id)
            choices[option_id] = name if option["unlocked"] else tf("{name}（不可用）", name=name)
    choices.setdefault(current, tf("编号 {id}", id=current))
    select.set_options([(label, value) for value, label in choices.items()], current)
