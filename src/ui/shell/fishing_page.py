"""自动钓鱼设置与本机、桌面分身运行控制。"""

from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGraphicsOpacityEffect, QGridLayout, QSizePolicy, QWidget

from src.ui.shell import actions, clone_flow, data
from src.ui.shell.page import Page, pill, set_pill
from src.ui.shell.story_page import Chip, SmallCard
from src.ui.shell.widgets import Button, Card, Select, Stepper, Text, Toggle, hbox, t, tf, vbox

TASK = "FishingTask"


def _keys():
    from src.tasks import FishingTask as task_file

    return task_file


class _FlowGrid(QWidget):
    """Cards in as many columns (up to ``most``) as the width holds: three
    columns pushed the page wider than the window in English / Japanese and
    in a narrow window (12-19 language check), two made the Chinese page
    longer than it needs to be."""

    def __init__(self, cards, most: int):
        super().__init__()
        self._cards = list(cards)
        self._most = max(1, most)
        self._columns = 0
        self._layout = QGridLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(12)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._place(self._most)

    def _need(self) -> int:
        return max((card.minimumSizeHint().width() for card in self._cards), default=1)

    def columns_for(self, width: int) -> int:
        spacing = self._layout.spacing()
        return max(1, min(self._most, (width + spacing) // (self._need() + spacing)))

    def _place(self, columns: int) -> None:
        if columns == self._columns:
            return
        self._columns = columns
        for card in self._cards:
            self._layout.removeWidget(card)
        for column in range(self._most):
            self._layout.setColumnStretch(column, 1 if column < columns else 0)
        for index, card in enumerate(self._cards):
            self._layout.addWidget(card, index // columns, index % columns)

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        hint.setWidth(min(hint.width(), self._need()))
        return hint

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place(self.columns_for(event.size().width()))


class FishingPage(Page):
    interval = 1000

    def __init__(self, parent=None):
        super().__init__("shellFishing", "自动钓鱼", "", parent)
        keys = _keys()

        card = Card()
        column = vbox(card, (22, 20, 22, 20), 14)
        head = hbox(None, (0, 0, 0, 0), 10)
        head.addWidget(Text("钓鱼", "h2"))
        head.addStretch(1)
        self.count_pill = pill()
        head.addWidget(self.count_pill)
        column.addLayout(head)

        self.mode = Select()
        for name in keys.STOP_CHOICES:
            self.mode.addItem(t(name), userData=name)
        self.mode.currentIndexChanged.connect(
            lambda index: (
                self._save(keys.STOP_KEY, keys.STOP_CHOICES[index])
                if 0 <= index < len(keys.STOP_CHOICES)
                else None
            )
        )
        self.hours = Stepper()
        self.hours.setRange(1, keys.HOURS_LIMIT)
        self.hours.valueChanged.connect(lambda value: self._save(keys.HOURS_KEY, int(value)))
        self.dex = Toggle(False)
        self.dex.setToolTip(t("根据图鉴切换已解锁的钓场，补齐后提前结束。不会购买钓场许可证。"))
        self.dex.toggled.connect(lambda on: self._save(keys.DEX_KEY, bool(on)))
        self.notify = Toggle(True)
        self.notify.toggled.connect(lambda on: self._save(keys.NOTIFY_KEY, bool(on)))
        self.count = Stepper()
        self.count.setRange(1, keys.COUNT_LIMIT)
        self.count.setSingleStep(10)
        self.count.valueChanged.connect(lambda value: self._save(keys.COUNT_KEY, int(value)))
        self.sell = Toggle(True)
        self.sell.setToolTip(t("按出售设置清理背包后继续钓鱼。关闭后，背包满时停止。"))
        self.sell.toggled.connect(lambda on: self._save(keys.SELL_KEY, bool(on)))
        self.sell_rare = Toggle(False)
        self.sell_rare.setToolTip(t("同时出售未上锁的稀有鱼（两颗蓝色贝壳）。"))
        self.sell_rare.toggled.connect(lambda on: self._save(keys.SELL_RARE_KEY, bool(on)))
        self.sell_legend = Toggle(False)
        self.sell_legend.setToolTip(t("同时出售未上锁的传说鱼，包括美人鱼。请先锁定要保留的鱼。"))
        self.sell_legend.toggled.connect(lambda on: self._save(keys.SELL_LEGEND_KEY, bool(on)))
        self.clear_first = Toggle(False)
        self.clear_first.setToolTip(t("按当前出售设置清理背包后再开始钓鱼。"))
        self.clear_first.toggled.connect(lambda on: self._save(keys.CLEAR_FIRST_KEY, bool(on)))
        self.bait = Toggle(False)
        self.bait.setToolTip(t("饵团效果到期后在抛竿前使用一份，用尽后继续钓鱼。"))
        self.bait.toggled.connect(lambda on: self._save(keys.BAIT_KEY, bool(on)))
        self.buy_bait = Toggle(False)
        self.buy_bait.setToolTip(t("库存不足时用银币购买饵团，每份 300 银币。"))
        self.buy_bait.toggled.connect(lambda on: self._save(keys.BUY_BAIT_KEY, bool(on)))
        self.bait_min = Stepper()
        self.bait_min.setRange(0, keys.BAIT_LIMIT)
        self.bait_min.setSingleStep(10)
        self.bait_min.setToolTip(t("剩下的饵团少于这个数就去买"))
        self.bait_min.valueChanged.connect(lambda value: self._save(keys.BAIT_MIN_KEY, int(value)))
        self.bait_max = Stepper()
        self.bait_max.setRange(1, keys.BAIT_LIMIT)
        self.bait_max.setSingleStep(10)
        self.bait_max.setToolTip(t("买到这么多份（一次最多买 100 份，不够下次再补）"))
        self.bait_max.valueChanged.connect(lambda value: self._save(keys.BAIT_MAX_KEY, int(value)))
        self.buy_rod = Toggle(False)
        self.buy_rod.setToolTip(
            t("银币充足时，按下方设置购买并装备更高级的鱼竿。不会购买同级或低级鱼竿。")
        )
        self.buy_rod.toggled.connect(lambda on: self._save(keys.BUY_ROD_KEY, bool(on)))
        self.buy_rod.toggled.connect(self._show_rod_tiers)
        self.rod_tiers = {}
        for price in keys.rods.TIER_PRICES:
            select = Select()
            for name in keys.ROD_TIER_CHOICES[price]:
                select.addItem(t(name), userData=name)
            select.setMinimumWidth(170)
            select.setToolTip(t("这一级买哪一支，或不买"))
            select.currentIndexChanged.connect(
                lambda index, price=price: (
                    self._save(keys.ROD_TIER_KEYS[price], keys.ROD_TIER_CHOICES[price][index])
                    if 0 <= index < len(keys.ROD_TIER_CHOICES[price])
                    else None
                )
            )
            self.rod_tiers[price] = select
        self.home = Toggle(True)
        self.home.setToolTip(t("钓完从船上回码头再回主页"))
        self.home.toggled.connect(lambda on: self._save(keys.HOME_KEY, bool(on)))
        # Where to fish (Leo 2026-12-09 「每張圖都要釣」): 不换 or one spot.
        self.spot = Select()
        for name in keys.SPOT_CHOICES:
            self.spot.addItem(t(name), userData=name)
        self.spot.setMinimumWidth(150)
        self.spot.setToolTip(t("选择「不换」时，从码头出航前往烟波湖，已在钓场则留在原地。"))
        self.spot.currentIndexChanged.connect(
            lambda index: (
                self._save(keys.SPOT_KEY, keys.SPOT_CHOICES[index])
                if 0 <= index < len(keys.SPOT_CHOICES)
                else None
            )
        )
        self.rod_cards = [
            SmallCard("coins", tf("{price} 银币的钓竿", price=f"{price:,}"), self.rod_tiers[price])
            for price in keys.rods.TIER_PRICES
        ]
        column.addWidget(SmallCard("clock", "结束条件", self.mode))
        column.addWidget(SmallCard("map-pin", "钓场", self.spot))
        self.spot_note = Text(
            "脱钩也计入拉竿次数。补图鉴时自动选择已解锁的钓场，补齐后提前结束。", "muted", wrap=True
        )
        column.addWidget(self.spot_note)
        self.lacking = Text("", "muted", wrap=True)
        self.lacking.hide()
        column.addWidget(self.lacking)
        column.addWidget(
            _FlowGrid(
                [
                    SmallCard("fish", "拉竿次数", self.count, "次"),
                    SmallCard("clock", "钓鱼时长", self.hours, "小时"),
                    SmallCard("book-open", "自动补图鉴", self.dex),
                    SmallCard("bell", "结束时通知", self.notify),
                    SmallCard("coins", "背包满时卖鱼", self.sell),
                    SmallCard("house", "结束后回主页", self.home),
                    SmallCard("gem", "出售稀有鱼", self.sell_rare),
                    SmallCard("star", "出售传说鱼", self.sell_legend),
                    SmallCard("trash-2", "开始前卖鱼", self.clear_first),
                    SmallCard("sparkles", "自动使用鱼饵", self.bait),
                    SmallCard("shopping-cart", "自动补充鱼饵", self.buy_bait),
                    SmallCard("circle-minus", "低于此数量时补充", self.bait_min, "份"),
                    SmallCard("plus", "补充至", self.bait_max, "份"),
                    SmallCard("shopping-cart", "自动升级鱼竿", self.buy_rod),
                ],
                3,
            )
        )
        column.addWidget(_FlowGrid(self.rod_cards, 4))

        self.start_button = Button("开始钓鱼", "primary", "play", "lg", on_click=self.start)
        self.start_button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        column.addWidget(self.start_button)
        self.start_clone = Button(
            "桌面分身运行", "secondary", "monitor", on_click=self.start_in_clone
        )
        self.start_clone.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.start_clone.setToolTip(t("在独立桌面中运行，最小化分身后仍可继续钓鱼。"))
        self.start_clone.setVisible(clone_flow.available())
        column.addWidget(self.start_clone)
        self.note = Text("可从主页、码头或钓场开始。默认仅出售未上锁的一般鱼。", "muted", wrap=True)
        self.note.setAlignment(Qt.AlignHCenter)
        column.addWidget(self.note)
        self.body.addWidget(card)

        chips = hbox(None, (4, 2, 4, 0), 22)
        chips.addWidget(Chip("eye", t("画面识别")))
        chips.addWidget(Chip("refresh-cw", t("异常时尝试重新进入")))
        chips.addWidget(Chip("shield", t("保留已上锁的鱼")))
        chips.addStretch(1)
        self.body.addLayout(chips)
        self.body.addStretch(1)
        self._load()

    def task(self):
        return data.task_by_class_name(TASK)

    def _config(self):
        return getattr(self.task(), "config", None)

    def _show_rod_tiers(self, on: bool) -> None:
        """With 自动升级鱼竿 off its tier cards fade and take no presses
        (Leo 12-19 「取消後 那格介面應該都要淡化 或反白才對」)."""
        for card in getattr(self, "rod_cards", ()):
            card.setEnabled(bool(on))
            effect = card.graphicsEffect()
            if effect is None:
                effect = QGraphicsOpacityEffect(card)
                card.setGraphicsEffect(effect)
            effect.setOpacity(1.0 if on else 0.4)

    def _load(self) -> None:
        keys = _keys()
        config = self._config()
        if config is None:
            return
        self.mode.blockSignals(True)
        self.mode.setCurrentIndex(
            keys.STOP_CHOICES.index(keys.stop_mode(config.get(keys.STOP_KEY)))
        )
        self.mode.blockSignals(False)
        self.hours.blockSignals(True)
        self.hours.setValue(keys.fish_hours(config.get(keys.HOURS_KEY)))
        self.hours.blockSignals(False)
        for toggle, key, default in (
            (self.dex, keys.DEX_KEY, False),
            (self.notify, keys.NOTIFY_KEY, True),
        ):
            toggle.blockSignals(True)
            toggle.setChecked(bool(config.get(key, default)))
            toggle.blockSignals(False)
        self.count.blockSignals(True)
        self.count.setValue(keys.fish_count(config.get(keys.COUNT_KEY, keys.DEFAULT_COUNT)))
        self.count.blockSignals(False)
        self.sell.blockSignals(True)
        self.sell.setChecked(bool(config.get(keys.SELL_KEY, True)))
        self.sell.blockSignals(False)
        self.home.blockSignals(True)
        self.home.setChecked(bool(config.get(keys.HOME_KEY, True)))
        self.home.blockSignals(False)
        for toggle, key in (
            (self.sell_rare, keys.SELL_RARE_KEY),
            (self.sell_legend, keys.SELL_LEGEND_KEY),
            (self.clear_first, keys.CLEAR_FIRST_KEY),
            (self.bait, keys.BAIT_KEY),
            (self.buy_bait, keys.BUY_BAIT_KEY),
            (self.buy_rod, keys.BUY_ROD_KEY),
        ):
            toggle.blockSignals(True)
            toggle.setChecked(bool(config.get(key, False)))
            toggle.blockSignals(False)
        low, high = keys.FishingTask._bait_limits(SimpleNamespace(config=config))
        for stepper, value in ((self.bait_min, low), (self.bait_max, high)):
            stepper.blockSignals(True)
            stepper.setValue(value)
            stepper.blockSignals(False)
        for price, select in self.rod_tiers.items():
            choices = keys.ROD_TIER_CHOICES[price]
            name = str(config.get(keys.ROD_TIER_KEYS[price], keys.ROD_TIER_DEFAULTS[price]))
            select.blockSignals(True)
            select.setCurrentIndex(
                choices.index(name)
                if name in choices
                else choices.index(keys.ROD_TIER_DEFAULTS[price])
            )
            select.blockSignals(False)
        self._show_rod_tiers(self.buy_rod.isChecked())
        spot = str(config.get(keys.SPOT_KEY, keys.NO_SPOT))
        index = keys.SPOT_CHOICES.index(spot) if spot in keys.SPOT_CHOICES else 0
        self.spot.blockSignals(True)
        self.spot.setCurrentIndex(index)
        self.spot.blockSignals(False)
        self._sync_options(False)

    def _save(self, key: str, value) -> None:
        config = self._config()
        if config is None or config.get(key) == value:
            return
        config[key] = value
        self.refresh()

    @staticmethod
    def _running(task) -> bool:
        return task is not None and (
            getattr(task, "_start_after_login", False)
            or (task.enabled and data.current_task() is task)
        )

    def start(self) -> None:
        task = self.task()
        if task is None:
            return
        if self.remote() is not None:
            clone_flow.log_remote_press("stop", "自动钓鱼页")
            clone_flow.remote_control("stop")
        elif self._running(task):
            actions.stop(task)
        elif actions.can_start():
            actions.start(task, self.window())
        self.refresh()

    def start_in_clone(self) -> None:
        task = self.task()
        if task is None or data.busy() or clone_flow.busy_in_clone():
            return
        if not clone_flow.ready_to_go():
            clone_flow.ask_and_start(self.window(), task)
        else:
            clone_flow.open_clone(self.window(), task)
        self.refresh()

    def remote(self):
        task = self.task()
        if task is None or data.busy():
            return None
        remote = clone_flow.remote_task()
        if remote is None or remote.name != task.name:
            return None
        return remote

    def _sync_options(self, busy: bool) -> None:
        keys = _keys()
        mode = keys.STOP_CHOICES[max(0, self.mode.currentIndex())]
        self.count.setEnabled(mode == keys.STOP_COUNT)
        self.hours.setEnabled(mode == keys.STOP_HOURS)
        self.spot.setEnabled(not self.dex.isChecked())
        self.sell.setEnabled(mode != keys.STOP_FULL)
        self.clear_first.setEnabled(not busy and mode != keys.STOP_FULL)

    def refresh(self) -> None:
        task = self.task()
        running = self._running(task)
        remote = self.remote()
        busy = running or remote is not None
        self.set_sub(t("自动抛竿和收竿，运行中修改钓场或结束条件将在下一轮生效"))
        if remote is not None:
            set_pill(self.count_pill, "分身运行中", "ok")
        elif getattr(task, "_start_after_login", False):
            set_pill(self.count_pill, "等待登录")
        elif running:
            keys = _keys()
            text = tf("已钓 {n} 次", n=getattr(task, "rounds", 0))
            if keys.stop_mode(task.config.get(keys.STOP_KEY)) == keys.STOP_COUNT:
                text = tf(
                    "已钓 {n}/{total}",
                    n=getattr(task, "rounds", 0),
                    total=keys.fish_count(task.config.get(keys.COUNT_KEY)),
                )
            set_pill(self.count_pill, text)
        else:
            set_pill(self.count_pill, t("待运行"))
        self._sync_options(busy)
        info = getattr(remote or task, "info", {}) or {}
        missing = info.get("图鉴缺的鱼") if busy and self.dex.isChecked() else None
        self.lacking.setVisible(bool(missing))
        if missing:
            self.lacking.setText(
                tf("图鉴还缺 {n} 种鱼：{names}", n=info.get("图鉴还缺", ""), names=missing)
            )
        # 运行时禁止新开出售稀有鱼及花费银币的选项。
        for widget in (
            self.sell_rare,
            self.sell_legend,
            self.buy_bait,
            self.buy_rod,
            self.bait_min,
            self.bait_max,
            *self.rod_tiers.values(),
        ):
            widget.setEnabled(not busy)
        self.start_clone.setVisible(clone_flow.available() and not busy)
        self.start_clone.setEnabled(
            task is not None and actions.can_start() and not clone_flow.busy_in_clone()
        )
        self.start_button.set_label("停止钓鱼" if busy else "开始钓鱼")
        self.start_button.set_kind("danger" if busy else "primary")
        self.start_button.set_icon_name("square" if busy else "play")
        self.start_button.setEnabled(task is not None and (busy or actions.can_start()))
