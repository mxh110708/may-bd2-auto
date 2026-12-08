"""领地布局工具对话框：5x5 领地总览/单区预览、极简资源预设、BD2L1 分享码、费用预检与一键导入。"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QHeaderView,
    QLineEdit,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QToolTip,
    QWidget,
)

from src.ui.shell import theme
from src.ui.shell.page import pill, set_pill
from src.ui.shell.widgets import (
    Button,
    Card,
    Inset,
    Select,
    Separator,
    Text,
    hbox,
    t,
    tf,
    vbox,
)
from src.utils.sidecar_client import SidecarClient

_CLEAR_MODES = (
    ("保留其他设施（推荐，不拆除）", 0),
    ("仅收纳阻挡设施", 1),
    ("收纳全部多余设施", 2),
)
_VIEW_MODES = (("全领地总览", "full"), ("单区域放大", "single"))
_LAYER_FILTERS = (
    ("全部图层", "all"),
    ("建筑", "building"),
    ("农田", "farm"),
    ("家具", "furniture"),
    ("装饰 / 地面", "decor"),
)
_CATEGORY_TOKENS = {
    "building": "el_water",
    "farm": "el_wind",
    "furniture": "el_fire",
    "decor": "el_dark",
    "water": "el_water",
    "existing": "ink3",
    "removal": "warn",
    "conflict": "bad",
}
_LEGEND_ITEMS = (
    ("建筑", "el_water"),
    ("农田", "el_wind"),
    ("家具", "el_fire"),
    ("装饰", "el_dark"),
    ("现有", "ink3"),
    ("待收纳", "warn"),
    ("冲突", "bad"),
)
_CHUNK_GRID = 5
_CELLS_PER_CHUNK = 16


class _LayoutBridge(QObject):
    state_ready = Signal(dict)
    action_done = Signal(str, dict, str)


def _object_category(obj: dict[str, Any], catalog_by_id: dict[int, dict[str, Any]]) -> str:
    raw = str(obj.get("category") or "").lower()
    if raw in ("building", "farm", "furniture", "decor"):
        return raw
    meta = catalog_by_id.get(int(obj.get("objectId", 0))) or {}
    obj_type = int(meta.get("objectType", 0))
    func = int(meta.get("function", 0))
    if func in (2, 3) or "农田" in str(meta.get("name", "")):
        return "farm"
    if obj_type == 1:
        return "building"
    if obj_type == 2:
        return "furniture"
    return "decor"


class TerritoryMapCanvas(QWidget):
    """Interactive 5x5 chunk overview or zoomed single-chunk grid painted via QPainter."""

    chunk_selected = Signal(int)
    chunk_double_clicked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(280, 280)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self._world: dict[str, Any] = {}
        self._document: dict[str, Any] | None = None
        self._quote: dict[str, Any] | None = None
        self._view_mode = "full"
        self._selected_chunk = 1
        self._layer_filter = "all"
        self._angle = 0
        self._chunk_rects: dict[int, QRectF] = {}
        self._hover_info: dict[tuple[int, int, int], list[str]] = {}
        theme.on_theme_changed(self, self.update)

    def set_state(
        self,
        world: dict[str, Any] | None,
        document: dict[str, Any] | None,
        quote: dict[str, Any] | None,
    ) -> None:
        self._world = world or {}
        self._document = document
        self._quote = quote
        self.update()

    def set_view(self, view_mode: str, selected_chunk: int, layer_filter: str, angle: int) -> None:
        self._view_mode = view_mode
        self._selected_chunk = max(1, min(25, int(selected_chunk or 1)))
        self._layer_filter = layer_filter
        self._angle = angle % 360
        self.update()

    def _chunk_pos(self, chunk: dict[str, Any]) -> tuple[int, int]:
        cid = int(chunk.get("id", 1))
        x = int(chunk.get("x", (cid - 1) % _CHUNK_GRID))
        y = int(chunk.get("y", (cid - 1) // _CHUNK_GRID))
        return self._rotate_coord(x, y, _CHUNK_GRID)

    def _rotate_coord(self, x: int, y: int, size: int) -> tuple[int, int]:
        steps = (self._angle // 90) % 4
        for _ in range(steps):
            x, y = size - 1 - y, x
        return x, y

    def _board_rect(self) -> QRectF:
        pad = 12.0
        side = max(40.0, min(self.width(), self.height()) - pad * 2)
        return QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        bg_rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(theme.color("line2"), 1))
        painter.setBrush(theme.color("well"))
        painter.drawRoundedRect(bg_rect, 12, 12)

        board = self._board_rect()
        chunks = self._world.get("chunks") or [
            {"id": i + 1, "x": i % 5, "y": i // 5, "unlocked": False, "terrain": ""}
            for i in range(25)
        ]
        chunks_by_id = {int(c.get("id", 0)): c for c in chunks}
        catalog_by_id = {int(item.get("id", 0)): item for item in (self._world.get("catalog") or [])}

        self._chunk_rects.clear()
        self._hover_info.clear()

        if self._view_mode == "full":
            self._paint_full_map(painter, board, chunks, catalog_by_id)
        else:
            chunk = chunks_by_id.get(self._selected_chunk) or {
                "id": self._selected_chunk,
                "x": (self._selected_chunk - 1) % 5,
                "y": (self._selected_chunk - 1) // 5,
                "unlocked": False,
            }
            self._paint_single_chunk(painter, board, chunk, catalog_by_id)

    def _paint_full_map(
        self,
        painter: QPainter,
        board: QRectF,
        chunks: list[dict[str, Any]],
        catalog_by_id: dict[int, dict[str, Any]],
    ) -> None:
        cell_w = board.width() / _CHUNK_GRID
        cell_h = board.height() / _CHUNK_GRID

        existing_by_chunk: dict[int, list[dict[str, Any]]] = {}
        for obj in self._world.get("objects") or []:
            existing_by_chunk.setdefault(int(obj.get("chunkId", 0)), []).append(obj)

        planned_by_chunk: dict[int, list[dict[str, Any]]] = {}
        for obj in (self._document or {}).get("objects") or []:
            planned_by_chunk.setdefault(int(obj.get("chunkId", 0)), []).append(obj)

        issues_by_chunk: dict[int, list[dict[str, Any]]] = {}
        for issue in (self._quote or {}).get("issues") or []:
            issues_by_chunk.setdefault(int(issue.get("chunkId", 0)), []).append(issue)

        font = QFont(self.font())
        font.setPixelSize(max(10, theme.font_px(10)))
        painter.setFont(font)

        for chunk in chunks:
            cid = int(chunk.get("id", 1))
            gx, gy = self._chunk_pos(chunk)
            rect = QRectF(board.left() + gx * cell_w, board.top() + gy * cell_h, cell_w, cell_h)
            inner = rect.adjusted(2.0, 2.0, -2.0, -2.0)
            self._chunk_rects[cid] = inner

            unlocked = bool(chunk.get("unlocked"))
            selected = cid == self._selected_chunk
            fill = theme.color("card") if unlocked else theme.color("inset")
            border = theme.color("primary") if selected else theme.color("line2")
            painter.setPen(QPen(border, 2.0 if selected else 1.0))
            painter.setBrush(fill)
            painter.drawRoundedRect(inner, 6, 6)

            # Subtle water tint if terrain mentions water
            terrain = str(chunk.get("terrain") or "")
            if "W" in terrain or "1" in terrain:
                painter.setPen(Qt.NoPen)
                painter.setBrush(theme.color("el_water", 0.14))
                painter.drawRoundedRect(inner.adjusted(1, 1, -1, -1), 5, 5)

            # Plot existing objects (muted dots)
            for obj in existing_by_chunk.get(cid, []):
                cat = _object_category(obj, catalog_by_id)
                if self._layer_filter != "all" and cat != self._layer_filter:
                    continue
                self._draw_dot(painter, inner, obj, theme.color("ink3", 0.5), 3.0)

            # Plot planned objects (category color)
            for obj in planned_by_chunk.get(cid, []):
                cat = _object_category(obj, catalog_by_id)
                if self._layer_filter != "all" and cat != self._layer_filter:
                    continue
                token = _CATEGORY_TOKENS.get(cat, "primary")
                self._draw_dot(painter, inner, obj, theme.color(token, 0.88), 4.0)

            # Plot conflict markers
            for issue in issues_by_chunk.get(cid, []):
                self._draw_dot(painter, inner, issue, theme.color("bad"), 5.0)

            painter.setPen(theme.color("ink2" if unlocked else "ink3"))
            painter.drawText(inner.adjusted(5, 3, -4, -3), Qt.AlignTop | Qt.AlignLeft, f"#{cid}")

    def _paint_single_chunk(
        self,
        painter: QPainter,
        board: QRectF,
        chunk: dict[str, Any],
        catalog_by_id: dict[int, dict[str, Any]],
    ) -> None:
        cid = int(chunk.get("id", 1))
        step = board.width() / _CELLS_PER_CHUNK
        painter.setPen(QPen(theme.color("line2"), 0.7))
        painter.setBrush(theme.color("card") if chunk.get("unlocked") else theme.color("inset"))
        painter.drawRoundedRect(board, 8, 8)
        for i in range(1, _CELLS_PER_CHUNK):
            x = board.left() + i * step
            y = board.top() + i * step
            painter.drawLine(QPointF(x, board.top()), QPointF(x, board.bottom()))
            painter.drawLine(QPointF(board.left(), y), QPointF(board.right(), y))

        def draw_cell(obj: dict[str, Any], color: QColor, label_prefix: str) -> None:
            ox = max(0, min(_CELLS_PER_CHUNK - 1, int(obj.get("x", 0))))
            oy = max(0, min(_CELLS_PER_CHUNK - 1, int(obj.get("y", 0))))
            rx, ry = self._rotate_coord(ox, oy, _CELLS_PER_CHUNK)
            cell = QRectF(board.left() + rx * step + 1.5, board.top() + ry * step + 1.5, step - 3.0, step - 3.0)
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(cell, 3, 3)
            name = str(obj.get("name") or catalog_by_id.get(int(obj.get("objectId", 0)), {}).get("name") or obj.get("message") or "")
            self._hover_info.setdefault((cid, rx, ry), []).append(f"{label_prefix}{name} ({ox},{oy})")

        for obj in self._world.get("objects") or []:
            if int(obj.get("chunkId", 0)) != cid:
                continue
            cat = _object_category(obj, catalog_by_id)
            if self._layer_filter != "all" and cat != self._layer_filter:
                continue
            draw_cell(obj, theme.color("ink3", 0.45), "现有: ")

        for obj in (self._document or {}).get("objects") or []:
            if int(obj.get("chunkId", 0)) != cid:
                continue
            cat = _object_category(obj, catalog_by_id)
            if self._layer_filter != "all" and cat != self._layer_filter:
                continue
            draw_cell(obj, theme.color(_CATEGORY_TOKENS.get(cat, "primary"), 0.85), "目标: ")

        for issue in (self._quote or {}).get("issues") or []:
            if int(issue.get("chunkId", 0)) != cid:
                continue
            draw_cell(issue, theme.color("bad", 0.9), "冲突: ")

    def _draw_dot(self, painter: QPainter, rect: QRectF, obj: dict[str, Any], color: QColor, size: float) -> None:
        ox = max(0, min(_CELLS_PER_CHUNK - 1, int(obj.get("x", 0))))
        oy = max(0, min(_CELLS_PER_CHUNK - 1, int(obj.get("y", 0))))
        rx, ry = self._rotate_coord(ox, oy, _CELLS_PER_CHUNK)
        px = rect.left() + 6 + (rx + 0.5) / _CELLS_PER_CHUNK * max(8.0, rect.width() - 12)
        py = rect.top() + 16 + (ry + 0.5) / _CELLS_PER_CHUNK * max(8.0, rect.height() - 22)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(QRectF(px - size / 2, py - size / 2, size, size), 1.5, 1.5)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._view_mode == "full":
            pos = event.position()
            for cid, rect in self._chunk_rects.items():
                if rect.contains(pos):
                    self._selected_chunk = cid
                    self.chunk_selected.emit(cid)
                    self.update()
                    break
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            if self._view_mode == "full":
                pos = event.position()
                for cid, rect in self._chunk_rects.items():
                    if rect.contains(pos):
                        self._selected_chunk = cid
                        self.chunk_double_clicked.emit(cid)
                        break
            else:
                self.chunk_double_clicked.emit(0)
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._view_mode == "single":
            board = self._board_rect()
            if board.contains(event.position()):
                step = board.width() / _CELLS_PER_CHUNK
                rx = int((event.position().x() - board.left()) // step)
                ry = int((event.position().y() - board.top()) // step)
                lines = self._hover_info.get((self._selected_chunk, rx, ry))
                if lines:
                    QToolTip.showText(event.globalPosition().toPoint(), "\n".join(lines), self)
                    return
        QToolTip.hideText()
        super().mouseMoveEvent(event)


class TerritoryLayoutDialog(QDialog):
    """Native PySide6 Territory Layout Tool dialog backed by MayBD2Sidecar."""

    def __init__(self, client: SidecarClient, parent=None):
        super().__init__(parent)
        self.client = client
        self.setWindowTitle(t("领地布局"))
        self.setMinimumSize(920, 620)
        self.resize(1040, 700)
        self._state: dict[str, Any] = {}
        self._busy_rpc = False
        self._angle = 0

        self._bridge = _LayoutBridge(self)
        self._bridge.state_ready.connect(self._apply_state, Qt.QueuedConnection)
        self._bridge.action_done.connect(self._on_action_done, Qt.QueuedConnection)

        root = vbox(self, (20, 18, 20, 16), 12)

        # ---- Top Header ----
        header = hbox(None, (0, 0, 0, 0), 10)
        titles = vbox(None, (0, 0, 0, 0), 2)
        titles.addWidget(Text("领地布局", "h1", self))
        titles.addWidget(
            Text(
                "选择实用预设或载入布局文件，全图预览并预检占地与总费用后导入；优先复用并移动同类设施。",
                "sub",
                self,
                wrap=True,
            )
        )
        header.addLayout(titles, 1)
        self.load_file_button = Button(
            "载入布局文件", "secondary", "folder-open", parent=self, on_click=self._load_file
        )
        self.export_file_button = Button(
            "导出当前领地", "secondary", "download", parent=self, on_click=self._export_current
        )
        header.addWidget(self.load_file_button, 0, Qt.AlignVCenter)
        header.addWidget(self.export_file_button, 0, Qt.AlignVCenter)
        root.addLayout(header)

        # ---- Main Split Body ----
        body = hbox(None, (0, 0, 0, 0), 14)

        # Left: Map Preview Card
        map_card = Card(self)
        map_layout = vbox(map_card, (16, 14, 16, 14), 10)
        map_head = hbox(None, (0, 0, 0, 0), 8)
        self.doc_title = Text("尚未选择布局", "h2", map_card, elide=True)
        map_head.addWidget(self.doc_title, 1)
        self.footprint_pill = pill("尚未预检 · 仅按锚点预览", "warn")
        map_head.addWidget(self.footprint_pill)
        map_layout.addLayout(map_head)

        toolbar = hbox(None, (0, 0, 0, 0), 8)
        self.view_select = Select(map_card)
        self.view_select.set_options(list(_VIEW_MODES), "full")
        self.view_select.currentIndexChanged.connect(self._sync_canvas_view)
        self.chunk_select = Select(map_card)
        self.chunk_select.set_options([(f"区域 #{i}", i) for i in range(1, 26)], 1)
        self.chunk_select.currentIndexChanged.connect(self._sync_canvas_view)
        self.layer_select = Select(map_card)
        self.layer_select.set_options(list(_LAYER_FILTERS), "all")
        self.layer_select.currentIndexChanged.connect(self._sync_canvas_view)
        self.rotate_button = Button(
            "旋转视角", "secondary", "rotate-cw", size="sm", parent=map_card, on_click=self._rotate
        )
        toolbar.addWidget(self.view_select, 1)
        toolbar.addWidget(self.chunk_select, 1)
        toolbar.addWidget(self.layer_select, 1)
        toolbar.addWidget(self.rotate_button)
        map_layout.addLayout(toolbar)

        self.canvas = TerritoryMapCanvas(map_card)
        self.canvas.chunk_selected.connect(self._on_canvas_chunk_selected)
        self.canvas.chunk_double_clicked.connect(self._on_canvas_double_clicked)
        map_layout.addWidget(self.canvas, 1)

        legend = hbox(None, (2, 0, 2, 0), 10)
        for label_text, token_name in _LEGEND_ITEMS:
            dot = QFrame(map_card)
            dot.setFixedSize(9, 9)
            dot.setStyleSheet(
                f"background: {theme.rgba(token_name, 0.9)}; border-radius: 2px;"
            )
            legend.addWidget(dot, 0, Qt.AlignVCenter)
            legend.addWidget(Text(label_text, "muted", map_card), 0, Qt.AlignVCenter)
        legend.addStretch(1)
        map_layout.addLayout(legend)
        map_layout.addWidget(
            Text("悬停格子查看占地与冲突详情；全图下双击区域可放大查看。", "muted", map_card)
        )
        body.addWidget(map_card, 3)

        # Right: Scrollable Controls & Costs
        right_scroll = QScrollArea(self)
        right_scroll.setFrameShape(QFrame.NoFrame)
        right_scroll.setWidgetResizable(True)
        right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        right_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        right_host = QWidget(right_scroll)
        right_host.setStyleSheet("background: transparent;")
        right = vbox(right_host, (0, 0, 4, 0), 10)

        # Card: Minimal Resource Preset
        preset_card = Card(right_host)
        preset_box = hbox(preset_card, (16, 14, 16, 14), 10)
        preset_texts = vbox(None, (0, 0, 0, 0), 3)
        preset_texts.addWidget(Text("极简资源预设", "h2", preset_card))
        preset_texts.addWidget(
            Text(
                "仅尽可能摆满全部农田、伐木场与矿场，不管其他装饰；自动适应当前地形并避让水域与固定建筑。",
                "muted",
                preset_card,
                wrap=True,
            )
        )
        preset_box.addLayout(preset_texts, 1)
        self.preset_button = Button(
            "生成布局", "secondary", "sparkles", parent=preset_card, on_click=self._generate_preset
        )
        preset_box.addWidget(self.preset_button, 0, Qt.AlignVCenter)
        right.addWidget(preset_card)

        # Card: Share Code (BD2L1.)
        code_card = Card(right_host)
        code_box = vbox(code_card, (16, 14, 16, 14), 8)
        code_box.addWidget(Text("布局分享码", "h2", code_card))
        code_box.addWidget(
            Text(
                "使用紧凑二进制编码（BD2L1.），可直接复制分享或粘贴导入；载入文件同时兼容 .dwlayout 与旧版 .json。",
                "muted",
                code_card,
                wrap=True,
            )
        )
        self.code_input = QLineEdit(code_card)
        self.code_input.setObjectName("updaterProxyInput")
        self.code_input.setPlaceholderText(t("粘贴 BD2L1. 分享码…"))
        code_box.addWidget(self.code_input)
        code_btns = hbox(None, (0, 0, 0, 0), 8)
        self.import_code_button = Button(
            "导入分享码", "secondary", size="sm", parent=code_card, on_click=self._import_code
        )
        self.copy_code_button = Button(
            "复制分享码", "secondary", size="sm", parent=code_card, on_click=self._copy_code
        )
        code_btns.addWidget(self.import_code_button)
        code_btns.addWidget(self.copy_code_button)
        code_btns.addStretch(1)
        code_box.addLayout(code_btns)
        right.addWidget(code_card)

        # Card: World Info & Clear Mode
        info_card = Card(right_host)
        info_box = vbox(info_card, (16, 14, 16, 14), 8)
        self.account_text = Text("连接游戏并进入领地后，自动读取区域、设施和材料。", "body", info_card, wrap=True)
        info_box.addWidget(self.account_text)
        self.summary_text = Text("", "muted", info_card, wrap=True)
        self.summary_text.hide()
        info_box.addWidget(self.summary_text)
        info_box.addWidget(Separator(info_card))
        info_box.addWidget(Text("多余设施处理", "h3", info_card))
        self.clear_mode_select = Select(info_card)
        self.clear_mode_select.set_options(list(_CLEAR_MODES), 0)
        self.clear_mode_select.currentIndexChanged.connect(self._on_clear_mode_changed)
        info_box.addWidget(self.clear_mode_select)
        info_box.addWidget(
            Text("受保护的作物农田、工人/居民建筑与最低数量建筑绝不会被自动拆除。", "muted", info_card, wrap=True)
        )
        right.addWidget(info_card)

        # Card: Missing Craftable Furniture Banner (Conditional)
        self.craft_card = Inset(right_host)
        craft_box = vbox(self.craft_card, (14, 10, 14, 10), 6)
        self.craft_title = Text("", "h3", self.craft_card, wrap=True)
        self.craft_detail = Text("", "muted", self.craft_card, wrap=True)
        self.craft_button = Button(
            "一键补齐库存家具", "primary", size="sm", parent=self.craft_card, on_click=self._craft_missing
        )
        craft_box.addWidget(self.craft_title)
        craft_box.addWidget(self.craft_detail)
        craft_box.addWidget(self.craft_button, 0, Qt.AlignLeft)
        self.craft_card.hide()
        right.addWidget(self.craft_card)

        # Card: Costs & Issues
        cost_card = Card(right_host)
        cost_box = vbox(cost_card, (16, 14, 16, 14), 8)
        cost_box.addWidget(Text("购买与建造费用", "h2", cost_card))
        cost_box.addWidget(
            Text(
                "装饰按游戏原价购买，建筑使用现有建材；不会自动买地。",
                "muted",
                cost_card,
                wrap=True,
            )
        )
        self.cost_table = QTableWidget(0, 4, cost_card)
        self.cost_table.setHorizontalHeaderLabels([t("货币/材料"), t("所需"), t("持有"), t("缺口")])
        self.cost_table.verticalHeader().setVisible(False)
        self.cost_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.cost_table.setSelectionMode(QTableWidget.NoSelection)
        self.cost_table.setMinimumHeight(110)
        self.cost_table.setMaximumHeight(180)
        self.cost_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2, 3):
            self.cost_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        cost_box.addWidget(self.cost_table)
        self.issues_text = Text("", "bad", cost_card, wrap=True)
        self.issues_text.hide()
        cost_box.addWidget(self.issues_text)
        right.addWidget(cost_card)
        right.addStretch(1)

        right_scroll.setWidget(right_host)
        body.addWidget(right_scroll, 2)
        root.addLayout(body, 1)

        # ---- Bottom Action Bar ----
        bottom_card = Card(self)
        bottom = vbox(bottom_card, (16, 12, 16, 12), 8)
        self.status_text = Text("先生成或载入布局，再点击预检。", "body", bottom_card, wrap=True)
        bottom.addWidget(self.status_text)
        self.progress = QProgressBar(bottom_card)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.hide()
        bottom.addWidget(self.progress)

        actions_row = hbox(None, (0, 0, 0, 0), 8)
        self.preview_button = Button(
            "预检布局与费用", "secondary", "refresh-cw", parent=bottom_card, on_click=self._preview
        )
        self.apply_button = Button(
            "购买并导入", "primary", "play", parent=bottom_card, on_click=self._apply
        )
        self.pause_button = Button(
            "暂停", "secondary", "pause", parent=bottom_card, on_click=self._stop
        )
        actions_row.addWidget(self.preview_button)
        actions_row.addStretch(1)
        actions_row.addWidget(self.apply_button)
        actions_row.addWidget(self.pause_button)
        bottom.addLayout(actions_row)
        root.addWidget(bottom_card)

        self._apply_dialog_style()
        theme.on_theme_changed(self, self._apply_dialog_style)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(700)
        self._poll_timer.timeout.connect(self._poll_state)
        self._poll_timer.start()
        self._poll_state()

    def _apply_dialog_style(self) -> None:
        self.setStyleSheet(
            theme.style_sheet()
            + f"""
