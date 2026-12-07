"""Manage the optional .NET extension from the native shell."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal, Slot
from PySide6.QtWidgets import QApplication, QFileDialog
from qfluentwidgets import MessageBox

from src.ui.shell.page import Page
from src.ui.shell.widgets import (
    Alert,
    Bar,
    Button,
    Card,
    Separator,
    Text,
    Toggle,
    hbox,
    set_prop,
    shell_buttons,
    t,
    tf,
    vbox,
)
from src.utils import plugin_manager, portable_updater

logger = logging.getLogger(__name__)
PLUGIN_ID = plugin_manager.DOTNET_SIDECAR_ID


class _Download(QThread):
    progress = Signal(object, object)
    status = Signal(str)

    def __init__(self, root: Path | None):
        super().__init__(QApplication.instance())
        self.root = root
        self.cancel_event = threading.Event()
        self.error: Exception | None = None

    @Slot()
    def cancel(self) -> None:
        self.cancel_event.set()

    @Slot()
    def stop(self) -> None:
        self.cancel()
        self.wait()

    def run(self) -> None:
        def stop_before_install():
            if self.cancel_event.is_set():
                raise portable_updater.UpdateCancelledError("已取消下载插件。")
            plugin_manager.stop_sidecar_if_loaded()

        try:
            plugin_manager.download_and_install_plugin(
                PLUGIN_ID,
                root=self.root,
                progress_cb=self.progress.emit,
                status_cb=self.status.emit,
                cancel_event=self.cancel_event,
                stop_cb=stop_before_install,
            )
        except Exception as exc:
            self.error = exc


class PluginsPage(Page):
    interval = 0

    def __init__(
        self,
        on_plugins_changed: Callable[[], None] | None = None,
        root: Path | None = None,
        parent=None,
    ):
        super().__init__(
            "shellPlugins", "扩展插件", "按需安装可选扩展，日常主程序保持纯净无注入", parent
        )
        self.root = root
        self.on_plugins_changed = on_plugins_changed
        self._download: _Download | None = None
        spec = plugin_manager.get_plugin_spec(PLUGIN_ID)

        alert = Alert("warn", self.view)
        alert_layout = vbox(alert, (16, 12, 16, 12), 4)
        alert_layout.addWidget(Text("风险与隔离说明", "h3", alert))
        alert_layout.addWidget(Text(spec.risk_notice, "body", alert, wrap=True))
        self.body.addWidget(alert)

        card = Card(self.view)
        layout = vbox(card, (18, 16, 18, 16), 10)
        heading = hbox(spacing=8)
        heading.addWidget(Text(spec.name, "h2", card), 1)
        self.status_badge = Text("", "pill", card)
        self.version = Text("", "meta", card)
        heading.addWidget(self.status_badge)
        heading.addWidget(self.version)
        layout.addLayout(heading)
        layout.addWidget(Text(spec.summary, "meta", card, wrap=True))
        for feature in spec.features:
            layout.addWidget(
                Text(
                    tf(
                        "{name}：{description}",
                        name=t(feature.title),
                        description=t(feature.description),
                    ),
                    "body",
                    card,
                    wrap=True,
                )
            )
        self.error_text = Text("", "meta", card, wrap=True)
        self.error_text.hide()
        layout.addWidget(self.error_text)

        controls = hbox(spacing=8)
        self.online_button = Button(
            "在线安装", "primary", "download", parent=card, on_click=self._start_download
        )
        self.local_button = Button(
            "从本地压缩包安装", icon_name="folder-open", parent=card, on_click=self._install_local
        )
        self.enabled_toggle = Toggle(parent=card)
        self.enabled_toggle.setAccessibleName(t("启用"))
        self.enabled_toggle.toggled.connect(self._set_enabled)
        self.uninstall_button = Button(
            "卸载插件", icon_name="trash-2", parent=card, on_click=self._uninstall
        )
        controls.addWidget(self.online_button)
        controls.addWidget(self.local_button)
        controls.addStretch(1)
        controls.addWidget(Text("启用", "body", card))
        controls.addWidget(self.enabled_toggle)
        controls.addWidget(self.uninstall_button)
        layout.addLayout(controls)

        layout.addWidget(Separator(card))
        auto_row = hbox(None, (0, 2, 0, 2), 12)
        auto_texts = vbox(None, (0, 0, 0, 0), 2)
        auto_texts.addWidget(Text("自动更新插件", "sub", card))
        auto_texts.addWidget(
            Text(
                "开启后主程序检测更新发现插件新版本且插件空闲时，后台自动下载并更新",
                "muted",
                card,
                wrap=True,
            )
        )
        auto_row.addLayout(auto_texts, 1)
        self.auto_update_toggle = Toggle(parent=card)
        self.auto_update_toggle.setAccessibleName(t("自动更新插件"))
        self.auto_update_toggle.toggled.connect(self._set_auto_update)
        auto_row.addWidget(self.auto_update_toggle, 0, Qt.AlignVCenter)
        layout.addLayout(auto_row)

        progress_row = hbox(spacing=8)
        self.progress_bar = Bar(card)
        self.cancel_button = Button("取消", size="sm", parent=card, on_click=self._cancel_download)
        progress_row.addWidget(self.progress_bar, 1)
        progress_row.addWidget(self.cancel_button)
        layout.addLayout(progress_row)
        self.feedback = Text("", "meta", card, wrap=True)
        layout.addWidget(self.feedback)
        self._feedback_timer = QTimer(self, singleShot=True, interval=8000)
        self._feedback_timer.timeout.connect(self.feedback.hide)
        self.feedback.hide()
        self.body.addWidget(card)
        self.body.addStretch(1)
        self.refresh()

    def refresh(self) -> None:
        status = plugin_manager.inspect_plugin(PLUGIN_ID, self.root)
        if not status.installed:
            label, tone = "未安装", ""
        elif not status.healthy:
            label, tone = "文件异常", "bad"
        elif status.enabled:
            label, tone = "已启用", "ok"
        else:
            label, tone = "已停用", ""
        self.status_badge.set_text(label)
        set_prop(self.status_badge, "tone", tone)
        self.status_badge.setToolTip(t(status.error))
        self.error_text.set_text(status.error)
        self.error_text.setVisible(bool(status.error))
        version = status.version if status.version != "unknown" else ""
        self.version.set_text(f"v{version.lstrip('v')}" if version else "")
        self.version.setVisible(bool(version))
        self.online_button.setText(t("检查更新" if status.installed else "在线安装"))
        idle = self._download is None
        self.online_button.setEnabled(idle)
        self.local_button.setEnabled(idle)
        self.enabled_toggle.setEnabled(idle and status.installed and status.healthy)
        self.enabled_toggle.set_checked_quietly(status.enabled and status.healthy)
        self.auto_update_toggle.setEnabled(idle and status.installed and status.healthy)
        self.auto_update_toggle.set_checked_quietly(status.auto_update and status.healthy)
        self.uninstall_button.setEnabled(idle and status.installed)
        self.progress_bar.setVisible(not idle)
        self.cancel_button.setVisible(not idle)

    @Slot(str)
    def _show_feedback(self, message: str) -> None:
        self._feedback_timer.stop()
        self.feedback.set_text(message)
        self.feedback.show()
        if self._download is None:
            self._feedback_timer.start()

    def _changed(self) -> None:
        self.refresh()
        if self.on_plugins_changed is not None:
            self.on_plugins_changed()

    def _start_download(self) -> None:
        if self._download is not None:
            return
        worker = self._download = _Download(self.root)
        worker.progress.connect(self._update_progress)
        worker.status.connect(self._show_feedback)
        worker.finished.connect(self._download_finished)
        worker.finished.connect(worker.deleteLater)
        self.destroyed.connect(worker.cancel)
        QApplication.instance().aboutToQuit.connect(worker.stop)
        self.progress_bar.set_value(0)
        self.cancel_button.setEnabled(True)
        self.refresh()
        self._show_feedback("正在检查插件版本…")
        worker.start()

    @Slot(object, object)
    def _update_progress(self, done: int, total: int) -> None:
        if total > 0:
            self.progress_bar.set_value(done / total)

    def _cancel_download(self) -> None:
        if self._download is not None:
            self._download.cancel()
            self.cancel_button.setEnabled(False)
            self._show_feedback("正在取消下载…")

    @Slot()
    def _download_finished(self) -> None:
        error = self._download.error
        self._download = None
        if error is None:
            self._changed()
            self._show_feedback("插件安装完成")
        else:
            self.refresh()
            if isinstance(error, portable_updater.UpdateCancelledError):
                self._show_feedback("已取消下载插件。")
            else:
                self._show_feedback(tf("插件操作失败：{error}", error=t(str(error))))

    def _install_local(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, t("从本地压缩包安装"), "", t("ZIP 压缩包 (*.zip)")
        )
        if path:
            self._change_plugin(
                lambda: plugin_manager.install_from_zip(
                    PLUGIN_ID,
                    Path(path),
                    root=self.root,
                    stop_cb=plugin_manager.stop_sidecar_if_loaded,
                ),
                "插件安装完成",
            )

    def _set_enabled(self, enabled: bool) -> None:
        self._change_plugin(
            lambda: plugin_manager.set_plugin_enabled(PLUGIN_ID, enabled, self.root),
            "已启用" if enabled else "已停用",
        )
        if not enabled and not self.enabled_toggle.isChecked():
            plugin_manager.stop_sidecar_if_loaded()

    def _set_auto_update(self, enabled: bool) -> None:
        self._change_plugin(
            lambda: plugin_manager.set_plugin_auto_update(PLUGIN_ID, enabled, self.root),
            "已开启插件自动更新" if enabled else "已关闭插件自动更新",
        )

    def _uninstall(self) -> None:
        box = MessageBox(
            t("卸载插件"), t("确定卸载增强扩展引擎并移除其全部 .NET 文件吗？"), self.window()
        )
        box.yesButton.setText(t("卸载插件"))
        box.cancelButton.setText(t("取消"))
        shell_buttons(box)
        if box.exec():
            self._change_plugin(
                lambda: plugin_manager.uninstall_plugin(PLUGIN_ID, self.root), "插件已卸载"
            )

    def _change_plugin(self, operation: Callable[[], object], success: str) -> None:
        try:
            operation()
            self._changed()
        except Exception as exc:
            logger.exception("Plugin operation failed")
            self.refresh()
            self._show_feedback(tf("插件操作失败：{error}", error=t(str(exc))))
        else:
            self._show_feedback(success)

    def closeEvent(self, event):
        self._cancel_download()
        super().closeEvent(event)
