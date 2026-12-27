"""在付费商店中定位免费钻石礼包，并核对免费按钮及确认弹窗。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from qfluentwidgets import FluentIcon

from src.tasks import run_report
from src.tasks.RewardClaimTasks import _ClaimTaskBase
from src.utils import click_jitter
from src.utils.ocr_count import parse_count
from src.utils.ocr_utils import normalize_ocr_text, word_centre_x

LABEL = "免费钻石"
SHOP_LABEL = "付费商店"

# 主页 bottom bar: 「付费商店」 under its icon (cn 1920 frame x 1058-1138,
# y 1010-1032; tw 2560 frame the same in 1080p).  The neighbour 「商店」 is a
# different shop: the word must be 付费商店.
PAY_SHOP_LABEL_ROI = (880, 995, 440, 55)
PAY_SHOP_WORDS = ("付费商店",)
PAY_SHOP_ICON_Y = 985
# Where the label was on both frames, when it is not read (a harmless page:
# the title check below decides whether it is the shop).
PAY_SHOP_POINT = (1097, PAY_SHOP_ICON_Y)

# Top-left page title: any shop section (特别礼包, 礼包 ...) says the shop opened.
SHOP_TITLE_KEYWORDS = ("礼包",)
# The shop opens on its first section, 「特别礼包」 (4K clone 2026-12-21, banner
# cards); the free card is in the second section, whose title is exactly
# 「礼包」.  Section icons in the far-left column (1080p centres): 特别礼包
# (175, 152), 礼包 (175, 247, red badge), then (175, 347), (175, 441), (175, 536).
PACK_SECTION_TITLE = "礼包"
PACK_SECTION_POINT = (175, 247)
SECTION_CLICK_ATTEMPTS = 3
# Left column: 限时礼包 (y 142) and 常规礼包 (y 216); the 繁中 client calls the
# second tab 「常態禮包」 (2K clone 2026-12-21), simplified 常态礼包.
TAB_ROI = (160, 110, 330, 260)
REGULAR_TAB_WORDS = ("常规礼包", "常态礼包")
# The card grid's first two rows: titles y 306 / 677, 「每X可购买a/b次」 y 417 /
# 794, buttons y 455 / 826; columns 270 px apart from x 584.
# The whole visible grid (above the legal lines at y 1008): after a claim
# the sold-out card moves down the list (4K clone 2026-12-21: gone from row
# 1, a dimmed card in row 3), so the list is scrolled and read again.
GRID_ROI = (440, 150, 1430, 845)
GRID_SCROLL_POINT = (1135 / 1920, 600 / 1080)
GRID_SCROLL_ROUNDS = 3
CARD_HALF_WIDTH = 130
# Below its title: the count line 105-120 px, the button ~150 px.
COUNT_BELOW_TITLE = (60, 180)
BUTTON_BELOW_TITLE = (90, 220)
# Above its 「免费」 button: the count line 34-38 px, the title ~150 px, a
# claimed card's 「购买完成」 tick over the picture.  Rows are 371 px apart.
COUNT_ABOVE_BUTTON = (5, 120)
DONE_ABOVE_BUTTON = (0, 320)
# The tick on a claimed card: 繁中 「購買完成」 (2K clone 2026-12-21); the 简中
# shop says 「购买成功」 on a bought rod, so both.
DONE_WORDS = ("购买完成", "购买成功")
DONE_MAX_CHARS = 6
# 每日 + 每周 + 每月 (繁中 client 2026-12-21): at most this many presses a run.
MAX_CLAIMS = 3

FREE_WORD = "免费"
# A card title has 免费 and 礼包 (OCR dropped 石 once: 「免费钻礼包1」), and is
# short with no 「／」: a paid pack's contents line 「…抽抽乐券2／免费钻石500／
# 付费米饭60」 is not a title (4K clone 2026-12-21 took it for the card).
TITLE_PATTERN = re.compile(r"免费钻石?礼包[123]?")
COUNT_WORD = "可购买"

# A dialog the 「免费」 press opened: 取消 beside its confirm button.
DIALOG_ROI = (260, 160, 1400, 820)
CANCEL_WORDS = ("取消",)
DIALOG_ROW_DY = 45
# Any of these on a button = it costs something: never pressed here.
COST_MARKS = ("¥", "￥", "$", "€", "₩", "円", "원", "jp", "nt", "us", "hk", "krw", "usd", "twd")
DIALOG_LOOKS = 8


def _text(box) -> str:
    return normalize_ocr_text(str(getattr(box, "name", "") or ""))


def _centre(box) -> tuple[float, float]:
    return float(box.x) + float(box.width) / 2, float(box.y) + float(box.height) / 2


def costs_something(text: str) -> bool:
    """A digit or a currency mark: a price (JP¥1,200, 1,500 diamonds)."""
    text = normalize_ocr_text(str(text or ""))
    return any(ch.isdigit() for ch in text) or any(mark in text for mark in COST_MARKS)


def is_free_button(box) -> bool:
    """The button reads 「免费」 and nothing else."""
    return (
        box is not None and _text(box) == FREE_WORD
        and not costs_something(getattr(box, "game_raw", ""))
    )


@dataclass
class FreeCard:
    title: object | None  # None when a claimed card's tick covers it
    button: object | None  # the 「免费」 button, None when it reads anything else
    bought: int | None
    limit: int | None
    done: bool = False  # 「购买完成」 tick over the card

    @property
    def title_text(self) -> str:
        return _text(self.title) if self.title is not None else ""

    @property
    def used_up(self) -> bool:
        if self.done:
            return True
        return self.bought is not None and self.limit is not None and self.bought >= self.limit

    @property
    def claimable(self) -> bool:
        # A press needs the card's own 「免费…礼包」 title read: never a 「免费」
        # word whose card is unknown.
        return self.title is not None and self.button is not None and not self.used_up


def _is_title(box) -> bool:
    return TITLE_PATTERN.fullmatch(_text(box)) is not None


def _is_done_mark(box) -> bool:
    text = _text(box)
    return len(text) <= DONE_MAX_CHARS and any(word in text for word in DONE_WORDS)


def is_pack_section_title(text: str) -> bool:
    """One title box reads exactly 「礼包」 (the icon before it may add stray
    letters), not 「特别礼包」 or 「限时礼包」."""
    for word in str(text or "").split():
        han = "".join(ch for ch in word if "\u4e00" <= ch <= "\u9fff")
        if han == PACK_SECTION_TITLE:
            return True
    return False


def _below(title, box, span: tuple[int, int]) -> bool:
    tx, _ = _centre(title)
    bx, _ = _centre(box)
    dy = float(box.y) - float(title.y)
    return abs(bx - tx) <= CARD_HALF_WIDTH and span[0] <= dy <= span[1]


def _nearest_above(button, boxes, span: tuple[int, int], keep):
    found = [box for box in boxes if box is not button and keep(box) and _below(box, button, span)]
    return min(found, key=lambda box: float(button.y) - float(box.y)) if found else None


def _count_of(box) -> tuple[int | None, int | None]:
    count = parse_count(_text(box)) if box is not None else None
    return count if count is not None else (None, None)


def free_cards(boxes) -> list[FreeCard]:
    """Every 免费 pack card in the grid (reference boxes), top to bottom.

    Found from each 「免费」 button upward (a claimed card's title is covered),
    plus titles whose button reads something else (button None)."""
    cards: list[FreeCard] = []
    titled = set()
    for button in (box for box in boxes if is_free_button(box)):
        title = _nearest_above(button, boxes, BUTTON_BELOW_TITLE, _is_title)
        count_box = _nearest_above(
            button, boxes, COUNT_ABOVE_BUTTON, lambda box: COUNT_WORD in _text(box)
        )
        done = _nearest_above(button, boxes, DONE_ABOVE_BUTTON, _is_done_mark) is not None
        if title is None and count_box is None and not done:
            continue  # a lone 「免费」 word: no card to tell
        bought, limit = _count_of(count_box)
        if title is not None:
            titled.add(id(title))
        cards.append(FreeCard(title, button, bought, limit, done))
    for title in boxes:
        if not _is_title(title) or id(title) in titled:
            continue
        count_box = next(
            (
                box
                for box in boxes
                if COUNT_WORD in _text(box) and _below(title, box, COUNT_BELOW_TITLE)
            ),
            None,
        )
        bought, limit = _count_of(count_box)
        cards.append(FreeCard(title, None, bought, limit))

    def where(card):
        box = card.title if card.title is not None else card.button
        return (float(box.y), float(box.x))

    cards.sort(key=where)
    return cards


def free_diamond_card(boxes) -> FreeCard | None:
    """The card to act on: the first claimable one (a title with 钻 first),
    else a claimed one, else a titled one whose button is unread."""
    cards = free_cards(boxes)
    claimable = [card for card in cards if card.claimable]
    if claimable:
        return min(claimable, key=lambda card: "钻" not in card.title_text)
    for keep in (lambda card: card.used_up, lambda card: card.title is not None):
        picked = [card for card in cards if keep(card)]
        if picked:
            return picked[0]
    return None


def dialog_choice(boxes, expected_title: str = ""):
    """仅确认当前礼包的免费按钮。未识别到弹窗返回 None，其他情况取消。"""
    cancels = [box for box in boxes if _text(box) in CANCEL_WORDS]
    if not cancels:
        return None
    cancel = cancels[0]
    cx, cy = _centre(cancel)
    if len(cancels) != 1 or not 710 <= cx <= 910 or not 600 <= cy <= 850:
        return ("escape", None)
    # 叠加弹窗或商店背景文字无法归属时，不使用其标题为当前按钮授权。
    titles = [box for box in boxes if _is_title(box)]
    if (
        len(titles) != 1
        or not TITLE_PATTERN.fullmatch(expected_title)
        or not expected_title[-1].isdigit()
    ):
        return ("cancel", cancel)
    title = titles[0]
    tx, ty = _centre(title)
    if (
        _text(title).replace("钻石", "钻") != expected_title.replace("钻石", "钻")
        or not 780 <= tx <= 1140
        or not 300 <= ty <= 570
        or cy - ty < 100
    ):
        return ("cancel", cancel)
    # 金额、货币图标和用途不明的文字可能独立于按钮。没有可验证的
    # 「购买」弹窗样本，保守地只接受唯一且明确标为「免费」的操作。
    rest = [box for box in boxes if box is not title and box is not cancel]
    if len(rest) != 1 or not is_free_button(rest[0]):
        return ("cancel", cancel)
    confirm = rest[0]
    bx, by = _centre(confirm)
    if not 980 < bx <= 1300 or abs(by - cy) > DIALOG_ROW_DY:
        return ("cancel", cancel)
    return ("confirm", confirm)


def pay_shop_point(boxes):
    """Above the 「付费商店」 label (reference boxes), or None."""
    for box in boxes:
        text = str(getattr(box, "name", "") or "")
        x = word_centre_x(box, PAY_SHOP_WORDS, text=text)
        if x is not None:
            return (round(x), PAY_SHOP_ICON_Y)
    return None


class FreeDiamondTask(_ClaimTaskBase):
    claim_log_name = "free_diamond"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "领取免费钻石"
        self.description = "在付费商店领取免费钻石礼包，奖励发至商品邮箱。"
        self.icon = FluentIcon.SHOPPING_CART

    def _entry_point(self):
        boxes = self._reference_boxes(self.capture_frame(), PAY_SHOP_LABEL_ROI, "付费商店入口")
        point = pay_shop_point(boxes)
        if point is None:
            self.log_info("领取免费钻石：未识别到「付费商店」文字，按主页底栏位置打开并核对标题。")
            return PAY_SHOP_POINT
        return point

    def _grid(self) -> list:
        return self._reference_boxes(self.capture_frame(), GRID_ROI, "礼包列表")

    def run_claim(self) -> bool:
        if not self._open_page_from_home(SHOP_LABEL, self._entry_point, SHOP_TITLE_KEYWORDS):
            return self._claim_fail("打开付费商店")
        with click_jitter.exact(self):
            claimed = self._claim_on_shop_page()
        if not self._leave_to_home(SHOP_LABEL, SHOP_TITLE_KEYWORDS):
            return self._claim_fail("付费商店返回主页")
        if claimed is None:
            return self._claim_fail("领取免费钻石")
        return True

    def _open_regular_tab(self) -> None:
        tabs = self._wait_boxes(
            TAB_ROI,
            "礼包分页",
            lambda found: self._box_with(found, REGULAR_TAB_WORDS) is not None,
            timeout=2.0,
            reference=True,
        )
        tab = next(
            (box for box in tabs if any(word in _text(box) for word in REGULAR_TAB_WORDS)), None
        )
        self.info_set("礼包分页 OCR", self._boxes_text(tabs) or "-")
        if tab is None:
            self.log_info("领取免费钻石：未识别到「常规礼包」选项卡，跳过切换。")
            return
        changed = self._click_until_changed(
            "常规礼包",
            lambda: self._click_reference_box(
                tab, after_sleep=0.6
            ),  # 不用确认：_click_until_changed 列表没变会再点，分页重按无害
            (GRID_ROI,),
            wait=1.5,
        )
        if not changed:
            self.log_info("领取免费钻石：列表未变化，重新检查当前礼包。")

    def _in_pack_section(self) -> bool:
        return is_pack_section_title(self._page_title_text(self.capture_frame(), SHOP_LABEL))

    def _open_pack_section(self) -> bool:
        """The shop's 「礼包」 section (the second icon on the far left): a
        section icon is a tab, pressing it again is harmless."""
        if self._in_pack_section():
            return True
        for attempt in range(1, SECTION_CLICK_ATTEMPTS + 1):
            self.info_set("当前阶段", f"领取免费钻石：切到「礼包」（第{attempt}次）")
            self._click_reference(
                *PACK_SECTION_POINT, after_sleep=1.0
            )  # 不用确认：下面看标题，没变再点（分区图示，重按无害）
            for _look in range(4):
                if self._in_pack_section():
                    return True
                self.sleep(0.5)
            self.log_info("领取免费钻石：尚未进入「礼包」分页，重新检查。")
        return False

    def _claim_on_shop_page(self) -> bool | None:
        """True claimed (every free card) or already claimed today; None gave up (why noted)."""
        if not self._open_pack_section():  # 有备案：分区图示点三次，每次看四眼标题
            self._note_why("未能切换到付费商店的「礼包」分页")
            self._save_flow_diagnostic("free_diamond_section_not_opened")
            return None
        self._grid_scrolled = False
        first = free_diamond_card(self._wait_grid(timeout=1.5))
        if first is None or not first.claimable:
            self._open_regular_tab()
        claimed: list[str] = []
        for _round in range(MAX_CLAIMS):
            boxes, card, seen = self._scan_cards()
            self.info_set("礼包列表 OCR", self._boxes_text(boxes)[:160] or "-")
            if card is None:
                return self._after_scan(claimed, seen)
            self.info_set(
                "免费钻石礼包",
                f"{card.title.name}；已领 {card.bought if card.bought is not None else '?'}/"
                f"{card.limit if card.limit is not None else '?'}",
            )
            if not self._press_free(card):
                return None
            claimed.append(card.title_text)
        self.log_info(f"领取免费钻石：已达到本次领取上限（{MAX_CLAIMS} 个）。")
        return self._after_scan(claimed, [])

    def _after_scan(self, claimed: list[str], seen: list[FreeCard]) -> bool | None:
        """No claimable card left on the whole list."""
        if claimed:
            self.info_set(f"{LABEL}结果", f"已领取 {len(claimed)} 个")
            self.log_info(f"领取免费钻石：已领取 {'、'.join(claimed)}，请在商品邮箱查收。")
            return True
        used = [card for card in seen if card.used_up]
        if used:
            # The same cards are read again on every scroll: list each reading once.
            counts = "、".join(
                dict.fromkeys(
                    f"{card.bought}/{card.limit}" if card.limit is not None else "购买完成"
                    for card in used
                )
            )
            return self._done_already(f"免费钻石礼包今天已经领过（{counts}）")
        if any(card.title is not None and card.button is None for card in seen):
            # Only a read 「a/b次」 with a ≥ b (or the 购买完成 tick) says claimed.
            self._note_why("未识别到「免费」按钮，也未能确认礼包是否已领完")
            self._save_flow_diagnostic("free_diamond_button_unread")
            return None
        self._note_why("未在付费商店的常规礼包中找到「免费钻石礼包」")
        self._save_flow_diagnostic("free_diamond_card_not_found")
        return None

    def _done_already(self, why: str) -> bool:
        self.info_set(f"{LABEL}结果", "今天已领过")
        self.log_info(f"领取免费钻石：{why}，不按。")
        run_report.add_current_note(why)
        return True

    def _wait_grid(self, timeout: float) -> list:
        return self._wait_boxes(
            GRID_ROI,
            "礼包列表",
            lambda found: any(card.claimable or card.used_up for card in free_cards(found)),
            timeout=timeout,
            reference=True,
        )

    def _scan_cards(self) -> tuple[list, FreeCard | None, list[FreeCard]]:
        """The first claimable card: where the list is now, else from its top
        down (a claimed card moves to the end, the list may be left scrolled).
        Also every card seen on the way."""
        seen: list[FreeCard] = []
        boxes: list = []
        looks = ["here"]
        if self._grid_scrolled:
            looks.append("top")
        looks += ["down"] * GRID_SCROLL_ROUNDS
        for step, look in enumerate(looks):
            if look == "top":
                self.info_set("当前阶段", "领取免费钻石：回到礼包列表最上面")
                self.scroll_client(
                    GRID_SCROLL_POINT,
                    1,
                    count=3 * GRID_SCROLL_ROUNDS,
                    interval=0.05,
                    after_sleep=0.8,
                )
                self._grid_scrolled = False
            elif look == "down":
                self.info_set("当前阶段", f"领取免费钻石：往下找免费钻石礼包（第{step}次）")
                self.scroll_client(GRID_SCROLL_POINT, -1, count=3, interval=0.05, after_sleep=0.8)
                self._grid_scrolled = True
            boxes = self._wait_grid(timeout=3.0 if step == 0 else 1.5)
            cards = free_cards(boxes)
            seen.extend(cards)
            claimable = [card for card in cards if card.claimable]
            if claimable:
                return boxes, min(claimable, key=lambda card: "钻" not in card.title_text), seen
        return boxes, None, seen

    def _same_card_claimable(self, title_text: str) -> bool:
        return any(
            card.claimable and card.title_text == title_text for card in free_cards(self._grid())
        )

    def _dialog(self, title: str):
        return dialog_choice(
            self._reference_boxes(self.capture_frame(), DIALOG_ROI, "免费钻石确认"), title
        )

    def _press_free(self, card: FreeCard) -> bool | None:
        button = card.button
        if not is_free_button(button):  # 再核对一次：只按写着「免费」的
            self._note_why("未识别到「免费」按钮，已停止领取")
            return None
        baseline = self._frame_brightness(self.capture_frame())
        self._sleep_after_recognition()
        # 滚动或网络等待后卡片可能重新排序。按最新一帧核对名称和位置。
        before = _centre(button)
        if not self._in_pack_section() or not any(
            fresh.claimable
            and fresh.title_text == card.title_text
            and max(abs(a - b) for a, b in zip(_centre(fresh.button), before)) <= 8
            for fresh in free_cards(self._grid())
        ):
            self._note_why("礼包位置或状态已变化，已停止领取")
            return None
        self.info_set("当前阶段", "领取免费钻石：点击「免费」")
        self.log_info(f"领取免费钻石：点击「{card.title.name}」的免费按钮。")
        title = card.title_text
        outcome = self.press_and_confirm(
            LABEL,
            lambda: self._click_reference_box(button, after_sleep=1.0),
            lambda: self._dialog(title) is not None or not self._same_card_claimable(title),
            retries=0,
        )
        if not outcome:
            self._note_why("点击「免费」后画面未变化，未能确认领取结果")
            self._save_flow_diagnostic("free_diamond_press_unconfirmed")
            return None
        if not self._answer_dialog(title):  # 有备案：未通过免费核对的弹窗只取消，禁止重试
            return None
        if not self._settle_after_claim(LABEL, SHOP_TITLE_KEYWORDS, baseline):
            return None
        # The same card (same title) still free = not claimed; another free
        # card taking its place (每周 after 每日, 2K clone 2026-12-21) is the next one.
        self._wait_grid(timeout=2.0)
        if self._same_card_claimable(title):
            self._note_why(f"返回礼包列表后「{card.title.name}」仍可领取，未能确认领取结果")
            self._save_flow_diagnostic("free_diamond_still_free")
            return None
        self.log_info(f"领取免费钻石：「{card.title.name}」已领取，请在商品邮箱查收。")
        return True

    def _answer_dialog(self, title: str) -> bool:
        """两帧内均能确认当前礼包，且免费按钮位置稳定时才点击。"""
        previous = None
        for look in range(DIALOG_LOOKS):
            if look:
                self.sleep(0.4)
            choice = self._dialog(title)
            if choice is None:
                return True  # no dialog (or it closed): the reward step follows
            kind, box = choice
            if kind != "confirm":
                self.log_info("领取免费钻石：无法核实礼包或费用，取消本次领取。")
                again = self._dialog(title)
                if (
                    kind == "cancel"
                    and again
                    and again[0] == "cancel"
                    and max(abs(a - b) for a, b in zip(_centre(box), _centre(again[1]))) <= 8
                ):
                    self._click_reference_box(
                        again[1], after_sleep=0.8
                    )  # 不用确认：仅点击两次识别均稳定的取消按钮，未关闭则按 Esc
                if self._dialog(title) is not None:
                    self.tap_escape(after_sleep=0.8)
                self._note_why("无法核实礼包或费用，已停止领取")
                self._save_flow_diagnostic("free_diamond_dialog_cancelled")
                return False
            here = (*_centre(box), _text(box))
            if (
                previous is not None
                and previous[2] == here[2]
                and abs(previous[0] - here[0]) <= 8
                and abs(previous[1] - here[1]) <= 8
            ):
                self.log_info("领取免费钻石：已核对礼包，点击免费按钮。")
                return bool(
                    self.press_and_confirm(
                        f"{LABEL}确认",
                        lambda: self._click_reference_box(box, after_sleep=1.0),
                        lambda: self._dialog(title) is None,
                        retries=0,
                    )
                )
            previous = here
        # A dialog that kept moving: leave it.
        self.tap_escape(after_sleep=0.8)
        self._note_why("确认窗口位置不稳定，已按 Esc 退出，未继续领取")
        self._save_flow_diagnostic("free_diamond_dialog_unsettled")
        return False


__all__ = [
    "FreeCard",
    "FreeDiamondTask",
    "costs_something",
    "dialog_choice",
    "free_cards",
    "free_diamond_card",
    "is_free_button",
    "is_pack_section_title",
    "pay_shop_point",
]
