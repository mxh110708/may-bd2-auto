"""自动搓粉的装备清单、资源预估与本机和分身共享的进度。"""

from __future__ import annotations

import re

from PySide6.QtCore import QRectF, QSignalBlocker, QSize, Qt
from PySide6.QtGui import QPainter, QPen, QPixmap
from PySide6.QtWidgets import QAbstractButton, QGridLayout, QSizePolicy, QWidget
from qfluentwidgets import MessageBox

from src.tasks import powder_plan as plan
from src.ui.shell import actions, clone_flow, data, icons, theme
from src.ui.shell.page import Page, pill, set_pill
from src.ui.shell.widgets import (
    Bar,
    Button,
    Card,
    Picture,
    Select,
    Separator,
    Stepper,
    Text,
    TileGrid,
    draw_fitted,
    hbox,
    shell_buttons,
    t,
    tf,
    vbox,
)
from src.utils import accounts

TASK = "PowderTask"
TITLE = "自动搓粉"
PLAN_KEY = plan.PLAN_KEY
UNAVAILABLE = "无法读取当前账号的搓粉清单，请检查配置文件。"
SAVE_ERROR = "设置已变更或无法保存，请核对当前选项和目录权限后重试。"
PROGRESS_ERROR = "无法读写搓粉进度，请检查文件和目录权限。"
COUNT_HINT = "请输入 1 到 99,999 之间的整数。"
STALE = "搓粉清单或账号已变更，请核对后重新开始。"
PENDING = "上一批结果尚未确认，请先核对背包。重新开始可能重复消耗材料和金币。"


def short_name(gear: plan.Gear) -> str:
    return t(gear.name).removeprefix("Mercenary ")


class GearTile(QAbstractButton):
    """装备图和名称共用一个可点击区域，完整名称保留在提示和无障碍标签中。"""

    def __init__(self, gear):
        super().__init__()
        self.gear = gear
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setAccessibleName(t(gear.name))
        self.setToolTip(t(gear.name))
        self.setFixedHeight(94)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._picture = QPixmap(str(gear.icon))

    def sizeHint(self) -> QSize:
        return QSize(94, self.height())

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        on = self.isChecked()
        hot = self.underMouse() and self.isEnabled()
        body = QRectF(1, 1, self.width() - 2, self.height() - 2)
        if on or hot or self.hasFocus():
            painter.setPen(QPen(theme.color("primary" if on else "line2"), 2))
        else:
            painter.setPen(Qt.NoPen)
        painter.setBrush(theme.color("accent_soft" if on else "inset"))
        painter.drawRoundedRect(body, theme.corner(7), theme.corner(7))
        painter.setOpacity(1.0 if on or hot else 0.75)
        draw_fitted(
            painter, QRectF(6, 6, self.width() - 12, 57), self._picture, self.devicePixelRatioF()
        )
        painter.setOpacity(1.0)
        if on:
            tick = QRectF(self.width() - 24, 6, 18, 18)
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.color("primary"))
            painter.drawEllipse(tick)
            icons.paint(painter, tick.adjusted(3, 3, -3, -3), "check", theme.color("on_primary"), 3)
        font = theme.body_font(self.font())
        font.setPixelSize(theme.size("text_md"))
        painter.setFont(font)
        painter.setPen(theme.color("ink" if on else "ink2"))
        width = self.width() - 10
        painter.drawText(
            QRectF(5, 63, width, 26),
            Qt.AlignCenter,
            painter.fontMetrics().elidedText(short_name(self.gear), Qt.ElideRight, width),
        )


