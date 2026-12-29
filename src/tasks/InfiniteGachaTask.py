"""特别无限抽抽乐: draw again until the result is what the player wants.

Leo 2026-12-04: the 3.5 anniversary 「特别无限抽抽乐」 can be redrawn for free
until the player buys a result.  The player picks costumes and/or a least
number of UR on the 无限抽抽乐 page; both set = both must hold.

The player opens the pull and draws once; the task starts on its result
page (it is not a 主页 task and never leaves the page).  Each round:

1. read the ten cards (src/tasks/infinite_gacha.py) twice, the same both
   times (cards still flipping in are never judged);
2. what the player asked for → stop, keep the picture, call the player
   (sound + card, also out of the 桌面分身).  Never anything more:
   **确定结果 / 购买 is a real payment and is never pressed** — every click
   of this task goes through ``_click_safe``, which refuses the buy corner;
3. else 再抽一次 → the 「特别无限抽抽乐」 dialog's 确认 (it only redraws,
   Leo 2026-12-04) → skip the animation (top right, like 免费抽抽乐) →
   the new result page.

A result page that cannot be read whole is never drawn away: after a few
looks the run stops and calls the player.  A close but not sure costume is
looked at on a few more frames, then its card is opened and its name read;
only a name nobody matches still stops for the player (a good result drawn
away is gone for good).
"""

from __future__ import annotations

from dataclasses import replace
from time import monotonic

import numpy as np
from qfluentwidgets import FluentIcon

from src.tasks import infinite_gacha as gacha
from src.tasks.BaseBD2Task import BaseBD2Task
from src.tasks.task_vision_mixin import TaskVisionMixin
from src.utils import player_call
from src.utils.ocr_utils import keyword_match_count
from src.utils.stop_exc import reraise_if_stopping
from src.utils.wait_limits import LOADING_MAX_SECONDS, STUCK_SECONDS, StillTimer

LABEL = "无限抽抽乐"
WANTED_KEY = "想要的服装"
MIN_UR_KEY = "最少UR数量"
MAX_DRAWS_KEY = "最多重抽次数"
POOL_KEY = "范围服装"
POOL_MIN_KEY = "范围至少几张"
MODE_KEY = "停止方式"
MODE_WANTED = "指定服装"
MODE_POOL = "范围"
DEFAULT_MAX_DRAWS = 1000
MAX_DRAWS_LIMIT = 9999

# 1920x1080 reference (Leo's 2K frames 2026-12-04).
BUTTONS_ROI = (1320, 940, 600, 140)  # 再抽一次 + 确定结果/购买
DIALOG_ROI = (680, 360, 560, 400)  # 「特别无限抽抽乐」 … 取消 / 确认
REROLL_POINT = (1462, 1000)  # measured centre, 2K clone 2026-12-04
DIALOG_OK_POINT = (1044, 674)  # measured centre (取消 874,674)
SKIP_POINT = (1770, 60)  # the animation's ⏭ (免费抽抽乐's skip spot)
# A card's detail popup (tap the face, bar y - 150, e.g. 416,517): the first
# lines are the costume and character names, then 「服装」; ✕ top right closes
# it and the same ten cards are back.
DETAIL_TAP_ABOVE = 150  # px above the star bar (1080p)
DETAIL_NAME_ROI = (480, 320, 560, 140)  # costume name, character, 「服装」
DETAIL_CLOSE_POINT = (1420, 323)  # the popup's ✕
DETAIL_WORDS = ("服装",)
DETAIL_WAIT = 2.0  # s for the popup to open, and again to close
# The 确定结果/购买 button and everything right of 再抽一次 below it: no
# click of this task may land here, whatever any read says.
BUY_BOX = (1575, 940, 1920, 1080)  # x0, y0, x1, y1

REROLL_WORDS = ("再抽一次",)
BUY_WORDS = ("确定结果", "购买")
DIALOG_TITLE_WORDS = ("无限抽抽乐",)
DIALOG_OK_WORDS = ("确认",)
DIALOG_CANCEL_WORDS = ("取消",)
# A dialog with these is not ours (a shop, a payment): nothing is pressed.
SPEND_WORDS = ("充值", "储值", "钻石", "结帐", "结账", "支付")

