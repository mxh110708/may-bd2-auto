"""在付费商店中定位免费钻石礼包，并核对免费按钮及确认弹窗。"""

from __future__ import annotations

import re
from dataclasses import dataclass

import cv2
import numpy as np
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

# 新活动可能将「礼包」下移一栏。图标只用于导航，不作为购买或领取证据。
SHOP_TITLE_KEYWORDS = ("礼包", "付费钻石商店")
PACK_SECTION_TITLE = "礼包"
SECTION_ICON_X = 175
PACK_SECTION_YS = (247, 348)
SECTION_COLUMN_ROI = (150, 100, 50, 900)
SECTION_ICON_LEVEL = 120
SECTION_ICON_ROW_PIXELS = 3
SECTION_ICON_GAP = 8
SECTION_ICON_HEIGHT = (18, 60)
SECTION_ICON_PITCH = (75, 135)
SECTION_ICON_PITCH_SPREAD = 30
SECTION_ICONS = (5, 8)
SECTIONS_TRIED = 5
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
# 1080p 下「确定购买」面板的内边界。面板外仍可透出货架上的其他礼包和标价。
PURCHASE_ROI = (432, 348, 1056, 396)
PACK_REWARDS = {"1": "10", "2": "50", "3": "100"}
_PACK_CHARS = str.maketrans("費鑽禮購買確認將發郵會", "费钻礼购买确认将发邮会")
_MAIL_NOTICE = re.compile(
    r"(?:所?购买的?)?(?:商品|道具|物品)(?:将会|将|会)?(?:直接)?"
    r"(?:发送|发放|寄送|配送|送)(?:至|到)(?:您的?|你的?)?(?:商品)?(?:邮箱|邮件|信箱)[。.]?"
)
_PURCHASE_QUESTION = re.compile(r"(?:是否(?:确定|确认|要)?|确定要)购买[？?]?")
CANCEL_WORDS = ("取消",)
DIALOG_ROW_DY = 45
# Any of these on a button = it costs something: never pressed here.
COST_MARKS = ("¥", "￥", "$", "€", "₩", "円", "원", "jp", "nt", "us", "hk", "krw", "usd", "twd")
DIALOG_LOOKS = 8


def _text(box) -> str:
    return normalize_ocr_text(str(getattr(box, "name", "") or "")).translate(_PACK_CHARS)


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
    def number(self) -> str:
        # OCR 可能漏掉「石」。只有编号能区分同一轮中的日、周、月礼包。
        suffix = self.title_text[-1:]
        return suffix if suffix in PACK_REWARDS else ""

    @property
    def used_up(self) -> bool:
        if self.done:
            return True
        return self.bought is not None and self.limit is not None and self.bought >= self.limit

    @property
    def claimable(self) -> bool:
        # A press needs the card's own 「免费…礼包」 title read: never a 「免费」
        # word whose card is unknown.
        return bool(self.number) and self.button is not None and not self.used_up


def _is_title(box) -> bool:
    return TITLE_PATTERN.fullmatch(_text(box)) is not None


def _is_done_mark(box) -> bool:
    text = _text(box)
    return len(text) <= DONE_MAX_CHARS and any(word in text for word in DONE_WORDS)


def section_icon_ys(frame) -> list[int]:
    """Centres (reference y) of the shop's section icons, top to bottom; []
    unless the far-left column holds an even row of icons and nothing else."""
    if frame is None:
        return []
    height, width = frame.shape[:2]
    x, y, w, h = SECTION_COLUMN_ROI
    crop = frame[
        round(y / 1080 * height) : round((y + h) / 1080 * height),
        round(x / 1920 * width) : round((x + w) / 1920 * width),
    ]
    if crop.size == 0:
        return []
    crop = cv2.resize(crop, (w, h), interpolation=cv2.INTER_AREA)
    # The darkest channel: a coloured badge or picture is no white icon.
    white = crop if crop.ndim == 2 else crop[:, :, :3].min(axis=2)
    lit = np.flatnonzero((white >= SECTION_ICON_LEVEL).sum(axis=1) >= SECTION_ICON_ROW_PIXELS)
    bands: list[list[int]] = []
    for row in lit.tolist():
        if bands and row - bands[-1][1] <= SECTION_ICON_GAP:
            bands[-1][1] = row
        else:
            bands.append([row, row])
    if not SECTION_ICONS[0] <= len(bands) <= SECTION_ICONS[1]:
        return []
    low, high = SECTION_ICON_HEIGHT
    if any(not low <= bottom - top + 1 <= high for top, bottom in bands):
        return []
    centres = [y + (top + bottom) / 2 for top, bottom in bands]
    steps = [below - above for above, below in zip(centres, centres[1:])]
    if not all(SECTION_ICON_PITCH[0] <= step <= SECTION_ICON_PITCH[1] for step in steps):
        return []
    if max(steps) - min(steps) > SECTION_ICON_PITCH_SPREAD:
        return []
    return [round(centre) for centre in centres]


