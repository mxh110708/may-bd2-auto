"""推主线: a state that moves the main story on by itself (Leo 2026-11-06).

「其实很简单他不是一个任务 而是定义成一个状态」: the player turns it on
wherever they are in the story; it looks at the screen again and again and
answers each look with one press (main_story/screen.py says which).  It is
not a 主页 task: it neither goes home first nor goes home when it ends.

- 「这是一个状态 用户按键盘鼠标 都不会中断操作」: the player's own keyboard and
  mouse never stop it (``player_plays_along``); 停止 on the game's status
  bar or in the tool does.  The bar shows while it is on, whatever 设置 says.
- 「战斗那边我决定不要按自动战斗 让玩家去操作」: nothing is pressed in a battle.
- DEFEAT waits for the player (Leo 2026-11-07, was 「打输就停下来」): nothing is
  pressed; once they retry or leave and a known screen shows, it goes on.
- 「侦测回主页 就自动暂停」「回主页或进商店页面 他只是暂停」: on 主页 or a page
  with buying or spending words it pauses itself (继续 goes on); only 停止
  ends it.
- 「这是一个状态 不要自己进下一章」: it never opens another chapter.
- 「显示移动中但是卡住了」: a walk that stands still gets E, ✕ then E, the
  quest line, 快速进行任务, one each 8 s; then it pauses and says so.
- 「我希望程式可以就算被盖住也能继续运行」: it goes on behind other windows; each
  press borrows the front for a moment (main_story/borrow.py) and waits for
  the player's mouse first.
- 「无法自动进行的探索」: the step is the player's.  Nothing is pressed until the
  quest line changes or a story, battle or step list shows; then it goes on
  by itself (Leo 「程式有显示已暂停 但我操作到完」 had to press 继续 before).
- 「用户要做的就是选卡带 然后 放开双手 接著让程式推完同卡带的三个难度」: a
  cleared difficulty leads back to 游戏中. With automatic advancement enabled,
  verify Ⅲ before selecting an unfinished cartridge on the same row.
- Leo 2026-11-07: a battle still on TURN 1 sixty seconds after it was first
  seen gets the game's auto battle pressed, once (a second way only if that
  press did nothing).  Otherwise battles stay the player's.
- Player 2026-12-03 「很久屏幕未变化时需求玩家介入提醒…提示音…弹窗提醒」: every
  wait for the player is a call (src/utils/player_call.py: toast + sound +
  card, also out of the 桌面分身), and a story that has not moved on for
  STALL_CALL (a battle BATTLE_STALL_CALL) calls the player too, whatever the
  picture does (fireflies and snow never stand still).  The state goes on
  looking and pressing meanwhile; once the story moves the card closes.

Every press has a second way when the game ignores it (another key, then
the mouse on the button the screen showed); a screen that stays the same
after all of them is left alone until it changes, with the reason on the
status bar.  「其他画面就按 Enter」 is never pressed while the screen shows
buying or spending words.
"""

from __future__ import annotations

import os
import time
from enum import Enum, auto
from pathlib import Path

from qfluentwidgets import FluentIcon

from src.tasks.BaseBD2Task import KEY_TAP_SECONDS, _set_foreground_attached
from src.tasks.main_story import borrow, options, screen
from src.tasks.main_story.screen import Kind
from src.tasks.RewardClaimTasks import _ClaimTaskBase
from src.utils import clone_guard, letterbox, player_call
from src.utils.ocr_utils import normalize_ocr_text
from src.utils.stop_exc import reraise_if_stopping
from src.utils.wait_limits import HeldFor, is_loading_dark

LABEL = "推剧情"
LOOK_GAP = 0.6  # between looks (one whole-screen OCR each)
PRESS_GAP = 1.6  # the same screen gets its next press after this long
STILL_FOR_E = 1.2  # E only once the field stood still this long (not walking)
# 「Still walking?」 is asked of two new pictures this far apart:
# the looks themselves can be 5-6 s apart on a slow PC (whole-screen OCR), and
# two pictures that far apart told a standing party 「walking」 on every look,
# so E never came (YES-BD2 #143, v0.5.55, 主线引导 62 s with no press).
WALK_RECHECK_GAP = 0.3
# On 主线引导 / the F prompt this long held off as 「walking」 with no 自动移动中
# banner: E (or F) goes anyway; a real walk after E shows the banner.
GUIDE_HOLD_CAP = 30.0
BATTLE_HOLD = 10.0  # after a battle frame, its end animation gets no Enter
HOME_LOOK_EVERY = 3.0
ENTER, SPACE, ESC = 0x0D, 0x20, 0x1B
# 「其他画面就按 Enter」 is held back on a screen with any of these (a shop or
# a spending dialog the player opened while the state is on).
SPEND_WORDS = (
    "购买", "消耗", "钻石", "付费", "支付", "花费",
    "确定购买", "结账", "结帐", "充值", "储值", "抽取", "分解", "出售",
    # Legal and terms dialogs are never pressed (product rule).
    "条款", "同意", "隐私",
    # Leaving the game: never Enter there either.
    *screen.EXIT_WORDS,
)
# Test runs (env BD2_MAIN_STORY_SHOTS = a folder): a 1080p picture each time
# the screen kind changes, named by time and kind, to learn screens not met yet.
SHOTS_ENV = "BD2_MAIN_STORY_SHOTS"
# Test runs only (never a setting): prove the E route on a chapter that has
# 快速进行任务 (Leo 「雪地待会还要不用快速任务做一次」).
NO_QUICK_ENV = "BD2_MAIN_STORY_NO_QUICK"
AUTO_AFTER = 10.0  # 「60 秒没开始就按一次自动」→ Leo 11-30 「过剧情1分钟自动战斗改成10秒」
AUTO_RECHECK = 8.0  # the press gets this long before its second way
SP_SETTLE = 5.0  # a battle opens showing 15/20, then 0/20: that is no player (live 第13章)
TURN_GONE_LOOKS = 3  # 「TURN.1」 missing this many looks in a row: the turn ran
# 「你点画面太快了 如果有人网路比较卡 可能你补点的时候他还在载入」: the first
# press on a screen goes at once, each further one waits longer, counted from
# the last press or the last loading look, whichever is later.
REMEDY_GAPS = (3.0, 5.0, 8.0)
DIALOG_GAP = 0.6  # story lines come fast, the next Enter does not wait 1.6 s
# Spending words that stay this long are a page, not a banner: 「消耗」 passed
# for 2 s on 2026-11-07 when 超困难 was cleared, a typing story line too.
SPEND_HOLD = 6.0
ARRIVED_E = 3
PLAIN_E = 6
# Fireflies keep a picture moving, so the ladder alone never runs out: this
# many presses on one kind of screen count as tried (not on dialog).
MANY_PRESSES = 8
ESC_WAIT = 8.0  # 「卡了一样esc」: this long after the last-remedy Esc, then pause
WALK_STUCK = 8.0  # standing this long under 「自动移动中」: the next remedy
WALK_GONE = 4.0  # the banner away this long: a new walk (E brings it back in 1 s)
WALK_RUNGS = 4
STILL_PAUSE = 180.0  # the same picture this long, nothing it knows: pause and tell
# No progress this long (another known screen, another quest, a new dialog
# line) calls the player, the picture moving or not; a battle gets longer.
STALL_CALL = 60.0  # Leo 2026-12-03 「改成1分钟 3分钟」; the player sets 30–120 s (player_call)
BATTLE_STALL_CALL = 180.0
LOOK_BREAK = 30.0  # looks this far apart: a pause came between, start over
# Screens that come and go while nothing moves on: our own Esc's menu, a
# black moment, an unknown picture.
NOISE_KINDS = {Kind.OTHER, Kind.EXIT_MENU, Kind.LOADING}

