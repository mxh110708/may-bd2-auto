"""领地采集的账号设置和本机、桌面分身共用的收获统计。"""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, QSize
from PySide6.QtWidgets import QSizePolicy, QWidget

from src.tasks import GatherTask as keys
from src.tasks import run_report
from src.tasks.BaseBD2Task import task_info_snapshot
from src.tasks.gather import options
from src.tasks.task_names import ticked
from src.ui.shell import actions, clone_flow, data
from src.ui.shell.page import Page
from src.ui.shell.story_page import OutlinedCard, SmallCard
from src.ui.shell.widgets import (
    Button,
    Card,
    FlowGrid,
    Picture,
    Select,
    Stepper,
    Text,
    Toggle,
    hbox,
    t,
    tf,
    vbox,
)
from src.utils import accounts

TASK = "GatherTask"
DAILY = "一键日常采集一轮"
NO_SITE = "请至少选择一个采集地点。"
SAVE_ERROR = "设置已变更或无法保存，请核对当前选项和目录权限后重试。"
ITEMS = {
    "石头": "stone",
    "铜矿石": "copper",
    "铁矿石": "iron",
    "银矿石": "silver",
    "金矿石": "gold",
    "树枝": "branch",
    "普通木材": "lumber",
    "坚硬木材": "hardwood",
}


def _image(name, size):
    return Picture(str(data.ASSET_DIR / "gather" / f"{name}.png"), fixed=QSize(size, size))


