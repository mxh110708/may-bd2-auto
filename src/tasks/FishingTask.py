"""自动钓鱼 (Leo 2026-12-09 「開發釣魚功能 用桌面分身」).

Screen and input only, like every other task: the game is looked at and
pressed, never read from memory or changed (the tool Leo pointed at,
Dustweave, injects into the game; this one does not).

Where it starts: the fishing scene, the 码头, or 主页 (每日结算 → the 鱼笼
row's ↗ → 码头 → 开始钓鱼 → 出航/启航).  Then, the number of times the player
set (src/tasks/fishing/scene.py has what each screen shows):

1. the scene is idle (coin pill top middle, no result card);
2. cast: hold Space a moment and let go; the HUD hides once the line is out
   (still idle after the press = the cast was lost: cast again);
3. wait for the bite 「!」, then press;
4. the minigame: look at the bar as fast as frames come and press on
   yellow/blue, never on green (src/tasks/fishing/planner.py); after each
   hit the bar freezes ~0.45 s and the cursor jumps back, so the next look
   waits for that;
5. the result card 「点击画面关闭」 comes 2.3-3 s after the last hit: wait
   for it, close it, see it gone;
6. 「背包已满」 → the fishing bag sells every unlocked fish (一鍵販售 → 全选
   → ✓ → 确认), when 背包满了先卖鱼 is on; else the run stops there.

At the end it goes back to 主页 (anchor → 返回码头 → 确认 → 码头 → house)
when 钓完回主页 is on.

Live 2K 桌面分身 2026-12-09 (diag/fishing-1209) found the three faults the
first version had: it tapped the result card 1.2 s after the last hit (the
card shows at 2.3-3 s, so the taps and the next cast were lost and the run
waited 40 s on the card), it looked again 0.2 s after a hit while the bar was
frozen and pressed again into a MISS, and it gave a fish 25 s where the game
gives 34.
"""

from __future__ import annotations

import random
from collections import deque
from datetime import datetime, timedelta
from time import monotonic, perf_counter

from qfluentwidgets import FluentIcon

from src.tasks import daily_settle, login_resume, problem_report
from src.tasks.BaseBD2Task import BaseBD2Task, RecognitionConfig
from src.tasks.fishing import bar as fish_bar
from src.tasks.fishing import dex, planner, rods, scene, species
from src.tasks.task_vision_mixin import REFERENCE_HEIGHT, REFERENCE_WIDTH
from src.utils import cartridge_collection as collection
from src.utils import click_jitter, known_popups, player_fix
from src.utils.ocr_utils import keyword_match_count, normalize_ocr_text
from src.utils.stop_exc import reraise_if_stopping
from src.utils.wait_limits import STUCK_SECONDS

LABEL = "自动钓鱼"
COUNT_KEY = "钓鱼次数"
DEFAULT_COUNT = 30
COUNT_LIMIT = 999
STOP_COUNT = "按次数"
STOP_KEY = "结束条件"
STOP_NEVER = "持续钓鱼"
STOP_HOURS = "按时长"
STOP_FULL = "背包满就停"
STOP_CHOICES = (STOP_COUNT, STOP_HOURS, STOP_FULL, STOP_NEVER)
HOURS_KEY = "钓鱼小时数"
HOURS_DEFAULT = 3
HOURS_LIMIT = 24
# YES-BD2 #170 (Leo 2026-12-23 「170說的是補圖鑑」): fish for what the 图鉴 still
# lacks, spot after spot, and end once it is full; the hours and the full bag
# still stop it before that.
DEX_KEY = "自动补图鉴"
NOTIFY_KEY = "结束时通知"
# Where to fish: a spot of scene.SPOTS by its 简中 name, or stay where the
# run starts (from the 码头 that is 烟波湖, the one the map picks itself).
SPOT_KEY = "钓场"
NO_SPOT = "不换"
SPOT_CHOICES = (NO_SPOT,) + tuple(name for name, _words, _pin in scene.SPOTS)
SELL_KEY = "背包满了先卖鱼"
HOME_KEY = "钓完回主页"
# Leo 12-10 「要像我一開始傳給你看的那個注入程式一樣，要有清背包 用消耗品 那些選項」
# and 「我有一些max的美人魚千萬不要把它賣掉」: a sale takes 一般 fish only
# (稀有 on its own switch); 传说 (美人鱼 among them) are never sold.
SELL_RARE_KEY = "卖鱼也卖稀有鱼"
# Leo 12-10 「傳說魚也可能是會滿出來的 你應該開放讓用戶選擇」「且上鎖的不要去動就好」:
# 传说 on its own switch, off; locked fish are never picked by the game.
SELL_LEGEND_KEY = "卖鱼也卖传说鱼"
CLEAR_FIRST_KEY = "开始前先清背包"
BAIT_KEY = "自动用鱼饵"
# Leo 12-11 「可以設定成自動買魚餌 最大量 最少量」: fewer 面鱼饵 than the least
# → buy up to the most (300 silver each, the scene's shop).  Rods are never
# bought (「買釣竿 換圖那些就不需要了」).
BUY_BAIT_KEY = "自动买鱼饵"
BAIT_MIN_KEY = "鱼饵少于几份就买"
BAIT_MAX_KEY = "鱼饵买到几份"
BAIT_MIN_DEFAULT = 20
BAIT_MAX_DEFAULT = 100
BAIT_LIMIT = 999
# Leo 12-11 「釣魚幣到一定數量時選擇購買對應釣竿並裝備」 (never a rod at or below the
# best one owned), 12-19 「每個檔位也可以選擇要不要買」「像我50000的我就點不下去」「那你
# 其他檔位的 不能選嗎」: per tier a switch (50,000 off) and which of its rods.
BUY_ROD_KEY = "自动买更好的钓竿"
NO_ROD = "不买"
# One setting per tier: 不买 or which of its rods (a drop-down).
ROD_TIER_KEYS = {price: f"{price:,} 银币的钓竿" for price in rods.TIER_PRICES}
ROD_TIER_CHOICES = {
    price: (NO_ROD,) + tuple(rods.BY_ID[i].cn for i in ids)
    for price, ids in rods.TIER_CHOICES.items()
}
ROD_TIER_DEFAULTS = {
    price: (NO_ROD if price == 50000 else choices[1]) for price, choices in ROD_TIER_CHOICES.items()
}
KIND_NAMES = {"normal": "一般鱼", "rare": "稀有鱼", "legend": "传说鱼"}
SETTLE_ROW_SECONDS = 2.0  # re-reads of the 鱼笼 row's title before the 卡带机 way
ENTER_TRIES = 3  # getting into the scene, from wherever the last try left the game
SPOT_LOOKS = 3  # idle looks at the boat's spot name (「不换」) before giving up
RECOVER_MAX = 3  # home-and-back-in tries in a row before a run stops
LOGIN_RESUMES_MAX = 3  # title screen / game closed → log in → go on, per start
REOPEN_COUNTDOWN_SECONDS = 10  # a closed game is opened again after this (停止 cancels)
# Bag grid after a 筛选 switch: re-read while cells read "unknown" (round 9d).
BAG_SETTLE_TRIES = 3
BAG_SETTLE_SECONDS = 0.35
BAIT_LOOK_SECONDS = 60.0  # no dialog came: the effect is on, look again later

SPACE = 0x20
ESC = 0x1B
# Leo 12-09 「出竿 沒關係的」「哪個範圍都沒差」: where the charge ring stops
# does not matter.  Leo 12-11 「釣魚拋竿時機要隨機 但最多不要超過一半」: the
# hold is random, the ring at most half full.  Live 2K round 7 (V0, few
# casts): the ring starts ~0.15 s after the key, is full at ~0.55-0.6 s
# and runs on a little after the key-up; held 0.15-0.20 s it stopped at
# 18-27 %, 0.30 s at 72 %, 0.45 s at 66 % (on its way back); 0.10 s did not
# cast 2 times in 3.  So every cast holds a random time in CAST_HOLD_RANGE
# (a cast again after a lost one: the upper part of it).  Live 2K round 8
# (106 casts, 0.15-0.22 s): ring 10-34 %, but 26 did not cast (45 % of
# holds under 0.17 s), so 0.19-0.23 s (still at most ~40 %).
CAST_HOLD_RANGE = (0.19, 0.23)
CAST_HOLD_AGAIN_RANGE = (0.21, 0.23)
CAST_HOLD_SECONDS = 0.2  # a stuck charge's first release
CAST_HOLD_AGAIN_SECONDS = 0.45  # its second (CHARGE_RELEASE_HOLDS; not a cast hold)
TAP_SECONDS = 0.03
MISS_RUN_MATCH_PX = 40.0  # px between where a MISS should have run to and where the cursor is
LOOK_GAPS = 5  # looks whose longest length is the next look's
GHOST_END_ROOM = 60.0  # px from an end where a cursor out of hiding is not given the ghost's way
GHOST_MATCH_PX = 40.0  # px between where a hidden cursor was followed to and where it shows
PRESS_SPIN = 0.016  # s of a press wait spun, not slept (_sleep_until)
# 冰凍: three quick presses, then a look whether the ice is gone.
ICE_TAPS = 3
ICE_TAP_GAP = 0.12
ICE_RETRY_SECONDS = 0.8
ICE_CONFIRM_SECONDS = 0.4  # the ice stays this long in one place before the taps (round 10)
# 4K 天空島 s58-s76: all 13 runs of taps came 0.66-0.75 s after a key, on a
# hit's blue-white splash; 11 of them got 1-2 MISS (3 s each; s76 f108 got
# away with 114 cm left).  Real ice holds the cursor 11-14 s.
ICE_AFTER_PRESS = 1.2  # s after a key before the ice counts
ICE_SAME_PX = 25.0  # px: the same ice
ICE_CURSOR_PX = 40.0  # px: a cursor read further than this from the ice is not held by it
ICE_GONE_SECONDS = 0.15  # not seen this long: forgotten
CAST_TRIES = 3  # casts in a row that leave the scene idle
CAST_SEEN_SECONDS = 2.5  # the HUD hides within this after a cast that took
# Live 2K round 4 (濃霧湖 至尊 236 fish): 46 casts ~1 s after the coin pill
# slid back in did nothing at all (no charge ring; frames L1 f225), each seen
# only after CAST_SEEN_SECONDS.  A cast the game took hides the coin pill or
# lights the charge ring within ~0.45 s, so the pill still there with no
# ring this long after the press = not taken: cast again now.
CAST_RETRY_SECONDS = 1.2
CAST_QUICK_TRIES = 2  # quick casts again per cast, then the full waits
# 昼夜交替会短暂黑屏并重置船上位置。区分倒计时、暂时无法抛竿和确实离船边太远。
TURN_SECONDS = 20.0
TURNS_MAX = 2
CAST_PATIENCE_SECONDS = 40.0
CAST_LIT_SECONDS = 13.0  # 没有提示但按钮一直亮时，先等待转场，再尝试向船边移动。
CAST_DIM_SECONDS = 0.8
# 「当前位置无法抛竿。请移至船边重新尝试。」 (YES-BD2 #174): walk one way a
# step at a time.  Live 2K 2026-12-23 on the same turtle: a cast is taken only
# at the rail and facing the water; the cast button is dim where it would be
# refused and white where it would be taken (scene.cast_lit), so a step that
# lights it is followed by a cast, and so is each way's last step.  Round the
# boat twice, not A then D: D's steps only undo A's.
EDGE_KEYS = ("w", "a", "s", "d")
EDGE_STEP_SECONDS = 0.4
EDGE_STEPS = 5  # per way
EDGE_ROUNDS = 2
EDGE_LIT_SECONDS = 0.3  # for the button to light after a step
EDGE_TOAST_SECONDS = 4.0  # the old toast gone and the HUD back before the next cast
IDLE_WAIT_SECONDS = 10.0  # for the scene to settle before a cast
# A fish takes its time to bite; the float bobbing is the game working, not
# a stuck screen (like a battle), but never longer than this.
BITE_MAX_SECONDS = 40.0
BITE_CHECK_SECONDS = 5.0
BITE_EARLIEST_SECONDS = 1.5
# The line is still in the air this long after the cast: a 「!」 shape seen
# then is scenery, not a fish (real bites 2.7-4.95 s; YES-BD2 #167).
BITE_SCENERY_SECONDS = 0.8
BITE_EARLY_SECONDS = 2.5
BITE_LOOKS_EARLY = 3
BITE_LOOKS = 2  # while waiting: is the line really out?
# No bite this long (real ones 1.9-4.95 s, the 「!」 back every ~6 s): the 「!」
# was there and not read (YES-BD2 #179).  From here on a 「!」-like scenery that
# went away is forgotten, and a bar that newly came in over the girl counts.
BITE_LATE_SECONDS = 7.0
BITE_SCENERY_GONE = 1.0  # s unseen: not scenery any more
BITE_NEW_AGE = (0.25, 1.0)  # s: how old the look is that a new bar is told from
BITE_NEW_EVERY = 0.1  # s between the looks kept for that
BAR_WAIT_SECONDS = 5.0  # after the bite press, for the bar to show
# Live: a 34 s countdown at fishing Lv.35; the notes' formula
# (stamina sum / 2 + 6) stays well under this.
MINIGAME_MAX_SECONDS = 75.0
# The bar unread this long = the fish is landed (or gone).  A fish skill's
# mouth covers the cursor for a few frames only.
BAR_GONE_SECONDS = 1.2
# After a hit: the bar freezes ~0.45 s, then the cursor jumps to the left.
PRESS_SETTLE_MAX = 1.0
PRESS_MOVED_PX = 25.0
FROZEN_PX = 3.0  # a hit holds the cursor still within this
# 4K s58-s61 (diag long4k s5x_tools/after_press.txt, 149 HIT/CRIT): the
# press was taken for a MISS 23 times (15 %): 19 hidden right after the key,
# 4 seen only once thrown back to the left end (0.58-0.69 s).  A MISS seen
# running on was seen within 0.23-0.33 s.
RECHECK_WAIT = 0.12  # s: a key timed this far ahead is looked at once more (芙拉薇亞)
RECHECK_LEAD = 0.08  # 预留一次画面识别时间
MISS_SEEN_SECONDS = 0.5  # s from the key a cursor running on says MISS
PENDING_HIT_SECONDS = 0.9  # s from the key with no new lap: a MISS
MOUTH_RUNS_ON = 0.15  # s after a 大嘴 key a cursor out of sight is followed on
MISS_LANDED_MIN = 0.1  # s: a press is taken as landed no sooner than this (see _after_press)
MISS_RUNNING_PX = 8.0  # past the slowest press, moved this over two moving looks: a MISS runs on
THROWN_BACK_PX = 100.0  # moved off to within this of the left end: thrown back
STUCK_CHARGE_SECONDS = 4.0  # neither idle nor a card nor a bar this long
# A stuck cast charge (scene.charge_ring): the ring seen CHARGE_LOOKS times
# over CHARGE_SPAN s (it runs down to empty a few frames each cycle, and a
# normal cast shows it for its 0.2 s hold only).
CHARGE_LOOKS = 3
CHARGE_SPAN = 1.5  # 正常抛竿后会短暂残留蓄力弧，低帧率下需多等几帧。
CHARGE_GAP = 1.2  # s without the ring: it was not a stuck one
CHARGE_GONE_SECONDS = 1.2  # this long with no ring after a release: let go
# Presses to let it go: Space held this long (s); 0 = a click on the button.
CHARGE_RELEASE_HOLDS = (CAST_HOLD_SECONDS, CAST_HOLD_AGAIN_SECONDS, 0)
# Leo 12-14 「左上角使用時間如果到了 工具會處理嗎」「你進圖就是固定六小時一場，
# 你為什麼不進圖後，釣個固定時間再退出」: a sail lasts 6 h (2K 12-14: 「剩下5小時
# 59分鐘」 right after it).  The run keeps its own clock from the sail and,
# with this little left, goes home and sails out again between fish.  A run
# started on a sail already under way reads the time left once instead (the
# clock cannot know what was used); what the game does at 0 was never seen.
SAIL_SECONDS = 6 * 3600
SAIL_RENEW_MINUTES = 10
SAIL_READ_TRIES = 5  # fish the time left is looked for when the sail's start is unknown
RESULT_MAX_SECONDS = 8.0  # the result card shows 2.3-3 s after the last hit
# No card and no idle after a fight: the line was cast by the last hold
# (4K 12-13).  This many in a row go on fishing; one more goes home.
LOST_RESULTS_GO_ON = 1
# Times leave_to_home presses to reel in a line that is out before H.
REEL_IN_TRIES = 2
RESULT_CLOSE_TRIES = 3
# 自动补图鉴 reads the card before it is closed: it grows out of the middle
# for a moment, so it is looked at again until its fish is told.
CARD_READ_SECONDS = 2.5
CARD_READ_GAP = 0.15
ESCAPED_IDLE_SECONDS = 2.0  # idle with no result card: the fish got away
# 2K 天空 12-14 13:34 (s3 f97, ~6200 cm, 830 cm left): a hit landed as the
# countdown reached 0, the game showed no card but a server notice
# 「魚的體力尚未耗盡。，error:150402」 with a lone 確認 over the boat.  The tool
# took it for a line out, waited 40 s for a bite, then pressed H (blocked by
# the notice) and stopped.  A notice is looked for (OCR) this often while no
# card shows, and on the boat before calling the line out; its 确认 closes it.
NOTICE_LOOK_SECONDS = 1.0
NOTICE_GONE_SECONDS = 2.0
# 体力提示关闭后，游戏可能在 1.7 秒内补发结果卡，或重新显示拉竿进度条。
NOTICE_CARD_SECONDS = 2.5
# ... and once it was closed the boat stayed without its HUD (only the
# top-left panel): H and taps did nothing, Esc opened 返回码头 (2K 12-14
# 13:37-13:51, two segments stopped on it).
NOTICE_HUD_SECONDS = 3.0
BAR_BACK_LOOKS = 3  # looks in a row with the bar after it went: it is back
NO_BAR_ROUNDS_MAX = 3  # casts in a row with no minigame: stop
NAV_WAIT_SECONDS = 6.0
# A pin is clicked where it sits on the dragged map, then a little higher and
# lower (once the pins sat 14-24 px higher, live 4K).
PIN_NUDGES = (0, -18, 18)
PIN_SEEN_SECONDS = 1.5
PANEL_CHANGED = 2.0  # mean grey step between two spots' panels (the same one: 0)
DOCK_SEEN_SECONDS = 3.0  # the map closed onto the 码头 (else it was the boat)
DOCK_SETTLE_SECONDS = 1.0
HOME_PRESSES = 4
COLLECTION_WAIT_SECONDS = 5.0  # 主页卡带机 → 游戏卡珍藏集 (~2-3 s live)
CARD_REPRESS_SECONDS = 3.0  # the card's own title screen shows 1.4 s after the press
FISHING_CARD_LOWEST_Y = 960  # 2K: header at y 880 put the cards' middle ~1000, half cut off
FISHING_ROW_SCROLLS = 4  # 2K 繁中: the row's cards on screen after 2 scrolls of 3
BUY_LINE_READ_SECONDS = 2.0  # 购买框淡入后再核对数量和银币总价。
SAIL_WAIT_SECONDS = 20.0  # 出航 → the scene, ~5 s live (a loading screen)


def fish_count(value) -> int:
    try:
        count = int(value)
    except (TypeError, ValueError):
        count = DEFAULT_COUNT
    return max(1, min(COUNT_LIMIT, count))


def stop_mode(value) -> str:
    return value if value in STOP_CHOICES else STOP_COUNT


def fish_hours(value) -> int:
    try:
        hours = int(value)
    except (TypeError, ValueError):
        hours = HOURS_DEFAULT
    return max(1, min(HOURS_LIMIT, hours))


class _EdgeWalk:
    """The steps to the boat's edge.  ``known``: the walk that got there last
    time, ((key, steps), ...), taken first and whole.  ``next()``: (key,
    steps, cast after it whether the button is lit or not), None at the end."""

    def __init__(self, known=None):
        known = list(known or ())
        self._todo = [
            (key, steps, index == len(known) - 1) for index, (key, steps) in enumerate(known)
        ]
        self._todo += [
            (key, 1, step == EDGE_STEPS - 1)
            for _round in range(EDGE_ROUNDS)
            for key in EDGE_KEYS
            for step in range(EDGE_STEPS)
        ]
        self.walked = []

    def next(self):
        if not self._todo:
            return None
        key, steps, last = self._todo.pop(0)
        if self.walked and self.walked[-1][0] == key:
            self.walked[-1] = (key, self.walked[-1][1] + steps)
        else:
            self.walked.append((key, steps))
        return key, steps, last

    def way(self):
        """The whole walk, to take again after the next sail (None: grown
        longer than looking afresh)."""
        whole = sum(steps for _key, steps in self.walked)
        return (
            tuple(self.walked) if 0 < whole <= len(EDGE_KEYS) * EDGE_STEPS * EDGE_ROUNDS else None
        )


class _LateBite:
    """Has a bar come in over the girl since a moment ago?  And the look with
    the most new bright cream there, for a 回报 of a wait without a bite."""

    def __init__(self):
        self.boxes: deque = deque()  # (when, box), at most BITE_NEW_AGE[1] old
        self.best = None
        self.most = 0

    def look(self, frame, now: float) -> bool:
        box = scene.bite_box(frame)
        if box is None:
            return False
        while self.boxes and now - self.boxes[0][0] > BITE_NEW_AGE[1]:
            self.boxes.popleft()
        came = False
        if self.boxes and now - self.boxes[0][0] >= BITE_NEW_AGE[0]:
            earlier = self.boxes[0][1]
            fresh = int(scene.new_warm(box, earlier).sum())
            if fresh > self.most:
                self.most, self.best = fresh, frame
            came = scene.new_bar(box, earlier)
        if not self.boxes or now - self.boxes[-1][0] >= BITE_NEW_EVERY:
            self.boxes.append((now, box))
        return came


class _RingWatch:
    """Is the charge ring lit over and over (a stuck charge)?"""

    def __init__(self):
        self.first = self.last = None
        self.looks = 0

    def add(self, lit: bool, now: float) -> bool:
        if not lit:
            if self.last is not None and now - self.last > CHARGE_GAP:
                self.first = self.last = None
                self.looks = 0
            return False
        if self.first is None:
            self.first = now
        self.last = now
        self.looks += 1
        return self.looks >= CHARGE_LOOKS and now - self.first >= CHARGE_SPAN


HOLD_SPEED_SPAN = 0.1  # s of looks while held before their own speed counts
HOLD_SPEED_RANGE = (0.8, 1.3)  # of the speed from before the press
HOLD_JUMP_PX = 100.0  # moved back this far while held: thrown back, lap over


