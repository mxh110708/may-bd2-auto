"""日常编排 & single-task detail view: no nested double-sidebar."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QSizePolicy, QWidget

from src.ui.shell import actions, clone_flow, data, motion, theme
from src.ui.shell.config_form import ConfigForm
from src.ui.shell.page import Page
from src.ui.shell.widgets import (
    Button,
    Card,
    IconLabel,
    IconTile,
    Inset,
    Separator,
    StateIcon,
    Text,
    Toggle,
    WeekDots,
    clear_layout,
    fmt_duration,
    hbox,
    t,
    tf,
    vbox,
)

# Tasks whose settings live on their own dedicated page.
OWN_PAGES = {
    "MapTradeTask": ("trade", "每日跑商", "采购清单、料理制作与每日出售策略均在此页设置"),
    "MapCollectionTask": ("map", "每周跑图", "卡带选择与每次运行上限均在此页设置"),
}
OWN_PAGE_KEYS = {
    "MapCollectionTask": ("技能间隔秒数",),
}

# Settings shown on a task but kept on another: (owner task name, key, label).
BORROWED_KEYS = {
    "StealTask": ("每周跑图", "跑图时顺便偷窃", "跑图时顺便偷窃"),
}

BATCH_OPTION_LABELS = {
    "失败后继续": "单项失败后继续执行后续任务",
    "完成日常后关闭游戏": "完成后关闭游戏",
    "关闭游戏时机": "关闭时机",
    "完成日常后关闭分身": "桌面分身完成后关闭分身",
    "关闭分身方式": "关闭分身方式",
    "完成日常后自动关机": "完成后自动关机",
}


class TaskRow(QWidget):
    """One task row in the 日常编排 overview list: icon, name, today's state, arrow."""

    def __init__(self, key: str, icon_name: str, kind: str, name: str, on_click, parent=None):
        super().__init__(parent)
        self.key = key
        self._selected = False
        self._hover = motion.HoverFade(self, self.update)
        self._on_click = on_click
        self.setCursor(Qt.PointingHandCursor)
        layout = hbox(self, (10, 6, 10, 6), 10)
        self.tile = IconTile(icon_name, 28, 15, kind=kind, parent=self)
        self.tile.follow_hover(self)
        layout.addWidget(self.tile)
        self.name = Text(name, "h3", self, elide=True)
        layout.addWidget(self.name, 1)
        self.mark = StateIcon("done", 13, self)
        self.state = Text("", "muted", self)
        layout.addWidget(self.mark)
        layout.addWidget(self.state)
        layout.addWidget(IconLabel("chevron-right", 14, "ink3", parent=self))
        self.setFixedHeight(42)

    def set_selected(self, selected: bool) -> None:
        if selected != self._selected:
            self._selected = selected
            self.update()

    def set_state(self, kind: str, text: str) -> None:
        self.mark.setVisible(kind == "done")
        self.state.set_text(text)
        self.state.set_role("ok" if kind == "done" else "muted")
        self.tile.set_off(kind == "off")

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._on_click(self.key)
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event):
        hover = self._hover.value
        if not (self._selected or hover > 0):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(
            theme.color("row_on") if self._selected else theme.color("ink", 0.04 * hover)
        )
        painter.drawRoundedRect(QRectF(self.rect()), theme.corner(5), theme.corner(5))
        if self._selected:
            painter.setBrush(theme.color("row_on_bar"))
            painter.drawRoundedRect(QRectF(0, 8, 3, self.height() - 16), 1.5, 1.5)


SETTLE_TEXT = (
    "仅快速狩猎需要设置次数。点击「一键进行」后，游戏会自动完成其余已解锁且可结算的项目，"
    "包括服装和装备免费抽取、餐馆营业额、常客圣石、任务与玩法奖励。"
    "「挑战玩法」中的「立刻前往」只打开对应玩法，挑战需单独进行。"
    "日常后段会补领新增任务奖励。开启「最后再看一次每日结算」可再次一键进行。"
)