class GatherPage(Page):
    interval = 1000

    def __init__(self, parent=None):
        super().__init__(
            "shellGather",
            keys.LABEL,
            "前往领地采矿或砍树。仅采集已有资源，不建造、不出售、不升级建筑。",
            parent,
        )
        self._account = self._snapshot = None
        self._save_failed = False
        self.toggles = {}
        card = Card()
        column = vbox(card, (22, 20, 22, 20), 14)
        column.addWidget(Text("采集地点", "h2"))
        column.addWidget(
            FlowGrid(
                [
                    self._site("pickaxe", "采石场", keys.MINE_KEY),
                    self._site("axe", "伐木场", keys.CHOP_KEY),
                ],
                2,
            )
        )
        grow = self._toggle(keys.GROW_KEY)
        grow.setToolTip(t("小树只产出树枝。启用后会跳过尚未长成的树。"))
        column.addWidget(SmallCard("refresh-cw", keys.GROW_KEY, grow))
        self.mode = Select()
        for mode in keys.STOP_CHOICES:
            self.mode.addItem(t(mode), userData=mode)
        self.mode.currentIndexChanged.connect(
            lambda index: self._save(keys.STOP_KEY, self.mode.itemData(index))
        )
        self.hours = Stepper()
        self.hours.setRange(1, keys.HOURS_LIMIT)
        self.hours.valueChanged.connect(lambda n: self._save(keys.HOURS_KEY, n))
        column.addWidget(
            FlowGrid(
                [
                    SmallCard("list-checks", keys.STOP_KEY, self.mode),
                    SmallCard("clock", keys.HOURS_KEY, self.hours, "小时"),
                    SmallCard("house", keys.HOME_KEY, self._toggle(keys.HOME_KEY)),
                    SmallCard("bell", keys.NOTIFY_KEY, self._toggle(keys.NOTIFY_KEY)),
                ],
                2,
            )
        )
        column.addWidget(Text("每轮间隔约 10 分钟，等待资源刷新。", "muted", wrap=True))
        self.daily = Toggle()
        self.daily.toggled.connect(self._include)
        column.addWidget(SmallCard("calendar-check", DAILY, self.daily))
        column.addWidget(
            Text("单独启动时按所选方式停止。一键日常只采一轮，结束后返回主页。", "muted", wrap=True)
        )
        self.body.addWidget(card)

        card = Card()
        column = vbox(card, (22, 20, 22, 20), 14)
        header = hbox(None, (0, 0, 0, 0), 10)
        header.addWidget(Text("本次收获", "h2"))
        self.progress = Text("", "muted", wrap=True)
        header.addWidget(self.progress, 1)
        column.addLayout(header)
        self.counts = {}
        cells = []
        for name, image in ITEMS.items():
            cell = QWidget()
            row = hbox(cell, (0, 0, 0, 0), 6)
            row.addWidget(_image(image, 36))
            row.addWidget(Text(name, "muted"))
            row.addStretch(1)
            self.counts[name] = Text("0", "h3")
            row.addWidget(self.counts[name])
            cells.append(cell)
        column.addWidget(FlowGrid(cells, 4))
        self.status = Text("", "muted", wrap=True)
        column.addWidget(self.status)
        self.start_button = Button("开始采集", "primary", "play", "lg", on_click=self.start)
        self.start_clone = Button(
            "桌面分身运行", "secondary", "monitor", on_click=self.start_in_clone
        )
        for button in (self.start_button, self.start_clone):
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            column.addWidget(button)
        self.body.addWidget(card)
        self.body.addStretch(1)
        self.refresh()

    def _toggle(self, key):
        toggle = self.toggles[key] = Toggle()
        toggle.setAccessibleName(t(key))
        toggle.toggled.connect(lambda on: self._save(key, on))
        return toggle

    def _site(self, image, name, key):
        card = OutlinedCard()
        row = hbox(card, (16, 10, 16, 10), 10)
        row.addWidget(_image(image, 44))
        row.addWidget(Text(name, "h3"), 1)
        row.addWidget(Text(key, "muted"))
        row.addWidget(self._toggle(key))
        return card

    def task(self):
        return data.task_by_class_name(TASK)

    def remote(self):
        task = clone_flow.remote_task()
        return task if task is not None and task.name == keys.LABEL else None

    @staticmethod
    def _running(task):
        return task is not None and (
            data.current_task() is task or getattr(task, "_start_after_login", False)
        )

    def _can_edit(self):
        return (
            self._account == accounts.current_id()
            and not accounts.unreadable()
            and self._snapshot is not None
            and self.remote() is None
            and not clone_flow.busy_in_clone()
            and not self._running(self.task())
            and actions.can_start()
        )

    def _save(self, key, value):
        if self._can_edit():
            self._save_failed = not options.save(
                self.task(), key, value, account=self._account, expected=self._snapshot
            )
        self.refresh()

    def _include(self, on):
        batch = data.task_by_name(data.DAILY_BATCH)
        if self._can_edit() and batch is not None:
            data.set_included(batch, keys.LABEL, on)
            self._save_failed = ticked(batch.config, keys.LABEL) != on
        self.refresh()

    def keep_page_on_start(self):
        return True

    def start(self):
        task = self.task()
        if self.remote() is not None:
            clone_flow.log_remote_press("stop", "采集页")
            clone_flow.remote_control("stop")
        elif self._running(task):
            actions.stop(task)
        else:
            self._begin(task, clone=False)
        self.refresh()

    def start_in_clone(self):
        self._begin(self.task(), clone=True)
        self.refresh()

    @staticmethod
    def _has_site(config):
        return any(config.get(key, True) is True for key in (keys.MINE_KEY, keys.CHOP_KEY))

    def _begin(self, task, *, clone):
        if not self._can_edit() or self._save_failed or task is None:
            return
        account = self._account
        if self.hours.isEnabled():
            self.hours._typed()
        if (
            not self._can_edit()
            or self._save_failed
            or self._account != account
            or self.task() is not task
            or options.load(task) != self._snapshot
            or not self._has_site(self._snapshot)
        ):
            return
        if not clone:
            actions.start(task, self.window(), here=True)
        elif clone_flow.available():
            start = clone_flow.open_clone if clone_flow.ready_to_go() else clone_flow.ask_and_start
            start(self.window(), task)

    def refresh(self):
        task, remote = self.task(), clone_flow.remote_task()
        # 日常由外层任务控制启停。这里只展示当前子项的进度，不能把停止按钮交给它。
        report = (
            (getattr(remote, "status", None) or {}).get("report")
            if remote is not None
            else run_report.active()
        )
        in_batch = isinstance(report, dict) and report.get("current") == keys.LABEL
        remote_gather = remote is not None and (in_batch or remote.name == keys.LABEL)
        standalone = not in_batch and (self._running(task) or remote_gather)
        showing = standalone or in_batch
        account = accounts.current_id()
        changed = self._account != account
        if changed:
            self._save_failed = False
        self._account = account
        saved = options.load(task)
        self._snapshot = dict(saved) if saved is not None else None
        config = {**keys.DEFAULTS, **(saved or {})}
        writable = not in_batch and self._can_edit()
        for key, toggle in self.toggles.items():
            with QSignalBlocker(toggle):
                toggle.setChecked(config[key] is True)
            toggle.setEnabled(writable and (key != keys.GROW_KEY or config[keys.CHOP_KEY] is True))
        mode = keys.stop_mode(config[keys.STOP_KEY])
        hours = keys.gather_hours(config[keys.HOURS_KEY])
        with QSignalBlocker(self.mode), QSignalBlocker(self.hours):
            self.mode.setCurrentIndex(keys.STOP_CHOICES.index(mode))
            if changed or self.hours.value() != hours:
                self.hours.setValue(hours)
        self.mode.setEnabled(writable)
        self.hours.setEnabled(writable and mode == keys.STOP_HOURS)
        batch = data.task_by_name(data.DAILY_BATCH)
        with QSignalBlocker(self.daily):
            self.daily.setChecked(batch is not None and ticked(batch.config, keys.LABEL))
        self.daily.setEnabled(writable and batch is not None)

        info = task_info_snapshot(remote if remote_gather else task)
        if info.get("采集账号") != account or saved is None:
            info = {}
        gains = keys.read_items(info.get("采集收获"))
        for name, counter in self.counts.items():
            counter.set_text(str(gains.get(name, 0)))
        parts = []
        if info.get("采集轮次"):
            parts.append(tf("第 {n} 轮", n=info["采集轮次"]))
        if showing and info.get("下一轮"):
            parts.append(tf("下一轮 {time}", time=info["下一轮"]))
        if showing and info.get("预计结束"):
            parts.append(tf("预计结束 {time}", time=info["预计结束"]))
        self.progress.set_text("    ".join(parts))
        has_site = self._has_site(config)
        message = info.get("状态", "")
        if saved is None:
            message = options.UNAVAILABLE
        elif self._save_failed:
            message = SAVE_ERROR
        elif not has_site:
            message = NO_SITE
        elif showing:
            message = info.get("当前阶段") or message
            if remote_gather:
                message = tf("桌面分身运行中  {stage}", stage=t(message))
        self.status.set_text(message)
        self.status.setVisible(bool(message))
        ready = writable and has_site and not self._save_failed
        self.start_button.set_label("停止采集" if standalone else "开始采集")
        self.start_button.set_kind("danger" if standalone else "primary")
        self.start_button.set_icon_name("square" if standalone else "play")
        self.start_button.setEnabled(standalone or ready)
        self.start_clone.setVisible(not showing and clone_flow.available())
        self.start_clone.setEnabled(ready)
