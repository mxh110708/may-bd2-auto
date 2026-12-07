"""Alas-inspired 3-layer left navigation: slim workspace rail + collapsible grouped tree + status footer."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QWidget,
)

from src.ui.shell import clone_flow, data, icons, motion, theme
from src.ui.shell.safe import guarded
from src.ui.shell.widgets import (
    Bar,
    Segmented,
    Spinner,
    StateIcon,
    Text,
    draw_fitted,
    hbox,
    t,
    tf,
    vbox,
)

ICON_FILE = Path(__file__).resolve().parents[3] / "icons" / "icon.png"
RAIL_WIDTH = 54
TREE_WIDTH = 176
SIDE_WIDTH = RAIL_WIDTH + TREE_WIDTH
THEME_LABELS = {"light": "淡紫", "dark": "深色"}

RAIL_SPECS = (
    ("daily", "日常", "calendar-check", "日常与报表"),
    ("tools", "工具", "hammer", "独立工具与插件"),
    ("manage", "管理", "settings", "插件与系统设置"),
)
RAIL_DEFAULT_PAGE = {
    "daily": "home",
    "tools": "tools",
    "manage": "plugins",
}


def _mix(a: QColor, b: QColor, amount: float) -> QColor:
    if amount <= 0:
        return a
    if amount >= 1:
        return b
    return QColor.fromRgbF(
        a.redF() + (b.redF() - a.redF()) * amount,
        a.greenF() + (b.greenF() - a.greenF()) * amount,
        a.blueF() + (b.blueF() - a.blueF()) * amount,
        a.alphaF() + (b.alphaF() - a.alphaF()) * amount,
    )


class _RailButton(QAbstractButton):
    """Layer-1 slim vertical rail button (icon + 2-char label + active left bar + running dot)."""

    def __init__(self, key: str, label: str, icon_name: str, parent=None):
        super().__init__(parent)
        self.key = key
        self._label = t(label)
        self._icon = icon_name
        self._selected = False
        self._running = False
        self._hover = 0.0
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(40)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._hover_anim.valueChanged.connect(self._set_hover)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedSize(RAIL_WIDTH - 8, 48)

    def set_selected(self, selected: bool) -> None:
        if selected != self._selected:
            self._selected = selected
            self.update()

    def set_running(self, running: bool) -> None:
        if running != self._running:
            self._running = running
            self.update()

    def enterEvent(self, event):
        self._fade_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._fade_hover(0.0)
        super().leaveEvent(event)

    def _fade_hover(self, target: float) -> None:
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover)
        self._hover_anim.setEndValue(target)
        self._hover_anim.start()

    def _set_hover(self, value) -> None:
        self._hover = float(value)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        box = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        corner = theme.corner(8, 10)
        if self._selected:
            painter.setPen(QPen(theme.color("nav_on_line"), 1))
            painter.setBrush(theme.color("nav_on"))
            painter.drawRoundedRect(box, corner, corner)
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.color("primary"))
            painter.drawRoundedRect(QRectF(1.5, 11, 3, self.height() - 22), 1.5, 1.5)
        elif self._hover > 0:
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.color("ink", 0.06 * self._hover))
            painter.drawRoundedRect(box, corner, corner)

        icon_color = theme.color("primary" if self._selected else "nav_icon")
        text_color = theme.color("nav_on_ink" if self._selected else "ink2")
        icons.paint(
            painter,
            QRectF((self.width() - 18) / 2, 7, 18, 18),
            self._icon,
            icon_color,
            1.9,
        )
        font = QFont(self.font())
        font.setPixelSize(theme.font_px(11))
        font.setWeight(theme.body_weight())
        painter.setFont(font)
        painter.setPen(text_color)
        painter.drawText(QRectF(0, 27, self.width(), 16), Qt.AlignCenter, self._label)

        if self._running:
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.color("badge_run_ink"))
            painter.drawEllipse(QRectF(self.width() - 11, 6, 6, 6))


class _GroupHeader(QAbstractButton):
    """Collapsible group header (▸ / ▾ + group title + optional collapsed running spinner)."""

    def __init__(self, title: str, expanded: bool = True, parent=None):
        super().__init__(parent)
        self._title = t(title)
        self._expanded = expanded
        self._running = False
        self._hover = 0.0
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(40)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._hover_anim.valueChanged.connect(self._set_hover)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedHeight(26)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._spin = Spinner(11, self, colour="badge_run_ink")
        self._spin.hide()

    def set_expanded(self, expanded: bool) -> None:
        if expanded != self._expanded:
            self._expanded = expanded
            self._place_spinner()
            self.update()

    def set_running(self, running: bool) -> None:
        if running != self._running:
            self._running = running
            self._place_spinner()
            self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_spinner()

    def _place_spinner(self) -> None:
        show = self._running and not self._expanded
        self._spin.setVisible(show)
        if show:
            self._spin.move(self.width() - 18, (self.height() - 11) // 2)

    def enterEvent(self, event):
        self._fade_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._fade_hover(0.0)
        super().leaveEvent(event)

    def _fade_hover(self, target: float) -> None:
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover)
        self._hover_anim.setEndValue(target)
        self._hover_anim.start()

    def _set_hover(self, value) -> None:
        self._hover = float(value)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self._hover > 0:
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.color("ink", 0.04 * self._hover))
            painter.drawRoundedRect(QRectF(self.rect()), theme.corner(5), theme.corner(5))
        chevron = "chevron-down" if self._expanded else "chevron-right"
        icons.paint(painter, QRectF(4, (self.height() - 13) / 2, 13, 13), chevron, theme.color("ink3"), 2.0)
        font = QFont(self.font())
        font.setPixelSize(theme.font_px(11))
        theme.strong(font)
        painter.setFont(font)
        painter.setPen(theme.color("ink2"))
        painter.drawText(QRectF(20, 0, self.width() - 36, self.height()), Qt.AlignVCenter | Qt.AlignLeft, self._title)


class _NavGroup(QWidget):
    """Collapsible navigation group inside Layer-2 tree."""

    def __init__(self, title: str, expanded: bool = True, parent=None):
        super().__init__(parent)
        self._expanded = expanded
        root = vbox(self, (0, 2, 0, 2), 2)
        self.header = _GroupHeader(title, expanded, self)
        self.header.clicked.connect(self.toggle)
        root.addWidget(self.header)
        self.body = QWidget(self)
        self.body_layout = vbox(self.body, (8, 0, 0, 0), 2)
        self.body.setVisible(expanded)
        root.addWidget(self.body)

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        if expanded == self._expanded:
            return
        self._expanded = expanded
        self.header.set_expanded(expanded)
        self.body.setVisible(expanded)

    def toggle(self) -> None:
        self.set_expanded(not self._expanded)

    def add_item(self, widget: QWidget) -> None:
        self.body_layout.addWidget(widget)

    def set_running(self, running: bool) -> None:
        self.header.set_running(running)


class NavItem(QAbstractButton):
    """Layer-2 tree leaf row: icon + label + optional right badge + Alas-style left accent bar."""

    def __init__(self, key: str, label: str, icon_name: str, parent=None, strong=False, muted=False):
        super().__init__(parent)
        self.key = key
        self._label = t(label)
        self._strong = strong
        self._muted = muted
        self._icon = icon_name
        self._selected = False
        self._hover = 0.0
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(40)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._hover_anim.valueChanged.connect(self._set_hover)
        self._badge = ""
        self._badge_kind = ""
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(32)
        self._spin = Spinner(11, self, colour="badge_run_ink")
        self._spin.hide()

    def set_selected(self, selected: bool) -> None:
        if selected != self._selected:
            self._selected = selected
            self.update()

    def set_badge(self, text: str, kind: str = "") -> None:
        text = t(text)
        if (text, kind) != (self._badge, self._badge_kind):
            self._badge, self._badge_kind = text, kind
            self._place_spinner()
            self.update()

    def _label_font(self) -> QFont:
        font = QFont(self.font())
        font.setPixelSize(theme.font_px(12))
        font.setWeight(theme.body_weight())
        return font

    def sizeHint(self) -> QSize:
        return QSize(TREE_WIDTH - 16, 32)

    def enterEvent(self, event):
        self._fade_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._fade_hover(0.0)
        super().leaveEvent(event)

    def _fade_hover(self, target: float) -> None:
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover)
        self._hover_anim.setEndValue(target)
        self._hover_anim.start()

    def _set_hover(self, value) -> None:
        self._hover = float(value)
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_spinner()

    def _badge_font(self) -> QFont:
        font = QFont(self.font())
        font.setPixelSize(theme.font_px(10))
        return theme.strong(font)

    def _badge_rect(self) -> QRectF:
        metrics = QFontMetrics(self._badge_font())
        text_w = metrics.horizontalAdvance(self._badge) if self._badge else 0
        spin_w = 13 if self._badge_kind == "run" else 0
        width = max(18, text_w + spin_w + 10)
        return QRectF(self.width() - 4 - width, (self.height() - 17) / 2, width, 17)

    def _place_spinner(self) -> None:
        running = self._badge_kind == "run"
        self._spin.setVisible(running)
        if running:
            rect = self._badge_rect()
            self._spin.move(round(rect.x() + 4), round(rect.y() + 3))
            self._spin.raise_()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        corner = theme.corner(6, 10)
        if self._selected:
            painter.setPen(QPen(theme.color("nav_on_line"), 1))
            painter.setBrush(theme.color("nav_on"))
            painter.drawRoundedRect(box, corner, corner)
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.color("primary"))
            painter.drawRoundedRect(QRectF(1.0, 7.0, 3.0, self.height() - 14.0), 1.5, 1.5)
        elif self._hover > 0:
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.color("ink", 0.05 * self._hover))
            painter.drawRoundedRect(box, corner, corner)

        fg = theme.color("nav_on_ink" if self._selected else ("ink3" if self._muted else "ink"))
        icon_color = theme.color(
            "primary" if self._selected else ("ink3" if self._muted else "nav_icon")
        )
        side = 15 + (1.2 * self._hover if not self._selected else 0.0)
        icons.paint(
            painter,
            QRectF(10, (self.height() - side) / 2, side, side),
            self._icon,
            icon_color,
            1.85,
        )
        painter.setFont(self._label_font())
        painter.setPen(fg)
        badge_space = 0
        if self._badge or self._badge_kind == "run":
            badge_space = int(self._badge_rect().width()) + 6
        text_rect = QRectF(31, 0, max(20, self.width() - 34 - badge_space), self.height())
        elided = QFontMetrics(self._label_font()).elidedText(
            self._label, Qt.ElideRight, int(text_rect.width())
        )
        painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, elided)
        if not self._badge and self._badge_kind != "run":
            return
        rect = self._badge_rect()
        if self._badge_kind == "run":
            bg, ink = theme.color("badge_run"), theme.color("badge_run_ink")
        elif self._badge_kind == "ok":
            bg, ink = theme.color("badge_ok"), theme.color("ok")
        elif self._badge_kind == "must":
            bg, ink = theme.color("badge_must"), theme.color("badge_must_ink")
        elif self._selected:
            bg, ink = theme.color("badge_on"), theme.color("badge_on_ink")
        else:
            bg, ink = theme.color("badge"), theme.color("badge_ink")
        painter.setPen(Qt.NoPen)
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, theme.corner(4, 8), theme.corner(4, 8))
        if self._badge_kind == "ok" and self._badge == "✓":
            icons.paint(
                painter, QRectF(rect.center().x() - 5.5, rect.y() + 3, 11, 11), "check", ink, 2.6
            )
            return
        painter.setPen(ink)
        painter.setFont(self._badge_font())
        offset = 13 if self._badge_kind == "run" else 0
        painter.drawText(rect.adjusted(offset, 0, 0, 0), Qt.AlignCenter, self._badge)


class Sidebar(QWidget):
    """Alas-inspired 3-layer sidebar: Layer 1 slim rail + Layer 2 collapsible grouped tree + footer."""

    navigate = Signal(str)

    # Kept as canonical metadata tuples for callers & tests (guide stays above settings in BOTTOM).
    PAGES = (
        ("home", "首页", "house"),
        ("report", "今日报表", "list-checks"),
        ("daily", "任务设置", "calendar-check"),
        ("trade", "每日跑商", "coins"),
        ("map", "每周跑图", "map"),
        ("tools", "工具总览", "hammer"),
        ("story", "推剧情", "scroll-text"),
        ("talos", "塔洛斯教材", "swords"),
        ("gacha", "无限抽抽乐", "roulette"),
        ("skill_practice", "技能练习", "zap"),
    )
    BOTTOM = (
        ("guide", "使用说明", "book-open"),
        ("problem", "问题反馈", "message-circle-warning"),
        ("clone", "桌面分身", "monitor"),
        ("plugins", "扩展插件", "plug"),
        ("settings", "设置", "settings"),
        ("about", "关于", "info"),
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("shellSide")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedWidth(SIDE_WIDTH)

        self._root_layout = hbox(self, (0, 0, 0, 0), 0)
        self.items: dict[str, NavItem] = {}
        self._plugin_keys: list[str] = []
        self._selected: str | None = None
        self._active_rail: str = "daily"
        self._key_to_rail: dict[str, str] = {}
        self._key_to_group: dict[str, _NavGroup] = {}
        self.rail_buttons: dict[str, _RailButton] = {}
        self.groups: dict[str, _NavGroup] = {}

        # ---- Layer 1: Slim Icon Rail ----
        self.rail = QWidget(self)
        self.rail.setFixedWidth(RAIL_WIDTH)
        rail_layout = vbox(self.rail, (4, 14, 4, 12), 6)
        logo = QWidget(self.rail)
        logo.setFixedSize(30, 30)
        self._logo_pixmap = QPixmap(str(ICON_FILE)) if ICON_FILE.exists() else QPixmap()
        logo.paintEvent = lambda _e, w=logo: self._paint_logo(w)
        rail_layout.addWidget(logo, 0, Qt.AlignHCenter)
        rail_layout.addSpacing(8)
        for rail_key, label, icon_name, _sub in RAIL_SPECS:
            btn = _RailButton(rail_key, label, icon_name, self.rail)
            btn.clicked.connect(lambda *_a, rk=rail_key: self._rail_clicked(rk))
            self.rail_buttons[rail_key] = btn
            rail_layout.addWidget(btn, 0, Qt.AlignHCenter)
        rail_layout.addStretch(1)
        self._root_layout.addWidget(self.rail)

        # ---- Layer 2: Collapsible Grouped Tree + Theme + Footer ----
        self.tree_col = QWidget(self)
        self.tree_col.setFixedWidth(TREE_WIDTH)
        tree_layout = vbox(self.tree_col, (8, 12, 10, 12), 6)

        header_box = vbox(None, (4, 2, 4, 4), 1)
        header_box.addWidget(Text("May BD2 Auto", "h3", self.tree_col))
        self.rail_subtitle = Text("日常与报表", "muted", self.tree_col, elide=True)
        header_box.addWidget(self.rail_subtitle)
        tree_layout.addLayout(header_box)

        self.tree_scroll = QScrollArea(self.tree_col)
        self.tree_scroll.setFrameShape(QFrame.NoFrame)
        self.tree_scroll.setWidgetResizable(True)
        self.tree_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tree_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.tree_scroll.setAutoFillBackground(False)
        self.tree_scroll.viewport().setAutoFillBackground(False)
        self.tree_scroll.setStyleSheet("background: transparent; border: none;")
        self.tree_scroll.viewport().setStyleSheet("background: transparent;")

        self.tree_stack = QStackedWidget(self.tree_scroll)
        self.tree_stack.setAutoFillBackground(False)
        self.tree_stack.setStyleSheet("background: transparent;")
        self._rail_pages: dict[str, QWidget] = {}
        self._build_daily_tree()
        self._build_tools_tree()
        self._build_manage_tree()
        self.tree_scroll.setWidget(self.tree_stack)
        tree_layout.addWidget(self.tree_scroll, 1)

        self.theme_switch = Segmented(THEME_LABELS, self._theme_now(), self.tree_col, labels=THEME_LABELS)
        self.theme_switch.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.theme_switch.changed.connect(self._switch_theme)
        tree_layout.addWidget(self.theme_switch)
        self.footer = _StatusFooter(self.tree_col)
        tree_layout.addWidget(self.footer)
        self._root_layout.addWidget(self.tree_col)

        self._switch_rail("daily", navigate_default=False)

        self._timer = QTimer(self)
        self._timer.setInterval(1500)
        self._map_timer = QTimer(self)
        self._map_timer.setInterval(20000)
        self.refresh = guarded("sidebar refresh", self._refresh_now, self._timer.stop)
        self._refresh_map = guarded(
            "sidebar map badge", self._refresh_map_now, self._map_timer.stop
        )
        self._timer.timeout.connect(self.refresh)
        self._map_timer.timeout.connect(self._refresh_map)
        self.apply_style()
        theme.on_theme_changed(self, self.apply_style)

    def _build_daily_tree(self) -> None:
        container = QWidget(self.tree_stack)
        container.setAutoFillBackground(False)
        container.setStyleSheet("background: transparent;")
        layout = vbox(container, (0, 0, 2, 0), 2)
        for key, label, icon_name in (
            ("home", "首页", "house"),
            ("report", "今日报表", "list-checks"),
        ):
            layout.addWidget(self._register_item(key, label, icon_name, "daily", None, container))
        group = _NavGroup("日常任务", expanded=True, parent=container)
        self.groups["daily_tasks"] = group
        for key, label, icon_name in (
            ("daily", "任务设置", "calendar-check"),
            ("trade", "跑商", "coins"),
            ("map", "跑图", "map"),
        ):
            group.add_item(self._register_item(key, label, icon_name, "daily", group, group.body))
        layout.addWidget(group)
        layout.addStretch(1)
        self._rail_pages["daily"] = container
        self.tree_stack.addWidget(container)

    def _build_tools_tree(self) -> None:
        container = QWidget(self.tree_stack)
        container.setAutoFillBackground(False)
        container.setStyleSheet("background: transparent;")
        layout = vbox(container, (0, 0, 2, 0), 2)
        layout.addWidget(self._register_item("tools", "工具总览", "hammer", "tools", None, container))
        vision_group = _NavGroup("纯视觉工具", expanded=True, parent=container)
        self.groups["vision_tools"] = vision_group
        for key, label, icon_name in (
            ("story", "推剧情", "scroll-text"),
            ("talos", "塔洛斯教材", "swords"),
            ("gacha", "无限抽抽乐", "roulette"),
            ("skill_practice", "技能练习", "zap"),
        ):
            vision_group.add_item(
                self._register_item(key, label, icon_name, "tools", vision_group, vision_group.body)
            )
        layout.addWidget(vision_group)

        plugin_group = _NavGroup("扩展插件", expanded=True, parent=container)
        self.groups["plugin_tools"] = plugin_group
        self._empty_plugins_item = NavItem(
            "_install_plugins", "前往安装插件", "plug", plugin_group.body, muted=True
        )
        self._empty_plugins_item.clicked.connect(lambda *_a: self.navigate.emit("plugins"))
        plugin_group.add_item(self._empty_plugins_item)
        layout.addWidget(plugin_group)
        layout.addStretch(1)
        self._rail_pages["tools"] = container
        self.tree_stack.addWidget(container)

    def _build_manage_tree(self) -> None:
        container = QWidget(self.tree_stack)
        container.setAutoFillBackground(False)
        container.setStyleSheet("background: transparent;")
        layout = vbox(container, (0, 0, 2, 0), 2)
        env_group = _NavGroup("扩展与环境", expanded=True, parent=container)
        self.groups["manage_env"] = env_group
        for key, label, icon_name in (
            ("plugins", "扩展插件", "plug"),
            ("clone", "桌面分身", "monitor"),
        ):
            env_group.add_item(
                self._register_item(key, label, icon_name, "manage", env_group, env_group.body)
            )
        layout.addWidget(env_group)

        help_group = _NavGroup("帮助与设置", expanded=True, parent=container)
        self.groups["manage_help"] = help_group
        for key, label, icon_name in (
            ("guide", "使用说明", "book-open"),
            ("problem", "问题反馈", "message-circle-warning"),
            ("settings", "设置", "settings"),
            ("about", "关于", "info"),
        ):
            help_group.add_item(
                self._register_item(key, label, icon_name, "manage", help_group, help_group.body)
            )
        layout.addWidget(help_group)
        layout.addStretch(1)
        self._rail_pages["manage"] = container
        self.tree_stack.addWidget(container)

    def _register_item(
        self,
        key: str,
        label: str,
        icon_name: str,
        rail_key: str,
        group: _NavGroup | None,
        parent: QWidget,
    ) -> NavItem:
        item = NavItem(key, label, icon_name, parent)
        item.clicked.connect(lambda *_a, k=key: self.navigate.emit(k))
        self.items[key] = item
        self._key_to_rail[key] = rail_key
        if group is not None:
            self._key_to_group[key] = group
        return item

    def _rail_clicked(self, rail_key: str) -> None:
        self._switch_rail(rail_key, navigate_default=True)

    def _switch_rail(self, rail_key: str, *, navigate_default: bool) -> None:
        if rail_key not in self._rail_pages:
            return
        self._active_rail = rail_key
        for key, btn in self.rail_buttons.items():
            btn.set_selected(key == rail_key)
        self.tree_stack.setCurrentWidget(self._rail_pages[rail_key])
        subtitle = next((sub for rk, _lbl, _ico, sub in RAIL_SPECS if rk == rail_key), "")
        self.rail_subtitle.set_text(subtitle)
        if navigate_default and self._key_to_rail.get(self._selected or "") != rail_key:
            target = RAIL_DEFAULT_PAGE.get(rail_key)
            if target:
                self.navigate.emit(target)

    def active_rail(self) -> str:
        return self._active_rail

    @staticmethod
    def _theme_now() -> str:
        return "dark" if theme.isDarkTheme() else "light"

    def _switch_theme(self, mode: str) -> None:
        motion.switch_theme(mode, self.theme_switch.button(mode))
        self.theme_switch.set_value(self._theme_now())

    def sync_plugin_items(self, features: Sequence[tuple[str, str, str]]) -> None:
        static_keys = self.items.keys() - set(self._plugin_keys)
        wanted: dict[str, tuple[str, str]] = {}
        for key, label, icon_name in features:
            if key not in static_keys:
                wanted.setdefault(key, (label, icon_name))

        plugin_group = self.groups["plugin_tools"]
        for key in self._plugin_keys:
            if key in wanted:
                continue
            item = self.items.pop(key)
            self._key_to_rail.pop(key, None)
            self._key_to_group.pop(key, None)
            if self._selected == key:
                self.select(None)
            item.hide()
            plugin_group.body_layout.removeWidget(item)
            item.deleteLater()

        for index, (key, (label, icon_name)) in enumerate(wanted.items()):
            item = self.items.get(key)
            if item is None:
                new_item = self._register_item(
                    key, label, icon_name, "tools", plugin_group, plugin_group.body
                )
                plugin_group.body_layout.insertWidget(index, new_item)
            elif plugin_group.body_layout.indexOf(item) != index:
                plugin_group.body_layout.removeWidget(item)
                plugin_group.body_layout.insertWidget(index, item)

        self._plugin_keys = list(wanted)
        self._empty_plugins_item.setVisible(not self._plugin_keys)
        self.update()

    def _paint_logo(self, widget: QWidget) -> None:
        painter = QPainter(widget)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        if not self._logo_pixmap.isNull():
            draw_fitted(
                painter, QRectF(widget.rect()), self._logo_pixmap, widget.devicePixelRatioF()
            )

    def apply_style(self) -> None:
        self.setStyleSheet(theme.style_sheet())
        self.theme_switch.set_value(self._theme_now())
        inset = int(theme.shape("side_inset"))
        self.setFixedWidth(SIDE_WIDTH + 2 * inset)
        self._root_layout.setContentsMargins(inset, inset, inset, inset)
        for item in self.items.values():
            item.update()
        for btn in self.rail_buttons.values():
            btn.update()
        for group in self.groups.values():
            group.header.update()
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        inset = theme.shape("side_inset")
        if inset:
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.color("side"))
            panel = QRectF(self.rect()).adjusted(inset, inset, -inset / 2, -inset)
            painter.drawRoundedRect(panel, 22, 22)
        # Subtle divider between Layer-1 rail and Layer-2 tree
        divider_x = inset + RAIL_WIDTH - 0.5
        painter.setPen(QPen(theme.color("line"), 1))
        painter.drawLine(
            round(divider_x),
            round(inset + 14),
            round(divider_x),
            round(self.height() - inset - 14),
        )

    def select(self, key: str | None) -> None:
        self._selected = key if key in self.items else None
        if self._selected is not None:
            rail_key = self._key_to_rail.get(self._selected)
            if rail_key and rail_key != self._active_rail:
                self._switch_rail(rail_key, navigate_default=False)
            group = self._key_to_group.get(self._selected)
            if group is not None and not group.is_expanded():
                group.set_expanded(True)
        for item_key, item in self.items.items():
            item.set_selected(item_key == self._selected)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self._refresh_map()
        self._timer.start()
        self._map_timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        self._map_timer.stop()
        super().hideEvent(event)

    def _refresh_now(self) -> None:
        self._refresh_badges()
        self.footer.refresh()

    def _refresh_badges(self) -> None:
        from src.utils import sidecar_client

        plugin_busy_any = False
        for key in ("soul", "lastnight", "fishing", "territory", "territorydefense"):
            busy = sidecar_client.is_feature_busy(key) or clone_flow.remote_sidecar_busy(key)
            if busy:
                plugin_busy_any = True
            if key in self.items:
                self.items[key].set_badge("", "run" if busy else "")

        report, current = clone_flow.active_run()

        def _task_running(name: str, class_name: str = "") -> bool:
            task = data.task_by_name(name) if name else None
            if task is None and class_name:
                task = data.task_by_class_name(class_name)
            return (
                (current is task and task is not None)
                or (
                    getattr(current, "remote", False)
                    and getattr(current, "name", "") in (name, getattr(task, "name", ""))
                )
                or (report is not None and report.get("current") == name)
            )

        vision_busy_any = False
        for key, task_name, cls_name in (
            ("story", "", "MainStoryTask"),
            ("talos", "", "TalosTask"),
            ("gacha", "", "InfiniteGachaTask"),
            ("skill_practice", "技能练习", "SkillPracticeTask"),
        ):
            running = _task_running(task_name, cls_name)
            if running:
                vision_busy_any = True
            if key in self.items:
                self.items[key].set_badge("", "run" if running else "")

        batch_name = data.DAILY_BATCH
        batch = data.task_by_name(batch_name)
        children = [child for child in data.batch_cards(batch) if child.included]
        done = sum(1 for child in children if data.child_done(child))
        daily_running = report is not None and report.get("label") == batch_name
        if daily_running:
            rows = report.get("rows") or []
            finished = sum(1 for row in rows if row.get("state") in ("done", "skip", "fail"))
            self.items["daily"].set_badge(f"{finished}/{len(rows)}", "run")
        elif children:
            self.items["daily"].set_badge(
                f"{done}/{len(children)}", "ok" if done == len(children) else ""
            )
        else:
            self.items["daily"].set_badge("")

        trade_running = _task_running("每日跑商") or (
            report is not None and report.get("current") == "跑商"
        )
        if trade_running:
            self.items["trade"].set_badge("", "run")
        elif data.done_today("每日跑商"):
            self.items["trade"].set_badge("✓", "ok")
        else:
            self.items["trade"].set_badge("未运行")

        map_running = _task_running("每周跑图")
        if map_running:
            self.items["map"].set_badge("", "run")
        elif self._map_badge:
            from src.utils import accounts

            if self._map_badge_account != accounts.current_id():
                self._refresh_map_now()
            self.items["map"].set_badge(*self._map_badge)

        daily_group_busy = daily_running or trade_running or map_running
        self.groups["daily_tasks"].set_running(daily_group_busy)
        self.groups["vision_tools"].set_running(vision_busy_any)
        self.groups["plugin_tools"].set_running(plugin_busy_any)
        self.rail_buttons["daily"].set_running(daily_group_busy)
        self.rail_buttons["tools"].set_running(vision_busy_any or plugin_busy_any)

    _map_badge: tuple[str, str] | None = None
    _map_badge_account = ""

    def _refresh_map_now(self) -> None:
        from src.utils import accounts

        self._map_badge_account = accounts.current_id()
        progress = data.map_progress()
        if progress is None or not progress.cards:
            self._map_badge = ("", "")
            return
        done, total = progress.cards_done, len(progress.cards)
        self._map_badge = (f"{done}/{total}", "ok" if done == total else "")


class _StatusFooter(QFrame):
    """Game connection when idle; what is running (n/m, a thin bar) during a run."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("box", True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        layout = vbox(self, (10, 9, 10, 9), 3)
        top = hbox(None, (0, 0, 0, 0), 6)
        self.dot = StateIcon("off", 11)
        self.spin = Spinner(12)
        self.spin.hide()
        self.headline = Text("", "h3", elide=True)
        top.addWidget(self.dot)
        top.addWidget(self.spin)
        top.addWidget(self.headline, 1)
        layout.addLayout(top)
        self.bar = Bar(height=4)
        self.bar.hide()
        layout.addWidget(self.bar)
        self.line1 = Text("", "muted", elide=True)
        self.line2 = Text("", "muted", elide=True)
        layout.addWidget(self.line1)
        layout.addWidget(self.line2)
        self.on_click: Callable[[], None] | None = None

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and callable(self.on_click):
            self.on_click()
        super().mouseReleaseEvent(event)

    def refresh(self) -> None:
        report, current = clone_flow.active_run()
        if report is not None and report.get("rows"):
            rows = report["rows"]
            finished = sum(1 for row in rows if row.get("state") in ("done", "skip", "fail"))
            paused = bool(getattr(current, "paused", False))
            self._running("已暂停" if paused else "运行中")
            self.bar.set_value(finished / max(1, len(rows)), "run_bar")
            name = next(
                (row.get("name") for row in rows if row.get("key") == report.get("current")), ""
            )
            self.line1.set_text(name or report.get("label") or "")
            self.line2.set_text(tf("完成 {done} / {total} 项", done=finished, total=len(rows)))
            self.line2.show()
            return
        if current is not None:
            paused = bool(getattr(current, "paused", False))
            self._running("已暂停" if paused else "运行中")
            self.bar.hide()
            self.line1.set_text(data.tr(str(getattr(current, "name", ""))))
            self.line2.hide()
            return
        self.spin.hide()
        self.dot.show()
        self.bar.hide()
        window = data.game_window()
        if window["connected"]:
            self.dot.set_state("done")
            self.headline.set_text("已连接游戏")
            self.line1.set_text(window["title"] or "BrownDust II")
            self.line2.set_text(window["size"])
            self.line2.setVisible(bool(window["size"]))
        else:
            self.dot.set_state("off")
            self.headline.set_text("未连接游戏")
            self.line1.set_text("开始时会自动连接")
            self.line2.hide()

    def _running(self, text: str) -> None:
        self.dot.hide()
        self.spin.show()
        self.headline.set_text(text)
        self.bar.show()
