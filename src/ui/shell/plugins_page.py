"""Manage the optional .NET extension and per-plugin feature selection."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal, Slot
from PySide6.QtWidgets import QApplication, QFileDialog
from qfluentwidgets import MessageBox

from src.ui.shell.page import Page, pill, set_pill
from src.ui.shell.widgets import (
    Alert,
    Bar,
    Button,
    Card,
    CheckBox,
    IconTile,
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

    def __init__(self, root: Path | None, selected_features: Sequence[str] | None = None):
        super().__init__(QApplication.instance())
        self.root = root
        self.selected_features = list(selected_features) if selected_features is not None else None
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
            kwargs = dict(
                root=self.root,
                progress_cb=self.progress.emit,
                status_cb=self.status.emit,
                cancel_event=self.cancel_event,
                stop_cb=stop_before_install,
            )
            all_keys = [f.key for f in plugin_manager.get_plugin_spec(PLUGIN_ID).features]
            if self.selected_features is not None and list(self.selected_features) != all_keys:
                kwargs["selected_features"] = self.selected_features
            plugin_manager.download_and_install_plugin(PLUGIN_ID, **kwargs)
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
            "shellPlugins", "扩展插件", "按需勾选安装与启停扩展功能，未选中功能不会激活", parent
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

        # Card 1: Shared .NET 8 Runtime status & lifecycle
        card = Card(self.view)
        layout = vbox(card, (18, 16, 18, 16), 10)
        heading = hbox(spacing=8)
        heading.addWidget(Text(spec.name, "h2", card), 1)
        self.status_badge = Text("", "pill", card)
        self.version = Text("", "meta", card)
        heading.addWidget(self.status_badge)
        heading.addWidget(self.version)
        layout.addLayout(heading)
        layout.addWidget(
            Text(
                "5 个扩展功能共享同一份独立 .NET 8 运行时（避免重复下载），下方可按需勾选安装或单独启停。",
                "meta",
                card,
                wrap=True,
            )
        )
        self.error_text = Text("", "meta", card, wrap=True)
        self.error_text.hide()
        layout.addWidget(self.error_text)

        controls = hbox(spacing=8)
        self.online_button = Button(
            "安装所选插件", "primary", "download", parent=card, on_click=self._start_download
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
        controls.addWidget(Text("总开关", "body", card))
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

        # Card 2: Per-plugin feature selection (pre-install checkboxes + post-install toggles)
        features_card = Card(self.view)
        features_layout = vbox(features_card, (18, 16, 18, 16), 10)
        f_head = hbox(spacing=8)
        f_head.addWidget(Text("可选插件", "h2", features_card), 1)
        self.select_all_button = Button(
            "全选", "ghost", size="sm", parent=features_card, on_click=lambda: self._select_all(True)
        )
        self.clear_all_button = Button(
            "清空", "ghost", size="sm", parent=features_card, on_click=lambda: self._select_all(False)
        )
        f_head.addWidget(self.select_all_button)
        f_head.addWidget(self.clear_all_button)
        features_layout.addLayout(f_head)
        self.features_hint = Text("", "muted", features_card, wrap=True)
        features_layout.addWidget(self.features_hint)

        self.feature_checks: dict[str, CheckBox] = {}
        self.feature_toggles: dict[str, Toggle] = {}
        self.feature_pills: dict[str, Text] = {}
        for index, feature in enumerate(spec.features):
            if index > 0:
                features_layout.addWidget(Separator(features_card))
            row = hbox(spacing=10)
            check = CheckBox("", True, features_card)
            check.setFixedSize(26, 26)
            check.setAccessibleName(t(feature.title))
            check.toggled.connect(self._selection_changed)
            self.feature_checks[feature.key] = check
            row.addWidget(check, 0, Qt.AlignVCenter)
            row.addWidget(IconTile(feature.icon, 32, 17, parent=features_card), 0, Qt.AlignVCenter)
            info = vbox(None, (0, 0, 0, 0), 2)
            info.addWidget(Text(feature.title, "h3", features_card))
            info.addWidget(Text(feature.description, "muted", features_card, wrap=True))
            row.addLayout(info, 1)
            state_pill = pill("未安装")
            self.feature_pills[feature.key] = state_pill
            row.addWidget(state_pill, 0, Qt.AlignVCenter)
            toggle = Toggle(False, features_card)
            toggle.setAccessibleName(t(feature.title))
            toggle.toggled.connect(lambda on, k=feature.key: self._set_feature_enabled(k, on))
            self.feature_toggles[feature.key] = toggle
            row.addWidget(toggle, 0, Qt.AlignVCenter)
            features_layout.addLayout(row)

        self.body.addWidget(features_card)
        self.body.addStretch(1)
        self.refresh()

    def selected_install_features(self) -> list[str]:
        return [key for key, box in self.feature_checks.items() if box.isChecked()]

    def _select_all(self, checked: bool) -> None:
        for box in self.feature_checks.values():
            box.set_checked_quietly(checked)
        self.refresh()

    def _selection_changed(self, _checked: bool) -> None:
        self.refresh()

    def refresh(self) -> None:
        status = plugin_manager.inspect_plugin(PLUGIN_ID, self.root)
        enabled_keys = set(plugin_manager.enabled_feature_keys(PLUGIN_ID, self.root))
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

        idle = self._download is None
        picked = self.selected_install_features()
        if status.installed:
            self.online_button.setText(t("检查更新"))
            self.online_button.setEnabled(idle)
            self.local_button.setEnabled(idle)
            self.features_hint.set_text("可随时单独开启或关闭任意插件，关闭后将立即从首页与工具箱隐藏。")
        else:
            self.online_button.setText(
                tf("安装所选插件 ({n})", n=len(picked)) if picked else t("请先勾选插件")
            )
            self.online_button.setEnabled(idle and bool(picked))
            self.local_button.setEnabled(idle and bool(picked))
            self.features_hint.set_text("安装前请勾选需要的功能，未勾选的插件不会激活或显示在界面中。")

        self.select_all_button.setVisible(not status.installed)
        self.clear_all_button.setVisible(not status.installed)
        self.select_all_button.setEnabled(idle)
        self.clear_all_button.setEnabled(idle)

        for key, check in self.feature_checks.items():
            check.setVisible(not status.installed)
            check.setEnabled(idle)
            toggle = self.feature_toggles[key]
            toggle.setVisible(status.installed)
            toggle.setEnabled(idle and status.installed and status.healthy and status.enabled)
            is_on = status.installed and status.healthy and status.enabled and key in enabled_keys
            toggle.set_checked_quietly(key in enabled_keys and status.installed and status.healthy)
            state_pill = self.feature_pills[key]
            if not status.installed:
                set_pill(state_pill, "已选" if check.isChecked() else "未选", "ok" if check.isChecked() else None)
            elif not status.healthy:
                set_pill(state_pill, "异常", "warn")
            elif is_on:
                set_pill(state_pill, "已启用", "ok")
            else:
                set_pill(state_pill, "未启用")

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
        status = plugin_manager.inspect_plugin(PLUGIN_ID, self.root)
        selected = None if status.installed else self.selected_install_features()
        if selected is not None and not selected:
            self._show_feedback("请至少勾选一个插件后再安装。")
            return
        worker = self._download = _Download(self.root, selected_features=selected)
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
        status = plugin_manager.inspect_plugin(PLUGIN_ID, self.root)
        selected = None if status.installed else self.selected_install_features()
        if selected is not None and not selected:
            self._show_feedback("请至少勾选一个插件后再安装。")
            return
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
                    selected_features=selected,
                ),
                "插件安装完成",
            )

    def _set_feature_enabled(self, feature_key: str, enabled: bool) -> None:
        if not enabled:
            plugin_manager.stop_sidecar_if_loaded()
        self._change_plugin(
            lambda: plugin_manager.set_feature_enabled(PLUGIN_ID, feature_key, enabled, self.root),
            "已启用插件功能" if enabled else "已关闭插件功能",
        )
        if not enabled and not plugin_manager.enabled_feature_keys(PLUGIN_ID, self.root):
            box = MessageBox(
                t("全部插件已关闭"),
                t("已关闭所有扩展插件，是否同时卸载共享 .NET 8 运行时以释放磁盘空间？"),
                self.window(),
            )
            box.yesButton.setText(t("卸载运行时"))
            box.cancelButton.setText(t("仅保持关闭"))
            shell_buttons(box)
            if box.exec():
                self._change_plugin(
                    lambda: plugin_manager.uninstall_plugin(PLUGIN_ID, self.root), "插件已卸载"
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