def is_pack_section_title(text: str) -> bool:
    """One title box reads exactly 「礼包」 (the icon before it may add stray
    letters), not 「特别礼包」 or 「限时礼包」."""
    for word in str(text or "").translate(_PACK_CHARS).split():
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
        bx, by = _centre(button)
        if any(
            other is not button
            and abs(_centre(other)[0] - bx) <= CARD_HALF_WIDTH
            and abs(_centre(other)[1] - by) <= 18
            and _text(other)
            for other in boxes
        ):
            continue  # 同一按钮有分离的价签或其他文字，不能只取「免费」两字。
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


def _purchase_layout(frame) -> bool:
    """核实居中的金色礼包名、单个蓝钻奖励和下方两个浅色按钮。"""
    if frame is None or frame.ndim != 3 or frame.shape[2] < 3 or not frame.size:
        return False
    # 按问题回放的 480×270 尺寸检查，避免在 2K/4K 原图上分配整幅颜色掩码。
    small = cv2.resize(frame[:, :, :3], (480, 270), interpolation=cv2.INTER_AREA)
    for x in (189, 242):
        if np.mean(small[171:182, x : x + 49].min(axis=2) > 160) < 0.70:
            return False
    b, g, r = cv2.split(small.astype(np.int16))
    gold = (r > 125) & (r - b > 35) & (g - b > 15)
    if np.count_nonzero(gold[122:133, 215:265]) < 15:
        return False
    cyan = (b > 165) & (b - r > 44) & (g > 92)
    if np.count_nonzero(cyan[139:152, 230:250]) < 18:
        return False
    # 奖励格外的钻石和按钮里的金币可能是未被 OCR 读出的支付货币。
    cyan[136:160, 228:252] = False
    return (
        np.count_nonzero(cyan[90:186, 108:372]) < 5
        and np.count_nonzero(gold[168:185, 187:293]) < 5
    )


def _purchase_button(boxes, title, cancel):
    """仅识别免费礼包专用版式。正文只接受寄送说明、购买问题和奖励角标。"""
    tx, ty = _centre(title)
    cx, cy = _centre(cancel)
    if abs(tx - 960) > 40 or abs(ty - 510) > 18 or abs(cx - 854) > 30 or abs(cy - 705) > 18:
        return None
    reward = PACK_REWARDS[_text(title)[-1]]
    # 奖励数量很小，可能未识别。若读到了，只允许当前编号对应的角标值。
    rows = {}
    for box in boxes:
        if box is title or box is cancel:
            continue
        text = _text(box)
        x, y = _centre(box)
        if text == "确定购买" and abs(x - 960) <= 40 and abs(y - 388) <= 20:
            key = "header"
        elif text == "购买" and abs(x - 1065) <= 25 and abs(y - cy) <= 8:
            if costs_something(getattr(box, "game_raw", "")):
                return None
            key = "button"
        elif text == reward and 960 <= x <= 1006 and 603 <= y <= 635:
            key = "reward"
        elif abs(x - 960) <= 45 and 415 <= y <= 450 and _MAIL_NOTICE.fullmatch(text):
            key = "mail"
        elif abs(x - 960) <= 40 and 451 <= y <= 485 and _PURCHASE_QUESTION.fullmatch(text):
            key = "question"
        else:
            return None
        if key in rows:
            return None
        rows[key] = box
    if "header" not in rows or not ("question" in rows or "mail" in rows):
        return None
    return rows.get("button")