QDialog {{ background: {theme.tokens()['bg']}; }}
QTableWidget {{
    background: {theme.tokens()['well']};
    color: {theme.tokens()['ink']};
    border: 1px solid {theme.tokens()['line2']};
    border-radius: 8px;
    gridline-color: {theme.tokens()['line']};
    font-size: {theme.font_px(theme.TYPOGRAPHY['muted'])}px;
}}
QHeaderView::section {{
    background: {theme.tokens()['inset']};
    color: {theme.tokens()['ink2']};
    border: none;
    padding: 4px 8px;
    font-size: {theme.font_px(theme.TYPOGRAPHY['muted'])}px;
}}
QProgressBar {{
    background: {theme.tokens()['track']};
    border: none;
    border-radius: 3px;
}}
QProgressBar::chunk {{
    background: {theme.tokens()['primary']};
    border-radius: 3px;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 2px 0;
}}
QScrollBar::handle:vertical {{
    background: {theme.rgba('ink', 0.18)};
    border-radius: 3px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background: {theme.rgba('ink', 0.30)};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
    height: 0px;
}}
"""
        )

    def closeEvent(self, event) -> None:
        self._poll_timer.stop()
        op = self._state.get("operation") or {}
        if op.get("busy"):
            try:
                self.client.territory_layout_stop()
            except Exception:
                pass
        super().closeEvent(event)

    def _clear_mode(self) -> int:
        val = self.clear_mode_select.currentData()
        return int(val) if val is not None else 0

    def _sync_canvas_view(self, *_args) -> None:
        view = str(self.view_select.currentData() or "full")
        cid = int(self.chunk_select.currentData() or 1)
        layer = str(self.layer_select.currentData() or "all")
        self.canvas.set_view(view, cid, layer, self._angle)

    def _rotate(self) -> None:
        self._angle = (self._angle + 90) % 360
        self._sync_canvas_view()

    def _on_canvas_chunk_selected(self, cid: int) -> None:
        self.chunk_select.set_current_data(cid)
        self._sync_canvas_view()

    def _on_canvas_double_clicked(self, cid: int) -> None:
        if cid > 0:
            self.chunk_select.set_current_data(cid)
            self.view_select.set_current_data("single")
        else:
            self.view_select.set_current_data("full")
        self._sync_canvas_view()

    def _run_async(self, name: str, fn: Callable[[], dict[str, Any]]) -> None:
        if self._busy_rpc:
            return
        self._busy_rpc = True
        self._update_buttons()
        bridge = self._bridge

        def worker():
            try:
                result = fn() or {}
                bridge.action_done.emit(name, result, "")
            except Exception as exc:
                bridge.action_done.emit(name, {}, str(exc) or "操作失败")

        threading.Thread(target=worker, name=f"territory-layout-{name}", daemon=True).start()

    def _poll_state(self) -> None:
        if self._busy_rpc:
            return
        bridge = self._bridge

        def worker():
            try:
                res = self.client.territory_layout_state()
                if isinstance(res, dict):
                    bridge.state_ready.emit(res)
            except Exception:
                pass

        threading.Thread(target=worker, name="territory-layout-poll", daemon=True).start()

    @Slot(str, dict, str)
    def _on_action_done(self, name: str, result: dict, error: str) -> None:
        self._busy_rpc = False
        if error:
            self.status_text.set_text(error)
            self._update_buttons()
            return
        if name == "export_code":
            code = str(result.get("code") or "")
            if code:
                self.code_input.setText(code)
                QGuiApplication.clipboard().setText(code)
        state = result.get("state") if isinstance(result.get("state"), dict) else result
        if isinstance(state, dict) and ("world" in state or "operation" in state):
            self._apply_state(state)
        msg = str(result.get("message") or "")
        if msg:
            self.status_text.set_text(msg)
        self._update_buttons()

    @Slot(dict)
    def _apply_state(self, state: dict) -> None:
        self._state = state
        world = state.get("world") or {}
        doc = state.get("document")
        quote = state.get("quote")
        op = state.get("operation") or {}

        self.canvas.set_state(world, doc, quote)

        if doc:
            self.doc_title.set_text(
                f"{doc.get('name', '领地布局')} · {doc.get('worldName', '')} · "
                f"{doc.get('objectCount', 0)} 处（{doc.get('chunkCount', 0)} 区域）"
            )
        else:
            self.doc_title.set_text("尚未选择布局")

        if world.get("fresh"):
            self.account_text.set_text(
                tf(
                    "当前账号 ID：{account} · 领地类型：{world} · 已解锁 {unlocked} / {total} 个区域",
                    account=world.get("account") or "-",
                    world=world.get("worldName") or "-",
                    unlocked=world.get("unlockedChunks", 0),
                    total=world.get("totalChunks", 25),
                )
            )
        else:
            self.account_text.set_text("请先连接游戏并进入领地，以读取区域、设施和材料。")

        self._render_quote(quote, bool(state.get("worldMismatch")))
        self._render_operation(op)
        self._update_buttons()

    def _render_quote(self, quote: dict[str, Any] | None, mismatch: bool) -> None:
        if mismatch:
            set_pill(self.footprint_pill, "领地类型不一致", "bad")
        elif not quote:
            set_pill(self.footprint_pill, "尚未预检 · 仅按锚点预览", "warn")
        elif quote.get("stalePreflight"):
            set_pill(self.footprint_pill, "变动待重检", "warn")
        elif quote.get("prepared") and quote.get("footprintsComplete") and not (quote.get("issues") or []):
            set_pill(self.footprint_pill, "预检已通过 · 可导入", "ok")
        elif quote.get("footprintsComplete"):
            set_pill(self.footprint_pill, "已读取占地 · 待预检确认", "run")
        else:
            set_pill(self.footprint_pill, "尚未预检 · 仅按锚点预览", "warn")

        if not quote:
            self.summary_text.hide()
            self.cost_table.setRowCount(0)
            self.issues_text.hide()
            self.craft_card.hide()
            return

        self.summary_text.set_text(
            tf(
                "复用 {existing} · 移动 {moved} · 新建 {purchased} · 待收纳 {removals}",
                existing=quote.get("existing", 0),
                moved=quote.get("moved", 0),
                purchased=quote.get("purchased", 0),
                removals=quote.get("removalsCount", 0),
            )
        )
        self.summary_text.show()

        costs = quote.get("costs") or []
        self.cost_table.setRowCount(len(costs))
        for idx, row in enumerate(costs):
            self.cost_table.setItem(idx, 0, QTableWidgetItem(str(row.get("name") or "")))
            self.cost_table.setItem(idx, 1, QTableWidgetItem(str(row.get("count", 0))))
            self.cost_table.setItem(idx, 2, QTableWidgetItem(str(row.get("owned", 0))))
            missing = int(row.get("missing", 0))
            miss_item = QTableWidgetItem(str(missing))
            if missing > 0:
                miss_item.setForeground(theme.color("bad"))
            self.cost_table.setItem(idx, 3, miss_item)

        issues = quote.get("issues") or []
        if issues:
            lines = [
                f"区域 #{item.get('chunkId', 0)} ({item.get('x', 0)},{item.get('y', 0)}) · {item.get('message', '')}"
                for item in issues[:8]
            ]
            if len(issues) > 8:
                lines.append(tf("…另有 {more} 处冲突", more=len(issues) - 8))
            self.issues_text.set_text("\n".join(lines))
            self.issues_text.show()
        else:
            self.issues_text.hide()

        craft_missing = int(quote.get("craftMissingTotal", 0))
        craftable = int(quote.get("craftableTotal", 0))
        if craft_missing > 0:
            self.craft_title.set_text(
                tf("缺口库存家具：共 {missing} 件，当前可制作 {craftable} 件", missing=craft_missing, craftable=craftable)
            )
            mats = quote.get("craftMaterials") or []
            mat_line = "、".join(f"{m.get('name', '')} {m.get('count', 0)}" for m in mats[:6])
            self.craft_detail.set_text(tf("制作需消耗原料：{mats}", mats=mat_line) if mat_line else "")
            self.craft_button.setEnabled(craftable > 0)
            self.craft_card.show()
        else:
            self.craft_card.hide()

    def _render_operation(self, op: dict[str, Any]) -> None:
        busy = bool(op.get("busy"))
        total = int(op.get("total", 0))
        done = int(op.get("done", 0))
        if busy or total > 0:
            self.progress.setRange(0, max(1, total))
            self.progress.setValue(min(done, max(1, total)))
            self.progress.show()
        else:
            self.progress.hide()
        msg = str(op.get("message") or "")
        if msg:
            self.status_text.set_text(msg)

    def _update_buttons(self) -> None:
        world = self._state.get("world") or {}
        doc = self._state.get("document")
        quote = self._state.get("quote") or {}
        op = self._state.get("operation") or {}
        fresh = bool(world.get("fresh"))
        mismatch = bool(self._state.get("worldMismatch"))
        auto_busy = bool(self._state.get("automationBusy"))
        op_busy = bool(op.get("busy"))
        idle = not self._busy_rpc and not op_busy and not auto_busy

        self.preset_button.setEnabled(idle and fresh)
        self.load_file_button.setEnabled(idle)
        self.export_file_button.setEnabled(idle and fresh)
        self.import_code_button.setEnabled(idle)
        self.copy_code_button.setEnabled(idle and (doc is not None or fresh))
        self.clear_mode_select.setEnabled(idle)
        self.preview_button.setEnabled(idle and fresh and doc is not None and not mismatch)
        has_missing = any(int(c.get("missing", 0)) > 0 for c in (quote.get("costs") or []))
        can_apply = (
            idle
            and fresh
            and doc is not None
            and not mismatch
            and bool(quote.get("prepared"))
            and not (quote.get("issues") or [])
            and not has_missing
        )
        self.apply_button.setEnabled(can_apply)
        self.craft_button.setEnabled(idle and fresh and not mismatch and int(quote.get("craftableTotal", 0)) > 0)
        self.pause_button.setEnabled(op_busy)

    # ---- Actions ----

    def _generate_preset(self) -> None:
        self._run_async(
            "generate_preset",
            lambda: self.client.territory_layout_generate_preset(self._clear_mode()),
        )

    def _import_code(self) -> None:
        raw = self.code_input.text().strip()
        if not raw:
            raw = QGuiApplication.clipboard().text().strip()
            if raw:
                self.code_input.setText(raw)
        if not raw:
            self.status_text.set_text("请先输入或复制 BD2L1. 布局分享码。")
            return
        self._run_async(
            "import_code",
            lambda: self.client.territory_layout_import_code(raw, self._clear_mode()),
        )

    def _copy_code(self) -> None:
        has_doc = self._state.get("document") is not None
        self._run_async(
            "export_code",
            lambda: self.client.territory_layout_export_code(from_current_world=not has_doc),
        )

    def _load_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            t("载入领地布局"),
            "",
            t("领地布局 (*.dwlayout *.json);;压缩布局 (*.dwlayout);;JSON 布局 (*.json)"),
        )
        if not path:
            return
        self._run_async(
            "load_file",
            lambda: self.client.territory_layout_load_file(path, self._clear_mode()),
        )

    def _export_current(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            t("导出当前领地"),
            "territory-layout.dwlayout",
            t("压缩布局 (*.dwlayout);;JSON 布局 (*.json)"),
        )
        if not path:
            return
        self._run_async(
            "save_file",
            lambda: self.client.territory_layout_save_file(path, from_current_world=True),
        )

    def _on_clear_mode_changed(self, *_args) -> None:
        self._run_async(
            "set_clear_mode",
            lambda: self.client.territory_layout_set_clear_mode(self._clear_mode()),
        )

    def _preview(self) -> None:
        self._run_async(
            "preview",
            lambda: self.client.territory_layout_preview(self._clear_mode()),
        )

    def _craft_missing(self) -> None:
        self._run_async(
            "craft",
            lambda: self.client.territory_layout_craft(self._clear_mode()),
        )

    def _apply(self) -> None:
        self._run_async(
            "apply",
            lambda: self.client.territory_layout_apply(self._clear_mode()),
        )

    def _stop(self) -> None:
        self._run_async("stop", self.client.territory_layout_stop)
