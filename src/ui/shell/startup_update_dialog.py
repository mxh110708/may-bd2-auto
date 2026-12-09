"""Standalone pre-launch auto-update dialog (runs in a child process before main window)."""

from __future__ import annotations

import json
import logging
import shutil
import sys
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QFont,
    QFontDatabase,
    QIcon,
    QLinearGradient,
    QPainter,
    QPixmap,
)
from PySide6.QtWidgets import QApplication, QDialog, QProgressBar, QWidget

from src.compat.safe_json import write_text_atomic
from src.ui.quest_theme import APP_FONT_FAMILIES
from src.ui.shell import icons, theme
from src.ui.shell.widgets import Button, Separator, Text, hbox, mix, vbox
from src.utils import plugin_manager, portable_updater

WINDOW_TITLE = "May BD2 Auto - 自动更新"
AUTO_SKIP_SECONDS = 5


def _read_theme_mode(app_dir: Path) -> str:
    config_path = app_dir / "configs" / "ui_config.json"
    try:
        if config_path.is_file():
            raw = json.loads(config_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                qfw = raw.get("QFluentWidgets")
                if isinstance(qfw, dict):
                    mode = str(qfw.get("ThemeMode") or "Auto").strip().lower()
                    if mode in ("dark", "light", "auto"):
                        return mode
    except Exception:
        pass
    return "auto"


def _apply_standalone_theme(app: QApplication, app_dir: Path) -> None:
    from qfluentwidgets import Theme, setTheme

    mode_str = _read_theme_mode(app_dir)
    mode = {"dark": Theme.DARK, "light": Theme.LIGHT}.get(mode_str, Theme.AUTO)
    setTheme(mode, save=False, lazy=True)
    theme.sync_fluent_accent()

    font_file = app_dir / "assets" / "fonts" / "LXGWWenKaiScreen.ttf"
    try:
        if font_file.is_file():
            QFontDatabase.addApplicationFontFromData(font_file.read_bytes())
    except OSError:
        pass

    font = app.font()
    font.setFamilies(list(APP_FONT_FAMILIES))
    font.setPixelSize(theme.font_px(13))
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    app.setFont(font)

    for rel in (Path("icons") / "icon.png", Path("icons") / "icon.ico"):
        icon_file = app_dir / rel
        try:
            if icon_file.is_file():
                pixmap = QPixmap()
                if pixmap.loadFromData(icon_file.read_bytes()):
                    app.setWindowIcon(QIcon(pixmap))
                    break
        except OSError:
            continue


class _BadgeIcon(QWidget):
    """Violet disc with a white line icon (zero raw hex literals)."""

    def __init__(self, icon_name: str = "download", size: int = 44, parent=None):
        super().__init__(parent)
        self._icon = icon_name
        self.setFixedSize(size, size)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        side = float(self.width())
        painter.setPen(Qt.NoPen)
        painter.setBrush(theme.color("primary", 0.16))
        painter.drawEllipse(QRectF(0, 0, side, side))
        inner = QRectF(5, 5, side - 10, side - 10)
        gradient = QLinearGradient(inner.topLeft(), inner.bottomRight())
        gradient.setColorAt(0.0, mix(theme.color("primary"), theme.color("on_primary"), 0.18))
        gradient.setColorAt(1.0, theme.color("primary"))
        painter.setBrush(gradient)
        painter.drawEllipse(inner)
        pad = side * 0.3
        icons.paint(
            painter,
            QRectF(pad, pad, side - 2 * pad, side - 2 * pad),
            self._icon,
            theme.color("on_primary"),
            2.1,
        )


def _version_summary(
    local: portable_updater.CommitInfo,
    remote: portable_updater.CommitInfo,
    behind_count: int,
) -> str:
    if local.sha and behind_count > 0:
        return f"当前 {local.short_sha} → 最新 {remote.short_sha}（落后 {behind_count} 个提交）"
    return f"最新版本 {remote.short_sha}"


class StartupUpdateDialog(QDialog):
    """Pre-launch auto-update dialog shown before the main window opens."""

    download_status = Signal(str)
    download_progress = Signal(int, int)
    download_staged = Signal(str)
    download_failed = Signal(str)
    download_cancelled = Signal()

    def __init__(
        self,
        app_dir: Path,
        cfg: dict[str, Any],
        local: portable_updater.CommitInfo,
        remote: portable_updater.CommitInfo,
        behind_count: int = 0,
        proxy_label: str = "",
        *,
        auto_start: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self._app_dir = Path(app_dir)
        self._cfg = dict(cfg)
        self._local = local
        self._remote = remote
        self._behind_count = int(behind_count or 0)
        self._proxy_label = str(proxy_label or "").strip()

        self.action = "skip"
        self.staging_dir = ""
        self._cancel_event = threading.Event()
        self._downloading = False
        self._download_status_text = ""
        self._auto_skip_seconds = 0

        self.setObjectName("startupUpdateDialog")
        self.setWindowTitle(WINDOW_TITLE)
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowCloseButtonHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setFixedWidth(480)

        tok = theme.tokens()
        self.setStyleSheet(
            theme.style_sheet()
            + f"""
QDialog#startupUpdateDialog {{ background: {tok["bg"]}; }}
QProgressBar#startupUpdateProgress {{
    background: {tok["track"]};
    border: none;
    border-radius: 4px;
    min-height: 8px;
    max-height: 8px;
}}
QProgressBar#startupUpdateProgress::chunk {{
    background: {tok["primary"]};
    border-radius: 4px;
}}
"""
        )

        root = vbox(self, (24, 22, 24, 20), 14)

        head = hbox(None, (0, 0, 0, 0), 14)
        head.addWidget(_BadgeIcon("download", 44), 0, Qt.AlignTop)
        titles = vbox(None, (0, 0, 0, 0), 3)
        self.title_label = Text("发现新版本，正在自动更新", "h2")
        titles.addWidget(self.title_label)
        self.version_label = Text(_version_summary(local, remote, self._behind_count), "sub")
        titles.addWidget(self.version_label)
        if remote.message and remote.message != "-":
            self.commit_label = Text(remote.message, "muted", elide=True)
            titles.addWidget(self.commit_label)
        else:
            self.commit_label = None
        head.addLayout(titles, 1)
        root.addLayout(head)

        root.addWidget(Separator())

        self.progress_bar = QProgressBar(self)
        self.progress_bar.setObjectName("startupUpdateProgress")
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 0)
        root.addWidget(self.progress_bar)

        self.status_label = Text("正在准备下载更新…", "sub", wrap=True)
        root.addWidget(self.status_label)

        self.error_label = Text("", "bad", wrap=True)
        self.error_label.hide()
        root.addWidget(self.error_label)

        footer = hbox(None, (0, 4, 0, 0), 10)
        proxy_text = f"当前：{self._proxy_label}" if self._proxy_label else ""
        self.proxy_label = Text(proxy_text, "muted", elide=True)
        footer.addWidget(self.proxy_label, 1, Qt.AlignVCenter)
        self.retry_button = Button(
            "重试", "primary", "refresh-cw", size="sm", on_click=self.start_download
        )
        self.retry_button.hide()
        footer.addWidget(self.retry_button, 0, Qt.AlignVCenter)
        self.skip_button = Button("跳过本次更新", "secondary", size="sm", on_click=self.skip_update)
        footer.addWidget(self.skip_button, 0, Qt.AlignVCenter)
        root.addLayout(footer)

        self._auto_skip_timer = QTimer(self)
        self._auto_skip_timer.setInterval(1000)
        self._auto_skip_timer.timeout.connect(self._tick_auto_skip)

        self.download_status.connect(self._on_status)
        self.download_progress.connect(self._on_progress)
        self.download_staged.connect(self._on_staged)
        self.download_failed.connect(self._on_failed)
        self.download_cancelled.connect(self._on_cancelled)

        if auto_start:
            QTimer.singleShot(0, self.start_download)

    def start_download(self) -> None:
        if self._downloading:
            return
        self._auto_skip_timer.stop()
        self._auto_skip_seconds = 0
        self._cancel_event = threading.Event()
        self._downloading = True
        self._download_status_text = ""
        self.error_label.hide()
        self.retry_button.hide()
        self.skip_button.setEnabled(True)
        self.skip_button.set_label("跳过本次更新")
        self.progress_bar.setRange(0, 0)
        self.status_label.set_text("正在准备下载更新…")

        cfg_snapshot = dict(self._cfg)
        proxy_url, _ = portable_updater.resolve_proxy(cfg_snapshot)
        cancel_event = self._cancel_event
        target = self._remote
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
                    cancel_event=cancel_event,
                )
            except portable_updater.UpdateCancelledError:
                self.download_cancelled.emit()
                return
            except Exception as exc:
                self.download_failed.emit(str(exc))
                return
            if cancel_event.is_set():
                self.download_cancelled.emit()
                return
            try:
                if plugin_manager.has_auto_update_enabled_plugins(app_dir):
                    self.download_status.emit("主程序更新包已就绪，正在同步更新扩展插件…")
                    plugin_manager.sync_auto_update_plugins(
                        root=app_dir, cfg=cfg_snapshot,
                        status_cb=self.download_status.emit,
                        progress_cb=self.download_progress.emit,
                        cancel_event=cancel_event,
                    )
            except portable_updater.UpdateCancelledError:
                self.download_cancelled.emit()
                return
            except Exception as exc:
                logging.getLogger(__name__).warning("同步更新扩展插件失败：%s", exc)
            if cancel_event.is_set():
                self.download_cancelled.emit()
                return
            self.download_staged.emit(str(staging))

        threading.Thread(target=worker, daemon=True, name="startup-update-download").start()

    def _on_status(self, message: str) -> None:
        if self._cancel_event.is_set():
            return
        self._download_status_text = message
        self.status_label.set_text(message)

    def _on_progress(self, downloaded: int, total: int) -> None:
        if self._cancel_event.is_set():
            return
        fmt = portable_updater.format_transfer_size
        prefix = self._download_status_text.rstrip("…") or "正在下载更新包"
        if total > 0:
            pct = min(100, int(downloaded * 100 / total))
            if self.progress_bar.maximum() != 100:
                self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(pct)
            self.status_label.set_text(
                f"{prefix}… {fmt(downloaded)} / {fmt(total)} ({pct}%)"
            )
        else:
            if self.progress_bar.maximum() != 0:
                self.progress_bar.setRange(0, 0)
            self.status_label.set_text(f"{prefix}… {fmt(downloaded)}")

    def _on_staged(self, staging_path: str) -> None:
        self._downloading = False
        if self._cancel_event.is_set():
            shutil.rmtree(self._app_dir / "_update_staging", ignore_errors=True)
            return
        self.action = "apply"
        self.staging_dir = staging_path
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.skip_button.setEnabled(False)
        self.status_label.set_text("下载完成，正在应用更新并打开主程序…")
        QTimer.singleShot(150, self.accept)

    def _on_failed(self, message: str) -> None:
        self._downloading = False
        if self._cancel_event.is_set():
            return
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.error_label.set_text(f"更新失败：{message}")
        self.error_label.show()
        self.retry_button.show()
        self.skip_button.setEnabled(True)
        self.skip_button.set_label("跳过并打开主程序")
        self._auto_skip_seconds = AUTO_SKIP_SECONDS
        self.status_label.set_text(f"更新失败，{self._auto_skip_seconds} 秒后自动打开当前版本")
        self._auto_skip_timer.start()

    def _on_cancelled(self) -> None:
        self._downloading = False

    def _tick_auto_skip(self) -> None:
        self._auto_skip_seconds -= 1
        if self._auto_skip_seconds <= 0:
            self.skip_update()
            return
        self.status_label.set_text(f"更新失败，{self._auto_skip_seconds} 秒后自动打开当前版本")

    def skip_update(self) -> None:
        self._auto_skip_timer.stop()
        self._cancel_event.set()
        self.action = "skip"
        self.staging_dir = ""
        self.reject()

    def closeEvent(self, event) -> None:
        if self.action != "apply":
            self._auto_skip_timer.stop()
            self._cancel_event.set()
            self.action = "skip"
            self.staging_dir = ""
        event.accept()