# Leo 2026-12-04 「这个速度要快 因为要重复一直刷…我希望可以做到按钮秒点」:
# no fixed waits, a button is pressed the moment it shows.
LOOK_GAP = 0.05
STABLE_GAP = 0.12  # the second read of a result page
PRESS_AGAIN_AFTER = 1.2  # the same screen still there: press once more
OLD_PAGE_AFTER_OK = 3.0  # after 确认 the old page may show this long
PRESSES_MAX = 3  # per button per round
SKIP_GAP = 0.2
# Fast looks: once OCR has found 再抽一次 and the dialog's title/确认, their
# pixels are kept and later looks compare pixels only (a few ms, no OCR).
SNAP_ALIKE = 0.92  # zero-mean correlation of a kept button and the frame
SNAP_BRIGHTNESS = 0.15  # and its brightness within 15% (a dimmed page is not it)
# The whole button and a rim around it, not just the words: sparkles drift
# over 再抽一次 (2K clone 2026-12-04, its words alone matched 0.86-0.90 page
# to page, so most fast looks missed); with the rim and a median blur that
# wipes the sparkles it matches 0.99, and the dimmed dialog is 150 darker.
SNAP_PAD_X = 0.8  # of the box width, each side
SNAP_PAD_Y = 0.8  # of the box height, each side
SNAP_BLUR = 9  # px median at 1080p (sparkles are a few px)
OCR_EVERY = 0.6  # s: an unknown screen is OCR-read at most this often
RELOOK_GAP = 0.25  # seconds between the extra looks at a 「not sure」 page
UNREADABLE_SECONDS = 3.0  # result buttons shown, cards not readable this long: stop
# 以面部轮廓区分结果页，避免把多张高星卡的流光误判为新一轮抽取。
SAME_FACES = 0.40
NEW_PAGE_STEADY = 0.5
STRAY_AFTER = 1.0
DIALOG_CANCEL_MIRROR = 874 + 1044


def max_draws(value) -> int:
    try:
        count = int(value)
    except (TypeError, ValueError):
        count = DEFAULT_MAX_DRAWS
    return max(1, min(MAX_DRAWS_LIMIT, count))


def min_ur(value) -> int:
    try:
        count = int(value)
    except (TypeError, ValueError):
        count = 0
    return max(0, min(gacha.CARD_COUNT, count))


def _costume_list(value) -> list[str]:
    if isinstance(value, str):
        value = [part for part in value.replace("，", ",").split(",")]
    if not isinstance(value, (list, tuple)):
        return []
    seen: list[str] = []
    for item in value:
        item = str(item or "").strip()
        if item and item not in seen and not gacha.left_out(item):
            seen.append(item)
    return seen


def wanted_costumes(value) -> tuple[str, ...]:
    return tuple(_costume_list(value)[: gacha.MAX_WANTED])


def pool_costumes(value) -> tuple[str, ...]:
    """The 范围: as many costumes as the player ticks (no five cap)."""
    return tuple(_costume_list(value))


def stop_mode(value) -> str:
    return MODE_POOL if value == MODE_POOL else MODE_WANTED


def pool_min(value) -> int:
    try:
        count = int(value)
    except (TypeError, ValueError):
        count = 0
    return max(0, min(gacha.CARD_COUNT, count))


def in_buy_box(x: float, y: float) -> bool:
    x0, y0, x1, y1 = BUY_BOX
    return x0 <= x <= x1 and y0 <= y <= y1


def crop_reference(frame, roi):
    """The part of ``frame`` a 1920x1080 ROI covers, and its offset (frame px)."""
    height, width = frame.shape[:2]
    sx, sy = width / gacha.REFERENCE_WIDTH, height / gacha.REFERENCE_HEIGHT
    x, y, w, h = roi
    left, top = int(x * sx), int(y * sy)
    right, bottom = min(width, int((x + w) * sx)), min(height, int((y + h) * sy))
    return frame[top:bottom, left:right], (left, top), (sx, sy)


def ok_point(box) -> tuple[float, float]:
    """Where to press 确认: the middle of the word the look found.

    YES-BD2 #144 (v0.5.55, 1080p 简中): 「按了确认框的确认没有反应」, the player
    「点击位置上调一点就行」.  The fixed point was measured on one 繁中
    dialog; the dialog is as tall as its text (the 「先前的10次抽抽乐结果将消失」
    line is not always there), so its buttons move up and down.  The word
    sits in the middle of its button (繁中 1080/1440: 1044,675 = the measured
    centre).  The fixed point only when no word box is known.
    """
    if box is None:
        return DIALOG_OK_POINT
    x = float(box.x) + float(box.width) / 2
    y = float(box.y) + float(box.height) / 2
    left, top, width, height = DIALOG_ROI
    if not (left <= x <= left + width and top <= y <= top + height):
        return DIALOG_OK_POINT
    return x, y


def snap_roi(box) -> tuple[int, int, int, int]:
    """A reference ROI around an OCR box (reference coordinates)."""
    pad_x = max(12, int(box.width * SNAP_PAD_X))
    pad_y = max(8, int(box.height * SNAP_PAD_Y))
    x = max(0, int(box.x) - pad_x)
    y = max(0, int(box.y) - pad_y)
    w = min(gacha.REFERENCE_WIDTH - x, int(box.width) + 2 * pad_x)
    h = min(gacha.REFERENCE_HEIGHT - y, int(box.height) + 2 * pad_y)
    return x, y, max(1, w), max(1, h)


