"""魂之盘的棋盘选择、通关进度和按账号保存的兑换清单。"""

from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import QSignalBlocker
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

from src.tasks.soul_wager import options, run_state, token_shop
from src.tasks.soul_wager.teams import season
from src.ui.shell import actions, clone_flow, data
from src.ui.shell.page import Page, pill, set_pill
from src.ui.shell.story_page import SmallCard
from src.ui.shell.talos_page import StageTile
from src.ui.shell.trade import DishTile
from src.ui.shell.widgets import (
    Button,
    Card,
    CheckBox,
    FlowGrid,
    Stepper,
    Text,
    Toggle,
    hbox,
    t,
    tf,
    vbox,
)
from src.utils import accounts

TASK = "SoulWagerTask"


class SoulWagerPage(Page):
    interval = 1500

    def __init__(self, parent=None):
        super().__init__(
            "shellSoulWager",
            "魂之盘",
            "使用局内魂币选购棋子、布阵和升级。仅续玩有匹配存档的对局，保留手动开局的进度。",
            parent,
        )
        from src.tasks import SoulWagerTask as keys

        self.keys = keys
        self._account = None
        self._snapshot = None
        self._save_failed = False
        self._stamp = None
        self._cleared = {}
        card = Card()
        column = vbox(card, (22, 20, 22, 20), 14)
        head = hbox(None, (0, 0, 0, 0), 10)
        head.addWidget(Text(tf("第 {n} 赛季", n=season()["season"]), "h2"))
        self.progress = pill()
        head.addWidget(self.progress)
        head.addStretch(1)
        self.all_boards = Button("按顺序挑战", "secondary", "list-checks", on_click=self._pick_all)
        head.addWidget(self.all_boards)
        column.addLayout(head)
        self.selection = Text("", "muted", wrap=True)
        column.addWidget(self.selection)
        self.tiles = {}
        for n, (name, board) in enumerate(season()["boards"].items(), 1):
            tile = StageTile(n)
            tile.name.set_text(name)
            tile.setAccessibleName(
                tf("第 {n} 盘 {name}，共 {total} 关", n=n, name=t(name), total=board["stages"])
            )
            tile.toggled.connect(self._pick)
            self.tiles[n] = tile
        column.addWidget(FlowGrid(self.tiles.values(), len(self.tiles)))
        self.runs = Stepper()
        self.runs.setRange(1, keys.MAX_RUNS)
        self.runs.valueChanged.connect(lambda n: self._save(keys.RUNS_KEY, n))
        self.again = Toggle()
        self.again.toggled.connect(lambda on: self._save(keys.AGAIN_KEY, on))
        self.again.setToolTip(t(keys.AGAIN_HINT))
        self.shop = Toggle()
        self.shop.toggled.connect(lambda on: self._save(keys.SHOP_KEY, on))
        column.addWidget(
            FlowGrid(
                [
                    SmallCard("refresh-cw", "每盘上限", self.runs, "局"),
                    SmallCard("rotate-ccw", "重置已通关棋盘", self.again),
                ],
                2,
            )
        )
        self.rules = Text("", "muted", wrap=True)
        column.addWidget(self.rules)
        column.addWidget(SmallCard("shopping-cart", keys.SHOP_KEY, self.shop))
        self.shop_hint = Text(keys.SHOP_HINT, "muted", wrap=True)
        column.addWidget(self.shop_hint)
        self.ticks = {}
        self.pictures = {}
        rows = []
        for ware in token_shop.wares():
            name = ware["name"]
            tick = CheckBox(
                tf(
                    "{name}（{price} 筹码，限 {limit} 次）",
                    name=t(name),
                    price=ware["price"],
                    limit=ware["limit"],
                )
            )
            # 按完整名称和限购信息决定是否换行，防止窄窗口截掉价格或限额。
            tick.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            tick.toggled.connect(lambda on, name=name: self._save_ware(name, on))
            self.ticks[name] = tick
            picture = DishTile(name, 44)
            picture._pixmap = QPixmap(str(data.ASSET_DIR / "soul_shop" / f"{ware['icon']}.png"))
            picture.clicked.connect(tick.click)
            picture.setToolTip(tick.text())
            self.pictures[name] = picture
            row = QWidget()
            line = hbox(row, (0, 0, 0, 0), 8)
            line.addWidget(picture)
            line.addWidget(tick)
            line.addStretch(1)
            rows.append(row)
        self.wares = FlowGrid(rows, 2)
        column.addWidget(self.wares)
        self.status = Text("", "muted", wrap=True)
        column.addWidget(self.status)
        self.start_button = Button("开始挑战", "primary", "play", "lg", on_click=self.start)
        self.start_clone = Button(
            "桌面分身运行", "secondary", "monitor", on_click=self.start_in_clone
        )
        for button in (self.start_button, self.start_clone):
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            column.addWidget(button)
        self.body.addWidget(card)
        self.body.addStretch(1)
        self.refresh()

    def task(self):
        return data.task_by_class_name(TASK)

    def _save(self, key, value):
        self._save_changes({key: value})

    def _save_changes(self, edits):
        if self._account == accounts.current_id() and not self._busy():
            self._save_failed = not options.save_changes(
                self.task(), edits, account=self._account, expected=self._snapshot
            )
        self.refresh()

    def _save_ware(self, name, on):
        config = self._snapshot or {}
        if config.get(self.keys.SHOP_KEY) is not True:
            self.refresh()
            return
        wanted = token_shop.selection(config.get(self.keys.WARES_KEY))
        wanted = [key for key in wanted if key != name]
        if on:
            wanted.append(name)
        self._save(self.keys.WARES_KEY, wanted)

    def _pick_all(self):
        self._pick(0, False)

    def _pick(self, number, _checked):
        choice = 0 if number == self.picked else number
        self._save_changes(
            {self.keys.AGAIN_KEY: False, self.keys.BOARD_KEY: self.keys.BOARD_CHOICES[choice]}
        )

    def remote(self):
        remote = clone_flow.remote_task()
        if remote is not None and remote.name == self.keys.LABEL:
            return remote
        return None

    @staticmethod
    def _running(task):
        return task is not None and (
            data.current_task() is task or getattr(task, "_start_after_login", False)
        )

    def _busy(self):
        return self._running(self.task()) or self.remote() is not None

    def _can_start(self, task):
        return (
            task is not None
            and not self._save_failed
            and self._account == accounts.current_id()
            and not accounts.unreadable()
            and options.load(task) is not None
            and actions.can_start()
            and not clone_flow.busy_in_clone()
        )

    def start(self):
        task = self.task()
        if self.remote() is not None:
            clone_flow.log_remote_press("stop", "魂之盘页")
            clone_flow.remote_control("stop")
        elif self._running(task):
            actions.stop(task)
        elif self._can_start(task):
            actions.start(task, self.window())
        self.refresh()

    def start_in_clone(self):
        task = self.task()
        if self._busy() or not self._can_start(task):
            return
        if clone_flow.ready_to_go():
            clone_flow.open_clone(self.window(), task)
        else:
            clone_flow.ask_and_start(self.window(), task)
        self.refresh()

    def _read_progress(self):
        path = accounts.scoped(run_state.BOARDS_FILE)
        try:
            stamp = (path, path.stat().st_mtime_ns)
        except OSError:
            stamp = (path, None)
        if stamp != self._stamp:
            self._stamp = stamp
            self._cleared = run_state.boards_cleared() if stamp[1] is not None else {}

    def refresh(self):
        keys = self.keys
        task, remote = self.task(), self.remote()
        busy = self._running(task) or remote is not None
        account = accounts.current_id()
        changed_account = self._account != account
        self._account = account
        if changed_account:
            self._save_failed = False
        config = options.load(task)
        self._snapshot = deepcopy(dict(config)) if config is not None else None
        writable = config is not None and not busy
        config = config or {}
        choice = config.get(keys.BOARD_KEY, keys.NEXT_BOARD)
        choices = keys.BOARD_CHOICES
        self.picked = choices.index(choice) if choice in choices else 0
        self.all_boards.setEnabled(writable and self.picked != 0)
        self.selection.set_text(
            tf("仅挑战第 {n} 盘。再次点击该棋盘可恢复顺序挑战。", n=self.picked)
            if self.picked
            else "按顺序挑战未通关的棋盘。点击棋盘可单独挑战。"
        )
        self._read_progress()
        info = getattr(remote or task, "info", None) or {}
        stage = info.get("当前阶段") or info.get("状态") or ""
        line = stage if busy else info.get("魂之盘结果")
        if remote is not None:
            line = tf("桌面分身运行中  {stage}", stage=t(line or ""))
        elif not busy and not writable:
            line = options.UNAVAILABLE
        elif self._save_failed:
            line = "设置已变更或无法保存，请核对当前选项和目录权限后重试。"
        self.status.set_text(line or "")
        self.status.setVisible(bool(line))
        for n, tile in self.tiles.items():
            known = self._cleared.get(n)
            state = "unknown" if known is None else "done" if known else "todo"
            playing = busy and f"第 {n} 盘 " in stage
            tile.set_state("run" if playing else state, tile.accessibleName())
            tile.set_picked(self.picked in (0, n), writable)
        cleared = sum(bool(self._cleared.get(n)) for n in self.tiles)
        set_pill(
            self.progress,
            tf("已通关 {n}/{total}", n=cleared, total=len(self.tiles))
            if self._cleared
            else "待检查",
        )
        runs = config.get(keys.RUNS_KEY)
        runs = runs if type(runs) is int and 1 <= runs <= keys.MAX_RUNS else keys.DEFAULT_RUNS
        # 定时刷新不能覆盖用户还没按回车提交的数字。
        if changed_account or self.runs.value() != runs:
            with QSignalBlocker(self.runs):
                self.runs.setValue(runs)
        self.runs.setEnabled(writable)
        self.again.set_checked_quietly(self.picked != 0 and config.get(keys.AGAIN_KEY) is True)
        self.again.setEnabled(writable and self.picked != 0)
        rules = "棋子随机出现，无法保证每局通关。挑战次数用完后重新开局，达到上限即停止。"
        self.rules.set_text(t(rules) + (" " + t(keys.AGAIN_HINT) if self.picked else ""))
        shop = config.get(keys.SHOP_KEY) is True
        self.shop.set_checked_quietly(shop)
        self.shop.setEnabled(writable)
        self.shop_hint.setVisible(shop)
        self.wares.setVisible(shop)
        self.wares.setEnabled(writable)
        wanted = token_shop.selection(config.get(keys.WARES_KEY))
        for name, tick in self.ticks.items():
            picked = name in wanted
            tick.set_checked_quietly(picked)
            self.pictures[name].set_state(picked, str(wanted.index(name) + 1) if picked else "")
        can_start = not busy and self._can_start(task)
        self.start_clone.setVisible(clone_flow.available() and not busy)
        self.start_clone.setEnabled(can_start)
        self.start_button.set_label("停止挑战" if busy else "开始挑战")
        self.start_button.set_kind("danger" if busy else "primary")
        self.start_button.set_icon_name("square" if busy else "play")
        self.start_button.setEnabled(busy or can_start)
