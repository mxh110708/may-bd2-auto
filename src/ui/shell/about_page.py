"""版本与更新：主程序与扩展插件统一在线更新、网络代理与项目信息。"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from pathlib import Path

from ok import Logger
from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

from src.ui.shell.page import Page, pill, set_pill
from src.ui.shell.progress_button import ProgressButton
from src.ui.shell.widgets import (
    Bar,
    Button,
    Card,
    IconLabel,
    IconTile,
    Picture,
    Segmented,
    Separator,
    Text,
    Toggle,
    hbox,
    set_prop,
    t,
    tf,
    vbox,
)
from src.utils import plugin_manager, portable_updater

logger = Logger.get_logger(__name__)

ICON_FILE = Path(__file__).resolve().parents[3] / "icons" / "icon.png"

# The public repository; empty hides the GitHub row.
PROJECT_URL = "https://github.com/mxh110708/may-bd2-auto"

NOTICE = (
    "本工具免费、开源，不收取任何费用。",
    "非游戏官方工具，与游戏开发商及发行商无关。",
    "自动化操作存在账号风险，请充分了解后自行决定是否使用。",
)


def open_url(url: str) -> None:
    QDesktopServices.openUrl(QUrl(url))


def _in_clone_session() -> bool:
    try:
        from src.utils.clone_desktop import in_clone

        return bool(in_clone())
    except Exception:
        return False


_format_transfer_size = portable_updater.format_transfer_size


class LinkRow(QWidget):
    """Icon, title, one line, and an arrow."""

    def __init__(self, icon_name: str, title: str, sub: str, url: str, parent=None):
        super().__init__(parent)
        self.url = url
        layout = hbox(self, (2, 8, 2, 8), 12)
        tile = IconTile(icon_name, 30, 15)
        tile.follow_hover(self)
        layout.addWidget(tile)
        texts = vbox(None, (0, 0, 0, 0), 1)
        texts.addWidget(Text(title, "h3"))
        texts.addWidget(Text(sub, "muted", wrap=True))
        layout.addLayout(texts, 1)
        layout.addWidget(IconLabel("chevron-right", 16, "ink3"))
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(url)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            open_url(self.url)
        super().mouseReleaseEvent(event)


class PortableUpdaterPanel(Card):
    """Portable updater controls with proxy settings and download progress."""

    check_started = Signal()
    check_finished = Signal(dict)
    plugin_check_finished = Signal(dict)
    check_failed = Signal(str)
    download_status = Signal(str)
    download_progress = Signal(int, int)
    update_staged = Signal(str)
    update_failed = Signal(str)

    PROXY_OPTIONS = (
        ("system", "系统代理"),
        ("manual", "手动代理"),
        ("direct", "直连"),
    )

    def __init__(
        self, app_dir: Path | None = None, parent=None, *, plugin_root: Path | None = None,
    ):
        super().__init__(parent)
        self._plugin_root = plugin_root
        self._app_dir = app_dir
        self._cfg = portable_updater.load_updater_config(self._app_dir)
        self._checking = False
        self._updating = False
        self._last_result: dict | None = None
        self._download_status_text = ""

        root = vbox(self, (20, 16, 20, 16), 10)

        # Proxy controls row
        proxy_row = hbox(None, (0, 0, 0, 0), 10)
        proxy_row.addWidget(Text("网络代理", "sub"), 0, Qt.AlignVCenter)
        self.proxy_mode = Segmented(
            [key for key, _label in self.PROXY_OPTIONS],
            self._cfg["proxy_mode"],
            labels={key: label for key, label in self.PROXY_OPTIONS},
        )
        self.proxy_mode.changed.connect(self._on_proxy_mode_changed)
        proxy_row.addWidget(self.proxy_mode, 0, Qt.AlignVCenter)

        self.proxy_input = QLineEdit(self)
        self.proxy_input.setObjectName("updaterProxyInput")
        self.proxy_input.setPlaceholderText(t("例如 http://127.0.0.1:7890"))
        self.proxy_input.setText(self._cfg["proxy_url"])
        self.proxy_input.setMinimumWidth(220)
        self.proxy_input.editingFinished.connect(self._on_proxy_input_saved)
        self.proxy_input.returnPressed.connect(self._on_proxy_input_saved)
        proxy_row.addWidget(self.proxy_input, 1, Qt.AlignVCenter)
        proxy_row.addStretch(0)
        root.addLayout(proxy_row)

        self.proxy_hint = Text("", "muted", wrap=True)
        root.addWidget(self.proxy_hint)
        self._sync_proxy_ui()

        root.addWidget(Separator())

        auto_row = hbox(None, (0, 2, 0, 2), 12)
        auto_texts = vbox(None, (0, 0, 0, 0), 2)
        auto_texts.addWidget(Text("启动时自动更新", "sub"))
        auto_texts.addWidget(
            Text(
                "开启后启动应用前先检查更新；有新版本时弹出更新窗口，完成更新后再打开主程序（网络异常时自动跳过）",
                "muted",
                wrap=True,
            )
        )
        auto_row.addLayout(auto_texts, 1)
        self.auto_update_toggle = Toggle(self._cfg["auto_update_on_start"])
        self.auto_update_toggle.toggled.connect(self._on_auto_update_toggled)
        auto_row.addWidget(self.auto_update_toggle, 0, Qt.AlignVCenter)
        root.addLayout(auto_row)

        root.addWidget(Separator())

        self.status_hint = Text(
            "点击上方「检查更新」即可检测并获取最新版本",
            "muted",
            wrap=True,
        )
        root.addWidget(self.status_hint)

        self.progress_label = Text("", "sub", wrap=True)
        self.progress_label.hide()
        root.addWidget(self.progress_label)

        self.check_finished.connect(self._on_check_finished)
        self.check_failed.connect(self._on_check_failed)
        self.download_status.connect(self._on_download_status)
        self.download_progress.connect(self._on_download_progress)
        self.update_staged.connect(self._on_update_staged)
        self.update_failed.connect(self._on_update_failed)

    def _sync_proxy_ui(self) -> None:
        manual = self._cfg["proxy_mode"] == "manual"
        self.proxy_input.setVisible(manual)
        _url, label = portable_updater.resolve_proxy(self._cfg)
        self.proxy_hint.set_text(tf("当前：{label}", label=label))

    def _on_proxy_mode_changed(self, mode: str) -> None:
        self._cfg["proxy_mode"] = mode
        self._cfg = portable_updater.save_updater_config(self._cfg, self._app_dir)
        self._sync_proxy_ui()

    def _on_proxy_input_saved(self) -> None:
        self._cfg["proxy_url"] = self.proxy_input.text().strip()
        self._cfg = portable_updater.save_updater_config(self._cfg, self._app_dir)
        self._sync_proxy_ui()

    def set_proxy_mode(self, mode: str) -> None:
        self.proxy_mode.set_value(mode)
        self._on_proxy_mode_changed(mode)

    def set_proxy_url(self, url: str) -> None:
        self.proxy_input.setText(url)
        self._on_proxy_input_saved()

    def auto_update_enabled(self) -> bool:
        return bool(self._cfg.get("auto_update_on_start", False))

    def _on_auto_update_toggled(self, checked: bool) -> None:
        self._cfg["auto_update_on_start"] = bool(checked)
        self._cfg = portable_updater.save_updater_config(self._cfg, self._app_dir)

    def set_auto_update_on_start(self, enabled: bool) -> None:
        flag = bool(enabled)
        self.auto_update_toggle.set_checked_quietly(flag)
        self._on_auto_update_toggled(flag)

    def apply_check_result(self, result: dict) -> None:
        self._last_result = result
        has_update = bool(result.get("has_update"))
        if has_update:
            self.status_hint.set_text(t("检测到新版本，点击「立即更新」开始下载并自动重启更新"))
        else:
            self.status_hint.set_text(t("当前已是最新版本"))
        self._sync_proxy_ui()

    def check_for_updates(self) -> None:
        if self._checking or self._updating:
            return
        self._on_proxy_input_saved()
        self._checking = True
        self.status_hint.set_text(t("正在检查更新…"))
        self.check_started.emit()
        cfg_snapshot = dict(self._cfg)
        app_dir = self._app_dir

        def worker() -> None:
            error = None
            try:
                result = portable_updater.check_updates(root=app_dir, cfg=cfg_snapshot)
            except Exception as exc:
                error = str(exc)
                result = {}
            try:
                pending, auto_updated = plugin_manager.sync_auto_update_plugins(
                    root=self._plugin_root or app_dir, cfg=cfg_snapshot,
                )
                result.update(plugin_updates=pending, plugin_auto_updated=auto_updated)
            except Exception as exc:
                logger.warning(f"检查扩展插件更新失败：{exc}")
            if error is not None:
                self.plugin_check_finished.emit(result)
                self.check_failed.emit(error)
            else:
                self.check_finished.emit(result)

        threading.Thread(target=worker, daemon=True, name="portable-update-check").start()

    def _on_check_finished(self, result: dict) -> None:
        self._checking = False
        self.apply_check_result(result)

    def _on_check_failed(self, _message: str) -> None:
        self._checking = False
        self.status_hint.set_text(t("检查更新失败，请检查网络连接或代理设置"))

    def start_update(self) -> None:
        if self._updating or self._checking:
            return
        result = self._last_result
        if not result or not result.get("remote"):
            return
        if not portable_updater.can_apply_in_place(self._app_dir):
            self.update_failed.emit(
                "当前为 Git 源码目录，请使用 git pull 更新，或在便携版中使用一键更新。"
            )
            return
        self._updating = True
        self._download_status_text = ""
        self.progress_label.set_text(t("正在准备下载更新包…"))
        self.progress_label.show()
        target = result["remote"]
        cfg_snapshot = dict(self._cfg)
        proxy_url, _ = portable_updater.resolve_proxy(cfg_snapshot)
        app_dir = self._app_dir

        def worker() -> None:
            try:
                staging = portable_updater.download_and_stage_update(
                    target=target,
                    repo=cfg_snapshot["repo"],
                    branch=cfg_snapshot["branch"],
                    root=app_dir,
                    proxy_url=proxy_url,
                    progress_cb=lambda done, total: self.download_progress.emit(done, total),
                    status_cb=lambda msg: self.download_status.emit(msg),
                )
            except Exception as exc:
                self.update_failed.emit(str(exc))
                return
            try:
                if plugin_manager.has_auto_update_enabled_plugins(self._plugin_root or app_dir):
                    self.download_status.emit("主程序更新包已就绪，正在同步更新扩展插件…")
                    plugin_manager.sync_auto_update_plugins(
                        root=self._plugin_root or app_dir, cfg=cfg_snapshot,
                        status_cb=self.download_status.emit,
                        progress_cb=self.download_progress.emit,
                    )
            except Exception as exc:
                logger.warning(f"同步更新扩展插件失败：{exc}")
            self.update_staged.emit(str(staging))

        threading.Thread(target=worker, daemon=True, name="portable-update-download").start()

    def _on_download_status(self, message: str) -> None:
        self._download_status_text = message
        self.progress_label.set_text(message)
        self.progress_label.show()

    def _on_download_progress(self, downloaded: int, total: int) -> None:
        prefix = self._download_status_text.rstrip("…") or "正在下载更新包"
        if total > 0:
            pct = min(100, int(downloaded * 100 / total))
            self.progress_label.set_text(
                f"{prefix}… {_format_transfer_size(downloaded)} / "
                f"{_format_transfer_size(total)} ({pct}%)"
            )
        else:
            self.progress_label.set_text(f"{prefix}… {_format_transfer_size(downloaded)}")
        self.progress_label.show()

    def _on_update_staged(self, _staging: str) -> None:
        self._updating = False
        self.progress_label.set_text(t("更新包已就绪，正在重启并应用更新…"))
        self.progress_label.show()

    def _on_update_failed(self, _message: str) -> None:
        self._updating = False
        self.progress_label.hide()


class _PluginUpdateWorker(QThread):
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
                plugin_manager.DOTNET_SIDECAR_ID,
                root=self.root,
                progress_cb=self.progress.emit,
                status_cb=self.status.emit,
                cancel_event=self.cancel_event,
                stop_cb=stop_before_install,
            )
        except Exception as exc:
            self.error = exc


class AboutPage(Page):
    interval = 0

    def __init__(
        self,
        window,
        sidebar=None,
        navigate=None,
        on_plugins_changed: Callable[[], None] | None = None,
        plugin_root: Path | None = None,
    ):
        super().__init__(
            "shellAbout",
            "版本与更新",
            "主程序与扩展插件在线更新、网络代理与项目信息",
        )
        self._window = window
        self._sidebar = sidebar
        self._navigate = navigate
        self._on_plugins_changed = on_plugins_changed
        self._plugin_root = plugin_root
        self._plugin_worker: _PluginUpdateWorker | None = None
        self._main_has_update = False
        self._plugin_has_update = False
        self._startup_check_active = False
        self.portable_updater: PortableUpdaterPanel | None = None
        self._build_version()
        self._build_plugin_updater()
        self._build_portable_updater()
        self._build_notice()
        self.body.addStretch(1)
        self.refresh_plugin_status()

    def _section(self, title: str):
        self.body.addWidget(Text(title, "eyebrow"))
        card = Card()
        column = vbox(card, (16, 8, 16, 8), 0)
        self.body.addWidget(card)
        return column

    def _build_version(self) -> None:
        from ok import og

        config = getattr(og, "config", None) or {}
        self.body.addWidget(Text("版本", "eyebrow"))
        pair = QWidget()
        cards = hbox(pair, (0, 0, 0, 0), 14)
        self.body.addWidget(pair)

        tool = Card()
        left = vbox(tool, (20, 16, 20, 10), 10)
        cards.addWidget(tool, 2)
        top = hbox(None, (0, 0, 0, 0), 14)
        logo = Picture(str(ICON_FILE) if ICON_FILE.exists() else None, radius=14)
        logo.setFixedSize(56, 56)
        top.addWidget(logo, 0, Qt.AlignVCenter)
        names = vbox(None, (0, 0, 0, 0), 2)
        names.addWidget(Text(str(config.get("gui_title") or "May BD2 Auto"), "h1"))
        names.addWidget(Text("BD2 自动日常", "muted"))
        top.addLayout(names, 1)
        left.addLayout(top)
        left.addStretch(1)
        if PROJECT_URL:
            left.addWidget(Separator())
            left.addWidget(LinkRow("code", "GitHub", "源代码、下载、问题反馈", PROJECT_URL))

        update = Card()
        right = vbox(update, (20, 16, 20, 12), 10)
        cards.addWidget(update, 3)
        head = hbox(None, (0, 0, 0, 0), 8)
        head.addWidget(IconLabel("ticket", 16, "ink3"), 0, Qt.AlignVCenter)
        head.addWidget(Text("当前版本", "sub"), 0, Qt.AlignVCenter)
        self.version_text = pill(str(config.get("version") or ""), "run")
        head.addWidget(self.version_text, 0, Qt.AlignVCenter)
        self.update_pill = pill()
        self.update_pill.hide()
        head.addWidget(self.update_pill, 0, Qt.AlignVCenter)
        head.addStretch(1)
        right.addLayout(head)
        self.version_text.setVisible(bool(self.version_text.text()))
        state = hbox(None, (0, 0, 0, 0), 8)
        self.status_icon = IconLabel("circle-check", 20, "ok", 2.2)
        self.status_icon.hide()
        state.addWidget(self.status_icon, 0, Qt.AlignVCenter)
        self.status_text = Text("", "ok")
        self.status_text.hide()
        state.addWidget(self.status_text, 1, Qt.AlignVCenter)
        state.addStretch(1)
        self.check_button = ProgressButton(
            "检查更新", "primary", "refresh-cw", on_click=self.check_for_updates
        )
        self._checking = False
        state.addWidget(self.check_button, 0, Qt.AlignVCenter)
        self.portable_update_button = Button(
            "立即更新主程序", "primary", "download", on_click=self._start_portable_update
        )
        self.portable_update_button.hide()
        state.addWidget(self.portable_update_button, 0, Qt.AlignVCenter)
        right.addLayout(state)
        self.error_text = Text("", "bad", wrap=True)
        self.error_text.hide()
        right.addWidget(self.error_text)

        card = getattr(getattr(self._window, "about_tab", None), "update_card", None)
        if isinstance(card, QWidget):
            card.hide()

    def _build_plugin_updater(self) -> None:
        spec = plugin_manager.get_plugin_spec(plugin_manager.DOTNET_SIDECAR_ID)
        self.body.addWidget(Text("扩展插件更新", "eyebrow"))
        card = Card(self.view)
        layout = vbox(card, (20, 16, 20, 14), 10)

        head = hbox(None, (0, 0, 0, 0), 8)
        head.addWidget(IconLabel("plug", 16, "accent", parent=card), 0, Qt.AlignVCenter)
        head.addWidget(Text(spec.name, "h3", card), 1, Qt.AlignVCenter)
        self.plugin_status_badge = Text("", "pill", card)
        self.plugin_version_badge = Text("", "meta", card)
        head.addWidget(self.plugin_status_badge, 0, Qt.AlignVCenter)
        head.addWidget(self.plugin_version_badge, 0, Qt.AlignVCenter)
        layout.addLayout(head)

        self.plugin_update_row = QWidget(card)
        plugin_row_layout = hbox(self.plugin_update_row, (0, 2, 0, 0), 8)
        self.plugin_update_text = Text("", "sub", self.plugin_update_row, wrap=True)
        plugin_row_layout.addWidget(self.plugin_update_text, 1, Qt.AlignVCenter)
        self.plugin_install_button = Button(
            "更新扩展插件",
            "primary",
            "download",
            size="sm",
            parent=self.plugin_update_row,
            on_click=self._start_plugin_update,
        )
        plugin_row_layout.addWidget(self.plugin_install_button, 0, Qt.AlignVCenter)
        self.plugin_update_button = Button(
            "前往安装",
            "secondary",
            size="sm",
            parent=self.plugin_update_row,
            on_click=self._open_plugins,
        )
        plugin_row_layout.addWidget(self.plugin_update_button, 0, Qt.AlignVCenter)
        layout.addWidget(self.plugin_update_row)

        progress_row = hbox(None, (0, 0, 0, 0), 8)
        self.plugin_progress_bar = Bar(card)
        self.plugin_cancel_button = Button(
            "取消", size="sm", parent=card, on_click=self._cancel_plugin_update
        )
        progress_row.addWidget(self.plugin_progress_bar, 1)
        progress_row.addWidget(self.plugin_cancel_button)
        layout.addLayout(progress_row)

        self.plugin_feedback = Text("", "meta", card, wrap=True)
        self.plugin_feedback.hide()
        layout.addWidget(self.plugin_feedback)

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
        self.plugin_auto_update_toggle = Toggle(False, card)
        self.plugin_auto_update_toggle.setAccessibleName(t("自动更新插件"))
        self.plugin_auto_update_toggle.toggled.connect(self._set_plugin_auto_update)
        auto_row.addWidget(self.plugin_auto_update_toggle, 0, Qt.AlignVCenter)
        layout.addLayout(auto_row)

        self.body.addWidget(card)

    def refresh_plugin_status(self) -> None:
        status = plugin_manager.inspect_plugin(plugin_manager.DOTNET_SIDECAR_ID, self._plugin_root)
        idle = self._plugin_worker is None
        if not status.installed:
            label, tone = "未安装", ""
        elif not status.healthy:
            label, tone = "文件异常", "bad"
        elif status.enabled:
            label, tone = "已启用", "ok"
        else:
            label, tone = "已停用", ""
        self.plugin_status_badge.set_text(label)
        set_prop(self.plugin_status_badge, "tone", tone)
        version = status.version if status.version != "unknown" else ""
        self.plugin_version_badge.set_text(f"v{version.lstrip('v')}" if version else "")
        self.plugin_version_badge.setVisible(bool(version))

        self.plugin_auto_update_toggle.setEnabled(idle and status.installed and status.healthy)
        self.plugin_auto_update_toggle.set_checked_quietly(status.auto_update and status.healthy)
        self.plugin_progress_bar.setVisible(not idle)
        self.plugin_cancel_button.setVisible(not idle)

        if not status.installed:
            self.plugin_update_text.set_text("尚未安装扩展插件，可前往「扩展插件」按需勾选安装")
            self.plugin_install_button.hide()
            self.plugin_update_button.setText(t("前往安装"))
            self.plugin_update_button.setVisible(callable(self._navigate))
        else:
            if not self._plugin_has_update and not self.plugin_update_text.text():
                self.plugin_update_text.set_text("点击上方「检查更新」可同步检测主程序与扩展插件版本")
            self.plugin_install_button.setVisible(True)
            self.plugin_install_button.setEnabled(idle)
            self.plugin_update_button.hide()

    def _set_plugin_auto_update(self, enabled: bool) -> None:
        try:
            plugin_manager.set_plugin_auto_update(
                plugin_manager.DOTNET_SIDECAR_ID, bool(enabled), self._plugin_root
            )
            self.plugin_feedback.set_text(
                t("已开启插件自动更新") if enabled else t("已关闭插件自动更新")
            )
            self.plugin_feedback.show()
            if callable(self._on_plugins_changed):
                self._on_plugins_changed()
        except Exception as exc:
            self.plugin_feedback.set_text(tf("插件操作失败：{error}", error=t(str(exc))))
            self.plugin_feedback.show()
            self.refresh_plugin_status()

    def _start_plugin_update(self) -> None:
        if self._plugin_worker is not None:
            return
        worker = self._plugin_worker = _PluginUpdateWorker(self._plugin_root)
        worker.progress.connect(self._on_plugin_progress)
        worker.status.connect(self._on_plugin_status)
        worker.finished.connect(self._on_plugin_finished)
        worker.finished.connect(worker.deleteLater)
        self.destroyed.connect(worker.cancel)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(worker.stop)
        self.plugin_progress_bar.set_value(0)
        self.plugin_cancel_button.setEnabled(True)
        self.plugin_feedback.set_text(t("正在检查并下载扩展插件更新…"))
        self.plugin_feedback.show()
        self.refresh_plugin_status()
        worker.start()

    @Slot(object, object)
    def _on_plugin_progress(self, done: int, total: int) -> None:
        if total > 0:
            self.plugin_progress_bar.set_value(done / total)

    @Slot(str)
    def _on_plugin_status(self, message: str) -> None:
        self.plugin_feedback.set_text(message)
        self.plugin_feedback.show()

    def _cancel_plugin_update(self) -> None:
        if self._plugin_worker is not None:
            self._plugin_worker.cancel()
            self.plugin_cancel_button.setEnabled(False)
            self.plugin_feedback.set_text(t("正在取消下载…"))
            self.plugin_feedback.show()

    @Slot()
    def _on_plugin_finished(self) -> None:
        error = self._plugin_worker.error if self._plugin_worker is not None else None
        self._plugin_worker = None
        if error is None:
            self._plugin_has_update = False
            self.plugin_update_text.set_text(t("扩展插件已是最新版本"))
            self.plugin_feedback.set_text(t("扩展插件更新完成"))
            self.plugin_feedback.show()
            self._sync_update_badge()
            self.refresh_plugin_status()
            if callable(self._on_plugins_changed):
                self._on_plugins_changed()
        else:
            self.refresh_plugin_status()
            if isinstance(error, portable_updater.UpdateCancelledError):
                self.plugin_feedback.set_text(t("已取消下载插件。"))
            else:
                self.plugin_feedback.set_text(tf("插件操作失败：{error}", error=t(str(error))))
            self.plugin_feedback.show()

    def closeEvent(self, event):
        self._cancel_plugin_update()
        super().closeEvent(event)

    def _sync_update_badge(self) -> None:
        any_update = self._main_has_update or self._plugin_has_update
        if self._sidebar is not None and "about" in getattr(self._sidebar, "items", {}):
            self._sidebar.items["about"].set_badge(t("新") if any_update else "")
        if self._sidebar is not None and "plugins" in getattr(self._sidebar, "items", {}):
            self._sidebar.items["plugins"].set_badge("")

    def _update_available(self, available: bool) -> None:
        self._main_has_update = bool(available)
        set_pill(self.update_pill, "有新版本" if available else "", "run" if available else None)
        self._sync_update_badge()

    def _plugin_updates_available(self, updates: list, auto_updated: list | None = None) -> None:
        has_updates = bool(updates)
        has_auto_updated = bool(auto_updated)
        self._plugin_has_update = has_updates
        if has_updates:
            first = updates[0]
            tag = getattr(first, "remote_tag", "") or ""
            self.plugin_update_text.set_text(tf("发现扩展插件新版本（{tag}），可立即更新", tag=tag))
            self.plugin_install_button.setVisible(True)
            self.plugin_install_button.setEnabled(self._plugin_worker is None)
            self.plugin_update_button.hide()
        elif has_auto_updated:
            first = auto_updated[0]
            tag = getattr(first, "remote_tag", "") or ""
            self.plugin_update_text.set_text(tf("扩展插件已自动更新至 {tag}", tag=tag))
            self.plugin_update_button.hide()
        else:
            status = plugin_manager.inspect_plugin(
                plugin_manager.DOTNET_SIDECAR_ID, self._plugin_root
            )
            if status.installed:
                self.plugin_update_text.set_text(t("扩展插件已是最新版本"))
            else:
                self.plugin_update_text.set_text(t("尚未安装扩展插件，可前往「扩展插件」按需勾选安装"))
        self._sync_update_badge()

    def _open_plugins(self, _checked: bool = False) -> None:
        if callable(self._navigate):
            self._navigate("plugins")

    def check_for_updates(self) -> None:
        if self.check_button.working():
            return
        self._startup_check_active = False
        if self.portable_updater is not None:
            self.portable_updater.check_for_updates()

    def _build_portable_updater(self) -> None:
        self.body.addWidget(Text("更新器", "eyebrow"))
        self.portable_updater = PortableUpdaterPanel(plugin_root=self._plugin_root)
        self.body.addWidget(self.portable_updater)
        self.portable_updater.check_started.connect(self._portable_check_started)
        self.portable_updater.check_finished.connect(self._portable_check_finished)
        self.portable_updater.plugin_check_finished.connect(self._apply_plugin_check_result)
        self.portable_updater.check_failed.connect(self._portable_check_failed)
        self.portable_updater.update_staged.connect(self._portable_update_staged)
        self.portable_updater.update_failed.connect(self._portable_update_failed)

    def schedule_portable_check(self) -> None:
        if self.portable_updater is None:
            return
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return
        if _in_clone_session():
            return
        app_dir = self.portable_updater._app_dir
        from src.utils import startup_update

        result = startup_update.prelaunch_result
        if startup_update.prelaunch_checked:
            if result is not None:
                self.portable_updater.apply_check_result(result)
                self._portable_check_finished(result)
            elif startup_update.prelaunch_error:
                self.portable_updater.status_hint.set_text(
                    t("启动检查更新失败（网络异常），已跳过本次更新")
                )

        cfg = portable_updater.load_updater_config(app_dir)
        if (
            not startup_update.skipped_by_flag and not startup_update.prelaunch_checked
            and portable_updater.can_apply_in_place(app_dir) and cfg.get("auto_check_on_start", True)
        ):
            QTimer.singleShot(2500, self.start_startup_check)
        elif startup_update.skipped_by_flag or "plugin_updates" not in (result or {}):
            if plugin_manager.has_auto_update_enabled_plugins(self._plugin_root or app_dir):
                QTimer.singleShot(1500, self.start_plugin_auto_update_check)

    def start_plugin_auto_update_check(self) -> None:
        panel = self.portable_updater
        if panel is None or panel._checking or panel._updating or self._plugin_worker is not None:
            return
        root = self._plugin_root or panel._app_dir
        cfg = dict(panel._cfg)

        def worker() -> None:
            try:
                pending, updated = plugin_manager.sync_auto_update_plugins(root=root, cfg=cfg)
            except Exception as exc:
                logger.warning(f"启动时检查扩展插件更新失败：{exc}")
            else:
                panel.plugin_check_finished.emit({
                    "plugin_updates": pending, "plugin_auto_updated": updated,
                })

        threading.Thread(target=worker, daemon=True, name="startup-plugin-update").start()

    @Slot(dict)
    def _apply_plugin_check_result(self, result: dict) -> None:
        if "plugin_updates" not in result:
            return
        updated = result.get("plugin_auto_updated") or []
        if updated:
            self.refresh_plugin_status()
            if callable(self._on_plugins_changed):
                self._on_plugins_changed()
        self._plugin_updates_available(result["plugin_updates"], updated)

    def start_startup_check(self) -> None:
        if self.portable_updater is None or self.check_button.working():
            return
        self._startup_check_active = True
        self.portable_updater.check_for_updates()

    def _portable_check_started(self) -> None:
        self._checking = True
        self.error_text.hide()
        self.check_button.start()

    def _portable_check_finished(self, result: dict) -> None:
        self._checking = False
        self._startup_check_active = False
        self.check_button.finish(True)
        self.error_text.hide()
        has_update = bool(result.get("has_update"))
        self._update_available(has_update)
        self._apply_plugin_check_result(result)
        if has_update:
            msg = t("发现新版本")
            set_prop(self.status_text, "role", "sub")
            self.status_icon.set_icon("download", "accent")
            self.portable_update_button.setEnabled(True)
            self.portable_update_button.show()
        else:
            msg = t("已是最新版本")
            set_prop(self.status_text, "role", "ok")
            self.status_icon.set_icon("circle-check", "ok")
            self.portable_update_button.hide()
        self.status_text.set_text(msg)
        self.status_text.show()
        self.status_icon.show()

    def _portable_check_failed(self, message: str) -> None:
        self._checking = False
        was_startup = self._startup_check_active
        self._startup_check_active = False
        self.check_button.finish(False)
        self.status_text.hide()
        self.status_icon.hide()
        if was_startup:
            logger.warning(f"启动时检查更新失败： {message}")
            self.error_text.hide()
            if self.portable_updater is not None:
                self.portable_updater.status_hint.set_text(
                    t("启动检查更新失败（网络异常），已跳过本次更新")
                )
            return
        self.error_text.set_text(message)
        self.error_text.show()

    def _start_portable_update(self, _checked: bool = False) -> None:
        if self.portable_updater is None:
            return
        self.error_text.hide()
        self.check_button.setEnabled(False)
        self.portable_update_button.setEnabled(False)
        self.portable_updater.start_update()

    def _portable_update_staged(self, staging_path: str) -> None:
        root = (
            self.portable_updater._app_dir
            if self.portable_updater is not None and self.portable_updater._app_dir is not None
            else portable_updater.app_root()
        )
        portable_updater.launch_detached_apply(
            root,
            Path(staging_path),
            extra_args=(portable_updater.SKIP_STARTUP_UPDATE_FLAG,),
        )
        app = QApplication.instance()
        if app is not None:
            QTimer.singleShot(200, app.quit)

    def _portable_update_failed(self, message: str) -> None:
        self.check_button.setEnabled(True)
        self.portable_update_button.setEnabled(True)
        self.error_text.set_text(message)
        self.error_text.show()

    def _build_notice(self) -> None:
        column = self._section("使用须知")
        column.setContentsMargins(20, 14, 20, 14)
        column.setSpacing(4)
        for line in NOTICE:
            column.addWidget(Text(f"•  {t(line)}", "sub", wrap=True))
