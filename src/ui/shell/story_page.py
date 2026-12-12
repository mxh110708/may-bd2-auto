"""推主线: one switch that turns the main-story state on or off.

Leo 2026-11-06: 「这是一个状态」 (src/tasks/MainStoryTask.py), 「放侧边栏」,
and while it is on 「浮在游戏上的小条」 (the game status bar, shown for it
whatever 设置 says) carries its 停止.  「也要提醒用户」: turning it on first
shows what it does and that the player's keyboard and mouse do not stop it.
Leo 2026-11-07 「介面特色用有质感的卡片 shadcn」: the mockup he saw
(/mnt/project-files/main-story-ui/推主线页-卡片-v1.png): a hero card with the
switch on its right, four 它会做 cards with their key (the one at work lights
up), four 要知道 cards.
Leo 2026-11-17 「桌面分身也要可以跑剧情」: 「在桌面分身跑」 under the switch, the
same start as 首页's (that one only ran 一键日常); a run in the clone shows
here and 停止 here stops it.
Leo 2026-12-03 「提示音要在推剧情设定页让用户试听 调音量」「卡片一样要可以隐藏 然后
设定里可以开回来」: 「需要你时」 holds the call's volume with 试听 and the
「需要你」 card's switch (src/utils/player_call.py).
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QFont, QFontMetrics, QLinearGradient, QPainter
from PySide6.QtWidgets import QGridLayout, QSizePolicy, QWidget

from src.tasks.main_story import options as story_options
from src.ui.shell import actions, clone_flow, data, hotkeys, icons, theme
from src.ui.shell.floating import Floating
from src.ui.shell.page import Page, pill, set_pill
from src.ui.shell.run_confirm import HeroIcon
from src.ui.shell.widgets import (
    Button,
    Card,
    IconLabel,
    Slider,
    Text,
    Toggle,
    card_body,
    hbox,
    t,
    tf,
    vbox,
)
from src.utils import game_status_bar, player_call

TASK = "MainStoryTask"
DIFFICULTIES = ("普通", "困难", "超困难")

# What it does (MainStoryTask / main_story/screen.py): icon, key, title, line,
# and the 「状态」 words (screen.Kind values) that light the card.
DOES = (
    ("skip-forward", "F2", "跳过剧情", "自动跳过剧情与确认弹窗", ("跳过对话", "跳过对话确认")),
    (
        "zap",
        "",
        "快速探索",
        "优先使用快捷探索推进任务",
        ("快速进行任务", "前往快速探索", "自动进行", "战斗", "奖励"),
    ),
    ("map", "E", "自动寻路", "跟随主线指引前往下一目标", ("主线引导", "自动移动中")),
    ("message-square", "F · Enter", "互动与对话", "仅在对话界面自动继续", ("按 F 互动", "对话")),
)
# 「也要提醒用户」: shown on the page and again before it turns on.
NOTES = (
    ("swords", "战斗需手动", "超过 10 秒未开战会自动点一次自动；战败后将等待你重试"),
    ("hand", "手动环节提醒", "遇到需手动操作的步骤会自动等待，完成后继续推进"),
    ("copy", "后台窗口可用", "窗口被遮挡时仍可运行，但前台打字可能受到按键干扰"),
    ("house", "返回主页自动暂停", "回到主页时自动暂停，点击悬浮条或本页「继续」恢复"),
)


def lit_card(status: str) -> int | None:
    """Which 它会做 card the current step belongs to (None: none of them)."""
    for index, (_icon, _key, _title, _line, steps) in enumerate(DOES):
        if status in steps:
            return index
    return None


class Tile(QWidget):
    """A rounded square with a line icon; filled violet while its card is at work."""

    def __init__(self, icon_name: str, size: int = 34, hero: bool = False, parent=None):
        super().__init__(parent)
        self._icon = icon_name
        self._hero = hero
        self._on = False
        self.setFixedSize(size, size)

    def set_on(self, on: bool) -> None:
        if on != self._on:
            self._on = on
            self.update()

    def set_icon(self, icon_name: str) -> None:
        if icon_name != self._icon:
            self._icon = icon_name
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = box.width() * (0.26 if self._hero else 0.24)
        if self._hero or self._on:
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.color("primary"))
            fg = theme.color("on_primary")
        else:
            painter.setPen(theme.color("line2"))
            painter.setBrush(theme.color("inset"))
            fg = theme.color("primary")
        painter.drawRoundedRect(box, radius, radius)
        side = box.width() * 0.5
        offset = (self.width() - side) / 2
        icons.paint(painter, QRectF(offset, offset, side, side), self._icon, fg, 1.9)


class OutlinedCard(Card):
    def edge_colour(self):
        return theme.color("line2")


class HeroCard(Card):
    """A page's one big card with a soft violet wash from the top left (Leo
    2026-12-04 「介面可以有点设计感吗 也不需要那么多小字」, 「可以看一些组件」:
    the hero block of the admin/SaaS kits he pointed at; one accent colour)."""

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        body = card_body(QRectF(self.rect())).adjusted(1, 1, -1, -1)
        corner = float(theme.radius())
        # A diagonal violet wash, strongest top left, gone by two thirds.
        wash = QLinearGradient(body.topLeft(), body.bottomRight())
        wash.setColorAt(0.0, theme.color("primary", 0.16))
        wash.setColorAt(0.65, theme.color("primary", 0.0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(wash)
        painter.drawRoundedRect(body, corner, corner)


class Chip(QWidget):
    """A small icon + a few words (the page's 要知道, no sentences)."""

    def __init__(self, icon_name: str, text: str):
        super().__init__()
        row = hbox(self, (0, 0, 0, 0), 6)
        row.addWidget(IconLabel(icon_name, 15, "ink3"), 0, Qt.AlignVCenter)
        self.label = Text(text, "muted")
        row.addWidget(self.label, 0, Qt.AlignVCenter)

    def set_text(self, text: str) -> None:
        self.label.set_text(text)

    def text(self) -> str:
        return self.label.text()


class SmallCard(OutlinedCard):
    """One setting on one line: icon, a short name, its control."""

    def __init__(self, icon_name: str, title: str, control: QWidget, unit: str = ""):
        super().__init__()
        row = hbox(self, (16, 12, 16, 12), 10)
        row.addWidget(Tile(icon_name, 30), 0, Qt.AlignVCenter)
        row.addWidget(Text(title, "h3"), 1, Qt.AlignVCenter)
        row.addWidget(control, 0, Qt.AlignVCenter)
        if unit:
            row.addWidget(Text(unit, "muted"), 0, Qt.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)


class FeatureCard(Card):
    """One thing it does on one line: tile, title, key chip; the line is its
    hover hint (Leo 2026-12-04 「不需要那么多小字」)."""

    def __init__(self, icon_name: str, key: str, title: str, line: str):
        super().__init__()
        self._on = False
        row = hbox(self, (16, 12, 16, 12), 10)
        self.tile = Tile(icon_name, 32)
        row.addWidget(self.tile, 0, Qt.AlignVCenter)
        row.addWidget(Text(title, "h3"), 1, Qt.AlignVCenter)
        if key:
            row.addWidget(pill(key), 0, Qt.AlignVCenter)
        self.setToolTip(t(line))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def is_on(self) -> bool:
        return self._on

    def set_on(self, on: bool) -> None:
        if on != self._on:
            self._on = on
            self.tile.set_on(on)
            self.update()

    def edge_colour(self):
        return theme.color("primary" if self._on else "line2")


class NoteCard(OutlinedCard):
    """One thing to know: small tile, title, one line."""

    def __init__(self, icon_name: str, title: str, line: str):
        super().__init__()
        row = hbox(self, (16, 14, 16, 14), 12)
        row.addWidget(Tile(icon_name, 30), 0, Qt.AlignTop)
        texts = vbox(None, (0, 0, 0, 0), 2)
        texts.addWidget(Text(title, "h3"))
        texts.addWidget(Text(line, "card_desc", wrap=True))
        row.addLayout(texts, 1)


class BarCard(OutlinedCard):
    """「过剧情功能的悬浮视窗可以隐藏吗」 (Leo 2026-11-17): the capsule on the game
    shows or not.  The capsule's own eye turns this off; here it comes back."""

    def __init__(self, key: str = game_status_bar.STORY_KEY):
        super().__init__()
        self.key = key  # 无限抽抽乐 has its own (game_status_bar.GACHA_KEY)
        row = hbox(self, (16, 14, 16, 14), 12)
        self.tile = Tile("eye", 30)
        row.addWidget(self.tile, 0, Qt.AlignVCenter)
        texts = vbox(None, (0, 0, 0, 0), 2)
        texts.addStretch(1)
        texts.addWidget(Text("游戏内悬浮条", "h3"))
        self.line = Text("", "card_desc", wrap=True)
        texts.addWidget(self.line)
        texts.addStretch(1)
        row.addLayout(texts, 1)
        self.setToolTip(t("点击悬浮条右侧的眼睛图标可将其隐藏"))
        self.toggle = Toggle(game_status_bar.shown(self.key))
        self.toggle.toggled.connect(self._toggled)
        row.addWidget(self.toggle, 0, Qt.AlignVCenter)
        self.refresh()

    def _toggled(self, on: bool) -> None:
        if self.key == game_status_bar.STORY_KEY:
            game_status_bar.set_story_shown(on)
        else:
            game_status_bar.set_shown(self.key, on)
        self.refresh()

    def refresh(self) -> None:
        on = game_status_bar.shown(self.key)
        self.toggle.set_checked_quietly(on)
        self.tile.set_icon("eye" if on else "eye-off")
        self.line.setVisible(not on)  # only the hidden state needs words
        if on:
            self.line.set_text(t("点击悬浮条右侧的眼睛图标可将其隐藏"))
            return
        key = hotkeys.keys().get(hotkeys.STOP, hotkeys.NONE)
        self.line.set_text(
            tf("已隐藏：请在本页停止，或按快捷键 {key}", key=t(key))
            if key != hotkeys.NONE
            else t("已隐藏：请在本页点击停止")
        )


class StallCard(OutlinedCard):
    """Leo 2026-12-03 「1分钟开放让用户设定30秒到2分钟」: how long without
    progress before 推剧情 calls (a battle stays at 3 minutes)."""

    def __init__(self):
        super().__init__()
        row = hbox(self, (16, 14, 16, 14), 12)
        row.addWidget(Tile("clock", 30), 0, Qt.AlignVCenter)
        row.addWidget(Text("无进展提醒等待", "h3"), 1, Qt.AlignVCenter)
        self.setToolTip(t("战斗环节固定等待 3 分钟"))
        self.slider = Slider(self)
        self.slider.setRange(player_call.STALL_MIN, player_call.STALL_MAX)
        self.slider.setSingleStep(10)
        self.slider.setSuffix("秒")
        self.slider.setValue(player_call.stall_seconds())
        self.slider.valueChanged.connect(lambda value: player_call.set_stall_seconds(int(value)))
        self.slider.setMinimumWidth(150)
        row.addWidget(self.slider, 0, Qt.AlignVCenter)

    def refresh(self) -> None:
        if self.slider.value() != player_call.stall_seconds():
            self.slider.blockSignals(True)
            self.slider.setValue(player_call.stall_seconds())
            self.slider.blockSignals(False)


class CallSoundCard(OutlinedCard):
    """「让用户试听 调音量」「要不要声音」: the sound a call plays."""

    def __init__(self):
        super().__init__()
        row = hbox(self, (16, 14, 16, 14), 12)
        self.tile = Tile("volume-2", 30)
        row.addWidget(self.tile, 0, Qt.AlignVCenter)
        row.addWidget(Text("提示音", "h3"), 0, Qt.AlignVCenter)
        self.setToolTip(t("需要手动操作时播放提示音"))
        self.slider = Slider(self)
        self.slider.setRange(0, 100)
        self.slider.setSingleStep(5)
        self.slider.setSuffix("%")
        self.slider.setValue(player_call.volume())
        self.slider.valueChanged.connect(self._set)
        self.slider.setMinimumWidth(150)
        row.addWidget(self.slider, 1, Qt.AlignVCenter)
        self.listen = Button("试听", "secondary", "play", "sm", on_click=self.preview)
        row.addWidget(self.listen, 0, Qt.AlignVCenter)
        self.toggle = Toggle(player_call.sound_on())
        self.toggle.toggled.connect(self._toggled)
        row.addWidget(self.toggle, 0, Qt.AlignVCenter)
        self._show()

    def _set(self, value) -> None:
        player_call.set_volume(int(value))
        self._show()

    def _toggled(self, on: bool) -> None:
        player_call.set_sound_on(on)
        self._show()

    def preview(self) -> None:
        player_call.play_sound(int(self.slider.value()))

    def _show(self) -> None:
        on = player_call.sound_on()
        loud = on and int(self.slider.value()) > 0
        self.tile.set_icon("volume-2" if loud else "volume-x")
        self.slider.setEnabled(on)
        self.listen.setEnabled(loud)

    def refresh(self) -> None:
        self.toggle.set_checked_quietly(player_call.sound_on())
        if self.slider.value() != player_call.volume():
            self.slider.blockSignals(True)
            self.slider.setValue(player_call.volume())
            self.slider.blockSignals(False)
        self._show()


class CallCardCard(OutlinedCard):
    """「卡片一样要可以隐藏 然后设定里可以开回来」: the card's 「不再跳出」 turns it
    off; here it comes back."""

    def __init__(self):
        super().__init__()
        row = hbox(self, (16, 14, 16, 14), 12)
        self.tile = Tile("bell", 30)
        row.addWidget(self.tile, 0, Qt.AlignVCenter)
        texts = vbox(None, (0, 0, 0, 0), 2)
        texts.addStretch(1)  # beside the taller sound card: kept together in the middle
        texts.addWidget(Text("弹窗提醒卡片", "h3"))
        self.setToolTip(t("在屏幕右下角弹出提醒，完成后自动收起"))
        self.line = Text("", "card_desc", wrap=True)
        texts.addWidget(self.line)
        texts.addStretch(1)
        row.addLayout(texts, 1)
        self.toggle = Toggle(player_call.card_on())
        self.toggle.toggled.connect(self._toggled)
        row.addWidget(self.toggle, 0, Qt.AlignVCenter)
        self.refresh()

    def _toggled(self, on: bool) -> None:
        player_call.set_card_on(on)
        self.refresh()

    def refresh(self) -> None:
        on = player_call.card_on()
        self.toggle.set_checked_quietly(on)
        self.tile.set_icon("bell" if on else "eye-off")
        self.line.setVisible(not on)
        self.line.set_text(
            t("在屏幕右下角弹出提醒，完成后自动收起")
            if on
            else t("已关闭，仅保留系统通知和提示音")
        )


class ChoiceCard(OutlinedCard):
    """YES-BD2 #119, Leo 2026-12-10 「可以改 但要让用户选择」: a 推剧情 choice
    with its switch (src/tasks/main_story/options.py)."""

    def __init__(self, icon_name: str, title: str, on_line: str, off_line: str, read, write):
        super().__init__()
        self._read, self._write = read, write
        self._lines = (on_line, off_line)
        row = hbox(self, (16, 14, 16, 14), 12)
        row.addWidget(Tile(icon_name, 30), 0, Qt.AlignVCenter)
        texts = vbox(None, (0, 0, 0, 0), 2)
        texts.addStretch(1)
        texts.addWidget(Text(title, "h3"))
        self.line = Text("", "card_desc", wrap=True)
        texts.addWidget(self.line)
        texts.addStretch(1)
        row.addLayout(texts, 1)
        self.toggle = Toggle(read())
        self.toggle.toggled.connect(self._toggled)
        row.addWidget(self.toggle, 0, Qt.AlignVCenter)
        self.refresh()

    def _toggled(self, on: bool) -> None:
        self._write(on)
        self.refresh()

    def refresh(self) -> None:
        on = self._read()
        self.toggle.set_checked_quietly(on)
        self.line.set_text(t(self._lines[0] if on else self._lines[1]))


def stay_card() -> ChoiceCard:
    return ChoiceCard(
        "book-open",
        "通关后选择「继续进行」",
        "指南提供此选项时，继续留在当前卡带",
        "返回游戏卡珍藏集，再进入标记为「游戏中」的卡带",
        story_options.book_stay,
        story_options.set_book_stay,
    )


def next_card() -> ChoiceCard:
    return ChoiceCard(
        "skip-forward",
        "全部难度通关后自动推进下一张卡带",
        "按同一排的顺序继续，跳过已通关的难度",
        "当前卡带三个难度全部通关后停止",
        story_options.next_cartridge,
        story_options.set_next_cartridge,
    )


def _grid(cards, columns: int) -> QWidget:
    host = QWidget()
    grid = QGridLayout(host)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setSpacing(12)
    for index, card in enumerate(cards):
        grid.addWidget(card, index // columns, index % columns)
    for column in range(columns):
        grid.setColumnStretch(column, 1)
    return host


class StartReminder(Floating):
    """「也要提醒用户」: what changes while 推主线 is on, then 开启 / 取消."""

    PANEL_WIDTH = 540
    MARGIN = 64
    PAD = (24, 20)

    def __init__(self, parent: QWidget | None = None, clone: bool = False):
        super().__init__(parent)
        column = self.column
        head = hbox(None, (0, 0, 0, 0), 12)
        head.addWidget(HeroIcon("scroll-text", 40), 0, Qt.AlignTop)
        titles = vbox(None, (0, 0, 0, 0), 2)
        titles.addWidget(Text("桌面分身运行" if clone else "开启推剧情", "h2"))
        # The game in a clone just opened is on 主页, where 推剧情 pauses.
        sub = (
            "请在分身窗口进入剧情卡带；位于主页时将先暂停，进入后点击继续即可"
            if clone
            else "请先进入剧情地图或对话界面后再开启"
        )
        titles.addWidget(Text(sub, "sub", wrap=True))
        head.addLayout(titles, 1)
        column.addLayout(head)
        self.note_labels: list[Text] = []
        for icon_name, title, line in NOTES:
            row = hbox(None, (0, 0, 0, 0), 10)
            row.addWidget(Tile(icon_name, 26), 0, Qt.AlignTop)
            texts = vbox(None, (0, 0, 0, 0), 1)
            texts.addWidget(Text(title, "h3"))
            desc = Text(line, "card_desc", wrap=True)
            self.note_labels.append(desc)
            texts.addWidget(desc)
            row.addLayout(texts, 1)
            column.addLayout(row)
        buttons = hbox(None, (0, 6, 0, 0), 8)
        buttons.addStretch(1)
        buttons.addWidget(Button("取消", "secondary", on_click=self.reject))
        buttons.addWidget(Button("开启", "primary", "play", on_click=self.accept))
        column.addLayout(buttons)

        # Size panel wide enough for each note line to stay single-line across font scales.
        desc_font = QFont(self.font())
        desc_font.setPixelSize(theme.font_px(13))
        fm = QFontMetrics(desc_font)
        note_w = max(fm.horizontalAdvance(t(line)) for _icon, _title, line in NOTES)
        sub_w = fm.horizontalAdvance(t(sub))
        note_need = note_w + 2 * self.PAD[0] + 26 + 10 + 24
        head_need = sub_w + 2 * self.PAD[0] + 40 + 12 + 24
        self.PANEL_WIDTH = min(700, max(540, note_need, head_need))

    def mouseReleaseEvent(self, event):
        if not self.panel.geometry().contains(event.position().toPoint()):
            self.reject()
        super().mouseReleaseEvent(event)


def confirm_start(window: QWidget | None, clone: bool = False) -> bool:
    return bool(StartReminder(window, clone).exec())


def _section(text: str) -> Text:
    return Text(text, "eyebrow")


class StoryPage(Page):
    interval = 1000

    def __init__(self, parent=None):
        super().__init__("shellStory", "推剧情", "", parent)
        self.set_sub("选择目标卡带后开启，自动推进剧情")

        # Leo 2026-12-04 「过剧情也一样 要改 不好看」「也不需要那么多小字」:
        # one hero, one-line cards, the explanations in hover hints.
        hero = HeroCard()
        row = hbox(hero, (26, 22, 26, 22), 16)
        row.addWidget(Tile("scroll-text", 56, hero=True), 0, Qt.AlignVCenter)
        texts = vbox(None, (0, 0, 0, 0), 8)
        texts.addWidget(Text("推剧情", "h1"))
        title_row = hbox(None, (0, 0, 0, 0), 6)
        self.state = pill()
        title_row.addWidget(self.state, 0, Qt.AlignVCenter)
        self.where = pill(t("桌面分身"))
        self.where.hide()
        title_row.addWidget(self.where, 0, Qt.AlignVCenter)
        for name in DIFFICULTIES:
            title_row.addWidget(pill(t(name)), 0, Qt.AlignVCenter)
        title_row.addStretch(1)
        texts.addLayout(title_row)
        self.now = Text("", "card_desc", wrap=True)
        texts.addWidget(self.now)
        row.addLayout(texts, 1)
        self.resume = Button("继续", "secondary", "play", "lg", on_click=self.toggle_pause)
        self.resume.setVisible(False)
        row.addWidget(self.resume, 0, Qt.AlignVCenter)
        # Leo 2026-11-06: a toggle says its current choice inside the button.
        self.switch = Button("开启推剧情", "primary", "play", "lg", on_click=self.toggle)
        row.addLayout(self._starts(), 0)
        self.start_clone.setVisible(clone_flow.available())
        self.body.addWidget(hero)

        self.body.addWidget(_section("自动执行"))
        self.features = [
            FeatureCard(icon, key, title, line) for icon, key, title, line, _steps in DOES
        ]
        self.body.addWidget(_grid(self.features, 4))

        # 要知道: four short chips, the sentence on hover.
        chips = hbox(None, (4, 4, 4, 2), 22)
        for icon_name, title, line in NOTES:
            chip = Chip(icon_name, t(title))
            chip.setToolTip(t(line))
            chips.addWidget(chip)
        chips.addStretch(1)
        self.body.addLayout(chips)

        self.body.addWidget(_section("设置"))
        self.bar_card = BarCard()
        self.call_card = CallCardCard()
        self.stall_card = StallCard()
        self.sound_card = CallSoundCard()
        self.stay_card = stay_card()
        self.next_card = next_card()
        self.body.addWidget(
            _grid(
                [
                    self.bar_card,
                    self.call_card,
                    self.stall_card,
                    self.sound_card,
                    self.stay_card,
                    self.next_card,
                ],
                2,
            )
        )
        self.body.addStretch(1)

    def _starts(self):
        """The switch, and 「在桌面分身跑」 under it like 首页's two starts."""
        column = vbox(None, (0, 0, 0, 0), 6)
        column.addStretch(1)
        column.addWidget(self.switch)
        self.start_clone = Button(
            "桌面分身运行", "secondary", "monitor", on_click=self.start_in_clone
        )
        self.start_clone.setToolTip(
            t("纯后台执行：游戏在独立分身窗口中运行，最小化也不中断，不占用当前键鼠")
        )
        column.addWidget(self.start_clone)
        column.addStretch(1)
        return column

    def task(self):
        return data.task_by_class_name(TASK)

    def remote(self):
        """The 推剧情 run in the 桌面分身 (seen from outside), else None."""
        task = self.task()
        if task is None or data.busy():
            return None
        remote = clone_flow.remote_task()
        if remote is None or remote.name != task.name:
            return None
        return remote

    def running(self) -> bool:
        task = self.task()
        if task is None:
            return False
        return (data.busy() and data.current_task() is task) or self.remote() is not None

    def toggle(self) -> None:
        task = self.task()
        if task is None:
            return
        if self.remote() is not None:
            clone_flow.log_remote_press("stop", "推剧情页")
            clone_flow.remote_control("stop")
        elif self.running():
            actions.stop(task)
        elif confirm_start(self.window()):
            actions.start(task, self.window())
        self.refresh()

    def toggle_pause(self) -> None:
        # The page's 继续 reaches the run in the 桌面分身 too (#567 + #569),
        # the same way 总览's 暂停 does.
        remote = self.remote()
        if remote is not None:
            command = "resume" if remote.paused else "pause"
            clone_flow.log_remote_press(command, "推剧情页")
            clone_flow.remote_control(command)
        else:
            task = self.task()
            if task is not None and self.running():
                actions.toggle_pause(task)
        self.refresh()

    def start_in_clone(self) -> None:
        task = self.task()
        if task is None or data.busy() or clone_flow.busy_in_clone():
            return
        if not clone_flow.ready_to_go():
            # First-time setup and sign-in fixes go through their notes (首页's too).
            clone_flow.ask_and_start(self.window(), task)
        elif confirm_start(self.window(), clone=True):
            clone_flow.open_clone(self.window(), task)
        self.refresh()

    def _set_switch(self, on: bool) -> None:
        self.switch.set_label("停止推剧情" if on else "开启推剧情")
        self.switch.set_kind("danger" if on else "primary")
        self.switch.set_icon_name("square" if on else "play")

    def refresh(self) -> None:
        task = self.task()
        remote = self.remote()
        on = self.running()
        paused = on and bool(getattr(remote or task, "paused", False))
        status = ""
        if remote is not None:
            status = str(remote.info.get("状态") or "")
        elif on:
            try:
                from src.tasks.BaseBD2Task import task_info_snapshot

                status = str(task_info_snapshot(task).get("状态") or "")
            except Exception:
                status = ""
        if on:
            set_pill(self.state, t("已暂停" if paused else "推剧情中"), None if paused else "ok")
            fallback = "已暂停" if paused else "推剧情中"
            self.now.set_text(t("当前状态：") + t(status) if status else t(fallback))
        else:
            set_pill(self.state, t("未开启"))
            self.now.set_text(t("请先进入剧情地图或对话界面后再点击开启"))
        self._set_switch(on)
        self.resume.set_label("继续" if paused else "暂停")
        self.resume.set_icon_name("play" if paused else "pause")
        self.resume.setVisible(on)
        self.bar_card.refresh()
        self.stall_card.refresh()
        self.sound_card.refresh()
        self.call_card.refresh()
        self.stay_card.refresh()
        self.next_card.refresh()
        lit = lit_card(status) if on and not paused else None
        for index, card in enumerate(self.features):
            card.set_on(index == lit)
        self.switch.setEnabled(task is not None and (on or actions.can_start()))
        self.where.setVisible(remote is not None)
        self.start_clone.setVisible(clone_flow.available() and not on)
        self.start_clone.setEnabled(
            task is not None and actions.can_start() and not clone_flow.busy_in_clone()
        )