def dialog_choice(boxes, expected_title: str = "", *, purchase_layout: bool = False):
    """明确免费的按钮可直接核实。「购买」还须核实整张弹窗的图像与内容。"""
    expected_title = normalize_ocr_text(expected_title).translate(_PACK_CHARS)
    cancels = [box for box in boxes if _text(box) in CANCEL_WORDS]
    if not cancels:
        if purchase_layout or any(_text(box) == "确定购买" for box in boxes):
            return ("escape", None)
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
    if purchase_layout:
        confirm = _purchase_button(boxes, title, cancel)
        return ("confirm", confirm) if confirm is not None else ("cancel", cancel)
    # 其他版式仍只接受唯一且明确标为「免费」的操作。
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


@dataclass
class _Dialog:
    action: str
    button: object | None
    frame: np.ndarray
    boxes: list


class FreeDiamondTask(_ClaimTaskBase):
    claim_log_name = "free_diamond"
    # 商店卡屏时无法确认最后一次点击是否已生效，禁止从主页整项重做。
    frozen_retry = False
    failure_retry = True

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

    def _page_title_text(self, frame, name: str) -> str:
        return super()._page_title_text(frame, name).translate(_PACK_CHARS)

    def _open_pack_section(self) -> bool:
        """兼容活动前后的两种布局。只有明确识别到独立的「礼包」标题才进入列表。"""
        frame = self.capture_frame()
        title = self._page_title_text(frame, SHOP_LABEL)
        if is_pack_section_title(title):
            return True
        icons = section_icon_ys(frame)[:SECTIONS_TRIED]
        self.info_set("付费商店分区位置", "、".join(map(str, icons)) or "复查已知位置")
        # 默认打开首栏。若没看清整列图标，只查已有实图验证过的第二、第三栏。
        targets = icons[1:] + icons[:1] or PACK_SECTION_YS
        for number, y in enumerate(targets, 1):
            for _attempt in range(SECTION_CLICK_ATTEMPTS):
                self.info_set("当前阶段", f"领取免费钻石：查找礼包分区（第 {number} 个位置）")
                self._click_reference(
                    SECTION_ICON_X, y, after_sleep=1.0
                )  # 不用确认：只切换分页，下方检查新标题
                other = ""
                for _ in range(4):
                    now = self._page_title_text(self.capture_frame(), SHOP_LABEL)
                    if is_pack_section_title(now):
                        return True
                    if now and now != title and now == other:
                        break
                    other = now
                    self.sleep(0.5)
                if other and other != title:
                    title = other
                    break
        return False

    def _claim_on_shop_page(self) -> bool | None:
        """True claimed (every free card) or already claimed today; None gave up (why noted)."""
        if not self._open_pack_section():  # 有备案：分区切换次数有限，每次核对标题
            self._note_why("未能切换到付费商店的「礼包」分页")
            self._save_flow_diagnostic("free_diamond_section_not_opened")
            return None
        first = free_diamond_card(self._wait_grid(timeout=1.5))
        if first is None or not first.claimable:
            self._open_regular_tab()
        # 打开商店或切换分页都可能保留上次的位置，领完底部的月包后也要检查顶部。
        self._grid_scrolled = True
        claimed: list[str] = []
        for _round in range(MAX_CLAIMS):
            boxes, card, seen = self._scan_cards()
            self.info_set("礼包列表 OCR", self._boxes_text(boxes)[:160] or "-")
            if card is None:
                return self._after_scan(claimed, seen)
            if any(name.endswith(card.number) for name in claimed):
                self.no_redo(f"「{card.title_text}」再次显示可领取，请核对商品邮箱")
                self._save_flow_diagnostic("free_diamond_still_free")
                return None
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
        if any(
            card.number and not card.used_up and card.bought is not None
            and not any(name.endswith(card.number) for name in claimed)
            for card in seen
        ):
            self.no_redo("仍有礼包显示剩余次数，未能核实免费按钮，请检查礼包列表")
            self._save_flow_diagnostic("free_diamond_button_unread")
            return None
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
            card.claimable and card.number == title_text[-1:] for card in free_cards(self._grid())
        )

    def _dialog(self, title: str) -> _Dialog | None:
        frame = self.capture_frame()
        purchase = _purchase_layout(frame)
        roi = PURCHASE_ROI if purchase else DIALOG_ROI
        boxes = self._reference_boxes(frame, roi, "免费钻石确认")
        choice = dialog_choice(boxes, title, purchase_layout=purchase)
        return _Dialog(*choice, frame, boxes) if choice else None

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
            and fresh.number == card.number
            and max(abs(a - b) for a, b in zip(_centre(fresh.button), before)) <= 8
            for fresh in free_cards(self._grid())
        ):
            self._note_why("礼包位置或状态已变化，已停止领取")
            return None
        self.info_set("当前阶段", "领取免费钻石：点击「免费」")
        self.log_info(f"领取免费钻石：点击「{card.title.name}」的免费按钮。")
        title = card.title_text
        first = None

        def changed():
            nonlocal first
            first = self._dialog(title)
            return first is not None or not self._same_card_claimable(title)

        # 即使本次成功，后续换包或返回主页失败也不应重新提交已领礼包。
        self._no_redo_why = "本轮已点击免费礼包，请先核对领取结果"
        outcome = self.press_and_confirm(
            LABEL,
            lambda: self._click_reference_box(button, after_sleep=1.0),
            changed,
            retries=0,
        )
        if not outcome:
            self.no_redo("点击「免费」后画面未变化，未能确认领取结果")
            self._save_flow_diagnostic("free_diamond_press_unconfirmed")
            return None
        if not self._answer_dialog(title, first):  # 有备案：双帧复核免费礼包，歧义不提交
            return None
        if not self._settle_after_claim(LABEL, SHOP_TITLE_KEYWORDS, baseline):
            self.no_redo("未能确认领取结果，请核对商品邮箱")
            return None
        # The same card (same title) still free = not claimed; another free
        # card taking its place (每周 after 每日, 2K clone 2026-12-21) is the next one.
        self._wait_grid(timeout=2.0)
        if self._same_card_claimable(title):
            self.no_redo(f"返回礼包列表后「{card.title.name}」仍可领取，未能确认领取结果")
            self._save_flow_diagnostic("free_diamond_still_free")
            return None
        self.log_info(f"领取免费钻石：「{card.title.name}」已领取，请在商品邮箱查收。")
        return True

    def _record_dialog_failure(self, dialog: _Dialog, name: str, why: str) -> None:
        self.no_redo(why)
        self.info_set("免费钻石确认 OCR", self._boxes_text(dialog.boxes)[:360] or "未识别到文字")
        self._save_flow_diagnostic(name, dialog.frame)

    def _answer_dialog(self, title: str, first: _Dialog | None = None) -> bool:
        """两帧均能确认所选免费礼包且按钮稳定时，才允许提交一次。"""
        previous = None
        for look in range(DIALOG_LOOKS):
            if look:
                self.sleep(0.4)
            dialog = first if not look and first else self._dialog(title)
            if dialog is None:
                return True  # no dialog (or it closed): the reward step follows
            box = dialog.button
            if dialog.action != "confirm":
                self._record_dialog_failure(
                    dialog, "free_diamond_dialog_cancelled", "无法核实礼包或费用，已停止领取"
                )
                self.log_info(f"领取免费钻石：无法核实「{title}」或费用，取消本次领取。")
                again = self._dialog(title)
                if (
                    dialog.action == "cancel"
                    and again
                    and again.action == "cancel"
                    and max(abs(a - b) for a, b in zip(_centre(box), _centre(again.button))) <= 8
                ):
                    self._click_reference_box(
                        again.button, after_sleep=0.8
                    )  # 不用确认：仅点击两次识别均稳定的取消按钮，未关闭则按 Esc
                if self._dialog(title) is not None:
                    self.tap_escape(after_sleep=0.8)
                return False
            here = (*_centre(box), _text(box))
            if (
                previous is not None
                and previous[2] == here[2]
                and abs(previous[0] - here[0]) <= 8
                and abs(previous[1] - here[1]) <= 8
            ):
                self.log_info(f"领取免费钻石：已核对「{title}」，点击「{box.name}」。")
                submitted = self.press_and_confirm(
                    f"{LABEL}确认",
                    lambda: self._click_reference_box(box, after_sleep=1.0),
                    lambda: self._dialog(title) is None,
                    retries=0,
                )
                if not submitted:
                    self.no_redo("提交后未能确认弹窗已关闭，请核对商品邮箱")
                return bool(submitted)
            previous = here
        # A dialog that kept moving: leave it.
        self._record_dialog_failure(
            dialog, "free_diamond_dialog_unsettled", "确认窗口位置不稳定，已停止领取"
        )
        self.tap_escape(after_sleep=0.8)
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