def snap(frame, roi) -> np.ndarray | None:
    """Grey pixels of a reference ROI at reference size (any window size),
    median-blurred so drifting sparkles don't count."""
    import cv2

    part, _offset, (sx, _sy) = crop_reference(frame, roi)
    if part.size == 0:
        return None
    grey = cv2.cvtColor(part, cv2.COLOR_BGR2GRAY) if part.ndim == 3 else part
    kernel = max(3, int(round(SNAP_BLUR * sx)) | 1)
    if min(grey.shape[:2]) > kernel:
        grey = cv2.medianBlur(np.ascontiguousarray(grey), kernel)
    size = (max(1, roi[2] // 2), max(1, roi[3] // 2))
    return cv2.resize(grey, size, interpolation=cv2.INTER_AREA).astype(np.float32)


def snap_alike(kept: np.ndarray | None, seen: np.ndarray | None) -> bool:
    """The kept button is there: same shape (correlation) and brightness."""
    if kept is None or seen is None or kept.shape != seen.shape:
        return False
    kept_mean, seen_mean = float(kept.mean()), float(seen.mean())
    if abs(seen_mean - kept_mean) > SNAP_BRIGHTNESS * max(kept_mean, 1.0):
        return False
    a, b = kept - kept_mean, seen - seen_mean
    norm = float(np.sqrt((a * a).sum() * (b * b).sum()))
    if norm <= 1e-6:
        return False
    return float((a * b).sum()) / norm >= SNAP_ALIKE


def faces_signature(frame, page: gacha.Page) -> list[np.ndarray]:
    import cv2

    small = gacha.work_image(frame)
    size = (gacha.FACE_HALF, (gacha.FACE_TOP - gacha.FACE_BOTTOM) // 2)
    return [cv2.resize(gacha.detail(gacha.face(small, card)), size) for card in page.cards]


def same_faces(a: list[np.ndarray] | None, b: list[np.ndarray] | None) -> bool:
    """The same result page: every card shows the same costume's lines, the
    light sweeping over it or not."""
    if not a or not b or len(a) != len(b):
        return False
    for x, y in zip(a, b):
        x, y = x - x.mean(), y - y.mean()
        norm = float(np.sqrt((x * x).sum() * (y * y).sum()))
        if norm <= 1e-6 or float((x * y).sum()) / norm < SAME_FACES:
            return False
    return True


def cancel_point(ok_box) -> tuple[float, float]:
    """取消, the mirror of 确认 in the dialog (measured 874 and 1044)."""
    x, y = ok_point(ok_box)
    return DIALOG_CANCEL_MIRROR - x, y


class InfiniteGachaTask(TaskVisionMixin, BaseBD2Task):
    recover_home_on_failure = False
    start_from_home = False
    # The capsule on the game, like 推剧情's (Leo 2026-12-04 「和过剧情类似的悬
    # 浮视窗 但状态栏只要有抽取中以及抽取完成 然后一样可以隐藏 设定页打开」 +
    # 「抽到想要的才显示抽取完成」): its own eye hides it, the 无限抽抽乐 page
    # shows it again; 「抽取完成」 stays until the player moves on.
    status_bar_always = True
    status_bar_plain = True
    status_bar_key = "gacha_shown"  # game_status_bar.GACHA_KEY
    status_bar_linger = 1800.0

    # 付费选项附近的点击始终使用已校验的原始位置。
    _click_jitter_exact = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = LABEL
        self.description = (
            "特别无限抽抽乐：循环重抽直至满足目标服装或 UR "
            "数量条件后自动停止提醒，绝不会自动确认购买。"
        )
        self.icon = FluentIcon.GAME
        self.group_name = "活动"
        self.group_icon = FluentIcon.CALENDAR
        self.visible = False  # run from its own page
        self._init_vision_state()
        self.default_config.update(
            {
                WANTED_KEY: [],
                MIN_UR_KEY: 0,
                MAX_DRAWS_KEY: DEFAULT_MAX_DRAWS,
                POOL_KEY: [],
                POOL_MIN_KEY: 0,
                MODE_KEY: MODE_WANTED,
            }
        )
        self.config_description.update(
            {
                WANTED_KEY: "在无限抽抽乐页勾选的目标服装；单次结果同时包含全部所选服装时停止。",
                MIN_UR_KEY: (
                    "单次结果中至少包含指定数量的 UR（5★）"
                    "时停止；设为 0 表示不限制 UR 数量。"
                ),
                MAX_DRAWS_KEY: "达到设定的最大重抽次数后自动停止。",
                POOL_KEY: "在无限抽抽乐页勾选的服装范围（数量不限）。",
                POOL_MIN_KEY: "单次结果中至少命中多少件范围服装时停止；设为 0 表示不启用范围条件。",
                MODE_KEY: "指定服装（最多 5 套全部命中）或范围（命中指定数量），二选一。",
            }
        )
        self.config_type.update({MAX_DRAWS_KEY: {"min": 1, "max": MAX_DRAWS_LIMIT, "step": 1}})
        self.draws = 0
        self.last_page_line = ""
        self.got_it = False
        self._forget_buttons()

    def status_bar_step(self) -> str:
        return "抽取中"

    def status_bar_end(self) -> str | None:
        """「抽取完成」 only when the result is what the player asked for."""
        return "抽取完成" if self.got_it else None

    def _forget_buttons(self) -> None:
        self.kept = {}  # name -> (roi, pixels): 再抽一次, dialog title, 确认
        self.last_ocr = -1e9
        self.ocr_looks = 0

    # ---- settings -------------------------------------------------------

    def goal(self) -> gacha.Goal:
        ur = min_ur(self.config.get(MIN_UR_KEY))
        if stop_mode(self.config.get(MODE_KEY)) == MODE_POOL:
            return gacha.Goal(
                (),
                0,
                pool_costumes(self.config.get(POOL_KEY)),
                pool_min(self.config.get(POOL_MIN_KEY)),
            )
        return gacha.Goal(wanted_costumes(self.config.get(WANTED_KEY)), ur)

    # ---- reading --------------------------------------------------------

    def _words(self, frame, roi, name: str):
        """OCR boxes of a reference ROI, in 1920x1080 reference coordinates."""
        from types import SimpleNamespace

        part, (left, top), (sx, sy) = crop_reference(frame, roi)
        if part.size == 0:
            return []
        try:
            boxes = self.ocr(frame=part, threshold=0.2, log=False, name=name)
        except Exception as exc:
            reraise_if_stopping()
            self.info_set("OCR 错误", str(exc))
            return []
        return [
            SimpleNamespace(
                name=str(getattr(box, "name", "") or ""),
                x=(left + float(box.x)) / sx,
                y=(top + float(box.y)) / sy,
                width=float(box.width) / sx,
                height=float(box.height) / sy,
            )
            for box in boxes
            if getattr(box, "name", "")
        ]

    @staticmethod
    def _text(boxes) -> str:
        return " ".join(box.name for box in boxes)

    @staticmethod
    def _box_with(boxes, words):
        for box in boxes:
            if keyword_match_count(box.name, words, fuzzy_ratio=0.8):
                return box
        return None

    def _keep(self, name: str, frame, box) -> None:
        if name in self.kept or box is None:
            return
        roi = snap_roi(box)
        pixels = snap(frame, roi)
        if pixels is not None:
            self.kept[name] = (roi, pixels)

    def _kept_there(self, name: str, frame) -> bool:
        if name not in self.kept:
            return False
        roi, pixels = self.kept[name]
        return snap_alike(pixels, snap(frame, roi))

    @staticmethod
    def _kept_box(roi):
        from types import SimpleNamespace

        x, y, w, h = roi
        return SimpleNamespace(name="", x=x, y=y, width=w, height=h)

    def _fast_look(self, frame, page):
        """By kept pixels only; None when they don't settle it."""
        if self._kept_there("dialog_title", frame) and self._kept_there("dialog_ok", frame):
            return {"kind": "dialog", "ok": self._kept_box(self.kept["dialog_ok"][0])}
        if self._kept_there("reroll", frame):
            reroll = self._kept_box(self.kept["reroll"][0])
            if page.complete:
                # The button is back at full brightness only after every card
                # has landed (2K clone 2026-12-04: cards 1.2 s, buttons fade in
                # at 1.5 s), so one read is enough ("settled").
                return {"kind": "result", "page": page, "reroll": reroll, "settled": True}
            return {"kind": "result_unread", "page": page, "reroll": reroll}
        return None

    def _see(self):
        """Capture and look, timed (the round line says where time goes)."""
        started = monotonic()
        frame = self.capture_frame()
        captured = monotonic()
        seen = self._look(frame)
        timing = self.__dict__.setdefault("timing", {"looks": 0, "capture": 0.0, "look": 0.0})
        timing["looks"] += 1
        timing["capture"] += captured - started
        timing["look"] += monotonic() - captured
        return frame, seen

    def _round_line(self, seconds: float) -> str:
        timing = self.__dict__.pop("timing", None) or {"looks": 0, "capture": 0.0, "look": 0.0}
        looks = max(1, timing["looks"])
        return (
            f"{LABEL}：本轮耗时 {seconds:.1f} 秒，识别画面 {timing['looks']} 次，"
            f"截图均耗 {timing['capture'] * 1000 / looks:.0f} "
            f"ms，判定均耗 {timing['look'] * 1000 / looks:.0f} ms"
        )

    def _look(self, frame) -> dict:
        """What the frame is: result / dialog / spend / other, with its parts.

        Kept button pixels answer first (fast); OCR reads the rest, and on a
        known run an unknown screen at most every OCR_EVERY seconds (in
        between it is "other": the animation, which only gets ⏭)."""
        page = gacha.read_page(frame)
        fast = self._fast_look(frame, page)
        if fast is not None:
            return fast
        now = monotonic()
        if len(self.kept) == 3 and now - self.last_ocr < OCR_EVERY:
            # Not read (OCR rests): not known to be another screen either, so
            # a result read just before still counts (2K clone 2026-12-04:
            # these looks reset the 「read twice」 and a new page went unread
            # 10-17 s).
            return {"kind": "unknown"}
        self.last_ocr = now
        self.ocr_looks += 1
        return self._read_look(frame, page)

    def _read_look(self, frame, page) -> dict:
        """The OCR look; learns the buttons' pixels when it finds them."""
        buttons = self._words(frame, BUTTONS_ROI, "无限抽抽乐按钮")
        reroll = self._box_with(buttons, REROLL_WORDS)
        buy = keyword_match_count(self._text(buttons), BUY_WORDS, fuzzy_ratio=0.8)
        if reroll is not None and page.complete:
            self._keep("reroll", frame, reroll)
            return {"kind": "result", "page": page, "reroll": reroll}
        dialog = self._words(frame, DIALOG_ROI, "无限抽抽乐确认框")
        dialog_text = self._text(dialog)
        ok = self._box_with(dialog, DIALOG_OK_WORDS)
        if (
            ok is not None
            and keyword_match_count(dialog_text, DIALOG_TITLE_WORDS, fuzzy_ratio=0.8)
            and not keyword_match_count(dialog_text, SPEND_WORDS, fuzzy_ratio=0.9)
        ):
            self._keep("dialog_title", frame, self._box_with(dialog, DIALOG_TITLE_WORDS))
            self._keep("dialog_ok", frame, ok)
            return {"kind": "dialog", "ok": ok}
        if keyword_match_count(dialog_text, SPEND_WORDS, fuzzy_ratio=0.9):
            return {"kind": "spend", "text": dialog_text}
        if reroll is not None or buy:
            return {"kind": "result_unread", "page": page, "reroll": reroll}
        return {"kind": "other"}

    # ---- pressing -------------------------------------------------------

    def _click_safe(self, x: float, y: float, label: str) -> bool:
        """Every press of this task: never inside the buy corner."""
        if in_buy_box(x, y):
            self.log_warning(f"{LABEL}：「{label}」坐标落入「确定结果/购买」保护区，已拦截点击。")
            return False
        self._click_reference(
            int(round(x)), int(round(y)), after_sleep=0.0
        )  # 不用确认：调用处每次重看画面，没变才补按
        self.info_set("按下", label)
        return True


    # ---- the run --------------------------------------------------------

    def run(self):
        goal = self.goal()
        if goal.empty:
            message = "无限抽抽乐：尚未设置目标服装或最少 UR 数量，未启动。"
            self.info_set("状态", message)
            self.log_warning(message, notify=True)
            return False
        total = max_draws(self.config.get(MAX_DRAWS_KEY))
        self.draws = 0
        self.got_it = False
        self.handed = None
        self._forget_buttons()  # the window may have moved or resized since last run
        self.info_set("状态", f"{LABEL}：已启动，上限重抽 {total} 次。")
        self.info_set("目标", self._goal_line(goal))
        self.info_set("已重抽", f"0/{total}")
        round_started = None
        while True:
            result = self._read_result()
            if result is None:
                return self._stop_unread()
            frame, page = result
            if round_started is not None:
                self.log_info(self._round_line(monotonic() - round_started))
            self.__dict__.pop("timing", None)
            round_started = monotonic()
            verdict = gacha.judge(frame, page, goal, gacha.every_costume)
            if verdict.maybe:
                # Not sure: the 5★ shimmer moves on; re-read on a few more
                # frames so each card uses its best look.
                more = self._relook(page)
                if more:
                    verdict = gacha.judge(frame, page, goal, gacha.every_costume, more=more)
                    self.log_info(
                        f"{LABEL}：服装匹配置信度不足，补采 {len(more)} "
                        f"帧后判定：{self._verdict_word(verdict)}"
                    )
            if verdict.maybe:
                # Still not sure: open the card and read its name.
                verdict = self._read_names(page, verdict, goal)
                if verdict is None:
                    return self._stop_stuck("服装详情弹窗未能关闭，未回到结果页，已中止后续重抽")
            self._note_page(page, verdict, goal)
            if verdict.met:
                return self._stop_met(frame, page, verdict, goal)
            if verdict.maybe:
                return self._stop_maybe(frame, verdict)
            if self.draws >= total:
                message = (
                    f"{LABEL}：已达到重抽上限（{self.draws} 次），尚未抽中目标组合，已自动停止。"
                )
                self.info_set("状态", message)
                self.log_warning(message, notify=True)
                return True
            if not self._draw_again(faces_signature(frame, page)):
                return False
            self.draws += 1
            self.info_set("已重抽", f"{self.draws}/{total}")

    def _read_result(self):
        """A result page read twice the same; None when it can't be read."""
        handed = self.__dict__.pop("handed", None)
        if handed is not None:
            return handed
        unread_since = None
        last = None
        started = monotonic()
        stray = self._new_stray(started)
        while monotonic() - started <= LOADING_MAX_SECONDS:
            frame, seen = self._see()
            kind = seen["kind"]
            now = monotonic()
            if kind == "dialog":
                stray["dialog"] = now if stray["dialog"] is None else stray["dialog"]
            elif kind != "unknown":
                stray["dialog"] = None
            if self._close_stray(frame, seen, stray, now, dialog_too=True):
                # 清除遮挡后重新识别，但保持本次等待的总时限。
                unread_since, last = None, None
                self.sleep(LOOK_GAP)
                continue
            if kind == "result":
                page = seen["page"]
                if seen.get("settled") or (last is not None and page.same_cards(last)):
                    return frame, page
                last = page
                self.sleep(STABLE_GAP)
                continue
            if kind == "unknown":
                self.sleep(LOOK_GAP)  # not read this time; the last read still counts
                continue
            last = None
            if kind == "result_unread":
                unread_since = now if unread_since is None else unread_since
                if now - unread_since >= UNREADABLE_SECONDS:
                    return None
            elif unread_since is None and now - started > STUCK_SECONDS:
                return None
            self.sleep(LOOK_GAP)
        return None

    @staticmethod
    def _new_stray(now: float) -> dict:
        return {"dialog": None, "looked": now, "closed": 0}

    def _close_stray(self, frame, seen, stray: dict, now: float, dialog_too: bool = False) -> bool:
        """A popup that keeps the result page covered: the 「再抽一次」 dialog
        nobody answers (取消: the page under it is not judged yet) or a card's
        detail (✕; YES-BD2 #199 stood under one for 45 s).  True when closed."""
        if stray["closed"] >= PRESSES_MAX:
            return False
        kind = seen["kind"]
        if kind == "dialog":
            if not dialog_too or stray["dialog"] is None or now - stray["dialog"] < STRAY_AFTER:
                return False
            self.log_info(f"{LABEL}：「再抽一次」弹窗仍未关闭，先取消并核对当前结果。")
            self._click_safe(*cancel_point(seen.get("ok")), "取消")  # 不用确认：循环复核
        else:
            if kind not in ("other", "result_unread") or now - stray["looked"] < STRAY_AFTER:
                return False
            stray["looked"] = now
            if not self._detail_open(frame):
                return False
            self.log_info(f"{LABEL}：检测到服装详情页，关闭后继续识别。")
            self._click_safe(*DETAIL_CLOSE_POINT, "关闭服装详情")  # 不用确认：循环复核
        stray["closed"] += 1
        stray["dialog"], stray["looked"] = None, monotonic()
        return True

    def _draw_again(self, old_faces) -> bool:
        """再抽一次 → 确认 → skip the animation, until a NEW result page shows
        (its faces differ from ``old_faces``: the old page showing a moment
        after 确认 is never taken for the new one)."""
        started = monotonic()
        presses = {"reroll": 0, "ok": 0}
        last_press = {"reroll": -1e9, "ok": -1e9}
        confirmed = False  # 确认 pressed; the animation is on its way
        still = StillTimer()
        skip_at = 0.0
        other = {"faces": None, "since": 0.0}
        stray = self._new_stray(started)
        # The result page was just read: 再抽一次 at once, no look first.
        if not self._click_safe(
            *REROLL_POINT, "再抽一次"
        ):  # 不用确认：下面的循环每次重看，结果页还在就补按
            return self._stop_stuck("「再抽一次」按钮坐标异常")
        presses["reroll"] = 1
        last_press["reroll"] = monotonic()
        while True:
            now = monotonic()
            if now - started > LOADING_MAX_SECONDS:
                return self._stop_stuck("点击「再抽一次」后 45 秒内未检测到新的结果页")
            frame, seen = self._see()
            kind = seen["kind"]
            if kind == "spend":
                return self._stop_stuck(
                    f"检测到非无限抽抽乐付费弹窗（{seen['text'][:30]}），已拦截操作"
                )
            if kind == "result":
                faces = faces_signature(frame, seen["page"])
                if not same_faces(old_faces, faces):
                    if not confirmed:
                        # Nothing was drawn yet: the old page with the dialog
                        # opening over it (#197-#199), or the player drew.
                        if not same_faces(other["faces"], faces):
                            other = {"faces": faces, "since": now}
                        if now - other["since"] < NEW_PAGE_STEADY:
                            self.sleep(LOOK_GAP)
                            continue
                    # The new result; a settled one is judged as it is (one
                    # look less a round), else the caller reads it again.
                    self.handed = (frame, seen["page"]) if seen.get("settled") else None
                    return True
                other["faces"] = None  # the old page is back: the other did not stay
                if confirmed and now - last_press["ok"] < OLD_PAGE_AFTER_OK:
                    self.sleep(LOOK_GAP)  # the old page a moment before the animation
                    continue
                confirmed = False
                if now - last_press["reroll"] >= PRESS_AGAIN_AFTER:
                    if presses["reroll"] >= PRESSES_MAX:
                        return self._stop_stuck("多次点击「再抽一次」无响应")
                    if presses["reroll"]:
                        self.log_info(f"{LABEL}：结果页未变化，再次点击「再抽一次」。")
                    # The button's measured centre (2K clone 1080p: 1462,1000), not
                    # the OCR box: the box of 「确认」 sat 24 px low and one press
                    # hit the button's edge and did nothing.
                    if not self._click_safe(
                        *REROLL_POINT, "再抽一次"
                    ):  # 不用确认：这个循环每次重看，结果页还在就补按
                        return self._stop_stuck("「再抽一次」按钮坐标异常")
                    presses["reroll"] += 1
                    last_press["reroll"] = monotonic()
                self.sleep(LOOK_GAP)
                continue
            if kind == "dialog":
                if now - last_press["ok"] >= PRESS_AGAIN_AFTER:
                    if presses["ok"] >= PRESSES_MAX:
                        return self._stop_stuck("多次点击确认弹窗无响应")
                    if presses["ok"]:
                        self.log_info(f"{LABEL}：确认弹窗未关闭，再次点击「确认」。")
                    self._click_safe(
                        *ok_point(seen.get("ok")), "确认"
                    )  # 不用确认：这个循环每次重看，确认框还在就补按
                    presses["ok"] += 1
                    last_press["ok"] = monotonic()
                    confirmed = True
                    still.reset()
                self.sleep(LOOK_GAP)
                continue
            if not confirmed or now - last_press["ok"] >= PRESS_AGAIN_AFTER:
                # Also when our 确认 fell through the closing dialog on a card.
                if self._close_stray(frame, seen, stray, now):
                    still.reset()
                    self.sleep(LOOK_GAP)
                    continue
            if kind == "result_unread" or not confirmed:
                # Cards still flipping in, or the dialog on its way: just look.
                self.sleep(LOOK_GAP)
                continue
            # The animation (or a 5★ reveal): its ⏭ top right.
            if still.still_for(frame, now) >= STUCK_SECONDS:
                return self._stop_stuck(
                    f"抽卡动画后画面持续 {STUCK_SECONDS:.0f} 秒无变化且未进入结果页"
                )
            if now >= skip_at:
                self._click_safe(*SKIP_POINT, "跳过动画")  # 不用确认：动画还在就一直点跳过
                skip_at = monotonic() + SKIP_GAP  # 自己等：两次点跳过的间隔，不是等画面
            self.sleep(LOOK_GAP)

    # ---- endings --------------------------------------------------------

    def _goal_line(self, goal: gacha.Goal) -> str:
        parts = []
        if goal.wanted:
            parts.append("、".join(gacha.costume_label(c) for c in goal.wanted))
        if goal.min_ur:
            parts.append(f"UR 至少 {goal.min_ur} 个")
        if goal.pool_on:
            parts.append(f"范围 {len(goal.pool)} 套里至少 {goal.pool_need} 个")
        return " + ".join(parts)

    def _relook(self, page: gacha.Page) -> list:
        """The same result page on up to RELOOK_FRAMES more frames."""
        frames = []
        for _ in range(gacha.RELOOK_FRAMES):
            self.sleep(RELOOK_GAP)
            frame = self.capture_frame()
            if frame is not None and gacha.read_page(frame).same_cards(page):
                frames.append(frame)
        return frames

    def _read_names(self, page: gacha.Page, verdict: gacha.Verdict, goal: gacha.Goal):
        """Each 「not sure」 card's name read off its detail; None when the
        result page did not come back (nothing more is pressed then)."""
        lists = [list(verdict.found), list(verdict.pool_found)]
        read: dict[int, str] = {}
        for which, found in enumerate(lists):
            for index, f in enumerate(found):
                if not f.maybe or not 0 <= f.card < len(page.cards):
                    continue
                if f.card not in read:
                    text = self._card_text(page, f.card)
                    if text is None:
                        return None
                    read[f.card] = text
                text = read[f.card]
                says = gacha.name_says(text, f.costume)
                label = gacha.costume_label(f.costume)
                word = {True: "匹配目标", False: "非目标服装"}.get(says, "无法确认")
                self.log_info(
                    f"{LABEL}：查看第 {f.card + 1} 个格位详情「{text}」，比对 {label}：{word}"
                )
                if says is False and which == 1:
                    other = next(
                        (
                            c
                            for c in goal.pool
                            if c != f.costume and gacha.name_says(text, c) is True
                        ),
                        "",
                    )
                    if other:
                        named = gacha.costume_label(other)
                        self.log_info(
                            f"{LABEL}：第 {f.card + 1} 个格位属于范围服装 {named}，计入命中"
                        )
                        found[index] = replace(f, costume=other, sure=True, maybe=False)
                        continue
                if says is True:
                    found[index] = replace(f, sure=True, maybe=False)
                elif says is False:
                    found[index] = replace(f, maybe=False)
        return gacha.verdict_of(lists[0], verdict.ur, goal, lists[1])

    def _card_text(self, page: gacha.Page, index: int) -> str | None:
        """Tap card ``index``, read its detail, close it.  "" when nothing
        opened; None when the result page is not back after closing."""
        card = page.cards[index]
        text, opened, frame = "", False, None
        for _tap in range(2):  # a swallowed tap is tapped once more
            if not self._click_safe(
                card.x, card.y - DETAIL_TAP_ABOVE, f"第 {index + 1} 个格位（查看服装名称）"
            ):  # 不用确认：下面等详情框，没开再点一次
                return ""
            started = monotonic()
            while monotonic() - started < DETAIL_WAIT:
                self.sleep(SKIP_GAP)
                frame = self.capture_frame()
                if frame is None:
                    continue
                words = self._text(self._words(frame, DETAIL_NAME_ROI, "gacha_card_name"))
                if keyword_match_count(words, DETAIL_WORDS):
                    text, opened = words, True
                    break
            if opened or frame is None or not gacha.read_page(frame).same_cards(page):
                break
        if not opened:
            if frame is not None and gacha.read_page(frame).same_cards(page):
                return ""  # the tap opened nothing; the page is as it was
            # Something else is up: never press ✕ blind (it is over card 9).
            return None
        for attempt in range(PRESSES_MAX):
            if attempt and not (frame is not None and self._detail_open(frame)):
                # The popup is gone but the page reads otherwise: another ✕
                # would land on card 9, so wait instead.
                self.sleep(PRESS_AGAIN_AFTER)
                frame = self.capture_frame()
                if frame is not None and gacha.read_page(frame).same_cards(page):
                    return text
                continue
            self._click_safe(
                *DETAIL_CLOSE_POINT, "关闭服装详情"
            )  # 不用确认：下面等结果页回来，详情框还在才再按
            started = monotonic()
            while monotonic() - started < PRESS_AGAIN_AFTER:
                self.sleep(SKIP_GAP)
                frame = self.capture_frame()
                if frame is not None and gacha.read_page(frame).same_cards(page):
                    return text
        return None

    def _detail_open(self, frame) -> bool:
        return bool(
            keyword_match_count(
                self._text(self._words(frame, DETAIL_NAME_ROI, "gacha_card_name")), DETAIL_WORDS
            )
        )

    @staticmethod
    def _verdict_word(verdict: gacha.Verdict) -> str:
        if verdict.met:
            return "确认命中"
        if verdict.maybe:
            return "仍无法确认"
        return "未命中目标，继续重抽"

    def _note_page(self, page: gacha.Page, verdict: gacha.Verdict, goal: gacha.Goal) -> None:
        got = sum(1 for f in verdict.found if f.sure)
        line = f"第 {self.draws + 1} 次结果：UR {verdict.ur} 个（{page.stars_line()}）"
        if goal.wanted:
            line += (
                f"，目标服装 {got}/{len(goal.wanted)}"
                if verdict.found
                else "，UR 数量不足，跳过服装匹配"
            )
        if goal.pool_on:
            line += f"，范围 {verdict.pool_sure}/{goal.pool_need} 个"
        self.last_page_line = line
        self.info_set("上次结果", line)
        scores = self._scores_line(verdict)
        self.log_info(f"{LABEL}：{line}" + (f"；匹配分 {scores}" if scores else ""))

    @staticmethod
    def _scores_line(verdict: gacha.Verdict) -> str:
        """Each wanted costume's score, for a player's log (why confidence was low)."""
        parts = []
        for f in verdict.found + tuple(
            replace(f, costume=f"范围 {f.costume}") for f in verdict.pool_found
        ):
            if f.card < 0:
                parts.append(f"{f.costume} 最高 {f.score:.2f}")
                continue
            if not f.strict:
                parts.append(f"{f.costume} 第 {f.card + 1} 位 {f.score:.2f}（条件不足，未复核）")
                continue
            state = "确认" if f.sure else ("待确认" if f.maybe else "不匹配")
            rival = f"，次近 {f.runner_up} {f.runner_up_score:.2f}" if f.runner_up else ""
            parts.append(f"{f.costume} 第 {f.card + 1} 位 {f.score:.2f} {state}{rival}")
        return "；".join(parts)

    def _save(self, frame) -> None:
        try:
            from src.tasks import run_report

            run_report.save_picture(frame, "gacha")
        except Exception as exc:
            reraise_if_stopping()
            self.log_info(f"{LABEL}：结果截图保存失败（{exc}）。")

    def _stop_met(self, frame, page, verdict, goal) -> bool:
        self._save(frame)
        where = [
            f"第 {f.card + 1} 位 {gacha.costume_label(f.costume)}"
            for f in sorted(self._sure_cards(verdict).values(), key=lambda f: f.card)
        ]
        detail = f"UR {verdict.ur} 个" + (f"，{'、'.join(where)}" if where else "")
        message = (
            f"无限抽抽乐已命中目标（共重抽 {self.draws} 次）"
            f"：{detail}。请人工核对结果，如需购买请手动操作。"
        )
        self.got_it = True  # the capsule says 「抽取完成」
        self.info_set("状态", message)
        player_call.call(self, message)
        return True

    @staticmethod
    def _sure_cards(verdict: gacha.Verdict) -> dict:
        """Each sure card once (a card can be wanted and in the 范围)."""
        cards = {}
        for f in verdict.found + verdict.pool_found:
            if f.sure and f.card >= 0:
                cards.setdefault(f.card, f)
        return cards

    def _stop_maybe(self, frame, verdict) -> bool:
        self._save(frame)
        close = [
            f"第 {f.card + 1} 位疑似 {gacha.costume_label(f.costume)}"
            for f in verdict.found + verdict.pool_found
            if f.maybe
        ]
        message = (
            f"无限抽抽乐：{'、'.join(close)} 置信度不足，已暂停等待人工确认；如需继续请重新启动。"
        )
        self.info_set("状态", message)
        player_call.call(self, message)
        return True

    def _stop_unread(self) -> bool:
        frame = self.capture_frame()
        self._save(frame)
        message = (
            "无限抽抽乐：未能完整识别结果页的 10 个抽卡格位，已自动停止以防跳过有效结果。"
            "请确认游戏停留在特别无限抽抽乐结果页后重试。"
        )
        self.info_set("状态", message)
        player_call.call(self, message)
        return False

    def _stop_stuck(self, why: str) -> bool:
        message = f"无限抽抽乐：{why}，已停止（已重抽 {self.draws} 次）。"
        self.info_set("状态", message)
        player_call.call(self, message)
        return False
