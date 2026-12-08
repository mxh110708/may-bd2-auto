"""Native controls and live status for the optional Soul campaign."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import QApplication, QFrame, QGridLayout
from qfluentwidgets import MessageBox

from src.ui.shell import clone_flow
from src.ui.shell.page import Page
from src.ui.shell.widgets import (
    Button,
    Card,
    Segmented,
    Text,
    fmt_duration,
    hbox,
    set_prop,
    shell_buttons,
    t,
    tf,
    vbox,
)
from src.utils.sidecar_client import (
    SOLVER_CANDIDATE_OPTIONS,
    SidecarClient,
    get_sidecar_client,
    load_soul_settings,
)

_STATES = {
    "ready": ("待机", ""),
    "connecting": ("连接中", ""),
    "reconnecting": ("重连中", "warn"),
    "entering": ("进入关卡中", ""),
    "planning": ("规划中", ""),
    "applying": ("应用方案中", ""),
    "refreshing": ("刷新商店中", ""),
    "battling": ("战斗中", ""),
    "advancing": ("进入下一波", ""),
    "won": ("战斗胜利", "ok"),
    "lost": ("战斗失败", "warn"),
    "defeated": ("挑战失败", "warn"),
    "retrying": ("重试中", "warn"),
    "resumed": ("已恢复进度", "ok"),
    "pausing": ("暂停中", "warn"),
    "paused": ("已暂停", "warn"),
    "complete": ("已完成", "ok"),
    "error": ("出错", "bad"),
}
_PHASES = {"combinations": "筛选组合", "growth": "优化阵容", "verify": "验证方案"}
_METRICS = (
    ("dungeon", "当前关卡"),
    ("life", "生命"),
    ("coins", "金币"),
    ("completed", "已通关"),
    ("record", "胜 / 负"),
    ("win_rate", "预测胜率"),
    ("decision", "决策进度"),
    ("elapsed", "已用时间"),
)


class _Bridge(QObject):
    status_received = Signal(dict)
    exited = Signal(int)
    operation_finished = Signal(str, str)


class SoulPage(Page):
    interval = 0

    def __init__(self, client: SidecarClient | None = None, root: Path | None = None, parent=None):
        super().__init__(
            "shellSoul", "魂之盘", "五关自动规划与战斗辅助（由 .NET 8 扩展引擎驱动）", parent
        )
        self.client = client if client is not None else get_sidecar_client(root)
        self._pending = ""
        self._worker: threading.Thread | None = None
        self._state = "ready"
        self._running = False
        self._remote_active = False
        self._settings_dirty = False
        self._navigate: Callable[[str], None] | None = None
        self._build_controls()
        self._build_metrics()
        self._build_settings(load_soul_settings(root if root is not None else self.client.root))
        self.body.addStretch(1)

        bridge = self._bridge = _Bridge(self)
        bridge.status_received.connect(self._render_status, Qt.QueuedConnection)
        bridge.exited.connect(self._on_exit, Qt.QueuedConnection)
        bridge.operation_finished.connect(self._operation_finished, Qt.QueuedConnection)
        unsubscribe = self.client.subscribe(
            on_status=bridge.status_received.emit,
            on_exit=bridge.exited.emit,
        )
        self.destroyed.connect(unsubscribe)
        QApplication.instance().aboutToQuit.connect(self._finish_before_quit)
        self._clone_timer = QTimer(self)
        self._clone_timer.setInterval(1200)
        self._clone_timer.timeout.connect(self._poll_remote_clone)
        self._render_status(self.client.snapshot())

    def showEvent(self, event):
        super().showEvent(event)
        if clone_flow.available():
            self._clone_timer.start()
            self._poll_remote_clone()

    def hideEvent(self, event):
        self._clone_timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event):
        self._clone_timer.stop()
        super().closeEvent(event)

    def _poll_remote_clone(self) -> None:
        if not clone_flow.available():
            return
        remote = clone_flow.remote_sidecar_snapshot("soul")
        if remote is not None and isinstance(remote.get("status"), dict):
            remote_busy = bool(remote.get("running"))
            if remote_busy:
                self._remote_active = True
                self._render_status(remote)
                return
        if self._remote_active:
            self._remote_active = False
            self._render_status(self.client.snapshot())

    def _build_controls(self) -> None:
        card = Card(self.view)
        layout = vbox(card, (18, 16, 18, 16), 10)
        heading = hbox(spacing=8)
        heading.addWidget(Text("运行控制", "h2", card), 1)
        self.overview_log_button = Button(
            "运行日志",
            "flat",
            "file-text",
            size="sm",
            parent=card,
            on_click=self._open_overview_log,
        )
        self.overview_log_button.setToolTip(t("前往「总览」查看统一实时运行日志"))
        self.overview_log_button.hide()
        heading.addWidget(self.overview_log_button)
        self.state = Text("待机", "pill", card)
        heading.addWidget(self.state)
        layout.addLayout(heading)

        self.summary = Text("", "body", card, wrap=True)
        self.summary.hide()
        layout.addWidget(self.summary)
        controls = hbox(spacing=8)
        self.resume_button = Button(
            "继续当前进度", "primary", "play", parent=card, on_click=self._resume
        )
        self.clone_button = Button(
            "桌面分身运行",
            "secondary",
            "monitor",
            parent=card,
            on_click=self._start_in_clone,
        )
        self.clone_button.setToolTip(
            t("在桌面分身中启动并运行魂之盘，实时战况与暂停操作会同步回主桌面窗口")
        )
        self.clone_button.setVisible(clone_flow.available())
        self.restart_button = Button(
            "重新开始五关", icon_name="rotate-ccw", parent=card, on_click=self._restart
        )
        self.pause_button = Button("暂停", icon_name="pause", parent=card, on_click=self._pause)
        for button in (self.resume_button, self.clone_button, self.restart_button, self.pause_button):
            controls.addWidget(button)
        controls.addStretch(1)
        layout.addLayout(controls)
        self.control_feedback = Text("", "body", card, wrap=True)
        self.control_feedback.hide()
        layout.addWidget(self.control_feedback)
        self.body.addWidget(card)

    def _build_metrics(self) -> None:
        card = Card(self.view)
        layout = vbox(card, (18, 16, 18, 16), 12)
        layout.addWidget(Text("实时战况", "h2", card))
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        self.metrics: dict[str, Text] = {}
        for index, (key, label) in enumerate(_METRICS):
            row, column = divmod(index, 4)
            cell = QFrame(card)
            cell.setProperty("box", True)
            cell.setAttribute(Qt.WA_StyledBackground, True)
            cell_layout = vbox(cell, (12, 9, 12, 9), 3)
            cell_layout.addWidget(Text(label, "meta", cell))
            value = self.metrics[key] = Text("-", "h3", cell, wrap=True)
            cell_layout.addWidget(value)
            grid.addWidget(cell, row, column)
            grid.setColumnStretch(column, 1)
        layout.addLayout(grid)
        self.body.addWidget(card)

    def _build_settings(self, settings: dict) -> None:
        card = Card(self.view)
        layout = vbox(card, (18, 16, 18, 16), 8)
        layout.addWidget(Text("求解器设置", "h2", card))
        layout.addWidget(
            Text("修改保存在本地，插件空闲时不会启动后台进程。", "meta", card, wrap=True)
        )
        levels = {"1": "省电（1 线程）", "2": "均衡（2 线程）", "3": "全速（3 线程）"}
        self.worker_limit = Segmented(levels, str(settings["workerLimit"]), card, labels=levels)
        self.worker_limit.changed.connect(self._mark_settings_dirty)
        layout.addWidget(Text("并发线程 / 性能档位", "body", card))
        layout.addWidget(self.worker_limit, alignment=Qt.AlignLeft)
        layout.addSpacing(2)
        layout.addWidget(Text("每关候选方案数", "body", card))

        options = [str(value) for value in SOLVER_CANDIDATE_OPTIONS]
        chapters = QGridLayout()
        chapters.setHorizontalSpacing(12)
        chapters.setVerticalSpacing(5)
        chapters.setColumnStretch(2, 1)
        self.chapter_candidates: list[Segmented] = []
        for index, value in enumerate(settings["chapterCandidates"]):
            switch = Segmented(options, str(value), card)
            switch.changed.connect(self._mark_settings_dirty)
            self.chapter_candidates.append(switch)
            chapters.addWidget(Text(tf("第 {n} 关", n=index + 1), "meta", card), index, 0)
            chapters.addWidget(switch, index, 1, Qt.AlignLeft)
        layout.addLayout(chapters)

        actions = hbox(spacing=8)
        self.save_button = Button(
            "保存设置", icon_name="check", parent=card, on_click=self._save_settings
        )
        self.settings_feedback = Text("", "meta", card, wrap=True)
        actions.addWidget(self.save_button)
        actions.addWidget(self.settings_feedback, 1)
        layout.addLayout(actions)
        self.body.addWidget(card)

    def set_navigate(self, navigate: Callable[[str], None] | None) -> None:
        self._navigate = navigate
        self.overview_log_button.setVisible(callable(navigate))

    def _open_overview_log(self) -> None:
        if callable(self._navigate):
            self._navigate("overview")

    @Slot(dict)
    def _render_status(self, event: dict) -> None:
        status = event["status"]
        self._state = status.get("state", "ready")
        self._running = event.get("running", False)
        player = status.get("player", "")
        message = status.get("message", "")
        summary = " · ".join(
            part for part in (tf("玩家：{name}", name=player) if player else "", t(message)) if part
        )
        self.summary.set_text(summary)
        self.summary.setVisible(bool(summary))

        dungeon = status.get("dungeon")
        wave = status.get("wave")
        total = status.get("waveCount")
        location = tf("关卡 {dungeon}", dungeon=dungeon) if dungeon else "-"
        if dungeon and wave and total:
            location = tf(
                "关卡 {dungeon} · {wave}/{total} 波", dungeon=dungeon, wave=wave, total=total
            )
        rate = status.get("simulatedWinRate")
        phase = status.get("decisionPhase", "")
        evaluated = status.get("evaluatedPlans", 0)
        target = status.get("candidateTarget", 0)
        decision = t(_PHASES.get(phase, phase))
        if target:
            progress = f"{evaluated}/{target}"
            decision = f"{decision} · {progress}" if decision else progress
        values = {
            "dungeon": location,
            "life": status.get("life", "-") if dungeon else "-",
            "coins": status.get("coins", "-") if dungeon else "-",
            "completed": f"{status.get('completed', 0)}/5",
            "record": f"{status.get('wins', 0)} / {status.get('losses', 0)}",
            "win_rate": f"{rate:.1%}" if isinstance(rate, (int, float)) else "-",
            "decision": decision or "-",
            "elapsed": fmt_duration(status.get("seconds")),
        }
        for key, value in values.items():
            self.metrics[key].set_text(value)
        self._update_controls()

    def _update_controls(self) -> None:
        state = self._state
        if self._pending == "start" and not self._running and state == "ready":
            state = "connecting"
        elif self._running and state == "paused":
            state = "pausing"
        label, tone = _STATES.get(state, _STATES["ready"])
        if self._remote_active and self._running:
            label = f"分身·{label}"
        self.state.set_text(label)
        set_prop(self.state, "tone", tone)
        idle = not self._pending
        self.resume_button.setEnabled(idle and not self._running)
        self.clone_button.setVisible(clone_flow.available())
        self.clone_button.setEnabled(idle and not self._running and not clone_flow.busy_in_clone())
        self.restart_button.setEnabled(idle and not self._running)
        self.pause_button.setEnabled(idle and self._running and state != "pausing")
        self.save_button.setEnabled(idle)

    def _mark_settings_dirty(self, *_args) -> None:
        self._settings_dirty = True

    def _current_solver_settings(self) -> tuple[int, list[int]]:
        workers = int(self.worker_limit.value())
        candidates = [int(switch.value()) for switch in self.chapter_candidates]
        return workers, candidates

    def _sync_settings_before_start(self) -> None:
        if not self._settings_dirty:
            return
        workers, candidates = self._current_solver_settings()
        self.client.configure_soul(workers, candidates)
        self._settings_dirty = False

    def _clear_metrics_for_restart(self) -> None:
        for key, value in {
            "dungeon": "-",
            "life": "-",
            "coins": "-",
            "completed": "0/5",
            "record": "0 / 0",
            "win_rate": "-",
            "decision": "-",
            "elapsed": "-",
        }.items():
            self.metrics[key].set_text(value)

    def _resume(self) -> None:
        dirty = self._settings_dirty
        settings = self._current_solver_settings() if dirty else None

        def op():
            if settings is not None:
                self.client.configure_soul(*settings)
                self._settings_dirty = False
            return self.client.start_soul()

        self._run("start", op)

    def _start_in_clone(self) -> None:
        self._sync_settings_before_start()
        clone_flow.start_sidecar_in_clone(self.window(), "soul", "start", {"resume": True})
        self._poll_remote_clone()
        self._open_overview_log()

    def _restart(self) -> None:
        box = MessageBox(
            t("重新开始五关"), t("确定放弃当前进度，从第一关重新开始吗？"), self.window()
        )
        box.yesButton.setText(t("重新开始"))
        box.cancelButton.setText(t("取消"))
        shell_buttons(box)
        if box.exec():
            dirty = self._settings_dirty
            settings = self._current_solver_settings() if dirty else None
            self._clear_metrics_for_restart()

            def op():
                if settings is not None:
                    self.client.configure_soul(*settings)
                    self._settings_dirty = False
                return self.client.start_soul(resume=False)

            self._run("start", op)

    def _pause(self) -> None:
        if self._remote_active:
            clone_flow.send_sidecar_in_clone("soul", "pause")
            self._poll_remote_clone()
            return
        self._run("pause", self.client.pause_soul)

    def _save_settings(self) -> None:
        workers, candidates = self._current_solver_settings()

        def op():
            result = self.client.configure_soul(workers, candidates)
            self._settings_dirty = False
            return result

        self._run("settings", op)

    def _run(self, name: str, operation: Callable[[], object]) -> None:
        if self._pending:
            return
        self._pending = name
        if name == "settings":
            self.settings_feedback.set_text("正在保存设置…")
        else:
            self.control_feedback.hide()
        self._update_controls()
        bridge = self._bridge

        def run():
            error = ""
            try:
                operation()
            except Exception as exc:
                error = str(exc) or type(exc).__name__
            try:
                bridge.operation_finished.emit(name, error)
            except RuntimeError:
                pass  # The plugin page was removed during the operation.

        self._worker = threading.Thread(target=run, name=f"soul-{name}", daemon=True)
        self._worker.start()

    @Slot(str, str)
    def _operation_finished(self, name: str, error: str) -> None:
        self._pending = ""
        self._worker = None
        self._render_status(self.client.snapshot())
        if name == "settings":
            feedback = tf("保存设置失败：{error}", error=t(error)) if error else "设置已保存"
            self.settings_feedback.set_text(feedback)
        elif error:
            self.control_feedback.set_text(error)
            self.control_feedback.show()
        elif name == "start":
            self._open_overview_log()

    @Slot()
    def _finish_before_quit(self) -> None:
        if self._worker is not None:
            self._worker.join()
            self.client.shutdown()

    @Slot(int)
    def _on_exit(self, code: int) -> None:
        self._render_status(self.client.snapshot())