class _Item:
    """A task shown on the page (a batch child or a standalone task)."""

    def __init__(
        self,
        key: str,
        task,
        name: str,
        icon: str,
        kind: str,
        included: bool | None,
        child: data.Child | None = None,
    ):
        self.key = key
        self.task = task
        self.name = name
        self.icon = icon
        self.kind = kind
        self.included = included  # None: not part of a batch
        self.child = child

    @property
    def parts(self) -> tuple:
        return self.child.parts if self.child is not None else ()


class TaskPage(Page):
    """Full-width 日常编排 overview or single-task detail view (driven by Layer-2 sidebar)."""

    interval = 2000

    def __init__(
        self,
        object_name: str,
        title: str,
        batch_name: str | None = None,
        weekly: bool = False,
        navigate=None,
    ):
        super().__init__(object_name, title)
        self._overview_title = title
        self._navigate = navigate
        self.batch_name = batch_name
        self.weekly = weekly
        self._weekly_names: set[str] = set()
        self._mode: str = "overview"  # "overview" or "detail"
        self._selected: str | None = None
        self._rows: dict[str, TaskRow] = {}
        self._row_keys: list = []
        self._detail_key = None
        self._focus_part: str | None = None
        self._part_forms: dict[str, ConfigForm] = {}
        self._options_built = False

        if batch_name:
            self.start_button = self.add_action(
                Button(batch_name, "primary", "play", on_click=self._start_batch)
            )
            self.clone_batch_button = self.add_action(
                Button("桌面分身运行", "secondary", "monitor", on_click=self._start_batch_in_clone)
            )
            self.clone_batch_button.setToolTip(
                t("纯后台执行：游戏在独立分身窗口中运行，最小化也不中断，不占用当前键鼠")
            )
            self.clone_batch_button.setVisible(clone_flow.available())

        # ---- Overview mode (日常编排: batch options + full-width task execution list) ----
        self.overview_view = QWidget(self.view)
        overview_layout = vbox(self.overview_view, (0, 0, 0, 0), 16)
        self.options = Card(self.overview_view)
        self.options.hide()
        overview_layout.addWidget(self.options)

        self.list_card = Card(self.overview_view)
        self.list_layout = vbox(self.list_card, (12, 14, 12, 14), 2)
        self.list_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        overview_layout.addWidget(self.list_card)
        self.body.addWidget(self.overview_view)

        # ---- Detail mode (single concrete task full-width settings) ----
        self.detail_view = QWidget(self.view)
        detail_wrap = vbox(self.detail_view, (0, 0, 0, 0), 14)
        self.detail = Card(self.detail_view)
        self.detail_layout = vbox(self.detail, (22, 20, 22, 20), 16)
        self.detail.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        detail_wrap.addWidget(self.detail)
        self.detail_view.hide()
        self.body.addWidget(self.detail_view)
        self.body.addStretch(1)

    # ---------------------------------------------------------------- data

    def batch(self):
        return data.task_by_name(self.batch_name) if self.batch_name else None

    def items(self) -> list[_Item]:
        if not self.batch_name:
            return []
        children = [
            child
            for child in data.batch_cards(self.batch())
            if child.task is not None or child.parts
        ]
        self._weekly_names = {child.name for child in children if child.weekly}
        return [
            _Item(child.key, child.task, child.name, child.icon, child.kind, child.included, child)
            for child in children
        ]

    def _done(self, item: _Item) -> bool:
        if item.parts:
            return data.child_done(item.child)
        weekly = self.weekly or item.name in self._weekly_names
        return data.done_this_week(item.name) if weekly else data.done_today(item.name)

    @staticmethod
    def _record(item: _Item) -> dict:
        if item.child is not None:
            return data.child_record(item.child) or {}
        return data.last_run(item.name) or {}

    def show_overview(self) -> None:
        self._mode = "overview"
        self.overview_view.show()
        self.detail_view.hide()
        self.set_title(self._overview_title)
        if self.batch_name:
            self.start_button.show()
            self.clone_batch_button.setVisible(clone_flow.available())
        self.refresh()

    def select(self, key: str | None) -> None:
        if key in data.SETTLE_PARTS:
            self._focus_part = key
            key = data.SETTLE_KEY
        self._selected = key
        self._mode = "detail"
        self.overview_view.hide()
        self.detail_view.show()
        if self.batch_name:
            self.start_button.hide()
            self.clone_batch_button.hide()
        self.refresh()
        form = self._part_forms.get(self._focus_part or "")
        if key == data.SETTLE_KEY and form is not None:
            self.form = form

    def _row_clicked(self, key: str) -> None:
        if self._navigate is not None:
            if key == "跑商":
                self._navigate("trade")
                return
            if key == "每周跑图":
                self._navigate("map")
                return
            self._navigate(f"task:{key}")
            return
        self.select(key)

    # ---------------------------------------------------------------- refresh

    def _ensure_options_card(self) -> None:
        if not self.batch_name:
            return
        batch = self.batch()
        if batch is None:
            self.options.hide()
            return
        if not self._options_built:
            keys = [key for key in BATCH_OPTION_LABELS if key in batch.config]
            if not keys:
                self.options.hide()
                return
            column = vbox(self.options, (20, 16, 20, 16), 12)
            column.addWidget(Text("批量运行选项", "h3", self.options))
            self._options_form = ConfigForm(batch, keys=keys, labels=BATCH_OPTION_LABELS)
            column.addWidget(self._options_form)
            self._options_built = True
        else:
            self._options_form.sync()
        self.options.show()

    def refresh(self) -> None:
        items = self.items()
        included = [item for item in items if item.included]
        batch = self.batch()

        keys = [(item.key, item.included) for item in items]
        if keys != self._row_keys:
            self._build_list(items)
            self._row_keys = keys
        if self._selected not in {item.key for item in items}:
            self._selected = items[0].key if items else None
        for item in items:
            row = self._rows.get(item.key)
            if row is None:
                continue
            row.set_selected(item.key == self._selected and self._mode == "detail")
            weekly = self.weekly or item.name in self._weekly_names
            if self._done(item):
                record = self._record(item)
                stamp = data.clock_text(record.get("finished"))
                if weekly and data.day_text(record.get("finished")) != "今天":
                    stamp = data.day_text(record.get("finished")) or stamp
                row.set_state("done", stamp)
            elif item.included is False:
                row.set_state("off", "已跳过")
            else:
                row.set_state("wait", "本周未完成" if weekly else "未完成")

        if self._mode == "overview":
            self._ensure_options_card()
            self.set_title(self._overview_title)
            if self.batch_name:
                done = sum(1 for item in included if self._done(item))
                self.set_sub(
                    tf(
                        "一键运行将按下方顺序执行 {n} 项 · 本周已完成 {done} 项"
                        if self.weekly
                        else "一键运行将按下方顺序执行 {n} 项 · 今日已完成 {done} 项",
                        n=len(included),
                        done=done,
                    )
                )
                self.start_button.show()
                self.start_button.setEnabled(actions.can_start() and batch is not None)
                self.clone_batch_button.setVisible(clone_flow.available())
                self.clone_batch_button.setEnabled(
                    actions.can_start() and batch is not None and not clone_flow.busy_in_clone()
                )
            else:
                self.set_sub("选择任务并完成配置后点击开始")
            return

        selected = next((item for item in items if item.key == self._selected), None)
        if selected is not None and selected.key != self._detail_key:
            self._build_detail(selected)
        if selected is not None:
            self.set_title(selected.name)
            weekly = self.weekly or selected.name in self._weekly_names
            self.set_sub("每周任务详细设置" if weekly else "每日任务详细设置")
            self._refresh_detail(selected)

    def _build_list(self, items: list[_Item]) -> None:
        clear_layout(self.list_layout)
        self._rows = {}
        if self.batch_name:
            head = hbox(None, (8, 0, 8, 6), 6)
            head.addWidget(Text("执行顺序（点击任意项进入详细设置）", "eyebrow", self.list_card), 1)
            self.list_layout.addLayout(head)
        for item in [item for item in items if item.included is not False]:
            self._add_row(item)
        excluded = [item for item in items if item.included is False]
        if excluded:
            self.list_layout.addSpacing(8)
            self.list_layout.addWidget(Separator(self.list_card))
            self.list_layout.addSpacing(4)
            label = Text("未加入一键日常", "eyebrow", self.list_card)
            label.setContentsMargins(8, 4, 8, 4)
            self.list_layout.addWidget(label)
            for item in excluded:
                self._add_row(item)

    def _add_row(self, item: _Item) -> None:
        row = TaskRow(item.key, item.icon, item.kind, item.name, self._row_clicked, self.list_card)
        self.list_layout.addWidget(row)
        self._rows[item.key] = row

    # ---------------------------------------------------------------- detail

    def _build_detail(self, item: _Item) -> None:
        self._detail_key = item.key
        clear_layout(self.detail_layout)
        self._part_forms = {}
        task = item.task
        head = hbox(None, (0, 0, 0, 0), 14)
        head.addWidget(
            IconTile(item.icon, 46, 24, kind=item.kind, parent=self.detail), 0, Qt.AlignTop
        )
        titles = vbox(None, (0, 0, 0, 0), 3)
        titles.addWidget(Text(item.name, "h2", self.detail))
        description = SETTLE_TEXT if item.parts else str(getattr(task, "description", "") or "")
        if description:
            titles.addWidget(Text(description, "sub", self.detail, wrap=True))
        head.addLayout(titles, 1)
        run_buttons = hbox(None, (0, 0, 0, 0), 8)
        self.run_one = Button(
            "开始" if item.included is None else "单独运行",
            "primary",
            "play",
            parent=self.detail,
            on_click=(
                (lambda i=item: self._start_parts(i))
                if item.parts
                else (lambda t=task: self._start_one(t))
            ),
        )
        run_buttons.addWidget(self.run_one)
        self.run_one_clone = Button(
            "分身运行",
            "secondary",
            "monitor",
            parent=self.detail,
            on_click=(
                (lambda i=item: self._start_parts_in_clone(i))
                if item.parts
                else (lambda t=task: self._start_one_in_clone(t))
            ),
        )
        self.run_one_clone.setToolTip(t("在桌面分身中单独运行该任务"))
        self.run_one_clone.setVisible(clone_flow.available())
        run_buttons.addWidget(self.run_one_clone)
        head.addLayout(run_buttons, 0)
        self.detail_layout.addLayout(head)

        stats = Inset(self.detail)
        stats_row = hbox(stats, (16, 12, 16, 12), 24)
        first = vbox(None, (0, 0, 0, 0), 4)
        weekly = self.weekly or item.name in self._weekly_names
        first.addWidget(Text("本周" if weekly else "今天", "muted", stats))
        self.stat_state = Text("", "h3", stats)
        first.addWidget(self.stat_state)
        stats_row.addLayout(first, 1)
        second = vbox(None, (0, 0, 0, 0), 4)
        second.addWidget(Text("上次用时", "muted", stats))
        self.stat_time = Text("", "h3", stats)
        second.addWidget(self.stat_time)
        stats_row.addLayout(second, 1)
        third = vbox(None, (0, 0, 0, 0), 4)
        third.addWidget(Text("最近 7 天", "muted", stats))
        self.stat_week = WeekDots(stats)
        dots = QWidget(stats)
        dots.setFixedHeight(self.stat_state.sizeHint().height())
        hbox(dots).addWidget(self.stat_week, 0, Qt.AlignLeft | Qt.AlignVCenter)
        third.addWidget(dots)
        stats_row.addLayout(third, 1)
        for column in (first, second, third):
            column.addStretch(1)
        self.detail_layout.addWidget(stats)

        self.include_toggle = None
        if item.included is not None:
            include = Inset(self.detail)
            include_row = hbox(include, (16, 10, 16, 10), 12)
            texts = vbox(None, (0, 0, 0, 0), 2)
            texts.addWidget(Text(tf("加入{batch}", batch=t(self.batch_name)), "h3", include))
            texts.addWidget(Text("关闭后仅可在此处单独运行", "muted", include))
            include_row.addLayout(texts, 1)
            self.include_toggle = Toggle(bool(item.included), include)
            self.include_toggle.toggled.connect(
                lambda on, key=item.key: self._set_included(key, on)
            )
            include_row.addWidget(self.include_toggle)
            self.detail_layout.addWidget(include)

        self.form = None
        own = OWN_PAGES.get(type(task).__name__) if task is not None else None
        if item.parts:
            self._build_parts(item)
        elif own is not None and self._navigate is not None:
            page_key, page_name, hint = own
            pointer = Inset(self.detail)
            pointer_row = hbox(pointer, (16, 10, 16, 10), 12)
            texts = vbox(None, (0, 0, 0, 0), 2)
            texts.addWidget(Text(tf("相关设置在「{page}」页", page=t(page_name)), "h3", pointer))
            texts.addWidget(Text(hint, "muted", pointer, wrap=True))
            pointer_row.addLayout(texts, 1)
            pointer_row.addWidget(
                Button(
                    tf("前往{page}页", page=t(page_name)),
                    "secondary",
                    size="sm",
                    parent=pointer,
                    on_click=lambda k=page_key: self._navigate(k),
                )
            )
            self.detail_layout.addWidget(pointer)
            keys = [
                key for key in OWN_PAGE_KEYS.get(type(task).__name__, ()) if key in task.config
            ]
            if keys:
                box = Inset(self.detail)
                box_row = hbox(box, (16, 10, 16, 10), 12)
                form = ConfigForm(task, keys=keys)
                box_row.addWidget(form)
                self.detail_layout.addWidget(box)
                self.form = form
        elif task is not None:
            form = ConfigForm(task, skip=("启用",), right_inset=16)
            borrowed = self._borrowed_form(task)
            if borrowed is not None and form.is_empty():
                form.deleteLater()
                self.detail_layout.addWidget(Separator(self.detail))
                self.detail_layout.addWidget(Text("参数设置", "h3", self.detail))
                self.detail_layout.addWidget(borrowed)
            elif borrowed is not None:
                self.detail_layout.addWidget(borrowed)
            if not form.is_empty():
                self.detail_layout.addWidget(Separator(self.detail))
                self.detail_layout.addWidget(Text("参数设置", "h3", self.detail))
                self.detail_layout.addWidget(form)
                foot = hbox(None, (0, 4, 0, 0), 12)
                foot.addWidget(
                    Button("恢复默认", "ghost", size="sm", parent=self.detail, on_click=form.reset)
                )
                foot.addWidget(Text("修改后自动保存并立即生效", "muted", self.detail))
                foot.addStretch(1)
                self.detail_layout.addLayout(foot)
                self.form = form
            else:
                form.deleteLater()

    @staticmethod
    def _borrowed_form(task):
        """A setting kept on another task but chosen here."""
        borrowed = BORROWED_KEYS.get(type(task).__name__)
        if borrowed is None:
            return None
        owner_name, key, label = borrowed
        owner = data.task_by_name(owner_name)
        if owner is None or key not in owner.config:
            return None
        return ConfigForm(owner, keys=[key], labels={key: label}, right_inset=16)

    def _build_parts(self, item: _Item) -> None:
        forms = []
        for part in item.parts:
            self.detail_layout.addWidget(Separator(self.detail))
            row = hbox(None, (0, 0, 0, 0), 12)
            row.addWidget(
                IconTile(part.icon, 30, 17, kind=part.kind, parent=self.detail), 0, Qt.AlignVCenter
            )
            row.addWidget(Text(part.short, "h3", self.detail), 1, Qt.AlignVCenter)
            self.detail_layout.addLayout(row)
            if part.task is None:
                continue
            form = ConfigForm(part.task, skip=("启用",), right_inset=16)
            if form.is_empty():
                form.deleteLater()
                continue
            self.detail_layout.addWidget(form)
            self._part_forms[part.key] = form
            forms.append(form)
        if forms:
            foot = hbox(None, (0, 4, 0, 0), 12)
            foot.addWidget(
                Button(
                    "恢复默认",
                    "ghost",
                    size="sm",
                    parent=self.detail,
                    on_click=lambda: [f.reset() for f in forms],
                )
            )
            foot.addWidget(Text("修改后自动保存并立即生效", "muted", self.detail))
            foot.addStretch(1)
            self.detail_layout.addLayout(foot)
            self.form = self._part_forms.get(self._focus_part or "") or forms[0]

    def _start_parts(self, item: _Item) -> None:
        from src.tasks.DailyBatchTask import RUN_MODE_ALL
        from src.utils import scheduled_start

        keys = [part.key for part in data.card_parts(item.child)]
        scheduled_start.set_run_tasks(keys)
        if not actions.start(self.batch(), self.window(), RUN_MODE_ALL):
            scheduled_start.set_run_tasks(None)
        self.refresh()

    def _refresh_detail(self, item: _Item) -> None:
        if getattr(item.task, "account_only_keys", ()) and self.form is not None:
            # 详情页会复用。切换工具账号后不沿用上个账号的消费开关。
            self.form.sync()
        name = item.name
        record = self._record(item)
        if self._done(item):
            when = data.clock_text(record.get("finished"))
            if self.weekly or name in self._weekly_names:
                when = f"{data.day_text(record.get('finished'))} {when}".strip()
            self.stat_state.set_text(tf("✓ {when} 完成", when=when))
            self.stat_state.set_role("ok")
        elif (
            record.get("finished")
            and record.get("ok") is False
            and data.day_text(record["finished"]) == "今天"
        ):
            self.stat_state.set_text("今日未完成")
            self.stat_state.set_role("bad")
        else:
            self.stat_state.set_text("未运行")
            self.stat_state.set_role("h3")
        duration = record.get("duration")
        self.stat_time.set_text(fmt_duration(duration) if duration else "-")
        self.stat_week.set_days(
            data.child_recent_days(item.child) if item.child is not None else data.recent_days(name)
        )
        self.run_one.setEnabled(
            actions.can_start() and (item.task is not None or bool(item.parts))
        )
        self.run_one_clone.setVisible(clone_flow.available())
        self.run_one_clone.setEnabled(
            actions.can_start()
            and not clone_flow.busy_in_clone()
            and (item.task is not None or bool(item.parts))
        )
        if self.include_toggle is not None:
            self.include_toggle.set_checked_quietly(bool(item.included))

    def _set_included(self, key: str, on: bool) -> None:
        data.set_included(self.batch(), key, on)
        self.refresh()

    def _start_one(self, task) -> None:
        actions.start(task, self.window())
        self.refresh()

    def _start_one_in_clone(self, task) -> None:
        if task is None or data.busy() or clone_flow.busy_in_clone():
            return
        if not clone_flow.ready_to_go():
            clone_flow.ask_and_start(self.window(), task)
        else:
            clone_flow.open_clone(self.window(), task)
        self.refresh()

    def _start_parts_in_clone(self, item: _Item) -> None:
        from src.tasks.DailyBatchTask import RUN_MODE_ALL

        batch = self.batch()
        if batch is None or data.busy() or clone_flow.busy_in_clone():
            return
        keys = [part.key for part in data.card_parts(item.child)]
        if not clone_flow.ready_to_go():
            clone_flow.ask_and_start(self.window(), batch, RUN_MODE_ALL)
        else:
            clone_flow.open_clone(
                self.window(), batch, RUN_MODE_ALL, auto={"scheduled": {"tasks": keys}}
            )
        self.refresh()

    def _start_batch(self) -> None:
        from src.tasks.DailyBatchTask import RUN_MODE_ALL

        actions.start(self.batch(), self.window(), RUN_MODE_ALL)
        self.refresh()

    def _start_batch_in_clone(self) -> None:
        from src.tasks.DailyBatchTask import RUN_MODE_ALL

        batch = self.batch()
        if batch is None or data.busy() or clone_flow.busy_in_clone():
            return
        if not clone_flow.ready_to_go():
            clone_flow.ask_and_start(self.window(), batch, RUN_MODE_ALL)
        else:
            clone_flow.open_clone(self.window(), batch, RUN_MODE_ALL)
        self.refresh()
