"""便携版在线更新、网络代理与项目信息。"""

from __future__ import annotations

import os
import threading
from pathlib import Path

from ok import Logger
from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

from src.ui.shell.page import Page, pill, set_pill
from src.ui.shell.progress_button import ProgressButton
from src.ui.shell.widgets import (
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
from src.utils import portable_updater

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

    channel_changed = Signal()
    check_started = Signal()
    check_finished = Signal(dict)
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
        self, app_dir: Path | None = None, parent=None,
    ):
        super().__init__(parent)
        self._app_dir = app_dir
        self._cfg = portable_updater.load_updater_config(self._app_dir)
        self._checking = False
        self._updating = False
        self._last_result: dict | None = None
        self._download_status_text = ""

        root = vbox(self, (20, 16, 20, 16), 10)

        self.channel = Segmented(
            ["main", "beta"], self._cfg["branch"], labels={"main": "正式版", "beta": "测试版"}
        )
        self.channel.changed.connect(self._on_channel_changed)
        if self._cfg["repo"] == portable_updater.DEFAULT_REPO and self._cfg["branch"] in (
            "main", "beta"
        ):
            channel_row = hbox(None, (0, 0, 0, 0), 10)
            channel_row.addWidget(Text("更新通道", "sub"))
            channel_row.addStretch(1)
            channel_row.addWidget(self.channel)
            root.addLayout(channel_row)
            root.addWidget(Text(
                "测试版仍在实机验证中。切换前请备份配置，切回正式版可能会安装较早版本。",
                "muted", wrap=True,
            ))
            root.addWidget(Separator())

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

    def _on_channel_changed(self, channel: str) -> None:
        previous = self._cfg["branch"]
        if self._checking or self._updating or channel not in ("main", "beta"):
            self.channel.set_value(previous)
            return
        if channel == previous:
            return
        try:
            self._cfg = portable_updater.save_updater_config(
                {**self._cfg, "channel": channel}, self._app_dir
            )
        except OSError:
            self.channel.set_value(previous)
            self.status_hint.set_text(t("无法保存更新通道，请检查配置目录权限"))
            return
        self._last_result = None
        self.status_hint.set_text(t("通道已切换，请重新检查更新"))
        self.channel_changed.emit()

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
        self.channel.setEnabled(False)
        self.status_hint.set_text(t("正在检查更新…"))
        self.check_started.emit()
        cfg_snapshot = dict(self._cfg)
        app_dir = self._app_dir

        def worker() -> None:
            try:
                result = portable_updater.check_updates(root=app_dir, cfg=cfg_snapshot)
            except Exception as exc:
                self.check_failed.emit(str(exc))
                return
            self.check_finished.emit(result)

        threading.Thread(target=worker, daemon=True, name="portable-update-check").start()

    def _on_check_finished(self, result: dict) -> None:
        self._checking = False
        self.channel.setEnabled(True)
        self.apply_check_result(result)

    def _on_check_failed(self, _message: str) -> None:
        self._checking = False
        self.channel.setEnabled(True)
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
        self.channel.setEnabled(False)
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
        self.channel.setEnabled(True)
        self.progress_label.hide()


class AboutPage(Page):
    interval = 0

    def __init__(
        self,
        window,
        sidebar=None,
    ):
        super().__init__(
            "shellAbout",
            "版本与更新",
            "在线更新、网络代理与项目信息",
        )
        self._window = window
        self._sidebar = sidebar
        self._main_has_update = False
        self._startup_check_active = False
        self.portable_updater: PortableUpdaterPanel | None = None
        self._build_version()
        self._build_portable_updater()
        self._build_notice()
        self.body.addStretch(1)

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

    def _sync_update_badge(self) -> None:
        any_update = self._main_has_update
        if self._sidebar is not None and "about" in getattr(self._sidebar, "items", {}):
            self._sidebar.items["about"].set_badge(t("新") if any_update else "")

    def _update_available(self, available: bool) -> None:
        self._main_has_update = bool(available)
        set_pill(self.update_pill, "有新版本" if available else "", "run" if available else None)
        self._sync_update_badge()

    def check_for_updates(self) -> None:
        if self.check_button.working():
            return
        self._startup_check_active = False
        if self.portable_updater is not None:
            self.portable_updater.check_for_updates()

    def _build_portable_updater(self) -> None:
        self.body.addWidget(Text("更新器", "eyebrow"))
        self.portable_updater = PortableUpdaterPanel()
        self.body.addWidget(self.portable_updater)
        self.portable_updater.channel_changed.connect(self._clear_channel_result)
        self.portable_updater.check_started.connect(self._portable_check_started)
        self.portable_updater.check_finished.connect(self._portable_check_finished)
        self.portable_updater.check_failed.connect(self._portable_check_failed)
        self.portable_updater.update_staged.connect(self._portable_update_staged)
        self.portable_updater.update_failed.connect(self._portable_update_failed)

    def _clear_channel_result(self) -> None:
        self._update_available(False)
        self.portable_update_button.hide()
        self.status_text.hide()
        self.status_icon.hide()
        self.error_text.hide()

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
            not startup_update.skipped_by_flag
            and not startup_update.prelaunch_checked
            and portable_updater.can_apply_in_place(app_dir)
            and cfg.get("auto_check_on_start", True)
        ):
            QTimer.singleShot(2500, self.start_startup_check)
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