# What each screen gets, press after press while it stays the same:
# ("key", code) / ("f2",) / ("e",) / ("click",) = the point the screen read gave.
LADDERS: dict[Kind, tuple[tuple, ...]] = {
    Kind.SKIP: (("f2",), ("f2",), ("click",)),
    Kind.SKIP_DIALOG: (("key", ENTER), ("key", SPACE), ("click",)),
    Kind.QUICK: (("click",), ("click",)),
    Kind.QUICK_ASK: (("click",), ("key", ENTER)),
    Kind.LIST_AUTO: (("click",), ("click",)),
    Kind.LIST_BATTLE: (("click",), ("click",)),
    Kind.REWARD: (("click",), ("key", ENTER)),
    # E, E again; a character that still stands: the quest line's text once.
    Kind.GUIDE: (("e",), ("e",), ("click",)),
    # F only with the prompt over the NPC showing; the last way is its pill.
    Kind.PROMPT: (("f",), ("f",), ("click",)),
    Kind.EXIT_MENU: (("key", ESC), ("key", ESC)),
    # A new line starts this over (see the look); only dialog repeats it.
    Kind.DIALOG: (("key", ENTER), ("key", SPACE), ("click",)),
    Kind.RESULT: (("key", ENTER), ("click",), ("key", SPACE)),
    Kind.BOOK: (("key", ENTER), ("key", SPACE), ("click",)),
    Kind.SHELF: (("click",), ("click",)),
    Kind.OTHER: (("key", ENTER), ("key", ENTER), ("key", SPACE)),
}
WAITS = {Kind.WALKING, Kind.LOADING, Kind.BATTLE, Kind.FIELD, Kind.MANUAL}
# Popups that a working press takes away, over a picture that moves by itself
# (REWARD's glowing band and sparkles, a dialog over a playing scene).  The
# picture moving there is no sign the press did something: it started the
# ladder over, so 奖励 got its first press only, eight times over 70 s, Enter
# never (player 2026-12-12 「推图经常停在奖励…必须得手动点一下」).
POPUP_KINDS = {Kind.REWARD, Kind.SKIP_DIALOG, Kind.QUICK_ASK}


# While the player does a step by hand these screens say nothing yet: the
# field and whatever they open.
PLAYER_STEP_KINDS = {
    Kind.GUIDE,
    Kind.QUICK,
    Kind.MANUAL,
    Kind.PROMPT,
    Kind.WALKING,
    Kind.FIELD,
    Kind.OTHER,
    Kind.LOADING,
    Kind.EXIT_MENU,  # the step may be a talent, used from that very menu (「使用莎拉的炼金术」)
}


# YES-BD2 #119, the player's choice (options.book_stay): a two-button book's
# 「继续进行」, its ESC cap first, then the button itself.
BOOK_STAY_LADDER = (("key", ESC), ("click",))
# 「三个难度打完推下一张卡带」: a row that goes on past the right edge is scrolled
# this many times at most while looking for the next cartridge.
# 故事 has 20 cartridges, about two more come in per drag.
SHELF_SCROLLS = 10
# 1080p, about two cartridges, slowly: a fast drag (960 px in 0.5 s, 2K
# 12-10) flings the row on by five or six cartridges.
SHELF_DRAG_FROM_X, SHELF_DRAG_TO_X = 1500, 900
SHELF_DRAG_SECONDS = 1.0
SHELF_STILL = 20  # px: a drag that moved the row less moved nothing
SHELF_STILL_DRAGS = 2  # that many such drags in a row: the row's end
SHELF_STEADY = 2  # px between two looks: the row stands still
SHELF_SETTLE_LOOKS = 6  # looks waited for it, then it is read as it is


def new_quest(quest: str, at_start: str) -> bool:
    """Another quest, not the same line read cut short (it scrolls)."""
    return bool(quest and at_start and quest not in at_start and at_start not in quest)


class ArrivedWatch:
    """E presses that only said 「已完成自动移动」 on one quest: at the spot, nothing
    more for E to do, and the game does not call the step 无法自动进行."""

    def __init__(self):
        self.quest = ""
        self.count = 0  # E presses followed by the banner
        self.plain = 0  # E presses with nothing else on screen in between
        self.seen = False

    def look(self, kind: Kind, arrived: bool) -> None:
        """Each look: the banner stays 2 s, often gone by the next press."""
        self.seen = self.seen or arrived
        # Our own Esc's menu or an unknown screen is no progress: live 第5章 the
        # 「结束游戏」 menu started the count over every round.
        if kind not in (Kind.GUIDE, Kind.WALKING, Kind.QUICK, Kind.EXIT_MENU, Kind.OTHER):
            self.count = self.plain = 0  # something happened: a story, a load, a fight
            self.seen = False

    def pressed(self, quest: str) -> bool:
        """Tell one E press; True when the step is the player's."""
        if quest != self.quest:
            self.quest, self.count, self.plain = quest, 0, 0
        self.count += 1 if self.seen and quest else 0
        self.plain += 1 if quest else 0
        self.seen = False
        return self.count >= ARRIVED_E or self.plain >= PLAIN_E