def _commit_from_dict(raw: dict[str, Any] | None) -> portable_updater.CommitInfo:
    data = raw if isinstance(raw, dict) else {}
    return portable_updater.CommitInfo(
        sha=str(data.get("sha") or ""),
        short_sha=str(data.get("short_sha") or "-"),
        author=str(data.get("author") or "-"),
        date=str(data.get("date") or "-"),
        message=str(data.get("message") or "-"),
    )


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    if len(args) < 2:
        return 10
    req_path = Path(args[0])
    res_path = Path(args[1])

    try:
        payload = json.loads(req_path.read_text(encoding="utf-8"))
    except Exception:
        return 10

    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
        try:
            from src.compat.taskbar_icon import set_process_app_id

            set_process_app_id()
        except Exception:
            pass

    app = QApplication.instance()
    if app is None:
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
        app = QApplication(sys.argv)

    app_dir = Path(payload.get("app_dir") or portable_updater.app_root())
    _apply_standalone_theme(app, app_dir)

    dialog = StartupUpdateDialog(
        app_dir=app_dir,
        cfg=payload.get("cfg") or portable_updater.load_updater_config(app_dir),
        local=_commit_from_dict(payload.get("local")),
        remote=_commit_from_dict(payload.get("remote")),
        behind_count=int(payload.get("behind_count") or 0),
        proxy_label=str(payload.get("proxy_label") or ""),
        auto_start=True,
    )
    dialog.adjustSize()
    screen = app.primaryScreen()
    if screen is not None:
        geo = screen.availableGeometry()
        dialog.move(
            geo.x() + (geo.width() - dialog.width()) // 2,
            geo.y() + (geo.height() - dialog.height()) // 2,
        )
    dialog.exec()

    out = {"action": dialog.action, "staging_dir": dialog.staging_dir}
    try:
        write_text_atomic(res_path, json.dumps(out, ensure_ascii=False))
    except OSError:
        pass
    return 0 if dialog.action == "apply" else 10


if __name__ == "__main__":
    raise SystemExit(main())