class CountBox(Stepper):
    """支持整千调整和手输精确件数。避免负号或小数点被吞掉后放大材料消耗。"""

    def __init__(self):
        super().__init__()
        self.setRange(plan.MIN_COUNT, plan.MAX_COUNT)
        self.setFixedWidth(178)
        self._edit.setAttribute(Qt.WA_InputMethodEnabled, False)
        self._edit.setToolTip(t(COUNT_HINT))

    def _nudge(self, direction):
        value = self.value()
        step = 1000 if direction > 0 or value > 1000 else 100
        self.setValue((value // step + 1) * step if direction > 0 else ((value - 1) // step) * step)

    def _typed(self):
        text = self._edit.text().strip()
        if not re.fullmatch(r"[0-9]{1,5}|[0-9]{1,2},[0-9]{3}", text):
            return False
        value = int(text.replace(",", ""))
        if not plan.MIN_COUNT <= value <= plan.MAX_COUNT:
            return False
        self.setValue(value)
        return True

    def _show(self):
        shown = f"{self.value():,}"
        if self._edit.text() != shown:
            self._edit.setText(shown)
        self._minus.setEnabled(self.value() > self._low)
        self._plus.setEnabled(self.value() < self._high)


class GearRow:
    def __init__(self, gear, changed):
        self.name = QWidget()
        line = hbox(self.name, (0, 0, 0, 0), 6)
        line.addWidget(Picture(str(gear.icon), fixed=QSize(30, 30)))
        self.label = Text(short_name(gear), "h3", elide=True)
        self.label.setToolTip(t(gear.name))
        line.addWidget(self.label, 1)
        self.level = Select()
        for level in range(plan.MIN_LEVEL, plan.MAX_LEVEL + 1):
            self.level.addItem(f"+{level}", userData=level)
        self.level.setFixedWidth(92)
        self.level.setAccessibleName(t(gear.name) + " " + t("强化等级"))
        self.level.currentIndexChanged.connect(
            lambda index: changed(gear, "level", self.level.itemData(index))
        )
        self.count = CountBox()
        self.count._edit.setAccessibleName(t(gear.name) + " " + t("制作数量"))
        self.count.valueChanged.connect(lambda value: changed(gear, "count", value))
        self.progress = QWidget()
        progress = vbox(self.progress, (0, 0, 0, 0), 3)
        self.made = Text("", "sub")
        self.bar = Bar(height=6)
        progress.addWidget(self.made)
        progress.addWidget(self.bar)
        self.cells = (self.name, self.level, self.count, self.progress)

    def update(self, order, made, *, editable, reset):
        for cell in self.cells:
            cell.setVisible(order is not None)
        if order is None:
            self.count._show()
            return
        with QSignalBlocker(self.level), QSignalBlocker(self.count):
            self.level.setCurrentIndex(order.level - plan.MIN_LEVEL)
            # 同一账号的定时刷新不能覆盖未提交的数字，切号后则必须清除。
            if reset or self.count.value() != order.count:
                self.count.setValue(order.count)
        self.level.setEnabled(editable)
        self.count.setEnabled(editable)
        self.made.set_text(f"{made:,} / {order.count:,}")
        self.bar.set_value(made / order.count)


class OrderTable(QWidget):
    """空间不足时将进度移至装备下方，保持件数和强化等级完整可见。"""

    def __init__(self, rows):
        super().__init__()
        self.rows = rows
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(6)
        self.grid.setColumnStretch(0, 1)
        self.last_title = Text("制作进度", "sub")
        for i, label in enumerate(("装备", "强化等级", "制作数量")):
            self.grid.addWidget(Text(label, "sub"), 0, i)
        self.grid.addWidget(self.last_title, 0, 3)
        self._compact = None
        self._place(False)

    def _place(self, compact):
        if self._compact == compact:
            return
        self._compact = compact
        self.grid.setColumnStretch(3, 0 if compact else 1)
        self.last_title.setVisible(not compact)
        for position, row in enumerate(self.rows.values()):
            index = 1 + position * (2 if compact else 1)
            for col, cell in enumerate(row.cells[:3]):
                self.grid.addWidget(cell, index, col)
            if compact:
                self.grid.addWidget(row.progress, index + 1, 0, 1, 3)
            else:
                self.grid.addWidget(row.progress, index, 3)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place(event.size().width() < 700)


class Outcome(QWidget):
    PARTS = (
        ("powder", "精炼粉末", "powder.png", "+"),
        ("gold", "金币", "gold.png", "−"),
        ("medicine", "天赋特效药", "pill.png", "−"),
    )

    def __init__(self, title):
        super().__init__()
        column = vbox(self, (0, 0, 0, 0), 6)
        self.title = Text(title, "h3")
        column.addWidget(self.title)
        row = TileGrid(min_width=248, spacing=8, max_columns=3)
        self.amounts = {}
        for key, name, file, _ in self.PARTS:
            item = QWidget()
            line = hbox(item, (0, 0, 0, 0), 6)
            line.addWidget(Picture(str(plan.ICON_DIR / file), fixed=QSize(30, 30)))
            texts = vbox(None, (0, 0, 0, 0), 0)
            texts.addWidget(Text(name, "muted"))
            self.amounts[key] = Text("", "h3")
            texts.addWidget(self.amounts[key])
            line.addLayout(texts)
            line.addStretch(1)
            row.addWidget(item)
        column.addLayout(row)

    def show_values(self, values):
        for key, _, _, sign in self.PARTS:
            self.amounts[key].set_text(f"{sign}{values[key]:,}")


class PowderPage(Page):
    interval = 1000

    def __init__(self, parent=None):
        super().__init__(
            "shellPowder",
            TITLE,
            "可多选装备，分别设置强化等级和制作数量。每次启动都按完整清单重新制作。",
            parent,
        )
        self._account = self._snapshot = None
        self._error = ""
        self._starting = False
        self._last = {}
        card = Card()
        column = vbox(card, (20, 16, 20, 18), 12)
        head = hbox(None, (0, 0, 0, 0), 10)
        head.addWidget(Text("N 级装备", "h2"))
        head.addStretch(1)
        self.chosen_count = pill()
        head.addWidget(self.chosen_count)
        column.addLayout(head)
        self.tiles = {}
        tiles = TileGrid(min_width=94, spacing=8, max_columns=len(plan.GEARS))
        for gear in plan.GEARS:
            tile = GearTile(gear)
            tile.toggled.connect(lambda on, gear=gear: self._tick(gear, on))
            self.tiles[gear.id] = tile
            tiles.addWidget(tile)
        column.addLayout(tiles)
        column.addWidget(
            Text(
                "只分解本轮制作且达到目标等级的装备。材料不足时按库存制作，跳过缺少的件数，不会自动购买。",
                "muted",
                wrap=True,
            )
        )
        self.body.addWidget(card)

        self.rows_card = Card()
        column = vbox(self.rows_card, (20, 16, 20, 18), 12)
        self.rows = {gear.id: GearRow(gear, self._change) for gear in plan.GEARS}
        column.addWidget(OrderTable(self.rows))
        column.addWidget(Separator())
        self.estimate = Outcome("资源预估")
        self.outcome = Outcome("本轮进度")
        column.addWidget(self.estimate)
        column.addWidget(self.outcome)
        column.addWidget(Text("金币按平均强化费用估算，实际消耗可能不同。", "muted", wrap=True))
        self.body.addWidget(self.rows_card)
        self.status = Text("", "muted", wrap=True)
        self.body.addWidget(self.status)
        self.start_button = Button("开始搓粉", "primary", "play", "lg", on_click=self.start)
        self.start_clone = Button(
            "桌面分身运行", "secondary", "monitor", on_click=self.start_in_clone
        )
        for button in (self.start_button, self.start_clone):
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.body.addWidget(button)
        self.body.addStretch(1)
        self.refresh()

    def task(self):
        return data.task_by_class_name(TASK)

    def remote(self):
        remote = clone_flow.remote_task()
        return remote if remote is not None and remote.name == TITLE else None

    @staticmethod
    def _running(task):
        return task is not None and (
            data.current_task() is task or getattr(task, "_start_after_login", False)
        )

    def _tick(self, gear, on):
        row = dict((self._snapshot or {}).get(gear.id) or self._last)
        row["on"] = bool(on)
        self._save(gear, row)

    def _change(self, gear, key, value):
        row = (self._snapshot or {}).get(gear.id)
        if not row or row.get("on") is not True:
            return
        row = {**row, key: value}
        self._save(gear, row)

    def _save(self, gear, row):
        task = self.task()
        if (
            not self._starting
            and self._account == accounts.current_id()
            and self._snapshot is not None
            and not self._running(task)
            and self.remote() is None
            and not clone_flow.busy_in_clone()
        ):
            edited = {**self._snapshot, gear.id: row}
            if plan.save(task, edited, account=self._account, expected=self._snapshot):
                self._error = ""
                self._last = {"level": row["level"], "count": row["count"]}
            else:
                self._error = SAVE_ERROR
        self.refresh()

    def keep_page_on_start(self):
        return True

    def start(self):
        task = self.task()
        if self.remote() is not None:
            clone_flow.log_remote_press("stop", "搓粉页")
            clone_flow.remote_control("stop")
        elif self._running(task):
            actions.stop(task)
        else:
            self._start(task, clone=False)
        self.refresh()

    def start_in_clone(self):
        self._start(self.task(), clone=True)
        self.refresh()

    def _ready(self, task):
        return (
            task is not None
            and not self._starting
            and self._error != SAVE_ERROR
            and not self._running(task)
            and self.remote() is None
            and actions.can_start()
            and not clone_flow.busy_in_clone()
        )

    def _confirm_restart(self):
        box = MessageBox(t("重新开始搓粉"), t(PENDING), self.window())
        box.yesButton.setText(t("确认重新开始"))
        box.cancelButton.setText(t("取消"))
        shell_buttons(box)
        return bool(box.exec())

    def _start(self, task, *, clone):
        if not self._ready(task) or clone and not clone_flow.available():
            return
        account = self._account
        if accounts.current_id() != account:
            return
        # 按钮不抢输入焦点，点击开始时数字仍可能在编辑框内。
        for order in plan.orders(self._snapshot):
            box = self.rows[order.gear.id].count
            if not box._typed():
                self._error = COUNT_HINT
                box._edit.setFocus()
                return
            if not self._ready(task) or account != self._account:
                return
        saved = self._snapshot
        orders = plan.orders(saved)
        if not orders:
            return
        previous = plan.load_progress(plan.progress_path(account))
        if previous.error:
            return
        replacing = bool(previous.pending)
        if replacing and not self._confirm_restart():
            return
        # 确认弹窗期间可能切号、修改清单或启动另一个任务，不能沿用旧授权。
        if (
            accounts.unreadable()
            or accounts.current_id() != account
            or self.task() is not task
            or plan.load(task) != saved
            or not self._ready(task)
        ):
            self._error = STALE
            return
        self._starting = True
        self._error = ""
        try:
            progress = plan.begin_round(
                orders, account=account, expected_progress=previous, replace_pending=replacing
            )
            started = False
            try:
                if clone:
                    run = (
                        clone_flow.open_clone
                        if clone_flow.ready_to_go()
                        else clone_flow.ask_and_start
                    )
                    started = run(self.window(), task)
                else:
                    started = actions.start(task, self.window(), here=True)
            finally:
                if not started and not plan.cancel_round(progress, previous, account=account):
                    self._error = PROGRESS_ERROR
        except OSError:
            self._error = PROGRESS_ERROR
        except ValueError:
            self._error = STALE
        finally:
            self._starting = False

    def refresh(self):
        account, task, remote = accounts.current_id(), self.task(), self.remote()
        busy = self._running(task) or remote is not None
        changed = self._account != account
        if changed:
            self._error = ""
            self._last = {"level": plan.DEFAULT_LEVEL, "count": plan.DEFAULT_COUNT}
        self._account = account
        saved = plan.load(task)
        self._snapshot = saved
        writable = (
            saved is not None and not busy and not self._starting and not clone_flow.busy_in_clone()
        )
        orders = plan.orders(saved)
        chosen = {order.gear.id: order for order in orders}
        progress = plan.load_progress(plan.progress_path(account))
        matching = not progress.error and progress.is_for(orders)
        for key, tile in self.tiles.items():
            with QSignalBlocker(tile):
                tile.setChecked(key in chosen)
            tile.setEnabled(writable)
            self.rows[key].update(
                chosen.get(key),
                progress.made(key) if matching else 0,
                editable=writable,
                reset=changed,
            )
        set_pill(self.chosen_count, tf("已选 {n} 种", n=len(orders)))
        self.rows_card.setVisible(bool(orders))
        self.estimate.show_values(plan.cost(orders))
        has_result = matching and any(progress.made(key) for key in chosen)
        self.outcome.setVisible(has_result)
        if has_result:
            self.outcome.show_values(plan.cost(orders, progress))

        message = self._error
        if busy:
            info = getattr(remote or task, "info", {}) or {}
            message = info.get("当前阶段") or info.get("状态") or ""
            if remote:
                message = tf("桌面分身运行中  {stage}", stage=t(message))
        elif saved is None:
            message = UNAVAILABLE
        elif progress.error:
            message = PROGRESS_ERROR
        elif progress.pending and not message:
            message = PENDING
        self.status.set_text(message)
        self.status.setVisible(bool(message))
        ready = writable and bool(orders) and not progress.error and self._ready(task)
        self.start_button.set_label("停止搓粉" if busy else "开始搓粉")
        self.start_button.set_kind("danger" if busy else "primary")
        self.start_button.set_icon_name("square" if busy else "play")
        self.start_button.setEnabled(busy or ready)
        self.start_clone.setVisible(not busy and clone_flow.available())
        self.start_clone.setEnabled(ready)