class ProgressWatch:
    """How long the story has not moved on (player 2026-12-03).

    Progress is another known screen, another quest line (read the same twice:
    one odd read is no new quest) or a new dialog line.  The picture alone is
    not: fireflies or snow keep it moving on a stuck screen.  ``look`` answers
    True once per stall, when the player is to be called; ``stalled`` stays
    until the story moves again."""

    def __init__(self):
        self.kind: Kind | None = None
        self.quest = ""
        self.candidate = ""
        self.since: float | None = None
        self.looked_at: float | None = None
        self.stalled = False

    def look(
        self, now: float, kind: Kind, quest: str = "", new_line: bool = False, waiting: bool = False
    ) -> bool:
        gap = self.looked_at is not None and now - self.looked_at >= LOOK_BREAK
        self.looked_at = now
        moved = kind not in NOISE_KINDS and kind != self.kind
        if moved:
            self.kind = kind
        if quest and (not self.quest or new_quest(quest, self.quest)):
            if not self.quest or quest == self.candidate:
                self.quest, self.candidate = quest, ""
                moved = True
            else:
                self.candidate = quest
        if self.since is None or moved or new_line or waiting or gap:
            self.since = now
            self.stalled = False
            return False
        if self.stalled:
            return False
        waited = now - self.since
        if waited < player_call.STALL_MIN:
            return False
        limit = BATTLE_STALL_CALL if kind == Kind.BATTLE else float(player_call.stall_seconds())
        if waited >= limit:
            self.stalled = True
            return True
        return False

    def waited(self, now: float) -> str:
        """「30 秒」「1 分 30 秒」「3 分钟」: how long it has not moved on."""
        seconds = int(round(now - (now if self.since is None else self.since)))
        minutes, rest = divmod(seconds, 60)
        if not minutes:
            return f"{rest} 秒"
        return f"{minutes} 分 {rest} 秒" if rest else f"{minutes} 分钟"


def player_step_over(kind: Kind, quest: str, at_start: str, last_new: str = "") -> bool:
    """Whether the step the game would not do by itself is done.  The banner
    means it is not, and a new quest counts when read the same twice: live
    10:59 one odd read ended the wait with Leo still doing the step."""
    if kind == Kind.MANUAL:
        return False
    if kind not in PLAYER_STEP_KINDS:
        return True
    return new_quest(quest, at_start) and quest == last_new


def without_quick(reading: screen.Reading, boxes) -> screen.Reading:
    """The test run's reading: quick is seen but the E route goes on."""
    if os.environ.get(NO_QUICK_ENV) != "1":
        return reading
    if reading.kind == Kind.QUICK:
        no_auto = screen._find(boxes, screen.NO_AUTO_WORDS)
        if no_auto is not None:
            return screen.Reading(Kind.MANUAL, None, no_auto.name)
        return screen.Reading(Kind.GUIDE, screen.QUEST_LINE_POINT, "测试：不按快速")
    if reading.kind == Kind.QUICK_ASK:
        # Esc: Enter on this dialog is its 立刻前往.
        return screen.Reading(Kind.EXIT_MENU, None, "测试：取消")
    return reading


def remedy_gap(kind: Kind, presses: int) -> float:
    """How long after ``presses`` on this screen the next press may go.  Not
    on dialog: there a new line means the last press worked."""
    if kind == Kind.DIALOG or presses <= 0:
        return 0.0
    return REMEDY_GAPS[min(presses, len(REMEDY_GAPS)) - 1]


class WalkWatch:
    """How many remedies a stuck walk has had.  ``look`` hears each look at
    「自动移动中」 and answers the next remedy (1..WALK_RUNGS, then WALK_RUNGS + 1
    for giving up) or 0; real walking or a long time without the banner
    starts it over."""

    def __init__(self):
        self.still_since: float | None = None
        self.seen_at = 0.0
        self.rung = 0

    def look(self, now: float, walking: bool) -> int:
        if self.still_since is None or now - self.seen_at >= WALK_GONE or walking:
            self.still_since = now
            self.rung = 0
        self.seen_at = now
        if now - self.still_since < WALK_STUCK:
            return 0
        self.still_since = now
        self.rung += 1
        return self.rung


class BattleWait:
    """Whether a battle still waits on TURN 1 (Leo's auto-battle rule, AUTO_AFTER).

    ``look`` hears each look at a battle and answers True when the auto
    toggle is to be pressed now.  The turn ran (「TURN.1」 gone for some looks
    after it was seen) or the player acted (SP moved): never again this battle.
    """

    def __init__(self, first_seen: float):
        self.first_seen = first_seen
        self.turn_seen = False
        self.gone = 0
        self.over = False
        self.sp = ""
        self.presses = 0
        self.pressed_at = 0.0

    def look(self, now: float, turn_one: bool, sp: str) -> bool:
        if self.over:
            return False
        if now - self.first_seen < SP_SETTLE:
            self.sp = sp or self.sp
        elif self.sp and sp and sp != self.sp:
            self.over = True  # the player is playing
            return False
        self.sp = self.sp or sp
        if turn_one:
            self.turn_seen = True
            self.gone = 0
        elif self.turn_seen:
            self.gone += 1
            self.over = self.gone >= TURN_GONE_LOOKS
        if not turn_one or now - self.first_seen < AUTO_AFTER:
            return False
        if self.presses >= 2 or (self.presses and now - self.pressed_at < AUTO_RECHECK):
            return False
        self.presses += 1
        self.pressed_at = now
        return True


def spend_words_on(boxes) -> str:
    text = "".join(normalize_ocr_text(getattr(box, "name", "")) for box in boxes or ())
    return next((word for word in SPEND_WORDS if normalize_ocr_text(word) in text), "")


class _Transition(Enum):
    WAIT = auto()
    OPENED_COLLECTION = auto()
    SCROLLED = auto()
    STOP = auto()