class _HoldWatch:
    """Looked at while a green hold's key is down: True (key up) when the
    cursor seen on the screen gets to the far square by the time the key-up
    lands (planner.release_in).  Live 2K round 6: the cursor keeps running
    while held, and a speed read before the press was ~20 % low on all
    three MISSes.  Until the cursor is seen the planned time stands."""

    def __init__(self, task, decision, delay: float):
        self.task = task
        self.decision = decision
        self.delay = delay
        self.speed = planner.Speed()
        self.started = None
        self.seen = 0
        self.last = None  # (x, when, speed) of the last sight
        self.last_look = 0.03
        self.how = "按住期间未检测到游标，按预计时间松开"

    def held(self) -> float:
        return 0.0 if self.started is None else monotonic() - self.started

    def __call__(self) -> bool:
        look_start = monotonic()
        if self.started is None:
            self.started = look_start
        if not self.seen and look_start - self.started >= self.decision.hold:
            return True
        frame = self.task.next_frame()
        got = monotonic()
        reading = fish_bar.read_bar(frame)
        self.last_look = max(0.01, got - look_start)
        if reading.cursor is None:
            if self.last is None:
                return False
            # Seen before, not now (a splash, a shell): run on from there.
            x, t, v = self.last
            cursor_now = x + v * (monotonic() - t)
        else:
            age = (got - look_start) / 2 + (monotonic() - got)
            self.speed.add(reading.cursor, monotonic() - age)
            planned = self.decision.speed
            before = self.last[0] if self.last is not None else self.decision.send_x
            if (
                before is not None
                and (reading.cursor - before) * (1 if planned > 0 else -1) < -HOLD_JUMP_PX
            ):
                # Thrown back to the start: the lap ended under the held key
                # (live 2K round 7 n150, a FAIL), nothing left to hold for.
                self.how = "本轮计时结束，游标跳回起点，立即松开"
                return True
            v = self.speed.value
            if self.speed.span < HOLD_SPEED_SPAN or v * planned <= 0:
                v = planned
            else:
                # Live 2K round 7 n157: three looks 31 ms apart read 487 px/s
                # for a 365 px/s cursor (a frame came late); the key came up
                # 15 px early.  The speed read while held only corrects the
                # one from before, within HOLD_SPEED_RANGE of it.
                low, high = HOLD_SPEED_RANGE
                v = max(abs(planned) * low, min(abs(planned) * high, abs(v))) * (
                    1 if planned > 0 else -1
                )
            self.seen += 1
            self.last = (reading.cursor, monotonic() - age, v)
            cursor_now = reading.cursor + v * age
        due = planner.release_in(cursor_now, v, self.decision.release_x, self.delay, self.last_look)
        if due is None:
            return False
        if due > 0:
            self.task.sleep(due)
        self.how = (
            f"根据游标位置松开（按住时速度 {abs(v):.0f}，按下前 {abs(self.decision.speed):.0f}）"
        )
        return True


def selected_rod(config, price: int) -> rods.Rod | None:
    """界面和购买计划共用同一个档位解析器。"""
    value = config.get(ROD_TIER_KEYS[price], ROD_TIER_DEFAULTS[price])
    return rods.BY_ID.get(rods.choice_id(price, value))


class _FishingConfig(RecognitionConfig):
    clone_reload_failed = False
    coupled_keys = frozenset(
        {
            BUY_BAIT_KEY,
            BAIT_MIN_KEY,
            BAIT_MAX_KEY,
            BUY_ROD_KEY,
            *ROD_TIER_KEYS.values(),
            SELL_KEY,
            SELL_RARE_KEY,
            SELL_LEGEND_KEY,
            CLEAR_FIRST_KEY,
        }
    )

    def prepare(self, saved, defaults):
        # 框架将错误类型恢复为默认值。损坏的出售开关或档位不能恢复为允许。
        for key in (
            SELL_KEY,
            SELL_RARE_KEY,
            SELL_LEGEND_KEY,
            CLEAR_FIRST_KEY,
            BUY_ROD_KEY,
            BUY_BAIT_KEY,
            BAIT_KEY,
        ):
            if key in saved:
                saved[key] = saved[key] is True
        for key in ROD_TIER_KEYS.values():
            if key in saved and not isinstance(saved[key], str):
                saved[key] = NO_ROD
        return super().prepare(saved, defaults)


class _FishingSettingsUnavailable(Exception):
    """读取配置失败或授权变化时直接结束本次任务，禁止自动重试交易。"""


class _FishingSaleUnconfirmed(Exception):
    """出售依据或提交结果不明确，不能通过重新进入钓场来重试。"""


