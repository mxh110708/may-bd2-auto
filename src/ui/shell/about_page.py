"""关于: version and app update, a short notice, and the projects we thank.

Replaces ok's old About page (Leo, 2026-10-05): its links all pointed to
the upstream ok-bd2 and its "other projects" grid listed unrelated games.
The update controls are ok's own ``UpdateCard``, moved here from the old
page so the launcher's update check, badge and restart keep working; it only
exists in installs made by the PyAppify launcher, not in a source checkout.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import threading

from ok import Logger
from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QGridLayout,
    QHeaderView,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)
from qfluentwidgets import ScrollArea

from src.ui.shell import theme, update_notes
from src.ui.shell.page import Page, disable_smooth_scroll, pill, set_pill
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
    clear_layout,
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

SOUSEHA = "https://browndust2-db.souseha.com/"
# souseha's page for each supported UI language (zh_CN / en_US).
SOUSEHA_PATHS = {"zh": "cn", "en": "en"}


@dataclass(frozen=True)
class Credit:
    name: str
    who: str
    what: str
    url: str


# Everything the tool is built on or learned from (code, docs/dev-notes and
# THIRD_PARTY_NOTICES.md checked 2026-10-05).  Names stay as their authors
# write them; ``what`` follows the UI language.
CREDITS = (
    Credit("YES-BD2", "nobell001", "上游原项目（GPL-3.0）", "https://github.com/nobell001/YES-BD2"),
    Credit("ok-bd2", "GodRaymond233", "这个工具的起点", "https://github.com/GodRaymond233/ok-bd2"),
    Credit(
        "ok-script", "ok-oldking", "底层框架和一键更新", "https://github.com/ok-oldking/ok-script"
    ),
    Credit(
        "PyQt-Fluent-Widgets",
        "zhiyiYo",
        "界面元件",
        "https://github.com/zhiyiYo/PyQt-Fluent-Widgets",
    ),
    Credit(
        "BetterGI", "babalae", "桌面分身的做法", "https://github.com/babalae/better-genshin-impact"
    ),
    Credit(
        "ChildStream", "mattxslv", "桌面分身的画面窗口", "https://github.com/mattxslv/childstream"
    ),
    Credit("MaaBD2", "JZPPP", "跑图路线的想法", "https://github.com/JZPPP/MaaBD2"),
    Credit("BD2DB 图鉴", "souseha", "游戏名称、角色和装备资料", SOUSEHA),
    Credit(
        "跑商售卖物品表",
        "時樂淵 · bilibili",
        "跑商要卖哪些东西",
        "https://space.bilibili.com/14949646",
    ),
    Credit("OnnxOCR / PP-OCRv5", "ok-oldking", "文字辨识", "https://github.com/ok-oldking/OnnxOCR"),
    Credit("OpenCC", "BYVoid", "简繁转换", "https://github.com/BYVoid/OpenCC"),
    Credit(
        "霞鹜文楷 LXGW WenKai",
        "lxgw",
        "界面字体（SIL OFL 1.1）",
        "https://github.com/lxgw/LxgwWenKai-Screen",
    ),
)


def _locale() -> str:
    try:
        from ok import og

        from src.ui.traditional import _locale_name

        return _locale_name(getattr(og, "app", None))
    except Exception:
        return ""


def souseha_url(locale_name: str | None = None) -> str:
    name = _locale() if locale_name is None else locale_name
    for prefix in (name, name.split("_")[0]):
        if prefix in SOUSEHA_PATHS:
            return f"{SOUSEHA}{SOUSEHA_PATHS[prefix]}/"
    return SOUSEHA


def open_url(url: str) -> None:
    if url == SOUSEHA:
        url = souseha_url()
    QDesktopServices.openUrl(QUrl(url))


class LinkRow(QWidget):
    """Icon, a title (with a quiet name beside it), one line, and an arrow."""

    def __init__(self, icon_name: str, title: str, who: str, sub: str, url: str, parent=None):
        super().__init__(parent)
        self.url = url
        layout = hbox(self, (2, 8, 2, 8), 12)
        tile = IconTile(icon_name, 30, 15)
        tile.follow_hover(self)
        layout.addWidget(tile)
        texts = vbox(None, (0, 0, 0, 0), 1)
        top = hbox(None, (0, 0, 0, 0), 6)
        top.addWidget(Text(title, "h3"))
        if who:
            top.addWidget(Text(who, "muted"))
        top.addStretch(1)
        texts.addLayout(top)
        texts.addWidget(Text(sub, "muted", wrap=True))
        layout.addLayout(texts, 1)
        layout.addWidget(IconLabel("chevron-right", 16, "ink3"))
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(url)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            open_url(self.url)
        super().mouseReleaseEvent(event)


class NotesBox(Card):
    """A version title over note lines that scroll inside a fixed height."""

    MAX_LIST_HEIGHT = 260

    def __init__(self, parent=None):
        super().__init__(parent)
        column = vbox(self, (16, 12, 8, 12), 8)
        self.title = Text("", "h3")
        column.addWidget(self.title)
        self.scroll = ScrollArea()
        disable_smooth_scroll(self.scroll)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(ScrollArea.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.scroll.viewport().setStyleSheet("background: transparent;")
        self.holder = QWidget()
        self.holder.setStyleSheet("background: transparent;")
        self.lines = vbox(self.holder, (0, 0, 8, 0), 4)
        self.scroll.setWidget(self.holder)
        column.addWidget(self.scroll)
        self.rows: list[Text] = []

    def set_notes(self, title: str, lines: list[str]) -> None:
        self.title.set_text(title)
        clear_layout(self.lines)
        self.rows = []
        for line in lines:
            row = hbox(None, (0, 0, 0, 0), 8)
            dot = Text("•")
            dot.setAlignment(Qt.AlignTop)
            row.addWidget(dot, 0, Qt.AlignTop)
            text = Text(line, wrap=True)
            row.addWidget(text, 1)
            self.lines.addLayout(row)
            self.rows.append(text)
        self._fit()

    def _fit(self) -> None:
        """As tall as the lines, up to MAX_LIST_HEIGHT; past that it scrolls."""
        width = self.scroll.viewport().width() or self.width()
        layout = self.lines
        wanted = (
            layout.heightForWidth(width) if layout.hasHeightForWidth() else -1
        )
        if wanted < 0:
            wanted = layout.sizeHint().height()
        self.scroll.setFixedHeight(max(1, min(wanted, self.MAX_LIST_HEIGHT)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


class PortableUpdaterPanel(Card):
    """Alas-style updater panel for portable/source runs with proxy controls."""

    check_started = Signal()
    check_finished = Signal(dict)
    check_failed = Signal(str)
    download_progress = Signal(int, int)
    update_staged = Signal(str)
    update_failed = Signal(str)

    PROXY_OPTIONS = (
        ("system", "系统代理"),
        ("manual", "手动代理"),
        ("direct", "直连"),
    )

    def __init__(self, app_dir: Path | None = None, parent=None):
        super().__init__(parent)
        self._app_dir = app_dir
        self._cfg = portable_updater.load_updater_config(self._app_dir)
        self._checking = False
        self._updating = False
        self._last_result: dict | None = None
        self._local_commit = portable_updater.read_local_commit(self._app_dir)

        root = vbox(self, (20, 16, 20, 16), 12)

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

        self.progress_label = Text("", "sub", wrap=True)
        self.progress_label.hide()
        root.addWidget(self.progress_label)

        # Comparison table: 本地 vs 上游仓库
        self.compare_table = self._make_table(("来源", "SHA1", "作者", "提交时间", "提交信息"), 2)
        self.compare_table.setColumnWidth(0, 84)
        self.compare_table.setColumnWidth(1, 82)
        self.compare_table.setColumnWidth(2, 110)
        self.compare_table.setColumnWidth(3, 152)
        self.compare_table.setFixedHeight(92)
        root.addWidget(self.compare_table)
        self._fill_compare(self._local_commit, None)

        # Commit history table
        root.addWidget(Text("详细提交历史", "sub"))
        self.history_table = self._make_table(("SHA1", "作者", "提交时间", "提交信息"), 0)
        self.history_table.setColumnWidth(0, 82)
        self.history_table.setColumnWidth(1, 110)
        self.history_table.setColumnWidth(2, 152)
        self.history_table.setMinimumHeight(140)
        self.history_table.setMaximumHeight(240)
        root.addWidget(self.history_table)

        self.check_finished.connect(self._on_check_finished)
        self.check_failed.connect(self._on_check_failed)
        self.download_progress.connect(self._on_download_progress)
        self.update_staged.connect(self._on_update_staged)
        self.update_failed.connect(self._on_update_failed)

    @staticmethod
    def _make_table(headers: tuple[str, ...], rows: int) -> QTableWidget:
        table = QTableWidget(rows, len(headers))
        table.setObjectName("updaterTable")
        table.setHorizontalHeaderLabels([t(h) for h in headers])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setFocusPolicy(Qt.NoFocus)
        table.setShowGrid(True)
        table.setAlternatingRowColors(False)
        header = table.horizontalHeader()
        header.setObjectName("updaterHeader")
        header.setHighlightSections(False)
        header.setStretchLastSection(True)
        for col in range(len(headers) - 1):
            header.setSectionResizeMode(col, QHeaderView.Interactive)
        header.setSectionResizeMode(len(headers) - 1, QHeaderView.Stretch)
        return table

    @staticmethod
    def _cell(text: str, mono: bool = False, accent: bool = False) -> QTableWidgetItem:
        item = QTableWidgetItem(str(text or "-"))
        if mono:
            font = QFont()
            font.setFamilies(
                ["Cascadia Mono", "Consolas", "LXGW WenKai Screen", "LXGW WenKai", "Microsoft YaHei UI"]
            )
            font.setPixelSize(theme.font_px(12))
            item.setFont(font)
        if accent:
            item.setForeground(theme.color("accent"))
        return item

    def _fill_compare(
        self,
        local: portable_updater.CommitInfo,
        remote: portable_updater.CommitInfo | None,
    ) -> None:
        rows = (
            ("本地", local),
            (
                "上游仓库",
                remote
                or portable_updater.CommitInfo(
                    sha="",
                    short_sha="-",
                    author="-",
                    date="-",
                    message="点击「检查更新」获取上游最新提交",
                ),
            ),
        )
        for idx, (label, info) in enumerate(rows):
            self.compare_table.setItem(idx, 0, self._cell(t(label)))
            self.compare_table.setItem(idx, 1, self._cell(info.short_sha, mono=True))
            self.compare_table.setItem(idx, 2, self._cell(info.author))
            self.compare_table.setItem(idx, 3, self._cell(info.date, mono=True))
            self.compare_table.setItem(idx, 4, self._cell(info.message))
            self.compare_table.setRowHeight(idx, 30)

    def _fill_history(
        self,
        commits: list[portable_updater.CommitInfo],
        local_sha: str,
    ) -> None:
        self.history_table.setRowCount(len(commits))
        newer = bool(local_sha)
        for idx, info in enumerate(commits):
            if local_sha and info.sha == local_sha:
                newer = False
            self.history_table.setItem(idx, 0, self._cell(info.short_sha, mono=True, accent=newer))
            self.history_table.setItem(idx, 1, self._cell(info.author))
            self.history_table.setItem(idx, 2, self._cell(info.date, mono=True))
            self.history_table.setItem(idx, 3, self._cell(info.message))
            self.history_table.setRowHeight(idx, 28)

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

    def apply_check_result(self, result: dict) -> None:
        self._last_result = result
        local = result["local"]
        remote = result["remote"]
        commits = result.get("commits") or []
        self._fill_compare(local, remote)
        self._fill_history(commits, local.sha)
        self._sync_proxy_ui()

    def check_for_updates(self) -> None:
        if self._checking or self._updating:
            return
        self._on_proxy_input_saved()
        self._checking = True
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
        self.apply_check_result(result)

    def _on_check_failed(self, _message: str) -> None:
        self._checking = False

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
                )
            except Exception as exc:
                self.update_failed.emit(str(exc))
                return
            self.update_staged.emit(str(staging))

        threading.Thread(target=worker, daemon=True, name="portable-update-download").start()

    def _on_download_progress(self, downloaded: int, total: int) -> None:
        done_mb = downloaded / (1024 * 1024)
        if total > 0:
            total_mb = total / (1024 * 1024)
            pct = min(100, int(downloaded * 100 / total))
            self.progress_label.set_text(
                f"正在下载更新包… {done_mb:.1f} / {total_mb:.1f} MB ({pct}%)"
            )
        else:
            self.progress_label.set_text(f"正在下载更新包… {done_mb:.1f} MB")
        self.progress_label.show()

    def _on_update_staged(self, _staging: str) -> None:
        self._updating = False
        self.progress_label.set_text(t("更新包已就绪，正在重启并应用更新…"))
        self.progress_label.show()

    def _on_update_failed(self, _message: str) -> None:
        self._updating = False
        self.progress_label.hide()


def _card_uses_pyappify(card) -> bool:
    """Return True only when ``card`` is backed by an active PyAppify launcher."""
    if card is None:
        return False
    if portable_updater.can_apply_in_place():
        return False
    if hasattr(card, "pyappify_module"):
        mod = card.pyappify_module
        return bool(getattr(mod, "pyappify_version", None) or getattr(mod, "app_version", None))
    return True


class AboutPage(Page):
    interval = 5000

    def __init__(self, window, sidebar=None):
        super().__init__("shellAbout", "关于", "版本、更新和致谢")
        self._window = window
        self._sidebar = sidebar
        self.update_card = None
        self.portable_updater: PortableUpdaterPanel | None = None
        self._build_version()
        if self.update_card is None:
            self._build_portable_updater()
        self._build_version_change()
        self._build_notice()
        self._build_credits()
        self.body.addStretch(1)

    # ---------------------------------------------------------- 版本

    def _section(self, title: str):
        self.body.addWidget(Text(title, "eyebrow"))
        card = Card()
        column = vbox(card, (16, 8, 16, 8), 0)
        self.body.addWidget(card)
        return column

    def _build_version(self) -> None:
        """Two cards side by side (Leo 10-14, 方案 B): the tool and GitHub on
        the left; this version, the update state, 检查更新 and 切换版本 on
        the right.

        The version list and test-version box are ok's own, moved out of its
        ``UpdateCard`` so its check, notes and restart keep working; its
        buttons stay in the card, which is kept as a hidden holder.
        """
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
            left.addWidget(LinkRow("code", "GitHub", "", "源代码、下载、问题反馈", PROJECT_URL))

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
        self.status_text.setStyleSheet("font-size: 17px;")
        self.status_text.hide()
        state.addWidget(self.status_text, 1, Qt.AlignVCenter)
        state.addStretch(1)
        # Shrinks into a spinner while checking, then a check (Leo 2026-11-24).
        self.check_button = ProgressButton(
            "检查更新", "primary", "refresh-cw", on_click=self.check_for_updates
        )
        self._checking = False
        state.addWidget(self.check_button, 0, Qt.AlignVCenter)
        self.portable_update_button = Button(
            "立即更新", "primary", "download", on_click=self._start_portable_update
        )
        self.portable_update_button.hide()
        state.addWidget(self.portable_update_button, 0, Qt.AlignVCenter)
        right.addLayout(state)
        self.error_text = Text("", "bad", wrap=True)
        self.error_text.hide()
        right.addWidget(self.error_text)

        card = getattr(getattr(self._window, "about_tab", None), "update_card", None)
        if not _card_uses_pyappify(card):
            if isinstance(card, QWidget):
                card.hide()
            return
        self.update_card = card
        card.setParent(update)
        card.hide()
        right.addWidget(Separator())
        strip = QWidget()
        self.version_strip = strip
        row = hbox(strip, (0, 2, 0, 2), 10)
        self.switch_icon = IconLabel("history", 16, "ink3")
        row.addWidget(self.switch_icon, 0, Qt.AlignVCenter)
        self.switch_label = Text("切换版本", "sub")
        row.addWidget(self.switch_label, 0, Qt.AlignVCenter)
        for name in ("version_combo", "test_version_checkbox"):
            widget = getattr(card, name, None)
            if isinstance(widget, QWidget):
                widget.setParent(strip)
                row.addWidget(widget, 0, Qt.AlignVCenter)
        checkbox = getattr(card, "test_version_checkbox", None)
        if isinstance(checkbox, QWidget):
            checkbox.setText(t("包含测试版"))
        row.addStretch(1)
        # ok's own buttons stay in the hidden card; these violet twins press
        # them and copy their text, so update and download work as before.
        self.download_button = Button("", "secondary", "download", on_click=self._press("download_button"))
        self.apply_button = Button("", "primary", "download", on_click=self._press("update_button"))
        row.addWidget(self.download_button, 0, Qt.AlignVCenter)
        row.addWidget(self.apply_button, 0, Qt.AlignVCenter)
        right.addWidget(strip)
        self._hook_update_card(card)
        try:
            card.check_started.connect(self._check_started)
        except Exception as exc:
            logger.warning(f"about page: no check-started signal ({exc})")
        try:
            card.update_available_changed.connect(self._update_available)
        except Exception as exc:
            logger.warning(f"about page: no update signal ({exc})")
        self._sync_controls()

    def _hook_update_card(self, card) -> None:
        """Mirror the card's state in the new controls after each of its steps."""

        def after(name, follow):
            original = getattr(card, name, None)
            if not callable(original):
                return

            def wrapped(*args, **kwargs):
                result = original(*args, **kwargs)
                follow(*args, **kwargs)
                return result

            setattr(card, name, wrapped)

        after("_set_status", self._show_status)
        after("_set_busy", lambda *_a, **_k: self._sync_controls())
        after("_set_version_controls_visible", lambda *_a, **_k: self._sync_controls())
        after("_selection_changed", lambda *_a, **_k: self._sync_controls())
        combo = getattr(card, "version_combo", None)
        if isinstance(combo, QWidget) and hasattr(combo, "currentIndexChanged"):
            combo.currentIndexChanged.connect(lambda *_: self._sync_controls())

    def _show_status(self, message="", error=False, *_args) -> None:
        """「已是最新版本」 in green beside the button; errors get their own line."""
        card = self.update_card
        tr = getattr(card, "tr", lambda text: text)
        message = str(message or "")
        if self._checking and message != tr("Checking for updates…"):
            # The first word after 「正在检查」 is the result: a check when the
            # list came back (newest or not), plain button again on an error.
            self._checking = False
            self.check_button.finish(not error)
        if error:
            self.status_text.hide()
            self.status_icon.hide()
            self.error_text.set_text(message)
            self.error_text.setVisible(bool(message))
            self._sync_controls()
            return
        self.error_text.hide()
        if message == tr("Click to check for updates"):
            message = ""
        latest = message == tr("No updates available.")
        set_prop(self.status_text, "role", "ok" if latest else "sub")
        self.status_text.set_text(message)
        self.status_text.setVisible(bool(message))
        self.status_icon.set_icon("circle-check" if latest else "loader-circle", "ok" if latest else "ink3")
        self.status_icon.setVisible(bool(message))
        self._sync_controls()

    def _press(self, name: str):
        def press():
            button = getattr(self.update_card, name, None)
            if button is not None and button.isEnabled():
                button.click()

        return press

    def _sync_controls(self) -> None:
        card = self.update_card
        if card is None:
            return
        busy = bool(getattr(card, "_busy", False))
        # While its own check runs the button spins (and ignores clicks)
        # instead of turning grey.
        self.check_button.setEnabled(not busy or self.check_button.working())
        combo = getattr(card, "version_combo", None)
        listed = isinstance(combo, QWidget) and not combo.isHidden()
        self.switch_label.setVisible(listed)
        self.switch_icon.setVisible(listed)
        # 「目前版本」 greyed out said nothing; 更新 shows only when another
        # version is picked, 下载 only when the check failed.
        for mine, name, shown in (
            (self.apply_button, "update_button", lambda b: b.isEnabled()),
            (self.download_button, "download_button", lambda b: not b.isHidden()),
        ):
            button = getattr(card, name, None)
            visible = isinstance(button, QWidget) and shown(button)
            if visible and mine.text() != button.text():
                mine.setText(button.text())
            mine.setVisible(visible)

    def _update_available(self, available: bool) -> None:
        set_pill(self.update_pill, "有新版本" if available else "", "run" if available else None)
        if self._sidebar is not None and "about" in getattr(self._sidebar, "items", {}):
            self._sidebar.items["about"].set_badge(t("新") if available else "")

    def _check_started(self) -> None:
        self._checking = True
        self.check_button.start()

    def check_for_updates(self) -> None:
        if self.check_button.working():
            return
        if self.update_card is not None:
            self.update_card.check_for_updates()
            return
        if self.portable_updater is not None:
            self.portable_updater.check_for_updates()

    def _build_portable_updater(self) -> None:
        self.body.addWidget(Text("更新器", "eyebrow"))
        self.portable_updater = PortableUpdaterPanel()
        self.body.addWidget(self.portable_updater)
        self.portable_updater.check_started.connect(self._portable_check_started)
        self.portable_updater.check_finished.connect(self._portable_check_finished)
        self.portable_updater.check_failed.connect(self._portable_check_failed)
        self.portable_updater.update_staged.connect(self._portable_update_staged)
        self.portable_updater.update_failed.connect(self._portable_update_failed)

    def schedule_portable_check(self) -> None:
        if self.update_card is not None or self.portable_updater is None:
            return
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return
        if not portable_updater.can_apply_in_place():
            return
        cfg = portable_updater.load_updater_config()
        if not cfg.get("auto_check_on_start", True):
            return
        QTimer.singleShot(2500, self.check_for_updates)

    def _portable_check_started(self) -> None:
        self._checking = True
        self.error_text.hide()
        self.check_button.start()

    def _portable_check_finished(self, result: dict) -> None:
        self._checking = False
        self.check_button.finish(True)
        self.error_text.hide()
        has_update = bool(result.get("has_update"))
        behind = int(result.get("behind_count") or 0)
        self._update_available(has_update)
        if has_update:
            msg = (
                tf("发现新版本（领先 {n} 个提交）", n=behind)
                if behind > 0
                else t("发现新版本")
            )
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
        self.check_button.finish(False)
        self.status_text.hide()
        self.status_icon.hide()
        self.error_text.set_text(message)
        self.error_text.show()

    def _start_portable_update(self) -> None:
        if self.portable_updater is None:
            return
        self.error_text.hide()
        self.check_button.setEnabled(False)
        self.portable_update_button.setEnabled(False)
        self.portable_updater.start_update()

    def _portable_update_staged(self, staging_path: str) -> None:
        portable_updater.launch_detached_apply(portable_updater.app_root(), Path(staging_path))
        app = QApplication.instance()
        if app is not None:
            QTimer.singleShot(200, app.quit)

    def _portable_update_failed(self, message: str) -> None:
        self.check_button.setEnabled(True)
        self.portable_update_button.setEnabled(True)
        self.error_text.set_text(message)
        self.error_text.show()

    def _build_version_change(self) -> None:
        """更新内容: one scrolling list with a dot on every line (Leo 10-10).

        It shows what the last update brought (the launcher reopens the
        tool here after one), else what this version brought, and follows
        the version picked in the update controls.  The controls' own notes
        stay hidden so the list is never shown twice.
        """
        self._notes = update_notes.load()
        self._startup = None
        try:
            from ok.ui.qt.util.pyappify_startup import get_startup_version_change

            self._startup = get_startup_version_change()
        except Exception:
            self._startup = None
        self.notes_label = Text("更新内容", "eyebrow")
        self.body.addWidget(self.notes_label)
        self.notes_box = NotesBox()
        self.body.addWidget(self.notes_box)
        card = self.update_card
        if card is not None and hasattr(card, "_set_notes"):
            notes_edit = getattr(card, "notes_edit", None)
            if notes_edit is not None:
                notes_edit.hide()
                notes_edit.setMaximumHeight(0)
            card._set_notes = self._picked_version_notes
        self._show_default_notes()

    def _current_version(self) -> str:
        from ok import og

        config = getattr(og, "config", None) or {}
        card_version = getattr(self.update_card, "current_version", "") if self.update_card else ""
        return str(card_version or config.get("version") or "")

    def _show_notes(self, title: str, lines: list[str]) -> None:
        self.notes_box.set_notes(title, lines)
        self.notes_label.setVisible(bool(lines))
        self.notes_box.setVisible(bool(lines))

    def _show_default_notes(self) -> None:
        change = self._startup
        if change and getattr(change, "from_version", None):
            old, new = change.from_version, change.to_version
            lines = update_notes.notes_between(self._notes, old, new)
            if lines is None:
                lines = update_notes.split_lines(getattr(change, "content", "") or "")
            self._show_notes(f"{old} → {new}", lines)
            return
        current = self._current_version()
        lines = update_notes.notes_between(self._notes, None, current) or []
        if not lines and change:
            lines = update_notes.split_lines(getattr(change, "content", "") or "")
        self._show_notes(current, lines)

    def _picked_version_notes(self, text: str) -> None:
        """Stands in for the update controls' notes: they land in 更新内容."""
        card = self.update_card
        combo = getattr(card, "version_combo", None)
        target = combo.currentText() if combo is not None else ""
        current = self._current_version()
        same = update_notes.version_key(target) == update_notes.version_key(current)
        if not text or not target or same:
            self._show_default_notes()
            return
        lines = update_notes.notes_between(self._notes, current, target)
        if lines is None:
            lines = update_notes.split_lines(text)
        self._show_notes(f"{current} → {target}", lines)

    # ---------------------------------------------------------- 使用须知 / 致谢

    def _build_notice(self) -> None:
        column = self._section("使用须知")
        # Bare lines, unlike the padded rows of the other cards: the same air
        # as those rows around them (they sat on the card's edges, 2026-10-22 check).
        column.setContentsMargins(20, 14, 20, 14)
        column.setSpacing(4)
        for line in NOTICE:
            column.addWidget(Text(f"•  {t(line)}", "sub", wrap=True))

    def _build_credits(self) -> None:
        column = self._section("致谢（参考或使用了这些项目）")
        grid_host = QWidget()
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(0)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self.credit_rows: list[LinkRow] = []
        rows = (len(CREDITS) + 1) // 2
        for index, credit in enumerate(CREDITS):
            line, col = divmod(index, 2)
            row = LinkRow("star", credit.name, credit.who, credit.what, credit.url)
            self.credit_rows.append(row)
            grid.addWidget(row, line * 2, col)
            if line < rows - 1:
                grid.addWidget(Separator(), line * 2 + 1, col)
        column.addWidget(grid_host)