class _CartridgeFlow:
    """一次推剧情运行的卡带状态。暂停期间保留，重新启动时重新建立。"""

    def __init__(self, task: MainStoryTask):
        self.task = task
        self.seeking_next = False
        self.replay_return = False
        self.resumed_on_shelf = False
        self.replay_esc = False
        self.shelf_misses = 0
        self.picked_at: tuple[int, int] | None = None
        self._reset_row()

    def _reset_row(self) -> None:
        self.shelf_anchor: tuple[int, int] | None = None
        self.shelf_scrolled = None  # 拖动前画面、行高和锚点横坐标
        self.shelf_prev = None
        self.shelf_scrolls = self.shelf_still_drags = self.shelf_settle = 0

    def _wait_for_evidence(self, reason: str) -> _Transition:
        self.shelf_misses += 1
        if self.shelf_misses >= SHELF_SETTLE_LOOKS:
            self.task._pause_next(reason)
            self.resumed_on_shelf = True
            self.shelf_misses = 0
        self.task.sleep(LOOK_GAP)
        return _Transition.WAIT

    def look(
        self, reading: screen.Reading, boxes, small, frame_size
    ) -> screen.Reading | _Transition:
        """返回可交给普通按键流程的读数，或要求主循环结束、重新取帧。"""
        kind = reading.kind
        if self.resumed_on_shelf and kind not in (Kind.LOADING, Kind.OTHER, Kind.SHELF):
            # 玩家已手动进入剧情，恢复普通识别；停在珍藏集时仍需核对Ⅲ。
            self.replay_return = self.resumed_on_shelf = False
        if self.replay_return:
            # 打开珍藏集后的过渡帧不能走 OTHER → Enter 或误选原卡带。
            if not options.next_cartridge():
                self.task.log_info(f"{LABEL}：已关闭自动推进，停止查找下一张卡带。")
                return _Transition.STOP
            if kind != Kind.SHELF or reading.point is None:
                return self._wait_for_evidence("珍藏集未识别到标有「游戏中」的卡带")
        if self.replay_esc and kind not in (Kind.CHAPTER_DONE, Kind.LOADING):
            self.replay_esc = False
            if kind == Kind.OTHER:
                self.task._pause_next("取消重挑战后未能确认当前画面")
                return _Transition.WAIT
        replay = kind == Kind.CHAPTER_DONE or (
            kind in (Kind.GUIDE, Kind.FIELD, Kind.PROMPT)
            and screen.replay_quest(boxes)
            and options.next_cartridge()
        )
        if replay:
            return self._replay(reading, boxes)
        if kind == Kind.BOOK and reading.why == screen.ALL_DONE:
            if not options.next_cartridge():
                self.task.info_set("状态", "全部难度已通关")
                self.task.log_info(
                    f"{LABEL}：当前卡带三个难度均已通关。"
                    "「全部难度通关后自动推进下一张卡带」未开启，推剧情结束。"
                    "如需继续同排卡带，请在「推剧情」页面的「设置」中开启该选项。",
                    notify=True,
                )
                return _Transition.STOP
            if not self.seeking_next:
                self.seeking_next = True
                self.task.log_info(
                    f"{LABEL}：当前卡带的全部难度均已通关，前往珍藏集查找下一张卡带。"
                )
        if kind == Kind.SHELF and options.next_cartridge():
            return self._shelf(reading, small, frame_size)
        if kind != Kind.SHELF:
            self._reset_row()
        return reading

    def _replay(self, reading, boxes) -> _Transition:
        kind = reading.kind
        if not options.next_cartridge():
            self.task.info_set("状态", "当前章节已通关")
            self.task.log_info(
                f"{LABEL}：当前章节已通关（{reading.why}），自动推进下一张卡带未开启，推剧情结束。",
                notify=True,
            )
            return _Transition.STOP
        # 重挑战弹窗只能取消。回到任务栏后再按 H，不能在箱庭直接按 P。
        if kind == Kind.CHAPTER_DONE and not screen.replay_on_field(boxes):
            if not self.replay_esc:
                self.task.log_info(f"{LABEL}：检测到重挑战提示，按 Esc 取消，不重复挑战。")
                self.task._key(ESC, "Esc")
                self.replay_esc = True
                self.task.sleep(1.0)
                return _Transition.WAIT
            self.task._pause_next("无法确认重挑战提示已关闭")
            self.replay_esc = False
            return _Transition.WAIT
        self.replay_esc = False
        self.task.log_info(
            f"{LABEL}：检测到主线重挑战入口，不重复挑战。"
            "自动推进已开启，返回游戏主页并从珍藏集确认当前卡带进度。"
        )
        if not self.task._open_story_collection():
            self.task._pause_next("未能确认游戏主页或打开游戏卡珍藏集")
            return _Transition.WAIT
        self.replay_return = True
        self.shelf_misses = 0
        self._reset_row()
        return _Transition.OPENED_COLLECTION

    def _shelf(self, reading, small, frame_size) -> screen.Reading | _Transition:
        playing = reading.point
        row_y = (
            self.shelf_anchor[1]
            if self.shelf_anchor is not None
            else (playing[1] if playing else None)
        )
        # The shelf slides after it opens and after each drag (it glides on
        # for a moment): nothing is measured or pressed until the row stands
        # still from one look to the next (2K 12-10: a drag's glide read as
        # the next drag's -19 px and ended the row seven cartridges early).
        if row_y is not None and self.shelf_settle < SHELF_SETTLE_LOOKS:
            moved = (
                screen.row_shift(self.shelf_prev, small, row_y)
                if self.shelf_prev is not None
                else None
            )
            self.shelf_prev = small
            if moved is None or abs(moved) > SHELF_STEADY:
                self.shelf_settle += 1
                self.task.info_set("状态", "等待珍藏集滚动结束")
                self.task.sleep(LOOK_GAP)
                return _Transition.WAIT
        self.shelf_prev, self.shelf_settle = small, 0
        if self.shelf_scrolled is not None:
            # The row was dragged: 游戏中 may be out of sight now.
            before_drag, drag_y, anchor_x = self.shelf_scrolled
            shift = screen.row_shift(before_drag, small, drag_y)
            self.shelf_scrolled = None
            self.shelf_anchor = (anchor_x + shift, drag_y) if shift is not None else None
            self.task.log_info(
                f"{LABEL}：这一排移动了 {shift if shift is not None else '?'} 像素。"
            )
            # Dragged twice and nothing moved: the row's last cartridge is in
            # sight (故事 20 stands at the right edge).  Once is not enough:
            # the game let one drag of three pass by (2K 12-10).
            self.shelf_still_drags = (
                self.shelf_still_drags + 1 if shift is not None and abs(shift) < SHELF_STILL else 0
            )
            if shift is None and playing is None:
                # Which cartridges came in is unknown now: none is pressed by guess.
                self.task.info_set("状态", "未识别到下一张卡带")
                self.task.log_info(
                    f"{LABEL}：珍藏集滚动后无法确认原卡带的位置，为避免误选已停止。",
                    notify=True,
                )
                return _Transition.STOP
        if playing is not None and (
            self.shelf_anchor is None or abs(playing[1] - self.shelf_anchor[1]) > 40
        ):
            done, score = screen.cartridge_done(small, playing)
            if self.replay_return and not done:
                return self._wait_for_evidence("无法确认当前卡带的Ⅲ通关标记，避免重打或跳关")
            self.replay_return = self.resumed_on_shelf = False
            self.shelf_anchor = playing if done else None
        else:
            score = 1.0  # 游戏中 was done before the drag
        if self.shelf_anchor is None:
            return reading
        return self._pick(small, frame_size, score)

    def _pick(self, small, frame_size, score: float) -> screen.Reading | _Transition:
        pick = screen.next_cartridge(small, self.shelf_anchor)
        if pick.point is None and pick.past_edge and self.shelf_still_drags >= SHELF_STILL_DRAGS:
            pick = screen.NextCartridge(
                None,
                f"已滚动到本排末尾，未找到待通关卡带（已跳过 {pick.skipped} 张）",
            )
        if pick.point is None and pick.past_edge and self.shelf_scrolls < SHELF_SCROLLS:
            self.shelf_scrolls += 1
            self.shelf_scrolled = (small, self.shelf_anchor[1], self.shelf_anchor[0])
            self.task._scroll_shelf_row(self.shelf_anchor[1], frame_size)
            self.task.log_info(
                f"{LABEL}：当前卡带已通关，{pick.why}，继续向右查找（第 {self.shelf_scrolls} 次）。"
            )
            return _Transition.SCROLLED
        if pick.point is None:
            if pick.past_edge:
                self.task.info_set("状态", "已达查找次数上限")
                self.task.log_info(
                    f"{LABEL}：向右查找 {self.shelf_scrolls} 次后仍无法确认下一张卡带，"
                    "已达到查找次数上限，推剧情停止。请检查珍藏集当前行。",
                    notify=True,
                )
                return _Transition.STOP
            self.task.info_set("状态", "没有下一张卡带")
            self.task.log_info(
                f"{LABEL}：当前卡带的全部难度均已通关，{pick.why}，推剧情结束。",
                notify=True,
            )
            return _Transition.STOP
        if pick.point != self.picked_at:
            self.picked_at = pick.point
            self.task.log_info(
                f"{LABEL}：当前卡带已通关（Ⅲ 匹配度 {score:.2f}），进入下一张卡带（{pick.why}）。"
            )
        return screen.Reading(Kind.SHELF, pick.point, f"下一张卡带（{pick.why}）")