class FishingTask(daily_settle.DailySettleMixin, BaseBD2Task):
    config_class = _FishingConfig
    recover_home_on_failure = False
    start_from_home = False
    login_wait_label = LABEL  # the auto-login's 「等…」 line while this run waits
    _edge_way = None  # ((key, steps), ...) that led to this boat's edge, kept between runs
    _cast_button_told = False  # 曾在按钮亮起时成功抛竿，之后才以按钮暗下判断偏离船边。
    _ring_is_scenery = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = LABEL
        self.description = (
            "自动抛竿和收竿，满足所选结束条件后收竿。可设置钓场、鱼饵补给和背包清理方式。"
        )
        self.icon = FluentIcon.GAME
        self.group_name = "小游戏"
        self.group_icon = FluentIcon.GAME
        self.visible = False  # run from its own page
        self._init_vision_state()
        self.default_config.update(self._claim_default_config())
        self.default_config.update(
            {
                STOP_KEY: STOP_COUNT,
                COUNT_KEY: DEFAULT_COUNT,
                HOURS_KEY: HOURS_DEFAULT,
                DEX_KEY: False,
                SELL_KEY: True,
                SELL_RARE_KEY: False,
                SELL_LEGEND_KEY: False,
                CLEAR_FIRST_KEY: False,
                BAIT_KEY: False,
                BUY_BAIT_KEY: False,
                BAIT_MIN_KEY: BAIT_MIN_DEFAULT,
                BAIT_MAX_KEY: BAIT_MAX_DEFAULT,
                HOME_KEY: True,
                NOTIFY_KEY: True,
                SPOT_KEY: NO_SPOT,
                BUY_ROD_KEY: False,
                **{key: ROD_TIER_DEFAULTS[price] for price, key in ROD_TIER_KEYS.items()},
            }
        )
        self.config_description.update(
            {
                COUNT_KEY: "达到设定的拉竿次数后结束，脱钩也计入次数。",
                SELL_KEY: "背包满时按出售设置卖鱼，关闭后背包满时停止。",
                STOP_KEY: "选择结束条件，默认按拉竿次数结束。",
                HOURS_KEY: "达到设定时长后，钓完当前一条再结束。",
                DEX_KEY: "选择有缺失鱼种的已解锁钓场，补齐图鉴后提前结束。不购买钓场许可证。",
                SELL_RARE_KEY: "同时出售未上锁的稀有鱼（两颗蓝色贝壳）。",
                SELL_LEGEND_KEY: "同时出售未上锁的传说鱼，包括美人鱼。",
                CLEAR_FIRST_KEY: "开始钓鱼前，按出售设置清理一次背包。",
                BAIT_KEY: "饵团效果结束后在抛竿前使用一份，用尽后继续钓鱼。",
                BUY_BAIT_KEY: "库存不足时用银币补充饵团，每份 300 银币。",
                BAIT_MIN_KEY: "饵团库存低于此数量时自动补充。",
                BAIT_MAX_KEY: "饵团补充后的目标库存，单次最多购买 100 份。",
                HOME_KEY: "钓鱼结束后返回码头，再回到主页。",
                NOTIFY_KEY: "达到结束条件或遇到异常时发送通知。",
                SPOT_KEY: "选择「不换」时，从码头出航前往烟波湖，已在钓场则留在原地。",
                BUY_ROD_KEY: "银币充足时，仅购买并装备所选的更高级鱼竿。",
                **{
                    key: f"选择 {price:,} 银币档位的鱼竿，或选择不买"
                    + ("（默认不买）。" if ROD_TIER_DEFAULTS[price] == NO_ROD else "。")
                    for price, key in ROD_TIER_KEYS.items()
                },
            }
        )
        self.config_type.update(
            {
                COUNT_KEY: {"min": 1, "max": COUNT_LIMIT, "step": 1},
                STOP_KEY: {"type": "drop_down", "options": list(STOP_CHOICES)},
                HOURS_KEY: {"min": 1, "max": HOURS_LIMIT, "step": 1},
                BAIT_MIN_KEY: {"min": 0, "max": BAIT_LIMIT, "step": 1},
                BAIT_MAX_KEY: {"min": 1, "max": BAIT_LIMIT, "step": 1},
                SPOT_KEY: {"type": "drop_down", "options": list(SPOT_CHOICES)},
                **{
                    key: {"type": "drop_down", "options": list(ROD_TIER_CHOICES[price])}
                    for price, key in ROD_TIER_KEYS.items()
                },
            }
        )
        self._reset_counts()

    def _reset_counts(self) -> None:
        self.rounds = 0
        self.caught = 0
        self.escaped = 0
        self.unread = 0  # rounds whose result card never showed (charge stuck)
        self._seen = None  # the settings as last looked at (_take_settings)
        self._place = None  # (自动补图鉴 on, 钓场) this run goes by; None: the settings themselves
        self._place_due = False  # the player changed one of them: go there between two fish
        # A server notice was closed and the boat's HUD has not come back
        # since (2K 12-14 13:37: only the top-left panel stayed; H and taps
        # did nothing, Esc opened 返回码头).
        self._hud_gone = False
        self._ring_is_scenery = False
        self._dex = None  # 自动补图鉴: what is missing (dex.Plan), once the map was read
        self._dex_spot = None  # the spot it fishes at
        self._dex_look_at = None  # monotonic() of the next look at the spot's own list
        self._dex_full = False  # nothing is missing any more (as far as it could be read)
        self._dex_now = ""  # day or night, as last seen
        self._dex_doubt = False  # a card was not told: the map knows
        self.cards_untold = 0  # cards whose fish could not be told
        self.late_skips = 0  # timed presses not sent: the wait overran the zone
        self.ice_breaks = 0  # times the 冰凍 crystal was tapped 3 times
        self.blind_presses = 0  # presses on a hidden cursor's worked-out place
        self.mouth_presses = 0  # presses on a 大嘴 (planner.MOUTH_POP)
        self.yellow_passed = 0  # yellows the cursor went through with no press
        self.recheck_skips = 0  # timed keys not sent after the look before them (芙拉薇亞)
        self.hurried_fish = 0  # big fish behind pace (thin yellows pressed too)
        self.stale_frames = 0  # looks that got the frame before again
        self.cast_holds = []  # s each cast held Space (random, ring at most half)
        self.casts_ignored = 0  # casts the game did not take (pressed again)
        self.presses = {"blue": 0, "yellow": 0}
        self.baits_used = 0
        self.sales = 0
        self._nothing_to_sell = False
        self.recoveries = 0  # times the run went home and back in after a stop
        self.sail_renewals = 0  # times the sail's 6 h ran low and it sailed out again
        self._sail_until = None  # monotonic() when this sail's 6 h end (None: unknown)
        self._sail_reads = 0  # looks at the time left while it was unknown
        self._stay_spot = None  # 「不换」: the spot to go back to after a trip home
        self._spot_looks = 0  # idle looks at the spot name for _stay_spot
        self._bait_next = 0.0
        self._bait_off = False
        self.baits_bought = 0
        self._rod_due = True  # look for a better rod to buy (start, after each sale)
        self._rod_off = False  # buying a rod went wrong: no more this run
        self._rod_owned = None  # rod ids the shop showed as owned (None: not looked yet)
        self.rods_bought: list[str] = []
        self._restock_due = True  # look at the bait count (start, after each use)
        self._buy_off = False  # a purchase went wrong: no more this run
        self._bait_short_said = False
        # Press cadence (Leo 12-09 「打不完通常是不夠穩不夠快」): seconds between
        # presses of one minigame, and from being ready again (freeze over)
        # to the next press.
        self.press_gaps: list[float] = []
        self.run_waits: list[float] = []
        self._last_press_at = None
        self._last_zone_press_at = (
            None  # the last press that was not a 大嘴's (the game's 2 s clock)
        )
        self._moved_look = (
            None  # (reading, when) of the look that saw the cursor move off after a key
        )
        self._ready_at = None
        self._runs_before = 0
        # The press delay is learned over the whole run (planner.Timing).
        self.timing = planner.Timing()
        # 電擊 windows (雷鳴鰻魚): their times are learned over the whole run.
        self.shock = planner.ShockClock()

    # ---- looking ------------------------------------------------------

    def _boxes(self, frame, roi, name: str) -> list:
        """OCR boxes in 1920x1080 reference coordinates."""
        try:
            return self._reference_boxes(frame, roi, name)
        except Exception as exc:
            reraise_if_stopping()
            self.info_set("OCR 错误", str(exc))
            return []

    def _words(self, frame, roi, name: str) -> str:
        boxes = self._boxes(frame, roi, name)
        if roi in (scene.BAIT_COUNT_ROI, scene.BUY_LINE_ROI, rods.SILVER_ROI):
            boxes = scene.outer_boxes(boxes)
        return " ".join(str(getattr(box, "name", "") or "") for box in boxes)

    def close_server_notice(self, frame=None):
        """A server notice over the boat (「魚的體力尚未耗盡。，error:150402」,
        a lone 确认): press its 确认 and see it go.  The notice, or None when
        none shows."""
        frame = self.next_frame() if frame is None else frame
        notice = known_popups.server_error(self._boxes(frame, scene.DIALOG_ROI, "服务器提示"))
        if notice is None:
            return None
        self.log_warning(f"{LABEL}：{known_popups.server_error_note(notice)}，点击「确认」关闭提示。")
        for _attempt in range(2):
            self._click_reference_box(notice.confirm)  # 不用确认：下面看提示有没有消失
            if self._until(
                lambda: (
                    known_popups.server_error(
                        self._boxes(self.next_frame(), scene.DIALOG_ROI, "服务器提示")
                    )
                    is None
                ),
                NOTICE_GONE_SECONDS,
                step=0.3,
            ):
                break
        self._hud_gone = True
        return notice

    @staticmethod
    def _has(text: str, words) -> bool:
        return bool(text) and bool(keyword_match_count(text, words, fuzzy_ratio=0.8))

    @staticmethod
    def _find(boxes, words):
        for word in words:
            wanted = normalize_ocr_text(word)
            for box in boxes:
                if wanted and wanted in normalize_ocr_text(getattr(box, "name", "")):
                    return box
        return None

    @staticmethod
    def _find_button(boxes, words):
        """A button's own word, not the same word inside a dialog line (简中
        「…是否确认出售所有所选道具？」 holds 确认 too): a box of that word
        alone, the lowest one."""
        found = []
        for box in boxes:
            text = normalize_ocr_text(getattr(box, "name", ""))
            if any(
                normalize_ocr_text(w) in text and len(text) <= len(normalize_ocr_text(w)) + 2
                for w in words
            ):
                found.append(box)
        return max(found, key=lambda b: float(getattr(b, "y", 0))) if found else None

    def in_fishing_scene(self, frame) -> bool:
        return self._has(self._words(frame, scene.SCENE_WORDS_ROI, "钓鱼场景"), scene.SCENE_WORDS)

    def result_card(self, frame) -> bool:
        return self._has(self._words(frame, scene.RESULT_ROI, "钓鱼结果"), scene.RESULT_WORDS)

    def idle(self, frame) -> bool:
        """The scene waits for a cast: the coin pill has slid in top middle.
        Its coin icon first: with under 1,000 silver the number is no
        coin-style 「2,701,657」 and a lone 「0」 is not read at all (player
        12-20 waited for a bite that never came and went home)."""
        if scene.coin_icon_shown(frame):
            return True
        return scene.coins_shown(self._words(frame, scene.IDLE_COINS_ROI, "钓鱼待机"))

    def cast_refused(self, frame) -> str | None:
        """区分背包已满、昼夜切换和角色位置不适合抛竿。"""
        words = self._words(frame, scene.BAG_FULL_ROI, "抛竿提示")
        if self._has(words, scene.BAG_FULL_WORDS):
            return "bag_full"
        if self._has(words, scene.TURN_WORDS):
            return "turn"
        return "off_edge" if self._has(words, scene.OFF_EDGE_WORDS) else None

    def _screen_black(self, frame) -> bool:
        return scene.black(frame)

    def cast_lit(self, frame) -> bool:
        return scene.cast_lit(frame)

    def _title(self, frame) -> str:
        return self._words(frame, scene.TITLE_ROI, "钓鱼标题")

    def _at_dock(self, frame=None, title: str | None = None) -> bool:
        """码头标题和按钮必须在同一帧中检查，以免切换钓场时误判。"""
        frame = self.next_frame() if frame is None else frame
        title = self._title(frame) if title is None else title
        if self._has(title, scene.MAP_TITLE):
            return False
        if self._has(title, scene.DOCK_TITLE):
            return True
        boxes = self._boxes(frame, scene.DOCK_BUTTONS_ROI, "码头按钮")
        return all(self._find_button(boxes, (word,)) is not None for word in scene.DOCK_BUTTONS)

    # ---- pressing -----------------------------------------------------

    def _press_button(self, seconds: float = TAP_SECONDS, until=None) -> bool:
        """The cast / reel / hit button: Space, else a click on it.
        ``until``: looked at while Space is down, lets it up early (a green
        hold, _HoldWatch); ``seconds`` is then the longest hold."""
        if until:
            self._holding_space = True
            try:
                sent = self._send_game_key(SPACE, seconds, until=until)
            finally:
                self._holding_space = False
        else:
            sent = self._send_game_key(SPACE, seconds)
        if sent:
            return True
        x, y = scene.CAST_POINT
        self._last_press = None  # 看准时机的一下：不当成重按，不先花 0.5 秒看转圈
        self._click_reference(x, y)  # 不用确认：每一下之后都重看画面决定下一步
        return True

    def _until(self, check, seconds: float, step: float = 0.15):
        """First truthy check() within ``seconds`` (always looks once)."""
        end_at = monotonic() + max(0.0, seconds)  # 自己等：每个调用处给自己的秒数，至少看一次
        while True:
            result = check()
            if result or monotonic() >= end_at:
                return result
            self.sleep(step)

    def _press_until(  # 会补点：每次按下后检查 confirmed，最多尝试 tries 次。
        self, label: str, press, confirmed, seconds: float = NAV_WAIT_SECONDS, tries: int = 2
    ) -> bool:
        for attempt in range(tries):
            if attempt:
                self.log_info(f"{LABEL}：未检测到「{label}」的操作结果，正在重试。")
            press()  # 不用确认：下一行等 confirmed，没看到再按
            if self._until(confirmed, seconds):
                return True
        self.log_warning(f"{LABEL}：「{label}」已尝试 {tries} 次，仍未检测到操作结果。")
        return False

    # ---- the run ------------------------------------------------------

    def run(self):
        try:
            with click_jitter.exact(self):
                done = self._run()
            if not self._start_after_login:
                self._tell_stopped()
            return done
        except (_FishingSettingsUnavailable, _FishingSaleUnconfirmed) as exc:
            self.info_set("失败", str(exc))
            return self._stop(str(exc))
        except RuntimeError as exc:
            reraise_if_stopping()
            # 4K 12-19: the game closed mid-run (Alt+F4) and fishing ended ~2
            # min later with 「未能从 BD2 截取画面」, nothing opened it again.
            if not self._game_gone() or not self._reopen_game(exc):
                raise
            return True

    def _tell_stopped(self) -> None:
        """「结束时通知」: the run ended by itself (停止 never gets here)."""
        self._read_settings()
        if self.config.get(NOTIFY_KEY, True):
            message = str(self.info.get("状态") or f"{LABEL}：任务已停止")
            self.notification(message, title=LABEL, tray=True)

    def next_frame(self):
        """A frame; when none comes and the game process is gone, raise at
        once (run() opens it again) instead of reading empty frames on.

        4K 12-19 retest of 600d6394: Alt+F4 at 23:15:59, noticed 23:17:47
        (the 40 s bite wait, then ~41 s of going home on no picture)."""
        frame = super().next_frame()
        if frame is None and self._game_gone():
            raise self._no_frame_error()
        # 拉竿时必须先释放空格，再处理网络等待。
        if getattr(self, "_holding_space", False):
            return frame
        return self._wait_for_network(frame)

    def _game_gone(self) -> bool:
        from src.utils import game_process

        return game_process.game_running() is False

    def _reopen_game(self, exc: Exception) -> bool:
        """The game closed under the run: open it again, and the auto-login
        starts this run again once home (counts kept).  True when on its way;
        the way 一键日常 reopens after 闪退 (DailyBatchTask._restart_after_crash)."""
        resumes = int(getattr(self, "_login_resumes", 0) or 0)
        if resumes >= LOGIN_RESUMES_MAX:
            self._stop(f"游戏再次关闭，已重新启动 {resumes} 次，本次停止钓鱼")
            return False
        login = self._login_task(self.executor)
        if login is None:
            return False
        self.log_warning(f"{LABEL}：{exc}")
        message = "游戏已关闭，{left} 秒后重新启动并继续钓鱼。点击「停止」可取消。"
        self.log_warning(f"{LABEL}：" + message.format(left=REOPEN_COUNTDOWN_SECONDS))
        for left in range(REOPEN_COUNTDOWN_SECONDS, 0, -1):
            self.info_set("状态", message.format(left=left))
            self.sleep(1)  # 自己等：给玩家按停止的时间（停止会从 sleep 抛出）
        # 临时启用登录和挂起任务必须作为一次交接，避免停止后又被重新启用。
        with login_resume.lock:
            if not login_resume.wait(self):
                return False
            login._enabled = True
            reset = getattr(login, "_reset_login_state", None)
            if callable(reset):
                reset("钓鱼时游戏已关闭，重新启动后将自动登录。")
            else:
                login._finished = False
            self._login_resumes = resumes + 1
            self._carry_counts = (self.rounds, self.caught, self.escaped, self.unread)
        self.info_set("状态", f"{LABEL}：游戏已关闭，重新启动并登录后将继续钓鱼。")
        self.log_warning(f"{LABEL}：第 {self._login_resumes} 次重新启动游戏，登录后将继续钓鱼。")
        try:
            from ok import og

            if not self._start_after_login:
                return False
            og.app.start_controller.start(None)
        except Exception as open_exc:
            reraise_if_stopping()
            self.cancel_resume()
            self.log_error(f"{LABEL}：重新启动游戏失败。", open_exc)
            return False
        return True

    def _run(self):
        carried = getattr(self, "_carry_counts", None)
        self._carry_counts = None
        self._start_after_login = False
        self._recovery_saw_title = False
        self._reset_counts()
        if carried:
            # Back after the auto-login: the fish before the title screen count.
            self.rounds, self.caught, self.escaped, self.unread = carried
            self.log_info(f"{LABEL}：自动登录完成，继续钓鱼（此前已钓 {self.rounds} 次）。")
        else:
            self._hours = self._fish_until = None  # after a login the hours go on running
        self._seen = self._read_settings()
        self._place = self._picked_place()
        self._reckon_hours()
        self._show_count()
        self.info.pop("图鉴还缺", None)
        self.info.pop("图鉴缺的鱼", None)
        self.info.pop("图鉴钓场", None)
        if not self._enter_with_retry():
            return self._wait_for_login(keep_counts=bool(carried))
        if (
            self.config.get(CLEAR_FIRST_KEY) is True
            and not self._dex_full
            and stop_mode(self.config.get(STOP_KEY)) != STOP_FULL
        ):
            self.sell_fish(before_start=True)
        if self.config.get(SELL_KEY, True) is True and not self._sells("rare"):
            self.log_info(f"{LABEL}：保留稀有鱼。背包满且无可出售的鱼时停止。")
        no_bar = 0
        # Leo 12-11 「程式要穩定 不要會中斷」: a stuck screen is left by going
        # home and sailing out again, up to RECOVER_MAX times in a row (a
        # fish landed in between starts the count again); only then it stops.
        recovers = 0
        lost_results = 0  # no_result rounds in a row (the first goes on fishing)

        def recover_or_stop(why: str) -> bool:
            nonlocal recovers, no_bar
            if recovers >= RECOVER_MAX:
                return False
            recovers += 1
            no_bar = 0
            return self._recover(why, recovers)

        full = False
        while True:
            self._take_settings()
            if self._time_is_up():
                break
            if not self._go_to_picked_place():
                if recover_or_stop("修改设置后未能切换钓场"):
                    continue
                if self._wait_for_login(keep_counts=True):
                    return True
                return self._stop("修改设置后未能切换钓场，已停止。")
            if not self._renew_sail_if_ending():
                if recover_or_stop("出航时间即将结束，未能返回码头重新出航"):
                    continue
                if self._wait_for_login(keep_counts=True):
                    return True
                return self._stop("出航时间即将结束，未能返回码头重新出航，已停止。")
            if self._dex is not None:
                if not self._dex_full and not self._dex_turn():
                    if recover_or_stop("补全图鉴时未能切换钓场"):
                        continue
                    if self._wait_for_login(keep_counts=True):
                        return True
                    return self._stop("补全图鉴时未能切换钓场，已停止。")
                if self._dex_full:
                    break
            outcome = self.fish_once()
            if outcome == "time_up":
                break
            why = None
            if outcome == "bag_full":
                self._take_settings()
                if stop_mode(self.config.get(STOP_KEY)) == STOP_FULL:
                    full = True
                    break
                if self.config.get(SELL_KEY, True) is not True:
                    return self._stop("背包已满，未启用自动出售，已停止钓鱼。")
                if self.sell_fish():
                    continue
                if self._nothing_to_sell:
                    # Going home and back in leaves the bag as it is (4K long1
                    # 12-12: 276 稀有 + 24 传说, 3 tries ~65 s, then stopped).
                    left = "、".join(
                        KIND_NAMES[k] for k in ("rare", "legend") if not self._sells(k)
                    )
                    hint = (
                        f"如需出售稀有鱼，请开启「{SELL_RARE_KEY}」。"
                        if not self._sells("rare")
                        else ""
                    )
                    return self._stop(
                        player_fix.mark(
                            f"背包已满，仅剩{f'未选择出售的{left}或' if left else ''}"
                            f"上锁的鱼，已停止。{hint}"
                        )
                    )
                why = "背包已满，未能完成出售"
            elif outcome == "not_idle":
                why = (
                    f"等待 {IDLE_WAIT_SECONDS:.0f} 秒后仍未检测到银币栏，暂时无法抛竿"
                )
            elif outcome == "off_edge":
                # Home and back in starts in the same place again.
                return self._stop(
                    player_fix.text(
                        "当前位置无法抛竿，多次向船边移动后仍未找到合适位置",
                        "请手动将角色移至船边，再启动自动钓鱼",
                    )
                )
            elif outcome == "cast_lost":
                why = "多次尝试后仍未能确认抛竿"
            elif outcome == "no_bite":
                why = f"抛竿后等待 {BITE_MAX_SECONDS:.0f} 秒，未检测到上钩提示「!」"
            elif outcome == "no_bar":
                no_bar += 1
                if no_bar < NO_BAR_ROUNDS_MAX:
                    continue
                why = f"连续 {no_bar} 次响应上钩提示后，仍未检测到拉竿进度条"
            if outcome != "no_result":
                lost_results = 0
            else:
                lost_results += 1
                if lost_results > LOST_RESULTS_GO_ON:
                    why = f"拉竿结束 {RESULT_MAX_SECONDS:.0f} 秒后未显示结果，也未回到待机"
                else:
                    # 4K S2 天空 12-13 fish 54: a green hold ran over the end
                    # of the fight; the rest of it charged a cast, its key-up
                    # threw the line (white streaks, blue splash) and the game
                    # showed no card.  The line is out and bites come every
                    # ~5 s: the next round's settle_idle finds the line out
                    # and waits for one.  (Was: home via H, which does
                    # nothing with the line out → stopped.)
                    self.log_info(
                        f"{LABEL}：{RESULT_MAX_SECONDS:.0f} 秒未显示结果，可能已再次抛竿。"
                        "本次渔获未确认，继续等待上钩。"
                    )
                    outcome = "charge_stuck"
            if why is not None:
                if recover_or_stop(why):
                    continue
                if self._wait_for_login(keep_counts=True):
                    return True
                tried = f"（已从主页重新进入钓场 {recovers} 次，仍未恢复）" if recovers else ""
                return self._stop(f"{why}{tried}，已停止。")
            no_bar = 0
            if not lost_results:  # an unseen result proves nothing: the count goes on
                recovers = 0
            self._count_round(outcome)
        extras = (
            (f"；使用饵团 {self.baits_used} 份" if self.baits_used else "")
            + (f"；购买饵团 {self.baits_bought} 份" if self.baits_bought else "")
            + (f"；已购买鱼竿 {'、'.join(self.rods_bought)}" if self.rods_bought else "")
            + (f"；出售渔获 {self.sales} 次" if self.sales else "")
            + (f"；从主页重新进入钓场 {self.recoveries} 次" if self.recoveries else "")
        )
        message = (
            f"{LABEL}：{self._dex_words()}{'背包已满，' if full else ''}"
            f"已拉竿 {self.rounds} 次，钓到 {self.caught} 条（脱钩 {self.escaped} 条"
            f"{f'，未确认结果 {self.unread} 次' if self.unread else ''}；"
            f"蓝 {self.presses['blue']} 黄 {self.presses['yellow']}，"
            f"按键延迟 {self.timing.delay * 1000:.0f}ms{extras}）。"
        )
        self.info_set("状态", message)
        self.log_info(message)
        if self.config.get(HOME_KEY, True) and not self.leave_to_home():
            self.log_warning(f"{LABEL}：钓鱼已结束，未能返回主页，目前仍在钓场。")
        return True

    def _show_count(self) -> None:
        if stop_mode(self.config.get(STOP_KEY)) == STOP_COUNT:
            total = fish_count(self.config.get(COUNT_KEY, DEFAULT_COUNT))
            self.info_set("钓鱼", f"{self.rounds}/{total}")
        else:
            self.info_set("钓鱼", self.rounds)

    def _count_round(self, outcome: str) -> None:
        self.rounds += 1
        if outcome == "caught":
            self.caught += 1
        elif outcome == "charge_stuck":
            self.unread += 1
        else:
            self.escaped += 1
        self._show_count()
        unread = f"，未确认结果 {self.unread} 次" if self.unread else ""
        self.info_set("钓到", f"{self.caught}（脱钩 {self.escaped} 条{unread}）")
        self.info_set("命中", f"蓝 {self.presses['blue']} 黄 {self.presses['yellow']}")

    # ---- settings changed while it fishes --------------------------------
    # 在两次抛竿之间更新设置，分身从配置文件读取。
    def _read_settings(self) -> dict:
        """The settings as they are now.  In the 桌面分身 the page the player
        presses belongs to the tool outside: its changes are in the file."""
        from src.utils import clone_desktop

        try:
            failed = clone_desktop.in_clone() and not clone_desktop.reload_config(self.config)
        except Exception as exc:
            reraise_if_stopping()
            raise _FishingSettingsUnavailable("钓鱼配置校验失败，已中止任务") from exc
        if (
            failed
            or getattr(self.config, "clone_reload_failed", False)
            or getattr(self.config, "read_only_reason", "")
        ):
            raise _FishingSettingsUnavailable("无法读取最新钓鱼设置，已中止任务。请检查配置后重试")
        return dict(self.config)

    def _picked_place(self) -> tuple[bool, str]:
        return bool(self.config.get(DEX_KEY, False)), str(
            self.config.get(SPOT_KEY, NO_SPOT) or NO_SPOT
        )

    def _take_settings(self) -> None:
        """What the player changed since the last look.  Most settings are
        read where they are used; here is what the run had put away."""
        before, now = self._seen or {}, self._read_settings()
        changed = {key for key in {*before, *now} if before.get(key) != now.get(key)}
        if not changed:
            return
        self._seen = now
        self.log_info(f"{LABEL}：设置已更新（{'、'.join(sorted(changed))}），下一轮生效。")
        if changed & {STOP_KEY, HOURS_KEY}:
            self._reckon_hours()
        if changed & {BAIT_KEY, BUY_BAIT_KEY} and self._bait_off:
            self._bait_off, self._bait_next = False, 0.0
        if changed & {BUY_BAIT_KEY, BAIT_MIN_KEY, BAIT_MAX_KEY}:
            self._restock_due = True
        if BUY_BAIT_KEY in changed:
            self._buy_off = False
        if changed & {BUY_ROD_KEY, *ROD_TIER_KEYS.values()}:
            self._rod_due = True
        if BUY_ROD_KEY in changed:
            self._rod_off = False
        if changed & {DEX_KEY, SPOT_KEY}:
            self._take_place()

    def _reckon_hours(self) -> None:
        """When the hours end: counted from the start, or from when 「按时长」
        was picked; more or fewer hours later move the end by as much."""
        was = getattr(self, "_hours", None)
        self._hours = hours = (
            fish_hours(self.config.get(HOURS_KEY))
            if stop_mode(self.config.get(STOP_KEY)) == STOP_HOURS
            else None
        )
        if hours is None:
            self._fish_until = None
        elif self._fish_until is None:
            self._fish_until = (  # 自己等：用户设置的收竿时间
                monotonic() + hours * 3600.0
            )
        elif was is not None:
            self._fish_until += (hours - was) * 3600.0
        self._say_until()

    def _take_place(self) -> None:
        """自动补图鉴 or 钓场 changed: where the boat is stays known, for
        「不换」 and for a spot it cannot get to."""
        had_dex = self._wants_dex()
        if not self._place_due:  # else it has not left yet for the pick before this one
            here = self._dex_spot if had_dex else self._wanted_spot()
            self._stay_spot, self._spot_looks = here, 0
        self._place = self._picked_place()
        wants_dex, name = self._place
        if had_dex and not wants_dex:
            self._dex = self._dex_spot = self._dex_look_at = None
            self._dex_full = self._dex_doubt = False
            for key in ("图鉴还缺", "图鉴缺的鱼", "图鉴钓场"):
                self.info.pop(key, None)
        if wants_dex:
            self._place_due = self._place_due or not had_dex
        else:
            self._place_due = name != NO_SPOT

    def _go_to_picked_place(self) -> bool:
        """Between two fish: off to the spot the player picked meanwhile.
        One it cannot get to is told and fishing goes on where it was (as
        Leo has it for 自动补图鉴); False when it is not on the boat any more."""
        if not self._place_due or self._settle_reeled_in() != "idle":
            return True  # a line still out: after that fish
        self._place_due = False
        if self._wants_dex():
            return self._dex_from_scene()
        if self._stay_spot is None:
            self._stay_spot = self._scene_spot(self.next_frame())
        name = self._spot_name()
        if self.enter_fishing():
            self.log_info(f"{LABEL}：已进入「{name}」，开始钓鱼。")
            return True
        self._place = (False, NO_SPOT)
        on_map = self._has(self._title(self.next_frame()), scene.MAP_TITLE)
        locked = on_map and self._has(
            self._words(self.next_frame(), scene.MAP_PANEL_ROI, "地图右侧钓场名"), dex.LOCKED_WORDS
        )
        why = "尚未解锁" if locked else "切换失败"
        after = "请在游戏中解锁后重新启动任务。" if locked else ""
        message = f"「{name}」{why}，继续在原钓场钓鱼。{after}"
        self.log_warning(f"{LABEL}：{message}")
        self.notification(message, title=LABEL, tray=True)
        if on_map:
            return self._back_from_map(message.rstrip("。"))
        return self.in_fishing_scene(self.next_frame())

    # ---- 自动补图鉴 ------------------------------------------------------

    def _wants_dex(self) -> bool:
        return (getattr(self, "_place", None) or self._picked_place())[0]

    def _dex_words(self) -> str:
        """How it went with the 图鉴, for the closing line."""
        plan = self._dex
        if plan is None:
            return ""
        unread = "、".join(f"「{scene.SPOTS[spot][0]}」" for spot in plan.unread())
        if not plan.lacks:
            left = "未能识别图鉴中缺少的鱼种，"
        elif self._dex_full and unread:
            left = f"{unread}的图鉴未能识别，其他钓场的图鉴均已集齐，"
        elif self._dex_full:
            left = "图鉴已补齐，" if plan.new else "图鉴已全部集齐，"
        else:
            left = f"图鉴还缺 {len(plan.left())} 种"
            left += f"{f'（{unread}未识别，未计入统计）' if unread else ''}，"
        new = (
            f"新增 {len(plan.new)} 种（{'、'.join(fish.name for fish in plan.new)}），"
            if plan.new
            else ""
        )
        return new + left

    def _dex_info(self) -> None:
        """What is missing, for the page."""
        left = self._dex.left()
        self.info_set("图鉴还缺", len(left))
        self.info_set("图鉴缺的鱼", "、".join(fish.name for fish in left))

    def _look_at_card(self, frame) -> None:
        """The result card is up: is it a fish the 图鉴 lacked?  Read before
        the card is closed; nothing is read without 自动补图鉴."""
        plan = self._dex
        if plan is None or not plan.left():
            return
        self.info_set("当前阶段", "看钓到什么鱼")
        end_at = monotonic() + CARD_READ_SECONDS  # 自己等：结果卡从中间放大出来，太早看字和图都还小
        while True:
            texts = [box.name for box in self._boxes(frame, species.NAME_ROI, "钓到的鱼")]
            fish = species.by_name(texts) or species.by_picture(frame, self._dex_spot)
            if fish is not None:
                if plan.caught(fish):
                    self._dex_look_at = (  # 自己等：长时间没有新鱼种时切换钓场
                        monotonic() + dex.DRY_SECONDS
                    )
                    self.log_info(f"{LABEL}：图鉴新增「{fish.name}」，还缺 {len(plan.left())} 种。")
                    self._dex_info()
                return
            if monotonic() >= end_at:
                break
            self.sleep(CARD_READ_GAP)
            frame = self.next_frame()
        self.cards_untold += 1
        self._dex_doubt = True
        self.log_warning(f"{LABEL}：未识别鱼种（{' '.join(texts) or '无文字'}），正在复核图鉴。")

    def _dex_turn(self) -> bool:
        """Between two fish: off to the next spot when this one has nothing
        more to give; False when that went wrong."""
        plan, here = self._dex, self._dex_spot
        self._dex_now = dex.time_of_day(self.next_frame()) or self._dex_now
        spot = plan.next_spot(here, self._dex_now)
        due = self._dex_look_at is not None and monotonic() >= self._dex_look_at
        # A spot that was not read is looked at again before calling it done.
        look_again = spot is None and plan.lacks and plan.unread() and (due or not plan.left())
        if not self._dex_doubt and not look_again:
            if spot is None and (plan.lacks or not due):
                # Else what is left is in spots not unlocked: fish on here.
                self._dex_full = bool(plan.lacks) and not plan.left()
                return True
            if spot == here and not due:
                return True
        if due and not self._dex_doubt and not look_again and here is not None:
            plan.ran_dry(here)
            self.log_info(
                f"{LABEL}：在「{scene.SPOTS[here][0]}」"
                f"{dex.DRY_SECONDS / 60:.0f} 分钟未发现新鱼种，切换钓场。"
            )
        return self._dex_from_scene()

    def _dex_from_scene(self) -> bool:
        """On the boat: open the map, see what is missing, and sail to the
        spot for it (or back to the boat when that is this one)."""
        if self._settle_reeled_in() != "idle":
            return False

        def read():
            spot = self._scene_spot(self.next_frame())
            return None if spot is None else spot + 1  # 烟波湖 is 0

        here = self._until(read, 1.0, step=0.2)
        if here is not None:
            self._dex_spot = here - 1
        return self._change_spot() and self.sail(from_map=True, moved=True)

    def _dex_choose(self, moved: bool) -> bool:
        """On the map: read what is missing and pick the spot to fish at
        (_dex_spot; _dex_full when there is nothing to go for)."""
        here = self._dex_spot
        if self._dex is None:
            self._dex = dex.Plan()
        plan = self._dex
        first = not moved or not plan.lacks
        if first:
            self._read_spots(range(len(scene.SPOTS)))
        elif here is not None and self._panel_spot() == here:
            self._read_spot(here)  # what the cards said, against the game's own list
        if plan.lacks and plan.unread() and (first or plan.next_spot(here, self._dex_now) is None):
            self._read_spots(plan.unread())  # once more: unread is not "nothing missing"
        self._dex_doubt = False
        self._dex_look_at = monotonic() + dex.DRY_SECONDS  # 自己等：多久没有新鱼就换个钓场
        self._dex_info()
        self._tell_locked()
        self._dex_now = dex.time_of_day(self.next_frame(), dex.MAP_DIAL) or self._dex_now
        spot = plan.next_spot(here, self._dex_now)
        if spot is None:
            if plan.lacks and not plan.left():
                self._dex_full = True
                if not plan.unread():
                    self.log_info(f"{LABEL}：图鉴已全部集齐。")
                return True
            spot = here if here is not None else self._wanted_spot() or 0
            why = "缺少的鱼种都在暂时无法前往的钓场" if plan.lacks else "未能识别图鉴中缺少的鱼种"
            self.log_warning(f"{LABEL}：{why}，继续在「{scene.SPOTS[spot][0]}」钓鱼。")
        else:
            names = "、".join(fish.name for fish in plan.left({spot}))
            self.log_info(
                f"{LABEL}：图鉴还缺 {len(plan.left())} 种，「{scene.SPOTS[spot][0]}」：{names}。"
            )
        self._dex_spot = spot
        self.info_set("图鉴钓场", scene.SPOTS[spot][0])  # the page shows its picture
        return True

    def _dex_refuse(self, spot: int | None) -> None:
        """Getting there went wrong: twice, and the plan leaves it out."""
        if self._dex is not None and spot is not None:
            self._dex.refused[spot] = self._dex.refused.get(spot, 0) + 1

    def _tell_locked(self) -> None:
        """A spot not unlocked that has missing fish: said once, with a
        notification (Leo 2026-12-23 「但要發提醒」); it is never bought."""
        plan = self._dex
        spots = [spot for spot in sorted(plan.shut - plan.told) if plan.lacks.get(spot)]
        if not spots:
            return
        plan.told.update(spots)
        names = "、".join(
            f"「{scene.SPOTS[spot][0]}」（缺 {len(plan.lacks[spot])} 种）" for spot in spots
        )
        message = f"{names}尚未解锁，继续在已解锁的钓场钓鱼。请在游戏中解锁后重新启动任务。"
        self.log_warning(f"{LABEL}：{message}")
        self.notification(message, title=LABEL, tray=True)

    def _read_spots(self, spots) -> bool:
        """The panels of ``spots``, one after the other."""
        self.info_set("当前阶段", "检查图鉴缺少的鱼种")
        self.sleep(scene.MAP_OPEN_SETTLE_SECONDS)
        for _drag in range(scene.MAP_DRAGS):
            if not self._drag_reference(*scene.MAP_DRAG):
                return False
        for spot in spots:
            state = self._show_panel(spot)
            if state is None:
                self.log_warning(
                    f"{LABEL}：选择「{scene.SPOTS[spot][0]}」后右侧面板未更新，暂时跳过该钓场。"
                )
                continue
            (self._dex.shut.add if state == "locked" else self._dex.shut.discard)(spot)
            self._read_spot(spot)
        return True

    def _read_spot(self, spot: int) -> bool:
        """The panel shows ``spot``: its missing fish, the same on two looks."""
        last = []

        def look():
            last.append(dex.missing(self.next_frame(), spot))
            return len(last) > 1 and last[-1] is not None and last[-1] == last[-2]

        if not self._until(look, PIN_SEEN_SECONDS, step=0.1):
            self.log_warning(
                f"{LABEL}：未能识别「{scene.SPOTS[spot][0]}」的鱼种，暂不计入缺失统计。"
            )
            return False
        self._dex.set_spot(spot, last[-1])
        return True

    def _show_panel(
        self, spot: int
    ) -> str | None:  # 会补点：点了钓场看右侧换过去没有，不对就上下挪一点再点
        """Click the spot's pin: "open", "locked", or None when the panel did
        not turn to it.  A locked spot shows no name: its panel is told from
        a locked one before it by the picture having changed."""
        x, y = scene.SPOTS[spot][2]
        left, top, width, height = scene.MAP_PANEL_PICTURE

        def words():
            return self._words(self.next_frame(), scene.MAP_PANEL_ROI, "地图右侧钓场名")

        def picture():
            frame = self.next_frame()
            sx, sy = frame.shape[1] / 1920, frame.shape[0] / 1080
            return frame[
                round(top * sy) : round((top + height) * sy),
                round(left * sx) : round((left + width) * sx),
            ].astype(float)

        def locked(text):
            return self._has(text, dex.LOCKED_WORDS) or scene.permit_button(
                box.name for box in self._boxes(self.next_frame(), scene.SAIL_ROI, "出航")
            )

        before = picture() if locked(words()) else None

        def turned():
            text = words()
            if scene.spot_of(text) == spot:
                return "open"
            if locked(text) and (before is None or abs(picture() - before).mean() > PANEL_CHANGED):
                return "locked"
            return None

        for dy in PIN_NUDGES:
            self._click_reference(x, y + dy)  # 不用确认：下一行看右侧面板换过去没有
            state = self._until(turned, PIN_SEEN_SECONDS, step=0.2)
            if state:
                return state
        return None

    def _time_is_up(self) -> bool:
        if stop_mode(self.config.get(STOP_KEY)) == STOP_COUNT and self.rounds >= fish_count(
            self.config.get(COUNT_KEY, DEFAULT_COUNT)
        ):
            return True
        until = getattr(self, "_fish_until", None)
        return until is not None and monotonic() >= until

    def _say_until(self) -> None:
        """The clock time the hours end, for the page."""
        if self._fish_until is None:
            self.info.pop("收竿", None)
            return
        left = max(0.0, self._fish_until - monotonic())
        self.info_set("收竿", (datetime.now() + timedelta(seconds=left)).strftime("%H:%M"))

    def _sail_left(self) -> float | None:
        """Seconds of this sail left: from the run's own clock (set when it
        sailed out), else read once off the top left; None when unknown."""
        if (
            self._sail_until is None
            and self._sail_reads < SAIL_READ_TRIES
            and self.in_fishing_scene(self.next_frame())
        ):
            self._sail_reads += 1
            left = scene.minutes_left(
                self._words(self.next_frame(), scene.TIME_LEFT_ROI, "出航剩余时间")
            )
            if left is not None:
                # Shown in whole minutes: the worst case of the shown one.
                self._sail_until = (  # 自己等：出航到期前回码头
                    monotonic() + left * 60
                )
                self.log_info(f"{LABEL}：出航剩余 {left} 分钟，到期前将返回码头重新出航。")
            elif self._sail_reads >= SAIL_READ_TRIES:
                self.log_info(
                    f"{LABEL}：未识别到出航剩余时间，继续钓鱼。遇到异常时尝试返回主页重新进入。"
                )
        return None if self._sail_until is None else self._sail_until - monotonic()

    def _renew_sail_if_ending(self) -> bool:
        """With SAIL_RENEW_MINUTES or less of the sail left, home and out
        again (same spot); False only when that failed."""
        left = self._sail_left()
        if left is None or left > SAIL_RENEW_MINUTES * 60:
            return True
        self.log_info(f"{LABEL}：出航剩余 {max(0, left) / 60:.0f} 分钟，重新出航至当前钓场。")
        self._remember_spot()
        self.sail_renewals += 1
        if not (self.leave_to_home() and self.enter_fishing()):
            return False
        self.log_info(f"{LABEL}：已重新出航，继续钓鱼。")
        return True

    def _remember_spot(self) -> None:
        """With 「不换」, the spot the boat is on, for going back to it after
        a trip home (from the 码头 the map would pick 烟波湖)."""
        if self._spot_name() in ("", NO_SPOT):
            spot = self._scene_spot(self.next_frame())
            if spot is not None:
                self._stay_spot = spot

    def _recover(self, why: str, attempt: int) -> bool:
        """Back to 主页 (the boat's own way first, else the general
        recovery) and into the fishing scene again; True when fishing can go
        on."""
        self.recoveries += 1
        self._recovery_saw_title = False
        self._remember_spot()
        self.info_set("当前阶段", "返回主页后重新进入钓场")
        self.log_warning(
            f"{LABEL}：{why}，将从主页重新进入钓场（第 {attempt}/{RECOVER_MAX} 次）。"
        )
        home = self.leave_to_home() or self._recover_home()
        if not home:
            self.log_warning(f"{LABEL}：未能返回主页。")
            return False
        if not self.enter_fishing():
            return False
        self._place_due = False
        self.log_info(f"{LABEL}：已重新进入钓场，继续钓鱼。")
        return True

    # ---- the title screen: wait for the auto-login, then go on ----------

    @staticmethod
    def _login_task(executor):
        try:
            from src.tasks.trigger.AutoLoginTask import AutoLoginTask
        except ImportError:  # pragma: no cover
            return None
        return executor.get_task_by_class(AutoLoginTask)

    def _title_hands_to_login(self) -> bool:
        """The way home met the title screen and the auto-login took it over
        (recovery rearmed it): the login will go on, this run waits for it."""
        if not getattr(self, "_recovery_saw_title", False):
            return False
        login = self._login_task(self.executor)
        return (
            login is not None
            and bool(getattr(login, "_enabled", False))
            and not bool(getattr(login, "_finished", False))
        )

    def _wait_for_login(self, keep_counts: bool) -> bool:
        """On the title screen with the auto-login taking over: end this run
        and let the login start it again when the game is home (True).

        4K 12-19: started on TOUCH TO START, recovery handed the screen to
        the auto-login and fishing ended (「自己回主页也没成功」); the login
        went in a second later and nothing fished.  一键日常 has waited this
        way since 2026-10 (DailyBatchTask._start_after_login)."""
        if not self._title_hands_to_login():
            return False
        resumes = int(getattr(self, "_login_resumes", 0) or 0)
        if resumes >= LOGIN_RESUMES_MAX:
            self._stop(f"游戏再次回到标题画面，已恢复 {resumes} 次，本次停止钓鱼")
            return False
        if not login_resume.wait(self, self._login_task(self.executor)):
            return False
        self._login_resumes = resumes + 1
        self._carry_counts = (
            (self.rounds, self.caught, self.escaped, self.unread) if keep_counts else None
        )
        message = f"{LABEL}：游戏停留在标题画面，等待自动登录完成后继续钓鱼。"
        self.info_set("状态", message)
        self.log_warning(message)
        return True

    @classmethod
    def release_after_login(cls, executor) -> bool:
        """The auto-login is home: start the run that waited for it again."""
        task = executor.get_task_by_class(cls)
        if not login_resume.release(task, executor):
            return False
        task.log_info(f"{LABEL}：自动登录完成，继续钓鱼。")
        return True

    def cancel_resume(self) -> None:
        """A start by the player (or 停止 while it waits): no carried counts,
        the count of title-screen waits begins again."""
        login_resume.cancel(self)
        self._carry_counts = None
        self._login_resumes = 0

    def _enter_with_retry(self) -> bool:
        """enter_fishing, tried again from where it stopped while that is a
        place it starts from (4K 12-19: the map closed during the spot pick →
        stopped after 10 s, no second try)."""
        for attempt in range(1, ENTER_TRIES + 1):
            if self.enter_fishing():
                return True
            if attempt == ENTER_TRIES or self._title_hands_to_login() or not self._entry_place():
                return False
            self.log_warning(f"{LABEL}：重试进入钓场（{attempt + 1}/{ENTER_TRIES}）。")
        return False

    def _entry_place(self) -> bool:
        """The game shows a place enter_fishing starts from."""
        frame = self.next_frame()
        if self.in_fishing_scene(frame):
            return True
        title = self._title(frame)
        if self._has(title, scene.MAP_TITLE) or self._at_dock(frame, title):
            return True
        return bool(
            self._wait_for_home_confirmation(f"{LABEL}重试前主页确认", timeout=2.0)
        )  # 有备案：不是这几个地方就照旧停下说明

    def _home_from_elsewhere(self) -> bool:
        """Started on another page (角色、背包、商城…): the general way home
        first (4K 12-19: it stopped with 「请先回主页」 instead)."""
        self.log_info(f"{LABEL}：未识别到钓场、码头或主页，正在尝试返回主页。")
        if not self._recover_home():
            return False
        return bool(
            self._wait_for_home_confirmation(f"{LABEL}回主页后确认", timeout=5.0)
        )  # 有备案：回不到就照旧停下说明

    def _recover_home(self) -> bool:
        from src.tasks import recovery

        return bool(recovery.recover_to_home(self))

    def _stop(self, why: str) -> bool:
        message = f"{LABEL}：{why}（已钓 {self.rounds} 次，钓到 {self.caught} 条）"
        # failure_reason reads it: without it 当前阶段 got 「失败：原因没有记录到」
        # (live 2K a1fde42, the 状态 line held the reason all along).
        self._why = why
        self.info_set("状态", message)
        self.log_warning(message)
        return False

    # ---- one fish -----------------------------------------------------

    def settle_idle(self) -> str:
        """Bring the scene to idle: close a result card, play a minigame
        left running.  "idle", "line_out" (a stuck charge was let go: the
        line may be out now), or "not_idle"."""
        end_at = monotonic() + IDLE_WAIT_SECONDS  # 自己等：结果卡淡出、银币栏滑进来要一两秒
        blank_since = monotonic()
        card_closed = False
        ring = _RingWatch()
        while True:
            frame = self.next_frame()
            now = monotonic()
            if ring.add(self._charge_lit(frame), now):
                # Releasing the charge casts the line.
                return "line_out" if self._release_charge() else "not_idle"
            if fish_bar.read_bar(frame).valid or scene.timer_shown(frame):
                # A fish already on the line (a run started mid-minigame).
                self.info_set("当前阶段", "继续拉竿（任务启动时已在拉竿）")
                self.play_minigame()
                self.close_result()
                blank_since = monotonic()
            elif self.result_card(frame):
                if self.close_result() == "caught" and not card_closed:
                    card_closed = True
                    end_at = monotonic() + IDLE_WAIT_SECONDS  # 自己等：结果卡关闭后再等一次银币栏
                blank_since = monotonic()
            elif self.idle(frame):
                if self.game_auto_on(frame):
                    # The coin pill shows under the game's own 自动钓鱼 too.
                    self.end_game_auto()
                    blank_since = monotonic()
                    continue
                # The HUD is still sliding in: a cast now is lost.
                self.sleep(scene.IDLE_SETTLE_SECONDS)
                if self.idle(self.next_frame()):
                    self._hud_gone = False
                    return "idle"
                blank_since = monotonic()
            elif now - blank_since >= STUCK_CHARGE_SECONDS and self.game_auto_on(frame):
                # Live 2K T3: the game's own 自动钓鱼 (F5) hides the coin pill.
                self.end_game_auto()
                end_at = monotonic() + IDLE_WAIT_SECONDS  # 自己等：关掉自动钓鱼后重新等待机
                blank_since = monotonic()
            elif (
                now - blank_since >= STUCK_CHARGE_SECONDS
                and self.close_server_notice(frame) is not None
            ):
                end_at = monotonic() + IDLE_WAIT_SECONDS  # 自己等：关掉服务器提示后重新等待机
                blank_since = monotonic()
            elif self._hud_gone and now - blank_since >= NOTICE_HUD_SECONDS:
                # After a server notice the boat stayed without its HUD (2K
                # 12-14 13:37): no line is out, the way on is 返回码头 by Esc.
                self.log_info(f"{LABEL}：关闭服务器提示后仍未显示船上操作按钮，返回码头重新出航。")
                return "not_idle"
            elif now - blank_since >= STUCK_CHARGE_SECONDS:
                # No HUD, no card, no bar and no charge ring: the line is
                # out (a run started while waiting for a bite).  Nothing is
                # pressed: a press now would reel in an empty line.
                self.log_info(
                    f"{LABEL}：未检测到待机界面、结果卡或蓄力提示，按已抛竿处理，等待上钩。"
                )
                return "line_out"
            if now >= end_at:
                return "not_idle"
            self.sleep(0.2)

    def cast(self) -> str:
        """仅在确认抛竿后等待上钩，转场期间等待船上界面恢复。"""
        attempt = quick = turns = 0
        edge = _EdgeWalk(self._edge_way)
        told_off_edge = lit_unreliable = False
        turning = False
        started = monotonic()
        if self._time_is_up():
            return "time_up"
        if self._cast_button_told and not self._until(
            lambda: self._time_is_up() or self.cast_lit(self.next_frame()),
            CAST_DIM_SECONDS,
            step=0.1,
        ):
            frame = self.next_frame()
            if (
                frame is not None
                and not self._screen_black(frame)
                and self.idle(frame)
                and not self.cast_refused(frame)
            ):
                self._walk_to_edge(edge, started)  # 不用确认：移动后依照抛竿提示复核位置

        while monotonic() - started < CAST_PATIENCE_SECONDS:  # 自己等：转场与找船边共用一次抛竿时限
            if self._time_is_up():
                return "time_up"
            frame = self.next_frame()
            if frame is None:
                self.sleep(0.1)
                continue
            if turning or self._screen_black(frame) or self.cast_refused(frame) == "turn":
                if turns >= TURNS_MAX or not self._wait_for_turn(started):
                    break
                turns += 1
                # 转场后角色会回到船中央，移动记录从新位置重新计算。
                edge = _EdgeWalk(self._edge_way)
                turning = told_off_edge = lit_unreliable = False
                continue
            if self._time_is_up():
                return "time_up"
            lit = self.cast_lit(frame)
            self.info_set(
                "当前阶段", "抛竿" if not attempt + quick else f"抛竿（第{attempt + quick + 1}次）"
            )
            hold = random.uniform(
                *(CAST_HOLD_RANGE if not attempt + quick else CAST_HOLD_AGAIN_RANGE)
            )
            self.cast_holds.append(hold)
            self._press_button(hold)  # 不用确认：下面看银币栏有没有收起来，没收就再抛
            # A quick retry only while some are left; then the old full wait
            # (a game slower to take casts still gets CAST_TRIES of them).
            pressed_at = monotonic() if quick < CAST_QUICK_TRIES else float("inf")

            def went_out():
                # Live 2K 12-10: with the bag full the cast does nothing and
                # 「背包已满，请清理背包。」 shows top middle for ~2 s only
                # (gone by the old one look after 2.5 s): look for it all along.
                frame = self.next_frame()
                if frame is None:
                    return None
                if self._screen_black(frame):
                    return "turn"
                if self._charge_lit(frame):
                    return "cast"
                # 银币栏可能漏读，同一帧出现的拒绝提示优先于“已抛竿”。
                idle = self.idle(frame)
                refused = self.cast_refused(frame)
                if refused or not idle:
                    return refused or "cast"
                if monotonic() - pressed_at >= CAST_RETRY_SECONDS:
                    return "ignored"
                return None

            seen = self._until(went_out, CAST_SEEN_SECONDS, step=0.1)
            if seen == "turn":
                turning = True
                continue
            if seen == "off_edge":
                told_off_edge = True
                lit_unreliable = lit_unreliable or lit
            elif seen in (None, "ignored"):
                frame = self.next_frame()
                if frame is not None and not self._screen_black(frame) and self.idle(frame):
                    if lit and monotonic() - started >= CAST_LIT_SECONDS:
                        lit_unreliable = True
                    if lit_unreliable or not self.cast_lit(frame):
                        seen = "off_edge"
            if seen == "ignored":
                quick += 1
                self.casts_ignored += 1
                self.log_info(f"{LABEL}：抛竿后 {CAST_RETRY_SECONDS:.1f} 秒仍在待机，重新抛竿。")
                continue
            if seen == "off_edge":
                if self._walk_to_edge(edge, started, whole=lit_unreliable):
                    continue
                break
            if seen:
                if seen == "cast":
                    self._cast_button_told = lit
                if edge.walked:  # a full bag is only said at the edge too
                    self._edge_way = edge.way()
                    self.log_info(f"{LABEL}：已到达船边，可以抛竿。")
                return seen
            attempt += 1
            frame = self.next_frame()
            if frame is not None and self.result_card(frame):
                self.close_result()
            self.log_info(f"{LABEL}：抛竿后仍处于待机状态，正在重新抛竿。")
        if self._time_is_up():
            return "time_up"
        if told_off_edge:
            return "off_edge"
        problem_report.note_give_up(self, self.next_frame())
        return "cast_lost"

    def _wait_for_turn(self, started: float) -> bool:
        """倒计时和黑屏时不送出按键，只有待机界面恢复后才允许抛竿。"""
        self.info_set("当前阶段", "等待昼夜切换")
        self.log_info(f"{LABEL}：正在切换昼夜，等待钓场画面恢复后再抛竿。")

        def back():
            if self._time_is_up():
                return True
            frame = self.next_frame()
            return (
                frame is not None
                and not self._screen_black(frame)
                and self.idle(frame)
                and self.cast_refused(frame) != "turn"
            )

        remaining = CAST_PATIENCE_SECONDS - (monotonic() - started)
        if not self._until(back, min(remaining, TURN_SECONDS), step=0.3) or self._time_is_up():
            return False
        self.sleep(scene.IDLE_SETTLE_SECONDS)
        return True

    def _walk_to_edge(self, edge: "_EdgeWalk", started: float, whole: bool = False) -> bool:
        """强光使按钮一直亮起时，等待从暗到亮的变化或走完整段再试。"""
        self.info_set("当前阶段", "走到船边")
        if not edge.walked:
            self.log_info(f"{LABEL}：当前位置无法抛竿，正在向船边移动。")
        while True:  # 自己等：最多 EDGE_ROUNDS 轮四个方向，每步 0.4 秒
            frame = self.next_frame()
            if self._time_is_up() or monotonic() - started >= CAST_PATIENCE_SECONDS:
                return False
            if frame is None or self._screen_black(frame) or self.cast_refused(frame) == "turn":
                return True  # 交回抛竿循环等画面恢复，不继续走动。
            step = edge.next()
            if step is None:
                self.log_warning(f"{LABEL}：已尝试向四个方向移动，当前位置仍无法抛竿。")
                return False
            key, steps, last = step
            if not self.hold_key(key, steps * EDGE_STEP_SECONDS):
                return False
            lit = bool(
                self._until(
                    lambda: self._time_is_up() or self.cast_lit(self.next_frame()),
                    EDGE_LIT_SECONDS,
                    step=0.1,
                )
            )
            whole = whole and lit
            if last or (lit and not whole):
                break

        def ready():
            if self._time_is_up():
                return True
            frame = self.next_frame()
            return frame is not None and self.idle(frame) and self.cast_refused(frame) is None

        self._until(ready, EDGE_TOAST_SECONDS)
        return True

    def wait_bite(self, fresh_cast: bool = True) -> str:
        """ "bite", "recast" (the line is not out after all) or "no_bite".

        fresh_cast: the wait starts at our own cast press, so a 「!」 shape
        seen while the line flies is scenery.  A line found already out (or
        cast by a stuck charge let go) may have its real bite up at once."""
        self.info_set("当前阶段", "等鱼上钩")
        started = monotonic()
        check_at = started + BITE_CHECK_SECONDS
        marks = 0
        scenery: list = []
        seen_at: dict = {}  # a scenery 「!」 → when it was last there
        late = _LateBite()
        watch_scenery = fresh_cast
        ring = _RingWatch()
        while True:  # 自己等：鱼上钩前浮标一直在动，是游戏在跑不是卡住，最多 BITE_MAX_SECONDS
            frame = self.next_frame()
            now = monotonic()
            if ring.add(self._charge_lit(frame), now):
                # Live 天空島 a22e8c3: the cast's Space stuck as held; a tap
                # did not let it go and the run waited 40 s for a bite.
                if not self._release_charge():
                    return "recast"
                started = monotonic()
                check_at = started + BITE_CHECK_SECONDS
                marks = 0
                scenery = []
                seen_at = {}
                late = _LateBite()
                watch_scenery = False
                ring = _RingWatch()
                self.info_set("当前阶段", "等鱼上钩")
                continue
            # Live 深渊岔口: white sea birds read as the 「!」 ~1 s after the
            # cast (a real bite took 2.7-4 s): two looks in a row, not early.
            # YES-BD2 #167 (浅岸): a 「!」-like shape sat in the box the whole
            # wait and every cast was pressed at 1.6 s.  What shows while the
            # line is still flying is scenery: a bite is a NEW 「!」 beside it.
            waited = now - started
            shapes = scene.bite_marks(frame)
            for old in scenery:
                if any(scene.same_mark(shape, old) for shape in shapes):
                    seen_at[old] = now
            if watch_scenery and waited < BITE_SCENERY_SECONDS:
                for shape in shapes:
                    if not any(scene.same_mark(shape, old) for old in scenery):
                        scenery.append(shape)
                        seen_at[shape] = now
                marks = 0
            else:
                if waited >= BITE_LATE_SECONDS:
                    scenery = [old for old in scenery if now - seen_at[old] < BITE_SCENERY_GONE]
                new = [
                    shape
                    for shape in shapes
                    if not any(scene.same_mark(shape, old) for old in scenery)
                ]
                came = late.look(frame, now) and waited >= BITE_LATE_SECONDS
                marks = marks + 1 if (new or came) and waited >= BITE_EARLIEST_SECONDS else 0
            # Live 2K round 7 (V1b f14): a 「!」 read 1.83 s after the cast
            # (69 real bites: 2.89-4.95 s) was pressed and the fish lost.
            # That early, one more look.
            if marks >= (BITE_LOOKS_EARLY if now - started < BITE_EARLY_SECONDS else BITE_LOOKS):
                if waited >= BITE_LATE_SECONDS:
                    how = "识别到「!」" if new else "角色上方出现新的亮条"
                    self.info_set("上钩", f"{waited:.1f} 秒后检测到上钩提示（{how}）")
                    self.log_info(f"{LABEL}：抛竿后 {waited:.1f} 秒后检测到上钩提示（{how}）。")
                elif scenery:
                    self.info_set(
                        "上钩",
                        f"{now - started:.1f} 秒（已排除 {len(scenery)} 处与「!」相似的景物）",
                    )
                return "bite"
            if now - started > BITE_MAX_SECONDS:
                # The look most like a 「!」, not the boat after going home, so
                # that a 回报 shows what the wait could not read.
                problem_report.note_give_up(self, late.best if late.best is not None else frame)
                return "no_bite"
            if now >= check_at:
                check_at = now + BITE_CHECK_SECONDS
                if self.result_card(frame) or self.idle(frame):
                    self.log_info(
                        f"{LABEL}：等待上钩时已回到结果卡或待机界面，正在重新抛竿。"
                    )
                    return "recast"
                if self.game_auto_on(frame):
                    self.end_game_auto()
                    return "recast"

    def _release_charge(self) -> bool:  # 会补点：放不掉就按久一点再放，最后点蓄力按钮
        """Let a stuck cast charge go (that casts the line) and see the ring
        stay dark.  Live: one 0.03 s Space tap did not always do it."""
        self.info_set("当前阶段", "放开卡住的蓄力")
        self.log_info(f"{LABEL}：右下角持续显示蓄力圈，尝试结束抛竿蓄力。")
        for attempt, hold in enumerate(CHARGE_RELEASE_HOLDS):
            if hold:
                self._press_button(hold)  # 不用确认：下一行看蓄力圈有没有停
            else:
                x, y = scene.CAST_POINT
                self._click_reference(x, y)  # 不用确认：下一行看蓄力圈有没有停
            if self._charge_gone():
                if attempt:
                    self.log_info(f"{LABEL}：第 {attempt + 1} 次尝试后已结束蓄力。")
                return True
        self._ring_is_scenery = True
        self.log_warning(
            f"{LABEL}：尝试 {len(CHARGE_RELEASE_HOLDS)} 次后蓄力提示仍在，"
            "可能是背景干扰，本轮不再根据该提示收竿。"
        )
        return False

    def _charge_lit(self, frame) -> bool:
        return not self._ring_is_scenery and scene.charge_ring(frame)

    def _charge_gone(self) -> bool:
        """No charge ring for CHARGE_GONE_SECONDS (it runs through empty for
        a few frames each cycle, so one dark look proves nothing)."""
        end_at = (  # 自己等：蓄力圈间歇消失，需持续观察
            monotonic() + CHARGE_GONE_SECONDS
        )
        while True:
            if scene.charge_ring(self.next_frame()):
                return False
            if monotonic() >= end_at:
                return True

    def fish_once(self) -> str:
        """One cast: "caught", "escaped", or what went wrong."""
        for _recast in range(CAST_TRIES):
            state = self.settle_idle()
            fresh_cast = False
            if state == "line_out":
                state = "cast"
            elif state != "idle":
                return state
            else:
                if (
                    getattr(self, "_stay_spot", None) is None
                    and getattr(self, "_spot_looks", 0) < SPOT_LOOKS
                ):
                    # 4K 12-19: read only at the recovery, the spot was
                    # already covered (bag open) → 「不换」 sailed to 烟波湖.
                    self._spot_looks = getattr(self, "_spot_looks", 0) + 1
                    self._remember_spot()
                if self._rod_due and self.upgrade_rod():
                    state = self.settle_idle()
                    if state == "not_idle":
                        return state
                if self._restock_due and self.restock_bait():
                    state = self.settle_idle()
                    if state == "not_idle":
                        return state
                if self._bait_due() and self.use_bait():
                    state = self.settle_idle()
                    if state == "not_idle":
                        return state
                fresh_cast = state != "line_out"
                state = "cast" if state == "line_out" else self.cast()
            if state != "cast":
                return state
            state = self.wait_bite(fresh_cast)
            if state == "bite":
                break
            if state == "no_bite":
                return state
        else:
            return "cast_lost"
        self._press_button()  # 不用确认：play_minigame 等进度条出现，没出现就算这一竿没拉到
        self.info_set("当前阶段", "拉竿")
        for _back in range(3):
            played = self.play_minigame()
            if played == "no_bar":
                return "no_bar"
            result = self.close_result()
            if result != "bar_back":
                return result
            self.log_info(f"{LABEL}：再次检测到进度条，继续拉竿。")
        return "no_result"

    def play_minigame(self) -> str:
        """Press on the bar until it is gone: "ended", "timeout" or "no_bar"."""
        speed = planner.Speed()
        timing = self.timing
        hit_yet = False  # until this fish's first HIT the game takes presses later
        missed_first = 0  # presses before the first HIT that did not freeze the bar

        def delay() -> float:
            if hit_yet:
                return timing.delay
            extra = timing.first_extra
            if missed_first % 2:
                # Missed with it: try the other way once (a PC whose first
                # press is not late would otherwise never hit to learn that).
                extra = 0.0 if extra >= planner.FIRST_HIT_EXTRA / 2 else planner.FIRST_HIT_EXTRA
            return timing.delay + extra

        started = monotonic()
        self._last_press_at = self._ready_at = self._last_zone_press_at = None
        gaps_before = len(self.press_gaps)
        self._runs_before = len(self.run_waits)
        seen = False
        last_seen = started
        last_look = 0.03
        ice_after = started
        ice_seen = None  # (x, first seen, last seen) of an ice not tapped yet
        # 游标看不到: followed from its last sight (planner.Ghost).
        ghost = planner.Ghost()
        held = planner.Held()
        passed = set()  # yellows the cursor went through unpressed (logged once)
        yellows = planner.YellowMemory()
        lap_yellows = planner.LapYellows()
        walls = planner.WallMemory()
        thrown = None  # the speed a hit threw the cursor back with (kept while hidden)
        kept = None  # a short plan from the last sight (planner.KeptPlan)
        bar_from = None  # when the bar was first seen
        red_phase = planner.RedPhase()  # 芙拉薇亞's red phases from the rim, once her 龍捲風 shows
        self.shock.start_fight()
        mouths = planner.MouthMemory()  # 大嘴: confirmed over 0.15 s, held through a cover
        inked = planner.InkMemory()  # 墨汁: zones carried on under a blot
        model = planner.LapModel()  # 芙拉薇亞: the cursor worked out from each lap's start
        pending_hit = None  # 等待判定的按键、计时和布局
        grown = planner.GrownBlue()
        lap = planner.LapClock()  # the game's 2 s lap clock: from a press, or a lap it ended itself
        # 大鱼: the fish on the line above the bar = distance left.
        pace = planner.Pace(started)
        hurried = False
        hidden_before = None  # the last look with zones but no cursor
        looked_at = started
        # The capture can hand back the frame it had (planner.same_frame).
        before = None
        before_at = started
        seen_reading = None  # the last reading with the cursor in it
        gaps = []  # the last few looks' lengths
        while (
            monotonic() - started < MINIGAME_MAX_SECONDS
        ):  # 自己等：拉竿小游戏逐帧看，最多 MINIGAME_MAX_SECONDS
            look_start = monotonic()
            frame = self.next_frame()
            got = monotonic()
            reading = inked.update(fish_bar.read_bar(frame), got)
            mouths.see(
                reading, got
            )  # every frame: a mouth stands still, the planner's looks come in bursts
            timer = scene.timer_shown(frame)
            if pending_hit is not None and (reading.blue or reading.yellow):
                if planner.layout_jumped(pending_hit[2], reading):
                    pending_hit = None  # a new lap: it was a hit
                elif got - pending_hit[0] > PENDING_HIT_SECONDS:
                    # No new lap: a MISS, the lap clock runs on from before.
                    self._last_zone_press_at = pending_hit[1]
                    pending_hit = None
            if red_phase.armed:
                reading = grown.update(reading, got)
            restarts = lap.restarts
            lap.see(reading, got, self._last_zone_press_at)
            if red_phase.armed and model.young(got):
                pass  # seen on its way right since: this lap has begun already
            elif lap.restarts != restarts:
                # A FAIL: the next lap starts from the left end now.
                model.start(
                    planner.lap_from(reading.cursor, got, self._last_zone_press_at),
                    speed.colour_speed() or ghost.speed,
                )
            elif red_phase.armed:
                dock = lap.last_dock(got, self._last_zone_press_at)
                if (
                    dock is not None
                    and model.t < dock - planner.DOCK_SEEN_EARLY
                    and got - dock < planner.DOCK_LAP
                ):
                    model.start(
                        dock, speed.colour_speed() or ghost.speed
                    )  # a FAIL under ink, worked out
            if lap.restarts != restarts and timer:
                # (Not as the bar folds away at the fish's end: 2K s54 33 of 50.)
                self.log_info(f"{LABEL}：新一轮开始，重新计时（{planner.LAP_AFTER_DOCK} 秒）。")
            if red_phase.armed:
                # (After lap.see: it goes by the zones read.)
                key_at = self._last_zone_press_at
                if lap.restarts != restarts or (
                    key_at is not None and got - key_at < planner.LAP_RESTART_AFTER_HIT
                ):
                    lap_yellows.clear()
                else:
                    reading = lap_yellows.update(reading, got)
            if bar_from is None and (timer or reading.valid):
                bar_from = got  # the fight's clock (電擊 every 4.035 s from 3.08 s)
            if timer:
                # The countdown ring: the minigame is on, cursor seen or not
                # (a shell, the ice, a mouth can hide it; live 冰霜海峡).
                seen = True
                last_seen = got
                # 芙拉薇亞 has no 冰凍 (her skills: 龍捲, 咬人, 噴墨汁): on her
                # a hit's blue-white splash held 0.44 s in one place (2K
                # s41-s52: 18 ice tap runs, 17 of them 0.6-1.2 s after a
                # HIT/CRIT, ~24 MISS, s52 f55/f58 6-6.5 s of the timer each).
                splash = (
                    self._last_press_at is not None and got - self._last_press_at < ICE_AFTER_PRESS
                )
                ice_x = (
                    scene.ice_at(frame)
                    if got >= ice_after and not red_phase.armed and not splash
                    else None
                )
                swirl = reading.tornado
                if (
                    ice_x is not None
                    and swirl is not None
                    and swirl.start - ICE_SAME_PX <= ice_x <= swirl.end + ICE_SAME_PX
                ):
                    ice_x = None  # the 龍捲風 read as the ice (round 10 f04: 3 taps)
                if (
                    ice_x is not None
                    and reading.cursor is not None
                    and abs(reading.cursor - ice_x) > ICE_CURSOR_PX
                ):
                    # Ice holds the cursor in it: a cursor read running
                    # elsewhere says this is not ice (a hit's splash).
                    ice_x = None
                    ice_seen = None
                if ice_x is not None and (
                    ice_seen is None or abs(ice_x - ice_seen[0]) > ICE_SAME_PX
                ):
                    ice_seen = (ice_x, got, got)  # first sight: look again before tapping
                elif ice_x is not None:
                    ice_seen = (ice_seen[0], ice_seen[1], got)
                elif ice_seen is not None and got - ice_seen[2] > ICE_GONE_SECONDS:
                    ice_seen = None
                # Live 4K round 10: a 龍捲風 and a hit's splash read as the ice
                # (at most 0.22 s), 3 taps went on the 6100 cm fish.  Real ice
                # holds the cursor 11-14 s: tapped once it stays put
                # ICE_CONFIRM_SECONDS.
                if ice_x is not None and got - ice_seen[1] >= ICE_CONFIRM_SECONDS:
                    ice_seen = None
                    self._break_ice()
                    ice_after = (  # 自己等：冰冻连按三下后再检查
                        monotonic() + ICE_RETRY_SECONDS
                    )
                    speed.reset()
                    ghost.forget()
                    hidden_before = None
                    continue
            # The frame was taken somewhere during the grab: count it half way.
            age = (got - look_start) / 2 + (monotonic() - got)
            if not reading.valid:
                if not seen and got - started > BAR_WAIT_SECONDS:
                    self.log_info(
                        f"{LABEL}：响应上钩提示后等待 {BAR_WAIT_SECONDS:.0f} 秒，"
                        "未检测到拉竿进度条。"
                    )
                    return "no_bar"
                if seen and got - last_seen >= BAR_GONE_SECONDS:
                    self._log_cadence(gaps_before)
                    return "ended"
                # Cursor hidden under a skill with the ring still on: one
                # press where it must be by now, well inside a zone, else wait.
                # The speed a hit threw it back with is kept while it cannot
                # have turned (planner.carried_prior).
                speed.reset(
                    prior=planner.carried_prior(
                        thrown, None if self._ready_at is None else monotonic() - self._ready_at
                    )
                )
                decision = None
                if timer and reading.cursor is None:
                    if hidden_before is None and planner.layout_jumped(seen_reading, reading):
                        # The lap ended between the last sight and this look
                        # (4K replay 天空 f130 8.97 s: followed the old lap,
                        # aimed 126 px off): nothing to follow.
                        ghost.forget()
                    if planner.layout_jumped(hidden_before, reading) and ghost.restart(
                        (looked_at + look_start) / 2 + (got - look_start) / 2
                    ):
                        self.info_set(
                            "拉竿", "未检测到游标，进度条位置已变化，按游标从左端重新移动估算"
                        )
                    hidden_before = reading
                    yellows.see_hidden(reading, got)
                    if kept is not None and not planner.layout_jumped(seen_reading, reading):
                        decision = planner.kept_press(kept, monotonic(), delay(), red_phase)
                    kept = None
                    # The rim turns while it is hidden too, and her ink, which
                    # hides it, is what she is first known by (4K s74 f52
                    # 3.4 s: 0.25 s of ink not counted, the red phase's first
                    # key at the white speed, MISS).
                    red_phase.see(reading, monotonic() - age, bar_from)
                    if red_phase.armed and planner.model_leads(model, ghost, monotonic()):
                        # The lap model agreed with a sight this lap: followed
                        # rather than the ghost (4K s64 f19 16.88 s: the ghost
                        # at 505 px/s on a white lap, 33 px off, the model 5).
                        model.turn(
                            bool(red_phase.red(reading, monotonic() - age)),
                            monotonic(),
                            red_phase.onset,
                            red_phase.ended(monotonic()),
                        )
                        ghost.x, ghost.v, ghost.t = model.x, model.v, model.t
                    if decision is None:
                        decision = planner.blind(
                            reading,
                            ghost,
                            now=monotonic(),
                            delay=delay(),
                            look_gap=max([last_look] + gaps),
                        )
                    if decision is None and red_phase.armed and not ghost.pressed:
                        decision = planner.model_blind(
                            reading,
                            model,
                            monotonic(),
                            delay(),
                            max([last_look] + gaps),
                            onset=red_phase.onset,
                            phase=red_phase,
                        )
                looked_at = look_start
                if decision is None:
                    continue
                ghost.pressed = True
                self.blind_presses += 1
                self.log_info(f"{LABEL}：{decision.why}，执行一次按键。")
            else:
                seen = True
                last_seen = got
                hidden_before = None
                seen_reading = reading
                looked_at = look_start
                seen_at = monotonic() - age
                if planner.same_frame(before, reading):
                    # Taken when the first copy was; it is that old now.
                    seen_at = before_at
                    age = monotonic() - seen_at
                    self.stale_frames += 1
                before, before_at = reading, seen_at
                if speed.count == 0 and speed.prior is None:
                    # Back from behind something (purple mark, shell): the
                    # speed it had, if it shows where it was followed to
                    # (live 2K round 9c 亞特 f14: out from behind the mark
                    # inside a 50 px blue, 「还在量游标速度」, FAIL).
                    at = ghost.where(seen_at)
                    if (
                        at is not None
                        and abs(at[0] - reading.cursor) <= GHOST_MATCH_PX
                        and ghost.straight(seen_at)
                        and planner.CURSOR_LEFT + GHOST_END_ROOM
                        <= reading.cursor
                        <= planner.CURSOR_RIGHT - GHOST_END_ROOM
                    ):
                        # Not when it turned at an end on the way or shows
                        # near one: which way it runs is not known from one
                        # look (4K replay 天空 f130 14.66 s: followed at 667
                        # past the end and back, it was still running right;
                        # pressed at once with -667, MISS).
                        speed.prior = speed.snap(at[1])
                # A yellow the cursor half covers is taken as wide as it was.
                reading = yellows.widen(reading, seen_at)
                # A white block the cursor turns back on, kept while it fades.
                reading = walls.update(reading, seen_at)
                reading = mouths.update(reading, seen_at)
                pace.see(fish_bar.read_track(frame))
                hurry = pace.hurry(got)
                if hurry and not hurried:
                    hurried = True
                    self.hurried_fish += 1
                    self.log_info(
                        f"{LABEL}：剩余 {pace.left:.0%}，耗时 {got - started:.0f} 秒，"
                        f"{planner.RISKY_THIN:.0f} 像素以上的独立黄色细条也将作为按键目标。"
                    )
                # The next look can take longer than the last (round 9: median
                # 39 ms, 1 in 10 over 62 ms; a 「0.10s 后到」 looked again and
                # the cursor was past the yellow): the longest of the last few.
                decision = planner.decide(
                    reading,
                    speed,
                    now=monotonic(),
                    age=age,
                    look_gap=max([last_look] + gaps),
                    delay=delay(),
                    cycle=timing.cycle,
                    hurry=hurry,
                    since_press=None
                    if self._last_press_at is None
                    else monotonic() - self._last_press_at,
                    fight_from=bar_from,
                    red_phase=red_phase,
                    shock=self.shock,
                    since_lap=self._since_lap(lap),
                    model=model,
                    held=held,
                )
                # A red cursor's plan is kept too once this fish's red runs
                # agree (2K s34 f29 +1.41: 「0.19s 后到yellow」 at ~410 red,
                # ink over it for 0.09 s, no press, the lap docked 2 s).
                steady = speed.steady_colour_speed()
                kept = planner.kept_plan(
                    decision,
                    monotonic(),
                    speed.value,
                    steady,
                    speed.red and steady is None,
                    reading,
                )
                last_look = max(0.01, monotonic() - look_start)
                gaps = (gaps + [last_look])[-LOOK_GAPS:]
                if speed.count >= 2 or (speed.count == 1 and speed.prior is not None):
                    # One look is enough with a known speed (restarted after
                    # a hit at this fish's speed): a hide right after it is
                    # followed too (long1 天空 f107 9.52 s: seen once, hidden
                    # 0.35 s over the yellow, FAIL).
                    # From a few looks, this fish's speed for the colour (4K replay
                    # f130 14.66 s: two sights 63 ms apart read 667 for 549).
                    ghost.see(
                        reading.cursor,
                        speed.value if speed.leg_line() is not None else speed.snap(speed.value),
                        seen_at,
                    )
                if decision.action == "remeasure":
                    speed.reset()
                    yellows.clear()
                    walls.clear()
                    inked.clear()  # (a mouth stays: it never moves, the speed is what was off)
                    continue
                if decision.action not in ("press", "press_after"):
                    self._note_yellow_passed(reading, decision, passed)
                    continue
            if decision.wait > 0:
                due = monotonic() + decision.wait  # 自己等：预判按键的等待，等过头就不按
                if (
                    red_phase.armed
                    and decision.wait >= RECHECK_WAIT
                    and decision.send_x is not None
                ):
                    # 芙拉薇亞 (4K s64, 6 fights): keys timed 0.12 s or more
                    # ahead missed 27 % (0.06 s: 11 %); 5 of 13 MISS were a
                    # colour change in the wait.  One more look shortly before
                    # the key: off the planned run, or the colour turned, the
                    # key is not sent.
                    self._sleep_until(due - RECHECK_LEAD)
                    check_at = monotonic()
                    frame = self.next_frame()
                    check_at = (
                        check_at + monotonic()
                    ) / 2  # the frame is from the middle of the grab
                    check = fish_bar.read_bar(frame)
                    off = planner.recheck_off(
                        decision,
                        check,
                        check_at - due,
                        bool(red_phase.red(check, check_at)),
                        speed.red,
                    )
                    turned = bool(red_phase.red(check, check_at))
                    again = (
                        planner.recheck_turned(
                            decision, check, monotonic() - check_at, turned, delay()
                        )
                        if off and turned != speed.red
                        else None
                    )
                    if again is not None:
                        self.log_info(
                            f"{LABEL}：按键前复核：{off}，按新速度调整为 {again:.2f} 秒后按键。"
                        )
                        due = monotonic() + again  # 自己等：变色后照新速度重新算的按键时间
                    elif off:
                        self.recheck_skips += 1
                        self.log_info(f"{LABEL}：按键前复核：{off}，跳过本次按键。")
                        continue
                    else:
                        due += planner.recheck_shift(decision, check, check_at - due)
                self._sleep_until(due)
                late = monotonic() - due
                if decision.slack is not None and late > decision.slack:
                    # The wait overran (a slow frame or timer): the press would
                    # land past the zone, a MISS costs 3 s.  Look again.
                    self.late_skips += 1
                    continue
            if self._ready_at is not None:
                self.run_waits.append(monotonic() - self._ready_at)
            # A green hold keeps the key down from the first square into the
            # far one (_HoldWatch); anything else is a tap.
            if decision.hold and decision.release_x is not None:
                # Up when the cursor, watched while held, reaches the far
                # square (planner.release_in); the planned time only when
                # it cannot be seen.
                watch = _HoldWatch(self, decision, delay())
                self._press_button(
                    planner.hold_cap(decision.hold), until=watch
                )  # 不用确认：拉竿是逐帧看进度条，下面等游标动了再判断
                self.log_info(
                    f"{LABEL}：绿区按住 {watch.held():.2f} 秒，"
                    f"预计 {decision.hold:.2f} 秒（{decision.why}，{watch.how}）。"
                )
            else:
                self._press_button(
                    decision.hold or TAP_SECONDS
                )  # 不用确认：拉竿是逐帧看进度条，下面等游标动了再判断
                if decision.hold:
                    self.log_info(f"{LABEL}：绿区按住 {decision.hold:.2f} 秒（{decision.why}）。")
            self.presses[decision.kind] = self.presses.get(decision.kind, 0) + 1
            self.info_set("拉竿", decision.why)
            pressed_at = monotonic()
            sent_at = pressed_at - (decision.hold or TAP_SECONDS)
            if self._last_press_at is not None:
                self.press_gaps.append(pressed_at - self._last_press_at)
            self._last_press_at = pressed_at
            hit_before = self._last_zone_press_at
            layout_before = reading
            pending_hit = None
            if decision.kind != "mouth":
                # 4K s58-s60 芙拉薇亞 (7 fights): a 大嘴 press or a MISS does
                # not start the game's 2 s no-press clock again, a HIT/CRIT
                # does; the clock kept from them planned crits past the
                # lap's end.  Taken back below when the press did not hold
                # the cursor (not a hit).
                self._last_zone_press_at = pressed_at
                held.key(
                    sent_at,
                    None
                    if decision.send_x is None
                    else decision.send_x + (decision.speed or 0.0) * delay(),
                )
            ghost.forget()
            kept = None
            hidden_before = seen_reading = None
            passed.clear()
            yellows.clear()
            walls.clear()
            if decision.kind != "mouth":
                inked.clear()  # a hit lays out new zones
                grown.clear()
                lap_yellows.clear()
            if decision.kind == "mouth":
                # A zone press leaves the mouth where it was (4K replay of
                # f96c3a057: clearing after every press cost a 0.15 s
                # re-confirm each time, 12 % of its frames).
                mouths.clear()
            # Not after a mouth press: it goes in 0.2-0.4 s and must not be
            # pressed again meanwhile.
            last_seen, frozen_x, moved_to = self._after_press(
                delay(),
                mouths=None if decision.kind == "mouth" else mouths,
                flavia=red_phase.armed,
                mouth=decision.kind == "mouth",
            )
            # Ready again: from here to the next press is the run to a zone.
            prior = self._speed_after(decision, frozen_x, moved_to, last_seen - sent_at)
            if (
                prior is None
                and frozen_x is not None
                and (moved_to is None or moved_to < planner.CURSOR_LEFT + THROWN_BACK_PX)
            ):
                # A hit throws it back to the left end at this fish's speed,
                # also when the press itself carried none or the throw-back
                # was not seen (4K replay 天空 f106 12.94, f107 9.59, f130
                # 12.47 s: one sight after the hit gave no speed to follow).
                prior = speed.base
            ran_on = (
                frozen_x is None
                and moved_to is not None
                and last_seen - sent_at <= MISS_SEEN_SECONDS
            )
            if (
                ran_on
                and red_phase.armed
                and decision.kind != "mouth"
                and self._moved_look is not None
                and planner.still_stands(
                    moved_to, held.x, decision.speed, self._moved_look[1] - sent_at - delay()
                )
            ):
                ran_on = False  # a hit's hold, read to and fro under a 龍捲風
            speed.reset(
                prior=prior,
                ran_from=(moved_to, self._moved_look[1]) if ran_on and self._moved_look else None,
            )
            self._ready_at = monotonic()
            # Thrown back by a hit: from the left end, running right.
            thrown = prior if frozen_x is not None and prior is not None and prior > 0 else None
            if ran_on:
                model.anchor(moved_to, prior, last_seen)  # a MISS runs on: no new lap
            elif decision.kind == "mouth":
                model.run_on(reading.cursor, decision.speed, seen_at)
            else:
                # A hit, or not seen either way (mostly hits: 4K s58-s61 19
                # of 24): the next lap from the left end.
                model.start(
                    sent_at + planner.LAP_MODEL_START,
                    abs(speed.prior) if speed.prior else (prior or speed.base),
                )
                if red_phase.armed:
                    ghost.new_lap()
                moved = self._moved_look
                if (
                    red_phase.armed
                    and moved is not None
                    and frozen_x is not None
                    and moved_to is not None
                    and moved_to < planner.CURSOR_LEFT + THROWN_BACK_PX
                ):
                    thrown_red = bool(red_phase.red(moved[0], moved[1]))
                    if planner.reached_after_hit(moved_to, thrown_red, moved[1] - sent_at):
                        model.thrown_back(moved_to, moved[1], thrown_red)
            if decision.kind == "mouth":
                # 大嘴: what a press on it does is measured live (frames and
                # the countdown); it teaches neither the key's delay nor the
                # first-hit extra.
                self.mouth_presses += 1
                self.log_info(
                    f"{LABEL}：大嘴（{decision.why}），"
                    f"{'停住' if frozen_x is not None else '未停住'}，"
                    f"按键前 {reading.line()}"
                )
                continue
            if ran_on:
                held.clear()
                self._last_zone_press_at = hit_before  # a MISS: the lap clock runs on
            elif frozen_x is None:
                # Not seen to hold or to run on (hidden right after the key:
                # 4K s58-s61 19 of 23 such were hits): a hit if the zones
                # jump to a new lap by PENDING_HIT_SECONDS.
                pending_hit = (pressed_at, hit_before, layout_before)
            if frozen_x is None and not hit_yet:
                missed_first += 1
            if frozen_x is not None:
                timing.learn_cycle(self._ready_at - pressed_at)
                if not decision.hold:  # a hold freezes where it let go
                    took = planner.measured_delay(decision, frozen_x)
                    if hit_yet:
                        timing.learn(took)
                    else:
                        timing.learn_first(took)  # the first hit is judged later
                hit_yet = True
                self.info_set(
                    "按键延迟", f"{timing.delay * 1000:.0f} 毫秒（共测量 {timing.samples} 次）"
                )
        self._log_cadence(gaps_before)
        self.log_info(f"{LABEL}：拉竿持续超过 {MINIGAME_MAX_SECONDS:.0f} 秒，按本轮结束处理。")
        return "timeout"

    def _sleep_until(self, due: float) -> None:
        """Sleep to ``due`` (monotonic) for a planned press.  A timed wait on
        Windows wakes up to ~15 ms late (round 12: presses 23-65 ms after the
        planned moment, spread ~±8 ms, ~3 px at 350 px/s): the last
        PRESS_SPIN seconds are spun on the clock instead."""
        left = due - monotonic()
        if left > PRESS_SPIN:
            self.sleep(left - PRESS_SPIN)
        stop = perf_counter() + PRESS_SPIN + 0.002
        while monotonic() < due and perf_counter() < stop:
            pass
        left = due - monotonic()
        if left > 0:
            self.sleep(left)  # a clock that does not run on its own (tests)

    def _note_yellow_passed(self, reading, decision, passed: set) -> None:
        """One log line when the cursor is inside a yellow and no press
        goes (Leo 12-11 「少數細黃條還是會沒點到」: why, for the next round)."""
        for zone in reading.yellow:
            key = (round(zone.start / 8), round(zone.end / 8))
            if zone.holds(reading.cursor) and key not in passed:
                passed.add(key)
                self.yellow_passed += 1
                self.log_info(
                    f"{LABEL}：跳过黄区 {zone.start:.0f}–{zone.end:.0f}，"
                    f"{decision.why}（{reading.line()}）"
                )

    def _since_lap(self, lap: "planner.LapClock") -> float | None:
        """Seconds on the game's 2 s clock (planner.LapClock), from the last
        zone press; with only 大嘴 presses so far it is not known (inf: no
        lap deadline, as before any press)."""
        since = lap.since(monotonic(), self._last_zone_press_at)
        if since is None and self._last_press_at is not None:
            return float("inf")
        return since

    def _break_ice(self) -> None:
        """冰凍: the cursor held in an ice crystal with a 「3」; three quick
        presses break it (巴哈).  Looked at again ICE_RETRY_SECONDS later."""
        self.ice_breaks += 1
        self.info_set("拉竿", "冰冻：连续按键 3 次")
        self.log_info(f"{LABEL}：游标已冻结，连续按键 {ICE_TAPS} 次解除冰冻。")
        for tap in range(ICE_TAPS):
            if tap:
                self.sleep(ICE_TAP_GAP)
            self._press_button()  # 不用确认：破冰后 play_minigame 接着逐帧看冰还在不在

    def _log_cadence(self, gaps_before: int) -> None:
        """One line per minigame: how often it pressed (the gaps between
        presses, and the run from the freeze's end to the next press)."""
        gaps = self.press_gaps[gaps_before:]
        if not gaps:
            return
        ordered = sorted(gaps)
        middle = ordered[len(ordered) // 2]
        line = f"按键 {len(gaps) + 1} 次，间隔中位数 {middle:.2f} 秒，最长 {ordered[-1]:.2f} 秒"
        runs = sorted(self.run_waits[self._runs_before :])
        if runs:
            line += f"；游标恢复移动至下次按键的间隔中位数 {runs[len(runs) // 2]:.2f} 秒"
        if self.late_skips:
            line += f"；累计因超时跳过 {self.late_skips} 次按键"
        if self.blind_presses:
            line += f"；游标不可见时，累计按估算位置按键 {self.blind_presses} 次"
        self.info_set("拉竿节奏", line)
        self.log_info(f"{LABEL}：{line}")

    def _after_press(
        self, delay: float | None = None, mouths=None, flavia: bool = False, mouth: bool = False
    ) -> tuple[float, float | None, float | None]:
        """Wait out the freeze after a press: until the cursor moved off the
        spot (thrown back after a hit, or running on after a MISS) or the bar
        went away, PRESS_SETTLE_MAX at most.  Returns when the bar was last
        seen, where the cursor froze (a hit) or None (a MISS runs on), and
        where it was when it moved off (None: it never did).

        "Ran on" counts only once the slowest press could have landed
        (planner.DELAY_MAX): a fast cursor (a speed-up skill, 600+ px/s, 20
        screenshots a second) moves 30 px a look while the key travels, and
        that read as a MISS before the freeze; the frozen cursor then got a
        second press."""
        started = monotonic()
        last_seen = started
        spot = None
        frozen_x = None
        still_looks = 0
        hidden_looks = 0
        # Where the cursor was once the slowest press must have landed: a
        # MISS runs on from there (live 2K round 7: it moves ~10 px a look,
        # the look-to-look check never saw 25 px and every MISS waited the
        # whole PRESS_SETTLE_MAX; 11 blues passed meanwhile, 18 of 30 FAILs
        # came right after a MISS).
        settled_at = None
        run_from = None  # the look before, once settled_at is set
        landed_by = planner.DELAY_MAX + planner.TIMING_SLIP
        if delay is not None:
            # The learned delay (Timing) twice over, but never under
            # MISS_LANDED_MIN: live 2K round 9e the fixed 0.18 s plus 25 px
            # let 2 blues go by after a MISS.
            landed_by = (
                min(planner.DELAY_MAX, max(MISS_LANDED_MIN, 2 * delay)) + planner.TIMING_SLIP
            )
        self._moved_look = None
        while (
            monotonic() - started < PRESS_SETTLE_MAX
        ):  # 自己等：命中后进度条停住约 0.45 秒，最多 PRESS_SETTLE_MAX
            grab_at = monotonic()
            frame = self.next_frame()
            frame_at = (grab_at + monotonic()) / 2  # the frame is from the middle of the grab
            reading = fish_bar.read_bar(frame)
            if mouths is not None:
                mouths.see(reading, monotonic())
            if not reading.valid:
                if (
                    flavia
                    and mouth
                    and frozen_x is None
                    and reading.cursor is None
                    and monotonic() - started >= MOUTH_RUNS_ON
                ):
                    # A 大嘴 does not hold her cursor (4K s58-s79: 89 of 93
                    # keys).  Out of sight after it, with the zones under ink
                    # too, it was waited for: 16 of 93 looked again only after
                    # 0.44-1.1 s (s79 f54 13.5 s: through a yellow, FAIL).
                    shown = reading.blue or reading.yellow or reading.mouths or reading.ink
                    return monotonic() if shown else last_seen, None, None
                if reading.cursor is None and (reading.blue or reading.yellow):
                    if (
                        flavia
                        and (frozen_x is not None or still_looks >= 1)
                        and monotonic() - started >= planner.LAP_RESTART_AFTER_HIT - TAP_SECONDS
                    ):
                        # 芙拉薇亞 (4K s58-s61 replay): the next lap has
                        # begun (the cursor leaves the left end 0.58 s after
                        # the key) and it is still hidden under ink: waiting
                        # on to PRESS_SETTLE_MAX lost 0.4 s of a 1.27 s lap.
                        # Other fish: not measured, as before.
                        return monotonic(), frozen_x if frozen_x is not None else spot, None
                    if frozen_x is not None or still_looks >= 1:
                        # Held by the hit and then hidden (live 2K round 9e
                        # 天空 金框: 865 865 866 - - 865): the lightning
                        # covers it, it has not gone anywhere; wait on.
                        continue
                    # The zones are there, the cursor is not (a skill hides
                    # it): play_minigame follows it from the zones' jump.
                    hidden_looks += 1
                    if hidden_looks >= 2:
                        return monotonic(), None, None
                    continue
                if monotonic() - last_seen >= BAR_GONE_SECONDS / 2:
                    break
                continue
            hidden_looks = 0
            last_seen = monotonic()
            if frozen_x is None and last_seen - started >= landed_by:
                if settled_at is None:
                    settled_at = reading.cursor
                elif abs(reading.cursor - settled_at) > PRESS_MOVED_PX or (
                    abs(reading.cursor - settled_at) > MISS_RUNNING_PX
                    and run_from is not None
                    and abs(reading.cursor - run_from) > FROZEN_PX
                    and abs(run_from - settled_at) > FROZEN_PX
                ):
                    # Live 2K round 9e (亞特 n145/n149): waiting for 25 px
                    # took 0.35-0.45 s after a MISS and the next blue went
                    # by.  Two looks in a row moving, past the slowest press,
                    # is a cursor running on.
                    self._moved_look = (reading, frame_at)
                    return last_seen, None, reading.cursor
                run_from = reading.cursor
            if spot is None:
                spot = reading.cursor
            elif abs(reading.cursor - spot) > PRESS_MOVED_PX:
                if frozen_x is not None or last_seen - started >= landed_by:
                    self._moved_look = (reading, frame_at)
                    return last_seen, frozen_x, reading.cursor
                spot, still_looks = reading.cursor, 0
            elif abs(reading.cursor - spot) <= FROZEN_PX:
                still_looks += 1
                if still_looks >= 2:
                    frozen_x = spot
            else:
                spot, still_looks = reading.cursor, 0
        return last_seen, frozen_x, None

    @staticmethod
    def _speed_after(decision, frozen_x, moved_to, since_send: float | None = None) -> float | None:
        """The cursor's speed right after a press, known without measuring:
        a hit throws it back to the left end running right at this fish's
        speed; a MISS runs on as it was (bounced off an end by then), if it
        is where that puts it.  None when unsure.

        Live 2K round 9d: after a MISS the speed was measured again from
        nothing; meanwhile the cursor ran through 67-96 px blues, 4 FAILs."""
        v = decision.speed
        if moved_to is None or abs(v) < 100:
            return None
        if frozen_x is not None:
            return abs(v) if moved_to < planner.CURSOR_LEFT + THROWN_BACK_PX else None
        if decision.send_x is None or since_send is None or since_send < 0:
            return None
        x, v_now = planner.bounce(decision.send_x, v, since_send)
        return v_now if abs(x - moved_to) <= MISS_RUN_MATCH_PX else None

    def close_result(self) -> str:
        """After the bar: wait for the result card, close it and see it gone.

        "caught", "escaped" (back to idle with no card), "bar_back" (the bar
        shows again: the minigame was not over), "charge_stuck" (no card, a
        cast charge instead) or "no_result"."""
        self.info_set("当前阶段", "等结果卡")
        end_at = monotonic() + RESULT_MAX_SECONDS  # 自己等：最后一击后 2.3-3 秒结果卡才出来
        idle_since = None
        bar_looks = 0
        noticed = False
        ring = _RingWatch()
        notice_at = (  # 自己等：定期检查服务器提示
            monotonic() + NOTICE_LOOK_SECONDS
        )
        while True:
            frame = self.next_frame()
            if ring.add(self._charge_lit(frame), monotonic()):
                # Live 天空島 a22e8c3: right as the minigame closed the game
                # went into a cast charge, no card (the last press's key-up
                # lost).  The catch cannot be read; the next round lets it go.
                self.log_info(
                    f"{LABEL}：拉竿结束后未出现结果卡，画面停留在抛竿蓄力阶段，本次渔获未确认。"
                )
                return "charge_stuck"
            # One stray frame can read as a bar (live: a flash after the last
            # hit); a real one shows look after look.
            bar_looks = (
                bar_looks + 1 if fish_bar.read_bar(frame).valid or scene.timer_shown(frame) else 0
            )
            if bar_looks >= BAR_BACK_LOOKS:
                return "bar_back"
            if bar_looks:
                continue
            if self.result_card(frame):
                self._look_at_card(frame)
                self.info_set("当前阶段", "关掉结果卡")
                for _attempt in range(RESULT_CLOSE_TRIES):
                    # A click, never Space: live 2K, a Space here once had
                    # its key-down taken by the scene and its key-up by the
                    # card, and the game charged a cast for good.
                    x, y = scene.RESULT_TAP_POINT
                    self._click_reference(x, y)  # 不用确认：下面看「点击画面关闭」有没有消失
                    if self._until(lambda: not self.result_card(self.next_frame()), 1.5, step=0.15):
                        return "caught"
                self.log_warning(f"{LABEL}：已尝试关闭结果卡 {RESULT_CLOSE_TRIES} 次，仍未成功。")
                return "no_result"
            now = monotonic()
            if not noticed and self.idle(frame):
                idle_since = idle_since or now
                if now - idle_since >= ESCAPED_IDLE_SECONDS:
                    self.log_info(f"{LABEL}：拉竿后直接返回待机界面，未出现结果卡，本次按脱钩统计。")
                    return "escaped"
            else:
                idle_since = None
            if not noticed and now >= notice_at:
                notice_at = now + NOTICE_LOOK_SECONDS
                notice = self.close_server_notice(frame)
                if notice is not None:
                    noticed = True
                    end_at = monotonic() + NOTICE_CARD_SECONDS  # 自己等：只为延迟结算留一次等待时间
                    continue
            if now >= end_at:
                if noticed:
                    self.log_info(f"{LABEL}：关闭服务器提示后仍未显示结果卡，本次按脱钩统计。")
                    return "escaped"
                return "no_result"

    # ---- getting there ------------------------------------------------

    def enter_fishing(self) -> bool:
        """From the fishing scene, the 码头 or 主页 to the fishing scene."""
        frame = self.next_frame()
        if self.in_fishing_scene(frame):
            if self._wants_dex():
                return self._dex_from_scene()
            wanted = self._wanted_spot()
            if wanted is None:
                return True

            # Read on a few frames: one may catch the HUD sliding in.
            def read():
                spot = self._scene_spot(self.next_frame())
                return None if spot is None else spot + 1  # 烟波湖 is 0

            here = self._until(read, 1.0, step=0.2)
            if here == wanted + 1:
                return True
            self.log_info(f"{LABEL}：准备切换至「{scene.SPOTS[wanted][0]}」。")
            if not self._change_spot():
                return False
            if here is None and self._until(lambda: self._panel_spot() == wanted, 1.0, step=0.2):
                # 2K 12-15 09:30: the name read 「-」, the map opened on the
                # boat's own spot and its 移动 is grey: pressed twice, then
                # every segment after failed on that map for 3 h.
                return self._back_from_map(
                    f"未识别到钓场名称，已通过地图确认当前位于「{scene.SPOTS[wanted][0]}」"
                )
            return self.sail(from_map=True, moved=True)
        title = self._title(frame)
        if self._has(title, scene.MAP_TITLE):
            return self.sail(from_map=True)
        if not self._at_dock(frame, title):
            if (
                not self._wait_for_home_confirmation(f"{LABEL}入口前主页确认", timeout=3.0)
                and not self._home_from_elsewhere()
            ):  # 有备案：先看过钓鱼场景、地图、码头，主页再等 3 秒，再走通用回主页
                if self._title_hands_to_login():
                    return False  # run() waits for the auto-login and goes on
                message = f"{LABEL}：当前不是钓鱼场景、码头或主页，请返回主页后重试。"
                self.info_set("状态", message)
                self.log_warning(message)
                return False
            if not self.open_dock_from_home():
                return False
        return self.sail()

    def open_dock_from_home(self) -> bool:
        """主页 → 每日结算 → the 鱼笼 row's ↗ → 码头."""
        self.info_set("当前阶段", "每日结算 → 鱼笼 → 码头")
        if not self._open_daily_settle():
            return self._fail("未能打开每日结算，无法前往码头。")
        title_y = self._find_settle_row(daily_settle.FISH_TRAP)
        if title_y is None:
            # 2K 12-18 03:39: right after 一键日常 the page held only 遊戲內容獎勵
            # and 助手工作現況, no 鱼笼 row, and fishing stopped here.
            self.log_info(
                f"{LABEL}：每日结算中未显示「鱼笼」，可能已完成结算。将从主页的卡带机前往码头。"
            )
            if not self._leave_to_home(daily_settle.LABEL, daily_settle.TITLE_KEYWORDS):
                return self._fail("每日结算中未显示「鱼笼」，且未能返回主页，无法前往码头。")
            return self.open_dock_by_cartridge()

        def trap_box():
            for b in self._settle_list_boxes():
                if float(getattr(b, "x", 1e9)) > daily_settle.TITLE_MAX_X:
                    continue
                if self._find([b], daily_settle.FISH_TRAP.titles):
                    return b
            return None

        # 4K 繁中 12-19: the row was found, the read 0.5 s later missed it 2
        # times in 4 and fishing stopped: read again, then the 卡带机 way.
        box = self._until(trap_box, SETTLE_ROW_SECONDS, step=0.3)
        if box is None:
            self.log_info(
                f"{LABEL}：多次识别后仍未能定位「鱼笼」，将从主页的卡带机前往码头。"
            )
            if not self._leave_to_home(daily_settle.LABEL, daily_settle.TITLE_KEYWORDS):
                return self._fail("未能定位「鱼笼」标题，也未能返回主页，无法前往码头。")
            return self.open_dock_by_cartridge()
        point = (round(box.x + box.width + scene.TRAP_LINK_GAP), round(box.y + box.height / 2))

        def press():
            self._click_reference(*point)  # 不用确认：_press_until 检查码头标题或按钮

        if not self._press_until(
            "鱼笼旁的前往按钮",
            press,
            self._at_dock,
            seconds=SAIL_WAIT_SECONDS,
        ):
            return self._fail("点击鱼笼旁的前往按钮后，未能确认已到达码头。")
        return True

    def open_dock_by_cartridge(self) -> bool:
        """主页 → 卡带机 → 游戏卡珍藏集 → 生活游戏卡带's FISHING VOYAGE → 码头
        (2K 繁中 12-18: 8.7 s from the card to 码头, through its title and a
        loading screen, no dialog)."""
        self.info_set("当前阶段", "卡带机 → 钓鱼卡带 → 码头")
        if not self._wait_for_home_confirmation(f"{LABEL}卡带机前主页确认", timeout=5.0):
            return self._fail("未检测到主页，无法通过卡带机前往码头。")

        def shelf() -> bool:
            text = self._words(self.next_frame(), collection.COLLECTION_TITLE_ROI, "游戏卡珍藏集")
            return self._has(text, collection.COLLECTION_TITLE_PATTERNS)

        def machine():
            self._click_reference(
                *collection.HOME_CARTRIDGE_MACHINE_POINT
            )  # 不用确认：_press_until 看珍藏集标题

        if not self._press_until("主页卡带机", machine, shelf, seconds=COLLECTION_WAIT_SECONDS):
            self.log_info(f"{LABEL}：点击主页卡带机后未显示游戏卡珍藏集，改用快捷键 P。")
            if not (
                self.tap_key(collection.COLLECTION_KEY)
                and self._until(shelf, COLLECTION_WAIT_SECONDS)
            ):
                return self._fail("点击卡带机和按快捷键 P 后均未显示游戏卡珍藏集，无法前往码头。")
        point = self._fishing_card_point()
        if point is None:
            return self._fail("未在游戏卡珍藏集的「生活游戏卡带」中找到钓鱼卡带，无法前往码头。")
        self.info_set("钓鱼卡带位置", f"({point[0]},{point[1]})")
        self._click_reference(*point)  # 不用确认：下面还停在珍藏集就再点一次，再等码头标题
        if not self._until(lambda: not shelf(), CARD_REPRESS_SECONDS):
            self.log_info(f"{LABEL}：点击钓鱼卡带后仍停留在游戏卡珍藏集，正在重试。")
            self._click_reference(*point)  # 不用确认：下面检查码头标题或按钮
        if not self._until(self._at_dock, SAIL_WAIT_SECONDS):
            return self._fail("点击钓鱼卡带后，未能确认已到达码头。")
        return True

    def _fishing_card_point(self) -> tuple[int, int] | None:
        """The FISHING VOYAGE card under 生活游戏卡带 (the shelf's last row),
        scrolling down until the header reads the same twice with its cards
        on screen.  By its word on the card, else by its place (third)."""
        steps = [0] + [-collection.COLLECTION_SCROLL_NOTCHES] * FISHING_ROW_SCROLLS
        for step in steps:
            if step:
                self.scroll_client(collection.COLLECTION_SCROLL_POINT, step, after_sleep=0.6)
            first = self._life_row()
            if first is None:
                continue
            self.sleep(0.3)
            second = self._life_row()
            if second is None or not collection.headers_agree(first[0], second[0]):
                continue
            header, boxes = second
            point = collection.row_card_point(header, collection.FISHING_CARD_COLUMN)
            if point is None or point[1] > FISHING_CARD_LOWEST_Y:
                continue  # the cards are cut off at the bottom: scroll on
            y_card = point[1]
            for box in boxes:
                word = normalize_ocr_text(getattr(box, "name", "")).upper()
                y = float(box.y) + float(box.height) / 2
                if (
                    collection.FISHING_CARD_WORD in word
                    and header.middle + 40 <= y <= header.middle + 260
                    and box.x > header.left
                ):
                    return round(float(box.x) + float(box.width) / 2), y_card
            return point
        return None

    def _life_row(self):
        boxes = self._boxes(self.next_frame(), None, "游戏卡珍藏集")
        header = collection.find_row_header(boxes, collection.LIFE_ROW_PATTERNS, (1920, 1080))
        return None if header is None else (header, boxes)

    def sail(self, from_map: bool = False, moved: bool = False) -> bool:
        """码头 → 开始钓鱼 → 选择钓鱼地区 (the spot already picked, the first
        one unless the player chose another) → 出航/启航 → scene."""
        if not from_map and not self._start_fishing():
            return False
        if self._wants_dex():
            here = self._dex_spot
            if not self._dex_choose(moved):
                return False
            if self._dex_full:
                return True  # _run ends here
            wanted = self._dex_spot
            if moved and wanted == here:
                return self._back_from_map(f"继续在「{scene.SPOTS[wanted][0]}」钓鱼")
        else:
            wanted = self._wanted_spot()
        if wanted is not None and not self._pick_spot(wanted):
            self._dex_refuse(wanted)
            return False
        self.info_set("当前阶段", "出航")

        def press_sail():
            boxes = self._boxes(self.next_frame(), scene.SAIL_ROI, "出航")
            if scene.permit_button(
                box.name for box in boxes
            ):  # 有备案：按下去会花银币解锁，绝不按，_press_until 超时说明
                return
            box = self._find(boxes, scene.SAIL_WORDS)
            if box is not None:
                self._click_reference_box(box)  # 不用确认：_press_until 看钓鱼场景
            else:
                self._click_reference(*scene.SAIL_POINT)  # 不用确认：_press_until 看钓鱼场景

        def arrived():
            frame = self.next_frame()
            if self.in_fishing_scene(frame):
                return True
            # From inside the scene, sailing to another spot asks first.
            boxes = self._boxes(frame, scene.DIALOG_ROI, "移动到钓鱼地点")
            if self._find(boxes, scene.MOVE_SPOT_WORDS):
                button = self._find_button(boxes, scene.CONFIRM_WORDS)
                if button is not None:
                    self.log_info(f"{LABEL}：已识别到切换钓场提示，点击「确认」。")
                    self._click_reference_box(
                        button
                    )  # 不用确认：arrived 被反复调用，接着看钓鱼场景
            return False

        if not self._press_until("出航", press_sail, arrived, seconds=SAIL_WAIT_SECONDS):
            if moved and self._has(self._title(self.next_frame()), scene.MAP_TITLE):
                # Opened from the boat: 移动 grey = the boat is on this spot.
                return self._back_from_map("点击「移动」后仍停留在地图界面，可能已在目标钓场")
            self._dex_refuse(wanted)
            return self._fail("点击「出航/启航」后未进入钓场。")
        if moved:
            # Another spot from inside the scene: whether that starts a new
            # 6 h was never seen, so the time left is read again.
            self._sail_until, self._sail_reads = None, 0
        else:
            self._sail_until, self._sail_reads = monotonic() + SAIL_SECONDS, 0
        return True

    # ---- the spot -----------------------------------------------------

    def _spot_name(self) -> str:
        return (getattr(self, "_place", None) or self._picked_place())[1]

    def _wanted_spot(self) -> int | None:
        name = self._spot_name()
        for index, (spot, _words, _pin) in enumerate(scene.SPOTS):
            if name == spot:
                return index
        return getattr(self, "_stay_spot", None)

    def _scene_spot(self, frame) -> int | None:
        return scene.spot_of(self._spot_words(frame))

    def _spot_words(self, frame) -> str:
        roi = scene.SCENE_SPOT_ROI
        return self._words(frame, roi, "钓场名")

    def _panel_spot(self) -> int | None:
        return scene.spot_of(self._words(self.next_frame(), scene.MAP_PANEL_ROI, "地图右侧钓场名"))

    def _back_from_map(self, why: str) -> bool:
        """选择钓鱼地区 opened from the boat → its back arrow → the boat (the
        sail and its time kept)."""
        self.log_info(f"{LABEL}：{why}，点击左上角的返回按钮回到船上。")

        def press():
            self._click_reference(*scene.MAP_BACK_POINT)  # 不用确认：_press_until 看钓鱼场景

        if not self._press_until(
            "地图返回", press, lambda: self.in_fishing_scene(self.next_frame())
        ):
            return self._fail("在「选择钓鱼地区」点击返回后，未能回到钓场。")
        return True

    def _change_spot(self) -> bool:
        """Scene → 更改/變更 → the map (opens round the current spot)."""
        self.info_set("当前阶段", "换钓场")

        def press():
            roi = scene.CHANGE_SPOT_ROI
            box = self._find(self._boxes(self.next_frame(), roi, "更改"), scene.CHANGE_SPOT_WORDS)
            if box is not None:
                self._click_reference_box(box)  # 不用确认：_press_until 看选择钓鱼地区标题
            else:
                self._click_reference(
                    *(scene.CHANGE_SPOT_POINT)
                )  # 不用确认：_press_until 看选择钓鱼地区标题

        if not self._press_until(
            "更改钓场", press, lambda: self._has(self._title(self.next_frame()), scene.MAP_TITLE)
        ):
            return self._fail("点击钓场左上角的「更改」后，未显示「选择钓鱼地区」。")
        return True

    def _drag_reference(self, start, end) -> bool:
        frame = self.next_frame()
        height, width = frame.shape[:2]
        sx, sy = width / 1920.0, height / 1080.0
        return self.drag_client(
            (round(start[0] * sx), round(start[1] * sy)),
            (round(end[0] * sx), round(end[1] * sy)),
            duration=0.5,
            after_sleep=0.5,
        )

    def _pick_spot(self, index: int) -> bool:  # 会补点：点了钓场看右侧名字，不对就上下挪一点再点
        """On 选择钓鱼地区: the map dragged to its bottom-right end, the spot's
        pin clicked, its name seen on the side panel."""
        name, _words, (x, y) = scene.SPOTS[index]
        self.info_set("当前阶段", f"选择钓场：{name}")
        if self._panel_spot() == index:
            return True
        self.sleep(scene.MAP_OPEN_SETTLE_SECONDS)
        for _drag in range(scene.MAP_DRAGS):
            if not self._drag_reference(*scene.MAP_DRAG):
                return self._fail(f"地图拖动失败，无法选择钓场「{name}」。")
        for dy in PIN_NUDGES:
            self._click_reference(x, y + dy)  # 不用确认：下一行看右侧面板的钓场名
            if self._until(lambda: self._panel_spot() == index, PIN_SEEN_SECONDS, step=0.2):
                self.log_info(f"{LABEL}：已选中钓场「{name}」。")
                return True
        seen = self._words(self.next_frame(), scene.MAP_PANEL_ROI, "地图右侧钓场名") or "未识别"
        return self._fail(
            f"未能选中「{name}」，右侧面板显示「{seen}」。请检查该钓场是否已解锁。"
        )

    def _start_fishing(self) -> bool:
        self.info_set("当前阶段", "码头 → 开始钓鱼")

        def press_start():
            box = self._find(
                self._boxes(self.next_frame(), scene.START_FISHING_ROI, "开始钓鱼"),
                scene.START_FISHING_WORDS,
            )
            if box is not None:
                self._click_reference_box(box)  # 不用确认：_press_until 看选择钓鱼地区标题
            else:
                self._click_reference(
                    *scene.START_FISHING_POINT
                )  # 不用确认：_press_until 看选择钓鱼地区标题

        if not self._press_until(
            "开始钓鱼",
            press_start,
            lambda: self._has(self._title(self.next_frame()), scene.MAP_TITLE),
        ):
            return self._fail("在码头点击「开始钓鱼」后，未显示「选择钓鱼地区」。")
        return True

    def _settle_reeled_in(self) -> str:
        """settle_idle, with a line still out reeled in first."""
        state = self.settle_idle()
        for _reel in range(REEL_IN_TRIES):  # 会补点：收线后再看一次待机
            if state != "line_out":
                break
            # 4K 12-13 10:57: with the line out the HUD is hidden and H does
            # nothing (recovery pressed it 7 times, then stopped).  A press
            # reels the line in (or hooks a biting fish: settle_idle plays it).
            self.log_info(f"{LABEL}：鱼线仍在水中，先收线再返回码头。")
            self._press_button()  # 不用确认：下一行 settle_idle 看回到待机没有
            state = self.settle_idle()
        return state

    def leave_to_home(self) -> bool:
        """Scene → anchor → 返回码头 → 确认 → 码头 → house → 主页."""
        self.info_set("当前阶段", "回码头")
        if self._has(self._title(self.next_frame()), scene.MAP_TITLE):
            # 自动补图鉴 found nothing missing: still on the map.
            def press_back():
                self._click_reference(
                    *scene.MAP_BACK_POINT
                )  # 不用确认：_press_until 看地图关掉没有

            if not self._press_until(
                "地图返回",
                press_back,
                lambda: not self._has(self._title(self.next_frame()), scene.MAP_TITLE),
            ):
                return False
            if self._until(self._at_dock, DOCK_SEEN_SECONDS):
                return self._dock_to_home()
        state = self._settle_reeled_in()
        if state != "idle" and not self._hud_gone:
            return False
        presses = []

        def dialog_box():
            boxes = self._boxes(self.next_frame(), scene.DIALOG_ROI, "返回码头")
            if not self._find(
                boxes, scene.RETURN_DOCK_WORDS
            ):  # 有备案：_press_until 反复调用、没看到再按
                return None
            return self._find_button(boxes, scene.CONFIRM_WORDS)

        def press_anchor():
            # H first: a click on the anchor's place can hit the bait panel
            # while the coin pill still sits top right (live 2K).  Esc when H
            # did nothing or the HUD is gone (2K 12-14 13:51: Esc opened
            # 返回码头 on a boat without its HUD).
            esc = self._hud_gone if not presses else not presses[-1]
            presses.append(esc)
            if esc:
                self._send_game_key(ESC, TAP_SECONDS)  # 不用确认：_press_until 看返回码头对话框
            elif not self._send_game_key(scene.ANCHOR_KEY, TAP_SECONDS):
                self._click_reference(
                    *scene.ANCHOR_POINT
                )  # 不用确认：_press_until 看返回码头对话框

        if not self._press_until("返回码头", press_anchor, dialog_box):
            return False
        box = dialog_box()
        if box is None:
            return False
        if not self._press_until(
            "返回码头·确认",
            lambda: self._click_reference_box(box),  # 不用确认：_press_until 检查码头标题或按钮
            self._at_dock,
            seconds=SAIL_WAIT_SECONDS,
        ):
            return False
        return self._dock_to_home()

    def _dock_to_home(self) -> bool:
        self.info_set("当前阶段", "码头 → 主页")
        # Live 2K: a click 0.2 s after the 码头 title showed was lost and the
        # run then waited 45 s; let the page settle, press again every 3 s.
        self.sleep(DOCK_SETTLE_SECONDS)
        for _ in range(HOME_PRESSES):
            self._click_reference(
                *scene.DOCK_HOME_POINT
            )  # 不用确认：下面等主页确认，还看到码头才再按
            if self._wait_for_home_confirmation(f"{LABEL}回主页", timeout=3.0):
                return True
            if not self._at_dock():
                # The press was taken and 主页 is still fading in (live 2K
                # 2026-12-24: 3.0 s).  A second press there opens its ≡ menu,
                # and the auto-login of the next task sat on it for 7 minutes.
                if self._wait_for_home_confirmation(f"{LABEL}回主页"):
                    return True
                if not self._at_dock():
                    return False
        return self._wait_for_home_confirmation(f"{LABEL}回主页")

    def _fail(self, why: str) -> bool:
        message = f"{LABEL}：{why}"
        self._why = why
        self.info_set("状态", message)
        self.log_warning(message)
        return False

    # ---- selling ------------------------------------------------------

    def sell_fish(self, *, before_start: bool = False) -> bool:
        """I → 筛选 一般 → 一键出售 → 全选 → ✓ → 注意 → 确认, then 稀有 the same
        way when that switch is on; 筛选 back to 全体, close the bag.

        The game's 全选 takes every unlocked fish the 筛选 shows, 传说 too
        (live 2K 12-10: 193 of 201 under 全体, a 482 cm 传说 among them), and
        Leo's 美人鱼 are 传说 with plain character names.  So each sale picks
        the 筛选 first and checks the rarity shells of every fish on screen,
        before 全选 and again after it; anything else on screen and nothing
        is sold.  True when some fish were sold."""
        self.info_set("当前阶段", "卖鱼")
        self._nothing_to_sell = False  # set when every kind was looked at and none was there
        self._sell_blocked = ""
        self.settle_idle()

        def bag_open():
            return self._has(self._title(self.next_frame()), scene.BAG_TITLE_WORDS)

        def press_bag():
            if not self._send_game_key(scene.BAG_KEY, TAP_SECONDS):
                self._click_reference(*scene.BAG_POINT)  # 不用确认：_press_until 看背包标题

        if not self._press_until("背包", press_bag, bag_open):
            return False
        kinds = ["normal"] + [kind for kind in ("rare", "legend") if self._sells(kind)]
        sold = []
        failed = False
        for kind in kinds:
            outcome = self._sell_kind(kind, before_start=before_start)
            if outcome == "sold":
                sold.append(KIND_NAMES[kind])
            elif outcome == "failed":
                failed = True
                break
        if self._selecting():
            self._click_reference(
                *scene.SELECT_CANCEL_POINT
            )  # 不用确认：取消选择，接着把筛选切回全体
            self.sleep(0.5)
        self._set_filter("all")
        if sold:
            self.sales += 1
            self._rod_due = True  # selling brings silver: a better rod may be due
            self._restock_due = True  # 出售后余额有变化，重新检查饵团库存。
            self.log_info(f"{LABEL}：已出售背包中未上锁的{'、'.join(sold)}。")
        elif not failed:
            self._nothing_to_sell = True
            self.log_info(f"{LABEL}：无可出售的{'、'.join(KIND_NAMES[k] for k in kinds)}。")
        closed = self._close_bag()
        if self._sell_blocked:
            raise _FishingSaleUnconfirmed(self._sell_blocked)
        return bool(sold) and closed

    def _sells(self, kind: str) -> bool:
        """The 卖鱼 settings sell ``kind`` too ("rare" / "legend")."""
        return self.config.get({"rare": SELL_RARE_KEY, "legend": SELL_LEGEND_KEY}[kind]) is True

    def _sell_button(self):
        return self._find(
            self._boxes(self.next_frame(), scene.SELL_ROW_ROI, "一键出售"), scene.SELL_ALL_WORDS
        )

    def _selecting(self) -> bool:
        return self._has(
            self._words(self.next_frame(), scene.SELECT_ROI, "请选择出售"), scene.SELECT_WORDS
        )

    def _filter_list(self):
        """The open drop-down's boxes, or None when it is folded away."""
        boxes = self._boxes(self.next_frame(), scene.FILTER_LIST_ROI, "筛选")
        return boxes if self._find(boxes, scene.FILTER_ANY_WORDS) else None

    def _filter_row(self, boxes, kind: str) -> float | None:
        """The y of ``kind``'s line: its own word, else counted from a line
        that reads well (live 2K 繁中 read 「一般」 as 「般」 every time; 传说
        sits below a scroll, which moves every line up one row)."""
        box = self._find(boxes, scene.FILTER_LINE_WORDS[kind])
        if box is not None:
            return float(box.y) + float(box.height) / 2
        for other, words in scene.FILTER_LINE_WORDS.items():
            if other == kind or other == "normal":
                continue
            box = self._find(boxes, words)
            if box is not None:
                step = scene.FILTER_KINDS.index(kind) - scene.FILTER_KINDS.index(other)
                return float(box.y) + float(box.height) / 2 + step * scene.FILTER_ROW_STEP
        return None

    def _set_filter(self, kind: str) -> bool:
        """筛选 → the kind's line → 筛选 again to fold the list away.  筛选 is
        a toggle: pressed only when the list is not open already (a second
        press folds it).  A line off the list (传说 below, 全体 above after a
        scroll) is dragged into view first.  The shells of every fish on
        screen are checked after it anyway."""

        def press_filter():
            self._click_reference(*scene.FILTER_POINT)  # 不用确认：_press_until 看下拉列表开没开

        if self._filter_list() is None and not self._press_until(
            "筛选", press_filter, lambda: self._filter_list() is not None, seconds=2.0, tries=1
        ):
            return False
        top, bottom = scene.FILTER_ROW_SPAN
        for scroll in range(2):
            y = self._filter_row(self._filter_list() or [], kind)
            if y is not None and top <= y <= bottom:
                break
            if scroll:
                return False
            up = kind == "legend" or (y is not None and y > bottom)
            self._drag_reference(*(scene.FILTER_SCROLL if up else scene.FILTER_SCROLL[::-1]))
        self._click_reference(
            scene.FILTER_ROW_X, round(y)
        )  # 不用确认：下面收起列表后看格子里的贝壳
        self.sleep(0.4)
        if self._filter_list() is None:
            return True  # the pick folded it
        return self._press_until(
            "收起筛选", press_filter, lambda: self._filter_list() is None, seconds=2.0, tries=1
        )

    def _settled_cells(self, kind: str) -> list[str]:
        """The bag cells once the grid has stopped sliding (round 9d: right
        after the 筛选 switch two cells read "unknown" while the grid still
        moved and a whole sale was refused).  Only "unknown" cells are waited
        out, up to BAG_SETTLE_TRIES looks; any other kind ends the wait at
        once and only_kind still refuses it."""
        frame = self.next_frame()
        cells = scene.bag_cells(frame)
        for _ in range(BAG_SETTLE_TRIES - 1):
            fish = [c for c in cells if c != "empty"]
            if "unknown" not in fish or any(c not in ("unknown", kind) for c in fish):
                break
            self.sleep(BAG_SETTLE_SECONDS)  # 自己等：格子滑动停下再认一次，最多 BAG_SETTLE_TRIES 次
            frame = self.next_frame()
            cells = scene.bag_cells(frame)
        checked = scene.checked_shells(frame, kind, cells)
        if checked is not None:
            if checked != cells:
                self.log_info(f"{LABEL}：已按贝壳数量复核，背包中仅有{KIND_NAMES[kind]}。")
            return checked
        fish = set(cells) - {"empty", "unknown"}
        if len(fish) <= 1:
            # 颜色全空、计数却有鱼时也不能当作背包已空。多种鱼混在一起时，
            # 仍沿用原来的筛选失败恢复流程，尚未触及选择或出售按钮。
            self._sell_blocked = f"无法核实{KIND_NAMES[kind]}的贝壳颜色和数量，已取消出售"
            return cells if "unknown" in cells or scene.others_picked(cells, kind) else ["unknown"]
        return cells

    def _sell_kind(self, kind: str, *, before_start: bool = False) -> str:
        """One sale under one 筛选: "sold", "none" or "failed"."""
        name = KIND_NAMES[kind]
        if not self._set_filter(kind):
            self.log_warning(f"{LABEL}：未能切换到「{name}」筛选，已取消出售。")
            return "failed"
        cells = self._settled_cells(kind)
        if all(cell == "empty" for cell in cells):
            return "none"
        if not scene.only_kind(cells, kind):
            self.log_warning(
                f"{LABEL}：筛选「{name}」后无法确认鱼种（{_cell_summary(cells)}），已取消出售。"
            )
            return "failed"
        high = scene.grid_high(self.next_frame())  # 全选 hides the grid's height
        button = self._until(self._sell_button, 2.0)
        if button is None:
            seen = self._words(self.next_frame(), scene.SELL_ROW_ROI, "一键出售") or "未识别到文字"
            self.log_info(
                f"{LABEL}：未识别到「一键出售」（右下角显示「{seen}」），尝试点击固定位置。"
            )

        def press_sell():
            if button is None:
                self._click_reference(*scene.SELL_ALL_POINT)  # 不用确认：_press_until 看「请选择…」
            else:
                self._click_reference_box(button)  # 不用确认：_press_until 看「请选择…」

        if not self._press_until("一键出售", press_sell, self._selecting, tries=1):
            self._sell_blocked = "未能打开出售选择界面，已停止，不会重复提交"
            return "failed"
        if not scene.select_all_on(self.next_frame()):
            self._press_until(
                "全选",
                lambda: self._click_reference(
                    *scene.SELECT_ALL_POINT
                ),  # 不用确认：只切换一次，下方按最新画面核对开关、数量和鱼种
                lambda: scene.select_all_on(self.next_frame()),
                seconds=2.0,
                tries=1,
            )
        frame = self.next_frame()
        picked = scene.bag_cells(frame, picked=True, high=high)
        selected = scene.select_all_on(frame)
        none = scene.nothing_selected(self._words(frame, scene.SELECTED_COUNT_ROI, "选了几条"))
        checked = scene.checked_shells(frame, kind, picked, picked=True)
        if none or not selected or not scene.only_kind(checked or [], kind):
            self._click_reference(
                *scene.SELECT_CANCEL_POINT
            )  # 不用确认：取消选择，接着把筛选切回全体
            self.sleep(0.5)
            if none and checked is not None:
                return "none"
            self._sell_blocked = (
                f"全选后无法确认所有鱼均为{name}（{_cell_summary(picked)}），已取消出售"
            )
            return "failed"

        def confirm_box():
            boxes = self._boxes(self.next_frame(), scene.DIALOG_ROI, "出售确认")
            if not self._find(
                boxes, scene.SELL_DIALOG_WORDS
            ):  # 有备案：只重复识别，超时后不再提交
                return None
            return self._find_button(boxes, scene.CONFIRM_WORDS)

        def check_sale():
            settings = self._read_settings()
            allowed = (
                settings.get(CLEAR_FIRST_KEY) if before_start else settings.get(SELL_KEY, True)
            )
            if (
                allowed is not True
                or stop_mode(settings.get(STOP_KEY)) == STOP_FULL
                or (kind != "normal" and not self._sells(kind))
            ):
                raise _FishingSettingsUnavailable(f"出售设置已变化，已停止出售{name}")

        def submit():
            check_sale()
            self._click_reference(*scene.SELECT_OK_POINT)  # 不用确认：下方检查出售弹窗

        if not self._press_until("出售 ✓", submit, confirm_box, tries=1):
            raise _FishingSaleUnconfirmed("未能核实出售确认窗口，已停止，不会重复提交")

        box = confirm_box()
        if box is None:
            raise _FishingSaleUnconfirmed("出售确认窗口已变化，已停止，不会重复提交")
        check_sale()
        if not self._press_until(
            "出售·确认",
            lambda: self._click_reference_box(box),  # 不用确认：下方复核弹窗关闭并返回背包
            lambda: not self._selecting() and confirm_box() is None,
            tries=1,
        ):
            raise _FishingSaleUnconfirmed("未能确认出售结果，请核对背包，不会重复提交")
        return "sold"

    # ---- bait and the game's own auto fishing -------------------------

    def _bait_limits(self) -> tuple[int, int]:
        def number(key, default):
            try:
                return max(0, min(BAIT_LIMIT, int(self.config.get(key, default))))
            except (TypeError, ValueError):
                return default

        low = number(BAIT_MIN_KEY, BAIT_MIN_DEFAULT)
        high = number(BAIT_MAX_KEY, BAIT_MAX_DEFAULT)
        return low, max(high, low)

    def bait_count(self, frame=None) -> int | None:
        """面鱼饵 left, read on the scene's top bar (None: not read)."""
        frame = self.next_frame() if frame is None else frame
        roi = scene.BAIT_COUNT_ROI
        return scene.bait_count(self._words(frame, roi, "鱼饵数量"))

    def restock_bait(self) -> bool:
        """At idle: fewer 面鱼饵 than BAIT_MIN_KEY → buy up to BAIT_MAX_KEY in
        the scene's shop.  True when the shop was opened (the scene needs to
        settle again).  A purchase that did not add up turns buying off for
        the run (never presses 购买 on a guess)."""
        self._restock_due = False
        if self.config.get(BUY_BAIT_KEY) is not True or self._buy_off:
            return False
        low, high = self._bait_limits()
        have = self._until(self.bait_count, 1.0, step=0.2)
        if have is None:
            self.log_info(f"{LABEL}：未识别到饵团库存，跳过本次补充。")
            return False
        self.info_set("鱼饵", f"剩余 {have} 份")
        if have >= low or high <= have:
            return False
        want = self._bait_affordable(min(high - have, scene.BUY_MAX_ONCE))
        if want <= 0:
            return False
        self.info_set("当前阶段", "补充饵团")
        self.log_info(f"{LABEL}：剩余饵团 {have} 份，计划购买 {want} 份，补充至 {have + want} 份。")
        bought = self._buy_bait(want)
        self._back_from_shop()
        if not bought:
            self._buy_off = True
            return True
        after = self._until(
            lambda: (lambda n: n if n is not None and n != have else None)(self.bait_count()),
            4.0,
            step=0.3,
        )
        if after is None or after <= have:
            self._buy_off = True
            self.log_warning(
                f"{LABEL}：购买后饵团仍为 {have if after is None else after} 份，停止补充。"
            )
            return True
        self.baits_bought += after - have
        self.info_set("鱼饵", f"剩余 {after} 份（已购买 {self.baits_bought} 份）")
        self.log_info(f"{LABEL}：已购买 {after - have} 份饵团，当前库存 {after} 份。")
        return True

    def _idle_silver(self) -> int | None:
        return scene.idle_silver(self._boxes(self.next_frame(), scene.IDLE_COINS_ROI, "银币"))

    def _bait_affordable(self, want: int) -> int:
        """余额不足时优先留给已开启的鱼竿升级，否则按实际购买力补充饵团。"""
        silver = self._idle_silver()
        if silver is None or silver >= want * scene.BAIT_PRICE:
            # 顶栏未读到银币时沿用原补货数量，仍需在购买框核对总价。
            return want
        if (
            self.config.get(BUY_ROD_KEY) is True
            and not self._rod_off
            and rods.cheapest_wanted(self._rod_owned or set(), self._wanted_rods()) is not None
        ):
            reason = "优先为升级鱼竿保留银币"
        elif silver < scene.BAIT_PRICE:
            reason = "不足以购买一份饵团"
        else:
            return silver // scene.BAIT_PRICE
        if not getattr(self, "_bait_short_said", False):
            self._bait_short_said = True
            self.log_info(f"{LABEL}：剩余 {silver:,} 银币，{reason}。卖鱼后将重新检查余额。")
        return 0

    def _shop_open(self) -> bool:
        return self._has(self._title(self.next_frame()), scene.SHOP_TITLE)

    def _open_shop(self) -> bool:
        """T (or its icon) until the 商店 title shows."""

        def press_shop():
            if not self._send_game_key(scene.SHOP_KEY, TAP_SECONDS):
                self._click_reference(*scene.SHOP_POINT)  # 不用确认：_press_until 看商店标题

        return self._press_until("商店", press_shop, self._shop_open, seconds=3.0)

    def _buy_box(self, item_names=scene.BAIT_NAME_WORDS, *, frame=None):
        """商品名称和右下角购买按钮必须同时出现，避免误认底层货架。"""
        boxes = self._boxes(
            self.next_frame() if frame is None else frame, scene.BUY_BOX_ROI, "购买框"
        )
        if self._find(boxes, item_names) and scene.buy_button_shown(boxes):
            return boxes
        return None

    def _submit_purchase(
        self, item_names, quantity: int, total: int, *, switch: str, limits=None
    ) -> bool:
        """购买前在同一帧复核商品、数量与银币总价，购买和二次确认均不补点。"""

        def authorized():
            settings = self._read_settings()
            if settings.get(switch) is not True:
                return False
            if switch == BUY_ROD_KEY and total in ROD_TIER_KEYS:
                rod = selected_rod(settings, total)
                return quantity == 1 and rod is not None and rod.names == item_names
            return (
                switch == BUY_BAIT_KEY
                and item_names == scene.BAIT_NAME_WORDS
                and 0 < quantity <= scene.BUY_MAX_ONCE
                and total == quantity * scene.BAIT_PRICE
                and self._bait_limits() == limits
            )

        def matches(frame):
            if self.config.get(switch) is not True:
                return False
            boxes = self._buy_box(item_names, frame=frame)
            if not boxes or scene.mentions_other_currency(boxes):
                return False
            line = self._words(frame, scene.BUY_LINE_ROI, "购买数量")
            return scene.buy_line(line) == (quantity, total)

        def box():
            return self._buy_box(item_names)

        if not self._until(lambda: matches(self.next_frame()), BUY_LINE_READ_SECONDS):
            self.log_warning(
                f"{LABEL}：未通过购买核对，已取消（数量 {quantity}，总价 {total:,} 银币）。"
            )
            if box():
                self._close_buy_box(box)
            return False

        confirmed = False

        def done():
            nonlocal confirmed
            frame = self.next_frame()
            boxes = self._boxes(frame, scene.DIALOG_ROI, "购买确认")
            confirm = self._find_button(boxes, scene.CONFIRM_WORDS)
            if confirm is not None:
                if (
                    not confirmed
                    and normalize_ocr_text(confirm.name) in scene.CONFIRM_WORDS
                    and self._find(boxes, ("是否购买",))
                    and not scene.mentions_other_currency(boxes)
                    and matches(frame)
                ):
                    if not authorized():
                        raise _FishingSettingsUnavailable("购买设置已变化，已中止购买")
                    confirmed = True
                    self._click_reference_box(confirm)  # 不用确认：下一轮检查弹窗是否消失。
                return False
            return self._buy_box(item_names, frame=frame) is None

        if not authorized():
            self.log_warning(f"{LABEL}：购买设置已变化，已取消本次购买。")
            if box():
                self._close_buy_box(box)
            return False
        self._click_reference(*scene.BUY_POINT)  # 不用确认：等待购买框关闭，再核查库存。
        if not self._until(done, STUCK_SECONDS) and box():
            self._close_buy_box(box)
        return True

    def _buy_amount(self) -> tuple[int, int | None] | None:
        text = self._words(self.next_frame(), scene.BUY_LINE_ROI, "购买数量")
        return scene.buy_line(text)

    def _buy_bait(self, want: int) -> bool:
        """Shop → 购买 → 面鱼饵 → set ``want`` → check 「N个 ◎ N×300」 → 购买."""
        limits = self._bait_limits()
        if not self._open_shop():
            return False

        def bait_cell():
            boxes = self._boxes(self.next_frame(), scene.SHOP_LIST_ROI, "商店购买页")
            return self._find(
                boxes, scene.BAIT_NAME_WORDS
            )  # 有备案：_press_until 反复调用、没看到再按

        if not self._press_until(
            "购买页",
            lambda: self._click_reference(*scene.SHOP_TAB_POINT),  # 不用确认：下方检查饵团商品
            bait_cell,
            seconds=2.0,
        ):
            return False
        if not self._press_until(
            "饵团",
            lambda: self._click_reference(*scene.BAIT_CELL_POINT),  # 不用确认：下方核对购买框
            self._buy_box,
            seconds=2.0,
        ):
            return False
        if not self._set_buy_amount(want):
            self._close_buy_box(self._buy_box)
            return False
        return self._submit_purchase(
            scene.BAIT_NAME_WORDS, want, want * scene.BAIT_PRICE, switch=BUY_BAIT_KEY, limits=limits
        )

    def _set_buy_amount(self, want: int) -> bool:
        """MIN (→ 0), +10 for the tens, ＋ for the rest; read back each time."""
        presses = 0

        def read():
            amount = self._until(self._buy_amount, 1.0, step=0.15)
            return None if amount is None else amount[0]

        self._click_reference(*scene.BUY_MIN_POINT)  # 不用确认：下面读数量
        self.sleep(0.2)
        now = read()
        while (
            now is not None and now != want and presses < 40
        ):  # 会补点：每按一下读回数量，读不到就停
            if want - now >= 10:
                point = scene.BUY_PLUS10_POINT
            elif want > now:
                point = scene.BUY_PLUS_POINT
            else:
                point = scene.BUY_MINUS_POINT
            self._click_reference(*point)  # 不用确认：下面读数量
            presses += 1
            self.sleep(0.15)
            now = read()
        if now != want:
            self.log_warning(f"{LABEL}：数量与目标不符（目标 {want}，识别值 {now}），已取消购买。")
            return False
        return True

    def _close_buy_box(self, box) -> None:
        """✕, then wait for the fade: a rod's cell lies under the ✕, and a
        second press on the fading box opened that rod's own (2K 2026-12-22)."""
        self._click_reference(*scene.BUY_CLOSE_POINT)  # 不用确认：之后 _back_from_shop 再看
        self._until(lambda: box() is None, 1.5)

    def _back_from_shop(self) -> None:
        """Out of the shop to the scene (top-left back arrow, Esc as backup)."""
        for _ in range(3):  # 会补点：最多 3 次
            if self._buy_box() is not None:
                self._close_buy_box(self._buy_box)
                continue
            if not self._shop_open():
                return
            self._click_reference(*scene.SHOP_BACK_POINT)  # 不用确认：下一圈看商店标题还在不在
            if self._until(lambda: not self._shop_open(), 2.0):
                return
        self._send_game_key(ESC, TAP_SECONDS)

    # ---- a better rod ---------------------------------------------------

    def _wanted_rods(self) -> tuple:
        """The rod picked for each tier that is not 不买."""
        return tuple(
            rod for price in rods.TIER_PRICES if (rod := selected_rod(self.config, price))
        )

    def _shop_cells(self):
        """The 购买 tab's rod cells, once every rod sold up to 50,000 shows."""
        cells = rods.shop_cells(self._boxes(self.next_frame(), rods.SHOP_GRID_ROI, "商店鱼竿"))
        seen = {cell.rod.id for cell in cells}
        return cells if all(rod_id in seen for rod_id in rods.SURE_IN_SHOP) else None

    def upgrade_rod(self) -> bool:
        """At idle: with 自动买更好的钓竿 on and silver enough, buy the dearest
        switched-on tier's rod above the best one owned, then wear it.  True
        when the shop or the bag was opened (the scene needs to settle
        again).  Anything that does not add up turns it off for the run."""
        self._rod_due = False
        if self.config.get(BUY_ROD_KEY) is not True or self._rod_off:
            return False
        wanted = self._wanted_rods()
        need = rods.cheapest_wanted(self._rod_owned or set(), wanted)
        if need is None:
            return False
        idle_silver = self._idle_silver()
        if idle_silver is not None and idle_silver < need:
            return False  # not enough yet: looked at again after the next sale
        self.info_set("当前阶段", "检查鱼竿")
        if not self._open_shop() or not self._press_until(
            "购买分页",
            lambda: self._click_reference(
                *scene.SHOP_TAB_POINT
            ),  # 不用确认：_press_until 看钓竿格子
            self._shop_cells,
            seconds=2.0,
        ):
            self._rod_off = True
            self.log_warning(f"{LABEL}：未能识别完整的鱼竿列表，本次不购买。")
            self._back_from_shop()
            return True
        cells = self._until(self._shop_cells, 1.0) or []
        if any(cell.owned is None for cell in cells):
            self._rod_off = True
            unread = "、".join(cell.rod.cn for cell in cells if cell.owned is None)
            self.log_warning(f"{LABEL}：无法确认是否已拥有{unread}，本次不购买鱼竿。")
            self._back_from_shop()
            return True
        owned = {cell.rod.id for cell in cells if cell.owned}
        self._rod_owned = owned
        silver = rods.silver_of(self._words(self.next_frame(), rods.SILVER_ROI, "商店银币"))
        rod = rods.pick(owned, silver, wanted)
        if rod is None:
            self.log_info(
                f"{LABEL}：暂无可购买的升级鱼竿（余额 {silver if silver is not None else '未知'}，"
                f"已有最高级鱼竿为{self._best_rod_name(owned)}）。"
            )
            self._back_from_shop()
            return True
        cell = next(cell for cell in cells if cell.rod.id == rod.id)
        if cell.price != rod.price:
            self._rod_off = True
            self.log_warning(f"{LABEL}：未能核实{rod.cn}售价为 {rod.price:,} 银币，取消购买。")
            self._back_from_shop()
            return True
        self.info_set("当前阶段", "购买鱼竿")
        self.log_info(f"{LABEL}：余额 {silver:,} 银币，准备购买{rod.cn}（{rod.price:,} 银币）。")
        bought = self._buy_rod(cell)
        self._back_from_shop()
        if not bought:
            self._rod_off = True
            return True
        owned.add(rod.id)
        self.rods_bought.append(rod.cn)
        self.info_set("鱼竿", f"已购买{rod.cn}")
        if not self._wear_rod(rod):
            self._rod_off = True
            self.log_warning(
                f"{LABEL}：已购买{rod.cn}，但未能自动装备。继续使用原鱼竿，"
                "可在钓鱼包的「渔具」页手动更换。"
            )
        else:
            self._rod_due = True  # silver may pay for the next tier too
        return True

    @staticmethod
    def _best_rod_name(owned) -> str:
        best = max(
            (rods.BY_ID[i] for i in owned if i in rods.BY_ID), key=lambda r: r.level, default=None
        )
        return best.cn if best is not None else "旧鱼竿"

    def _buy_rod(self, cell) -> bool:
        """Cell → its buy box (name + 「1个 ◎ price」) → 购买 → the cell turns
        「购买成功」/「购买完成」."""
        rod = cell.rod
        if not self._press_until(
            rod.cn,
            lambda: self._click_reference(cell.x, cell.y),  # 不用确认：_press_until 看购买框
            lambda: self._buy_box(rod.names),
            seconds=2.0,
        ):
            return False
        if not self._submit_purchase(rod.names, 1, rod.price, switch=BUY_ROD_KEY):
            return False

        def owned_now():
            cells = self._shop_cells()
            return next((c.owned for c in cells or () if c.rod.id == rod.id), None)

        if self._until(owned_now, 3.0, step=0.3):
            self.log_info(f"{LABEL}：已确认购买{rod.cn}。")
            return True
        self.log_warning(f"{LABEL}：未确认拥有{rod.cn}，本次不再尝试购买。")
        return False

    def _wear_rod(self, rod) -> bool:
        """钓鱼包 → 渔具 → the rod's card → 更换 → 「穿戴中」 on it → back."""

        def bag_open():
            return self._has(self._title(self.next_frame()), scene.BAG_TITLE_WORDS)

        def press_bag():
            if not self._send_game_key(scene.BAG_KEY, TAP_SECONDS):
                self._click_reference(*scene.BAG_POINT)  # 不用确认：_press_until 看背包标题

        if not self._press_until("钓鱼包", press_bag, bag_open):
            return False

        def card():
            return rods.gear_cards(self._boxes(self.next_frame(), rods.GEAR_ROI, "渔具")).get(
                rod.id
            )

        def any_card():
            return bool(rods.gear_cards(self._boxes(self.next_frame(), rods.GEAR_ROI, "渔具")))

        worn = False
        if self._press_until(
            "渔具页",
            lambda: self._click_reference(*rods.GEAR_TAB_POINT),  # 不用确认：下方检查鱼竿卡片
            any_card,
            seconds=2.0,
        ):
            at = self._until(card, 1.0)
            if at is None:
                # 15 rods = 3 rows of 5: the third needs the list scrolled.
                x, y = rods.GEAR_SCROLL_POINT
                self.scroll_client(
                    (x / REFERENCE_WIDTH, y / REFERENCE_HEIGHT),
                    -1,
                    count=rods.GEAR_SCROLL_NOTCHES,
                    interval=0.05,
                    after_sleep=0.8,
                )
                at = self._until(card, 1.5)
            if at is None:
                self.log_warning(f"{LABEL}：未在钓鱼包的「渔具」页找到{rod.cn}。")
            else:
                self._click_reference(*at)  # 不用确认：下面按更换后看「穿戴中」

                def wearing():
                    return (
                        rods.worn_rod(self._boxes(self.next_frame(), rods.GEAR_ROI, "渔具"))
                        == rod.id
                    )

                worn = self._press_until(
                    "更换",
                    lambda: self._click_reference(
                        *rods.CHANGE_POINT
                    ),  # 不用确认：_press_until 看「穿戴中」移到这支
                    wearing,
                    seconds=2.0,
                )
                if worn:
                    self.log_info(f"{LABEL}：已装备{rod.cn}。")
            # The bag opens on its 鱼 tab for selling: leave it there.
            self._click_reference(*rods.FISH_TAB_POINT)  # 不用确认：卖鱼时自己再看格子
        self._close_bag()
        return worn

    def _bait_due(self) -> bool:
        return (
            self.config.get(BAIT_KEY) is True
            and not self._bait_off
            and monotonic() >= self._bait_next
        )

    def use_bait(self) -> bool:
        """Key 1: with no bait effect on the game asks 「是否使用1个面鱼饵？」
        (确认 uses one); with the effect on nothing happens.  True when a
        dialog was handled (the scene needs to settle again)."""
        self._bait_next = (  # 自己等：饵团效果未结束，稍后检查
            monotonic() + BAIT_LOOK_SECONDS
        )
        if not self._send_game_key(scene.BAIT_KEY, TAP_SECONDS):
            self._click_reference(*scene.BAIT_POINT)  # 不用确认：下面看有没有跳确认框

        def dialog():
            boxes = self._boxes(self.next_frame(), scene.BAIT_DIALOG_ROI, "鱼饵")
            return (
                boxes if self._find(boxes, scene.BAIT_DIALOG_WORDS + scene.CANCEL_WORDS) else None
            )

        def asking():
            # Not 「鱼饵」 alone: 「已使用1个面鱼饵」 shows there right after 确认
            # (live 2K T2: read as the ask still open, 确认 pressed again).
            boxes = self._boxes(self.next_frame(), scene.BAIT_DIALOG_ROI, "鱼饵")
            return bool(self._find(boxes, scene.BAIT_USE_WORDS + scene.CANCEL_WORDS))

        boxes = self._until(dialog, 1.5)
        if not boxes:
            return False
        confirm = self._find_button(boxes, scene.CONFIRM_WORDS)
        if self._find(boxes, scene.BAIT_USE_WORDS) and confirm is not None:
            if (
                self._read_settings().get(BAIT_KEY) is not True
                or scene.mentions_other_currency(boxes)
            ):
                raise _FishingSettingsUnavailable("未能核实饵团使用设置或费用，已停止任务")
            if self._press_until(
                "用鱼饵·确认",
                lambda: self._click_reference_box(confirm),  # 不用确认：下方复核弹窗关闭
                lambda: not asking(),
                seconds=2.0,
                tries=1,
            ):
                self.baits_used += 1
                self._restock_due = True
                self._bait_next = monotonic() + scene.BAIT_SECONDS + 5  # 自己等：鱼饵效果 15 分钟
                self.info_set("鱼饵", f"已使用 {self.baits_used} 份")
                self.log_info(f"{LABEL}：已使用 1 份饵团，效果持续 15 分钟。")
                return True
        # Some other ask (no bait left, a shop…): never confirm it.
        self._bait_off = True
        cancel = self._find_button(boxes, scene.CANCEL_WORDS)
        if cancel is not None:
            self._click_reference_box(cancel)  # 不用确认：之后 settle_idle 看回到待机
        else:
            self._send_game_key(ESC, TAP_SECONDS)
        self.log_info(
            f"{LABEL}：未识别到使用饵团的确认窗口，本次任务不再使用饵团。"
        )
        return True

    def game_auto_on(self, frame) -> bool:
        return self._has(
            self._words(frame, scene.GAME_AUTO_ROI, "自动钓鱼中"), scene.GAME_AUTO_WORDS
        )

    def end_game_auto(self) -> bool:
        """F5 turned on the game's own 自动钓鱼: Esc, then close its result."""
        self.log_info(f"{LABEL}：游戏内自动钓鱼（F5）已开启，按 Esc 关闭。")

        def result_shown():
            return self._has(
                self._words(self.next_frame(), scene.GAME_AUTO_RESULT_ROI, "自动钓鱼结果"),
                scene.GAME_AUTO_RESULT_WORDS,
            )

        if not self._press_until(
            "结束自动钓鱼", lambda: self._send_game_key(ESC, TAP_SECONDS), result_shown, seconds=3.0
        ):
            return False
        return self._press_until(
            "关自动钓鱼结果",
            lambda: self._click_reference(
                *scene.GAME_AUTO_RESULT_CLOSE
            ),  # 不用确认：_press_until 看结果框关掉
            lambda: not result_shown(),
            seconds=2.0,
        )

    def _close_bag(self) -> bool:
        return self._press_until(
            "关背包",
            lambda: self._click_reference(
                *scene.BAG_BACK_POINT
            ),  # 不用确认：_press_until 看回到钓鱼场景
            lambda: self.in_fishing_scene(self.next_frame()),
        )


def _cell_summary(cells: list[str]) -> str:
    names = {"normal": "一般", "rare": "稀有", "legend": "传说", "unknown": "认不出"}
    counts = {}
    for cell in cells:
        if cell != "empty":
            counts[cell] = counts.get(cell, 0) + 1
    return "、".join(f"{names[k]} {n}" for k, n in counts.items()) or "没有鱼"