class MainStoryTask(_ClaimTaskBase):
    claim_log_name = "main_story"
    # A state, not a 主页 task (see the module note).
    recover_home_on_failure = False
    start_from_home = False
    frozen_retry = False
    failure_retry = False
    # The game's status bar shows while this runs, even with it off in 设置.
    status_bar_always = True
    # Start leaves the player's window in front: it runs behind it.
    stays_behind = True
    # Leo 2026-11-07 「顶部栏不用显示那么多资讯 不要重复资讯 不要显示参数」: the bar
    # says only which screen it is on; scores and points stay in the log.
    status_bar_plain = True
    # (rect, window size) of the game's picture inside black bars; None: no bars.
    _bars = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = LABEL
        self.description = (
            "在剧情里打开：自动跳过对话、按 E 寻路、优先快速进行任务、按自动进行；"
            "战斗由你自己打，打完自动继续。按键盘鼠标不会停，按停止才停。"
        )
        self.icon = FluentIcon.PLAY
        self.group_name = "剧情"
        self.group_icon = FluentIcon.PLAY
        self.player_plays_along = False
        self.waiting_for_player = False  # the status bar lights up on this

    # -- presses ---------------------------------------------------------

    def _mouse_button_held(self) -> bool:
        import win32api

        return any(win32api.GetAsyncKeyState(button) & 0x8000 for button in borrow.VK_BUTTONS)

    def _mouse_quiet(self) -> None:
        waited = borrow.wait_mouse_quiet(
            self._cursor_position, self._mouse_button_held, self._mouse_wait
        )
        if waited > 2 * borrow.MOUSE_QUIET:
            self.log_info(f"{LABEL}：检测到鼠标移动，已等待 {waited:.1f} 秒。")

    def _borrowing(self, action) -> bool:
        """``action`` with the game taking keys for a moment, once the player's
        mouse is still; the window in front before gets the front back.  Keys
        only: pinned on top, that window would be under a real click."""
        import win32gui

        interaction = getattr(self.executor, "interaction", None)
        window = getattr(interaction, "hwnd_window", None)
        game = getattr(window, "top_hwnd", None) or getattr(window, "hwnd", None)
        if not game:
            return False
        self._mouse_quiet()
        ran, returned = borrow.borrow_foreground(
            game,
            action,
            win32gui.GetForegroundWindow,
            _set_foreground_attached,
            time.sleep,
            borrow.pin_on_top,
        )
        if not ran:
            self.log_info(f"{LABEL}：游戏窗口未能置顶，本次操作已跳过。")
        elif not returned:
            self.log_warning(f"{LABEL}：操作完成后未能恢复原前景窗口。")
        return ran

    def _mouse_wait(self, seconds: float) -> None:
        self.sleep(seconds)  # 「不要跳等鼠标停下」: the bar keeps its step

    def _send_game_key(self, code: int, seconds: float) -> bool:
        """The base one raises the game and leaves it in front."""
        if not self._wait_unlocked():  # 有备案：锁屏时持续等待解锁
            return False

        def action():
            import win32api
            import win32con

            scan = win32api.MapVirtualKey(code, 0)
            clone_guard.require_input()
            win32api.keybd_event(code, scan, 0, 0)
            try:
                time.sleep(max(0.0, float(seconds)))
            finally:
                win32api.keybd_event(code, scan, win32con.KEYEVENTF_KEYUP, 0)

        return self._borrowing(lambda: self.operate(action, block=False, restore_cursor=False))

    def _click_reference(self, x: int, y: int, after_sleep: float = 0.0) -> None:
        """A click is posted to the game's window, so it needs no front and
        can land nowhere else; only the cursor moves for a moment, so the
        player's mouse is waited for and the cursor put back.

        Every point here is on the game's own picture (``_game_part``); a
        window with black bars gets it moved inside them."""
        self._mouse_quiet()
        bars = self._bars
        if bars is not None:
            rect, size = bars
            fx, fy = letterbox.to_frame(x, y, rect, size)
            x, y = int(round(fx)), int(round(fy))
        super()._click_reference(x, y, after_sleep=after_sleep)  # 不用确认：helper 本身，调用处检查

    def _scroll_shelf_row(self, y: int, frame_size) -> None:
        """Drag one shelf row to the left (shows the cartridges right of the
        edge); ``y`` is the row's cartridge point on the 1080p picture,
        ``frame_size`` the window picture's (height, width)."""
        self._mouse_quiet()
        height, width = frame_size
        if self._bars is not None:
            width, height = self._bars[1]  # the whole window, bars and all
        points = []
        for x in (SHELF_DRAG_FROM_X, SHELF_DRAG_TO_X):
            if self._bars is not None:
                rect, size = self._bars
                x, y_ref = letterbox.to_frame(x, y, rect, size)
            else:
                y_ref = y
            points.append(
                (int(round(x / screen.REF_W * width)), int(round(y_ref / screen.REF_H * height)))
            )
        self.drag_client(
            points[0], points[1], duration=SHELF_DRAG_SECONDS, after_sleep=0.8
        )  # 不用确认：下一次看收藏集就是确认

    def _game_part(self, frame):
        """The game's 16:9 picture: a window of another shape has black bars
        around it (player 2026-12-09 「点的地方太高了，点不到自动战斗」, the
        auto toggle point landed in the top bar).  Read and pressed on the
        picture alone; ``_click_reference`` moves the points back."""
        rect = letterbox.content_rect(frame)
        height, width = frame.shape[:2] if hasattr(frame, "shape") else (0, 0)
        bars = (rect, (width, height)) if rect is not None else None
        if bars != self._bars:
            if rect is not None:
                x, y, inner_w, inner_h = rect
                self.log_info(
                    f"{LABEL}：游戏窗口 {width}×{height}，画面"
                    f"{'上下' if y else '左右'}存在黑边，已按 "
                    f"{inner_w}×{inner_h} 有效区域校准识别和点击位置。"
                )
            elif self._bars is not None:
                self.log_info(
                    f"{LABEL}：游戏窗口 {width}x{height} 已恢复完整画面，使用整个窗口识别。"
                )
            self._bars = bars
        return letterbox.crop(frame, rect)

    def _key(self, code: int, label: str) -> bool:
        if not self._send_game_key(code, KEY_TAP_SECONDS):
            self.info_set("快捷键", f"{label} 未发送：游戏窗口未置于前台")
            return False
        self.info_set("快捷键", label)
        return True

    def _press_step(self, step: tuple, reading: screen.Reading, frame_size) -> str:
        """Press one ``step`` of a ladder; returns what was pressed ("" none)."""
        kind = step[0]
        if kind == "f2":
            return "F2" if self.tap_key("F2") else ""
        if kind == "e":
            return "E" if self.tap_key("E") else ""
        if kind == "f":
            return "F" if self.tap_key("F") else ""
        if kind == "key":
            code = step[1]
            label = {ENTER: "Enter", SPACE: "Space", ESC: "Esc"}.get(code, hex(code))
            return label if self._key(code, label) else ""
        if kind == "click" and reading.point is not None:
            x, y = reading.point
            self._click_reference(x, y)  # 不用确认：下一次看画面就是确认，没变会换下一招
            return f"点击「{reading.kind.value}」({x}, {y})"
        return ""

    # -- the state -------------------------------------------------------

    def run(self):
        self.info_set("状态", "开始")
        return self.run_state()

    def run_state(self) -> bool:
        self.player_plays_along = True
        self.log_info(f"{LABEL}：已开启。手动操作键鼠不会中断流程，点击「停止」可结束；战斗请手动操作。")
        last_small = None
        last_change = time.monotonic()
        last_kind: Kind | None = None
        step = 0  # presses so far on this screen
        last_press_at = 0.0
        battle_at = -BATTLE_HOLD
        home_look_at = 0.0
        idle_noted = ""
        battle_wait: BattleWait | None = None
        manual_retry = False
        last_quest = lost_quest = ""
        last_line = None
        # One misread look does not start the hold over (HeldFor).
        spend_held = HeldFor()
        walk_watch = WalkWatch()
        walked_at = 0.0
        held_since: float | None = None  # 主线引导 / F held off as 「walking」 since
        player_step: str | None = None  # the quest line while the player does a step
        player_new = ""  # the last other quest read during it
        arrived_watch = ArrivedWatch()
        presses = 0  # on this kind of screen; a moving picture does not reset it
        esc_at: float | None = None  # the last-remedy Esc on this screen
        loading_at = -BATTLE_HOLD
        progress = ProgressWatch()
        cartridges = _CartridgeFlow(self)
        try:
            while True:
                frame = self._game_part(self.capture_frame())
                small = screen.to_1080(frame)
                # Pictures first (cheap, Leo 「最好是连 图像的一起要可以辨识」),
                # the whole-screen OCR only when they do not tell.
                reading = screen.read_pictures(small)
                boxes = []
                if reading is None:
                    boxes = self._reference_boxes(frame, None, "推剧情画面")
                    reading = without_quick(screen.read(small, boxes), boxes)
                now = time.monotonic()
                before = last_small
                changed = screen.moved(last_small, small)
                if changed and reading.kind in (Kind.GUIDE, Kind.PROMPT):
                    # Fireflies or snow move the picture, only the party counts here.
                    changed = screen.party_walking(last_small, small)
                if changed:
                    last_change = now
                    # A popup's own glow and sparkles are no progress: its
                    # ladder goes on until the popup itself goes away.
                    if reading.kind not in POPUP_KINDS:
                        step = 0
                        esc_at = None
                last_small = small
                new_line = False
                if reading.kind == Kind.DIALOG:
                    line = screen.dialog_line(small, reading.point)
                    if screen.new_line(last_line, line):
                        last_change = now  # a new line, though the picture stands still
                        step = 0
                        new_line = True
                    last_line = line
                else:
                    last_line = None
                # A black picture is loading only when nothing on it is known
                # and nothing is written on it: black narration (with or
                # without the F2 row) is a screen to answer.  Counted as
                # loading, it got one Enter and no second way (player
                # 2026-12-04 「黑色背景纯文字的画面…卡住不动」).
                if reading.kind == Kind.LOADING or (
                    reading.kind == Kind.OTHER
                    and is_loading_dark(frame)
                    and not screen.has_words(boxes)
                ):
                    loading_at = now
                if reading.kind != last_kind:
                    step = 0
                    presses = 0
                    esc_at = None
                    last_kind = reading.kind
                    self.info_set("当前画面", reading.kind.value)
                    self._test_shot(small, reading)
                kind = reading.kind
                if kind == Kind.BATTLE:
                    battle_at = now
                    if battle_wait is None:
                        battle_wait = BattleWait(now)
                        # 继续推剧情不代表授权接管重打。即便中间穿插对话，也保留手动战斗。
                        battle_wait.over = manual_retry
                    if battle_wait.look(now, screen.turn_one(small, boxes), screen.sp_text(boxes)):
                        self._press_auto(
                            battle_wait.presses
                        )  # 不用确认：BattleWait 再看 TURN 和 SP，没开始才按第二次
                elif kind not in (Kind.OTHER, Kind.LOADING):
                    battle_wait = None
                    quest = screen.quest_text(boxes) if kind in (
                        Kind.GUIDE, Kind.FIELD, Kind.PROMPT
                    ) else ""
                    if kind == Kind.DEFEAT and not manual_retry:
                        manual_retry, lost_quest = True, last_quest
                    elif kind == Kind.RESULT or (
                        manual_retry and quest == last_quest and new_quest(quest, lost_quest)
                    ):
                        manual_retry = False
                    last_quest = quest or last_quest
                arrived_watch.look(kind, screen.arrived(boxes))
                if kind == Kind.MANUAL and player_step is None:
                    player_step = screen.quest_text(boxes)
                    self._call_player(f"{LABEL}：游戏提示当前步骤无法自动进行，请手动完成，完成后将自动继续。")
                waiting = player_step is not None
                if progress.look(now, kind, screen.quest_text(boxes), new_line, waiting):
                    self._call_stalled(kind, progress.waited(now))
                self.waiting_for_player = waiting or progress.stalled
                if player_step is not None:
                    quest = screen.quest_text(boxes)
                    player_step = player_step or quest
                    # A test run has the tester pass this step in the step list.
                    tester = os.environ.get(NO_QUICK_ENV) == "1" and kind in (
                        Kind.LIST_AUTO,
                        Kind.LIST_BATTLE,
                    )
                    if tester or not player_step_over(kind, quest, player_step, player_new):
                        player_new = quest if new_quest(quest, player_step) else ""
                        self.info_set("状态", "等待手动完成当前步骤")
                        self.sleep(1.0)
                        continue
                    self.log_info(
                        f"{LABEL}：当前步骤已完成（{kind.value}，"
                        f"{player_step} → {quest}），继续推进。"
                    )
                    player_step = None
                    player_new = ""
                    self.waiting_for_player = False
                    last_change = now
                    step = 0
                result = cartridges.look(reading, boxes, small, frame.shape[:2])
                if result is _Transition.STOP:
                    return True
                if result is _Transition.OPENED_COLLECTION:
                    last_small, step, last_change = None, 0, time.monotonic()
                    continue
                if result is _Transition.SCROLLED:
                    last_small, step = None, 0
                    self.sleep(LOOK_GAP)
                    continue
                if result is _Transition.WAIT:
                    continue
                reading = result
                if kind == Kind.SHELF and reading.point is None:
                    note = "收藏集中未识别出「游戏中」的卡带，等待画面切换"
                    if note != idle_noted:
                        self.log_info(f"{LABEL}：{note}。")
                        idle_noted = note
                    self.info_set("状态", "等待画面切换")
                    self.sleep(LOOK_GAP)
                    continue
                if kind == Kind.DEFEAT:
                    self._pause_on_defeat()
                    self.waiting_for_player = False
                    last_small, step, last_change, battle_at = (
                        None,
                        0,
                        time.monotonic(),
                        time.monotonic(),
                    )
                    battle_wait = None
                    continue
                if kind in (Kind.OTHER, Kind.FIELD):
                    home = screen.home_seen(boxes)
                    if not home and now - home_look_at >= HOME_LOOK_EVERY:
                        home_look_at = now
                        home = self._home_confirmation_ok(frame, LABEL)
                    if home:
                        self._pause_on_home()
                        last_small, step = None, 0
                        continue
                if kind not in (Kind.BATTLE, Kind.LOADING) and now - last_change >= STILL_PAUSE:
                    if esc_at is None:
                        esc_at = now
                        self._key(ESC, "Esc")
                        self.log_info(f"{LABEL}：{kind.value}画面持续无变化，按下 Esc。")
                        self.sleep(LOOK_GAP)
                        continue
                    if now - esc_at >= ESC_WAIT:
                        self._pause_stuck(kind)
                        last_small, step, last_change, esc_at = None, 0, time.monotonic(), None
                        continue
                if kind in (Kind.GUIDE, Kind.PROMPT) and screen.party_walking(before, small):
                    cues = screen.walk_cues(before, small)
                    if self._walking_now():
                        walked_at = now
                    else:
                        self.info_set("走动判定", f"{cues}，{WALK_RECHECK_GAP} 秒后静止")
                if kind in (Kind.GUIDE, Kind.PROMPT) and now - walked_at < STILL_FOR_E:
                    if held_since is None:
                        held_since = now
                    elif now - held_since >= GUIDE_HOLD_CAP:
                        cues = screen.walk_cues(before, small)
                        self.log_info(
                            f"{LABEL}：{kind.value}持续检测到移动（{cues}），"
                            f"{int(GUIDE_HOLD_CAP)} 秒内未出现自动移动提示，继续交互。"
                        )
                        walked_at = -STILL_FOR_E
                        held_since = None
                else:
                    held_since = None
                if kind == Kind.WALKING:
                    rung = walk_watch.look(now, screen.party_walking(before, small))
                    if rung > WALK_RUNGS:
                        self._pause_walk_stuck()
                        last_small, step, walk_watch = None, 0, WalkWatch()
                        continue
                    if rung:
                        self._walk_remedy(rung, reading, small, boxes)
                if kind in WAITS or (kind == Kind.OTHER and now - battle_at < BATTLE_HOLD):
                    self.info_set("状态", kind.value)
                    self.sleep(LOOK_GAP)
                    continue
                # The party, not the picture: falling snow never stands still.
                if kind in (Kind.GUIDE, Kind.PROMPT) and now - walked_at < STILL_FOR_E:
                    self.sleep(LOOK_GAP)  # still walking (the camera moves)
                    continue
                if kind == Kind.OTHER:
                    word = spend_words_on(boxes)
                    spend_for = spend_held.look(bool(word), now)
                    if word:
                        if spend_for >= SPEND_HOLD:
                            self._pause_on_spend(word)
                            last_small, step = None, 0
                            spend_held.reset()
                            continue
                        self.info_set("状态", "等待画面切换")
                        self.sleep(LOOK_GAP)
                        continue
                ladder = LADDERS.get(kind, ())
                if (
                    kind == Kind.BOOK
                    and reading.stay is not None
                    and reading.why != screen.ALL_DONE
                    and options.book_stay()
                ):
                    ladder = BOOK_STAY_LADDER
                    reading = screen.Reading(
                        kind, reading.stay, f"按设置继续进行，{reading.why}", reading.stay
                    )
                if (
                    now - last_press_at < (DIALOG_GAP if kind == Kind.DIALOG else PRESS_GAP)
                    and step
                ):
                    self.sleep(LOOK_GAP)
                    continue
                if now - max(last_press_at, loading_at) < remedy_gap(kind, presses):
                    self.sleep(LOOK_GAP)
                    continue
                if step >= len(ladder) and kind == Kind.DIALOG:
                    step = 0  # 「对话的时候」 the presses go on as long as it does
                if kind == Kind.GUIDE and step >= len(ladder):
                    # E, E and the quest line changed nothing: the player's step
                    # (第5章 「找来东西塞住凹槽」).  Esc on the field only opens 结束游戏.
                    player_step = screen.quest_text(boxes) or arrived_watch.quest
                    arrived_watch = ArrivedWatch()
                    self._call_player(
                        f"{LABEL}：「{player_step}」按 E "
                        "无法继续推进，请手动完成，完成后将自动继续。"
                    )
                    continue
                if step >= len(ladder) or (kind != Kind.DIALOG and presses >= MANY_PRESSES):
                    if esc_at is None:
                        esc_at = now
                        self._key(ESC, "Esc")
                        tried = f"{len(ladder)} 种方法" if step >= len(ladder) else f"{presses} 次"
                        self.log_info(f"{LABEL}：{kind.value}尝试 {tried} 后无变化，按 Esc。")
                    elif now - esc_at >= ESC_WAIT:
                        self._pause_stuck(kind)
                        last_small, step, esc_at = None, 0, None
                        continue
                    self.info_set("状态", "等待画面切换")
                    self.sleep(LOOK_GAP)
                    continue
                if ladder[step][0] == "e" and arrived_watch.pressed(screen.quest_text(boxes)):
                    player_step = arrived_watch.quest
                    arrived_watch = ArrivedWatch()
                    self._call_player(
                        f"{LABEL}：「{player_step}」按 E "
                        "无法继续推进，请手动完成，完成后将自动继续。"
                    )
                    continue
                pressed = self._press_step(
                    ladder[step], reading, frame.shape[:2]
                )  # 不用确认：下一次看画面就是确认，没变按下一招
                step += 1
                presses += 1
                last_press_at = time.monotonic()
                idle_noted = ""
                if pressed:
                    self.info_set("状态", kind.value)
                    detail = f"（{reading.why}）" if reading.why else ""
                    self.log_info(
                        f"{LABEL}：{kind.value}{detail} → {pressed}"
                        + (f"（第 {step} 次）" if step > 1 else "")
                    )
                self.sleep(LOOK_GAP)
        finally:
            self.player_plays_along = False
            self.waiting_for_player = False

    def _walking_now(self) -> bool:
        """Whether the party walks right now: two new pictures
        :data:`WALK_RECHECK_GAP` apart.  Not this look's picture, which can be
        seconds old by now (the look's OCR, YES-BD2 #143).  No picture: walking,
        as before."""
        first = self.capture_frame()
        self.sleep(WALK_RECHECK_GAP)
        second = self.capture_frame()
        if first is None or second is None:
            return True
        return screen.party_walking(
            screen.to_1080(self._game_part(first)), screen.to_1080(self._game_part(second))
        )

    def _press_auto(self, nth: int) -> None:
        """Leo's auto-battle rule (AUTO_AFTER): the top auto toggle; the second press is the second
        way, the same button a little to its side."""
        x, y = screen.AUTO_POINT
        self._click_reference(
            x + (0 if nth == 1 else 8), y
        )  # 不用确认：下一次看画面就是确认，TURN.1 还在才有第二次
        self.info_set("状态", "已点击自动战斗")
        self.log_info(
            f"{LABEL}：第 1 回合已等待 {int(AUTO_AFTER)} 秒未开始，点击自动战斗（第 {nth} 次）。"
        )

    def _test_shot(self, small, reading: screen.Reading) -> None:
        folder = os.environ.get(SHOTS_ENV, "")
        if not folder:
            return
        try:
            import cv2

            from src.utils import image_io

            Path(folder).mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
            image_io.write(
                Path(folder) / f"{stamp}-{reading.kind.name}.jpg",
                small,
                (cv2.IMWRITE_JPEG_QUALITY, 85),
            )
        except Exception as exc:  # a test aid: never stops the state
            reraise_if_stopping()
            self.log_info(f"{LABEL}：测试截图没存下（{exc!r}）。")

    def _pause_stuck(self, kind: Kind) -> None:
        """Everything tried, Esc last: pause and say where."""
        self.info_set("状态", f"流程受阻，当前画面：{kind.value}")
        self._call_player(f"{LABEL}：流程受阻（{kind.value}），已自动暂停，处理后点击「继续」恢复。")
        self.pause()

    def _walk_remedy(self, rung: int, reading: screen.Reading, small, boxes) -> None:
        """One way out of a stuck walk; the next look says whether it worked."""
        point = None
        if rung == 2:
            x, y = reading.point or screen.WALK_CANCEL_POINT
            self._click_reference(x, y)  # 不用确认：下一步紧接着按 E，还卡着就换下一招
            self.sleep(0.5)
        if rung in (1, 2):
            self.tap_key("E")
        elif rung == 3:
            point = screen.QUEST_LINE_POINT
        else:
            point = screen.quick_point(small, boxes)
        if point is not None:
            self._click_reference(*point)  # 不用确认：还卡着就换下一招，全试过就暂停
        self.info_set("状态", "自动寻路受阻，尝试恢复")
        self.log_info(f"{LABEL}：自动寻路受阻，执行第 {rung} 步恢复操作。")

    def _pause_walk_stuck(self) -> None:
        self.info_set("状态", "自动寻路受阻")
        self._call_player(f"{LABEL}：自动寻路受阻且多次恢复无效，已暂停。请手动处理后点击「继续」。")
        self.pause()

    def _call_player(self, message: str) -> None:
        """The state waits for the player: toast, sound and card (player_call)."""
        player_call.call(self, message)

    def _call_stalled(self, kind: Kind, waited: str) -> None:
        """Nothing moved on for long: call, press on (a change goes on by itself)."""
        self.info_set("状态", f"已 {waited}没有进展，请确认画面")
        where = "请在桌面分身窗口中查看" if self._in_clone() else "请切换至游戏窗口查看"
        self._call_player(
            f"{LABEL}：画面停留在「{kind.value}」，已 {waited}没有进展。"
            f"{where}，画面变化后将自动继续。"
        )

    def _in_clone(self) -> bool:
        """In the 桌面分身 nobody is at the game: every pause needs the player."""
        try:
            from src.utils import clone_desktop

            return clone_desktop.in_clone()
        except Exception:
            reraise_if_stopping()
            return False

    def _pause_on_spend(self, word: str) -> None:
        """「进商店页面 他只是暂停」: nothing is pressed; 继续 goes on."""
        self.info_set("状态", "商店或花费页面，已暂停")
        if self._in_clone():
            # Player 2026-12-03: paused in the clone with nothing said.
            self._call_player(f"{LABEL}：检测到「{word}」，已自动暂停。请在桌面分身窗口中处理后点击「继续」。")
        else:
            self.log_info(f"{LABEL}：检测到「{word}」，已自动暂停。处理后点击「继续」即可恢复。")
        self.pause()

    def _pause_on_home(self) -> None:
        """「侦测回主页 就自动暂停」: nothing is pressed on 主页; 继续 goes on."""
        self.info_set("状态", "回到主页，已暂停")
        if self._in_clone():
            # The clone's game always opens on 主页 (player 2026-12-03: it sat
            # there unannounced); the player goes into the story there.
            self._call_player(f"{LABEL}：检测到游戏主页，已自动暂停。请在桌面分身窗口进入剧情后点击「继续」。")
        else:
            self.log_info(f"{LABEL}：检测到游戏主页，已自动暂停。返回剧情后点击「继续」即可恢复。")
        self.pause()

    def _open_story_collection(self) -> bool:
        from src.tasks.home_cartridge_guard import _open_collection

        if not self.tap_key("H", after_sleep=1.0):
            return False
        if not self._wait_for_home_confirmation(LABEL):  # 有备案：多帧复核，失败后暂停交给玩家
            return False
        return _open_collection(
            self, LABEL, lambda: self._home_confirmation_ok(self.capture_frame(), LABEL)
        )

    def _pause_next(self, reason: str) -> None:
        self.info_set("状态", "自动推进已暂停")
        self._call_player(f"{LABEL}：{reason}，已暂停。请手动进入下一张卡带后点击「继续」。")
        self.pause()

    def _pause_on_defeat(self) -> None:
        """战斗失败直接暂停，避免玩家手动调整阵容或重新挑战时脚本抢操作。"""
        self.waiting_for_player = True
        self.info_set("状态", "战斗失败，已暂停")
        if self._in_clone():
            self._call_player(f"{LABEL}：战斗失败，已自动暂停。请在桌面分身窗口中手动处理后点击「继续」。")
        else:
            self._call_player(f"{LABEL}：战斗失败，已自动暂停。请手动处理后点击「继续」。")
        self.pause()
