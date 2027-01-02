"""What the 格鲁Talk window shows (GLU TALK, 主页 top left).

Measured on the 繁中 client, 2K clone 2026-12-22 (tests/fixtures/glu_talk),
in 1920x1080 reference pixels.  The 简中 client's screens were not seen, so
what decides a press is read by colour and place first, by words second:

* window (390,245)-(1530,868): blue title bar, 「GLU TALK」, right of it
  「今日剩餘相遇 N」, a 「＋」 (补充次数) and ✕;
  With bought 相遇 it reads 「N +M」, M in orange and N left of it (简中 player
  picture 2026-12-25);
* left tabs: contacts (440,354), chats (440,455);
* chats: 「未讀訊息 N」, one row per character, 94 px apart, a light blue
  round 「1」 at x 976 on a row with something new;
* right pane: her messages; a question shows 「傳送訊息」 with a light blue
  bar per answer under it (the answer can be 「……」, which OCR misses); an
  episode's event is a card with 「♥2 進行相遇事件」; an episode ends with
  「EP2. 對話結束」 / 「EXTRA03. 對話結束」.
"""

from __future__ import annotations

import re

import cv2
import numpy as np

from src.utils.ocr_count import parse_count
from src.utils.ocr_utils import normalize_ocr_text
from src.utils.vision_models import TemplateSpec

# -- window -------------------------------------------------------------------
HOME_ENTRY_ROI = (60, 80, 520, 320)
HOME_ENTRY_POINT = (264, 262)
HOME_ICON_ABOVE_LABEL = 37  # label 「格魯Talk」 y 299, its icon 262
ENTRY_WORD = "talk"
CLOSE_POINT = (1497, 274)
TITLE_ROI = (540, 248, 200, 52)
TITLE_WORD = "talk"
# The empty part of the title bar, between 「GLU TALK」 and the 「?」 (the English
# client's 「Today's remaining Encounters」 begins at x ~1060).
BAR_ROI = (760, 262, 260, 24)
COUNT_ROI = (1240, 248, 260, 52)
COUNT_DIGIT_ROI = (1404, 250, 34, 44)
# 「0 +3」: the free ones, and 「+3」 in orange where the lone digit stands.
FREE_DIGIT_ROI = (1366, 250, 28, 44)
BOUGHT_ROI = (1392, 258, 40, 32)
COUNT_WORDS = ("剩余", "相遇", "encounters")  # the English line is cut at its left
CONTACTS_TAB_POINT = (440, 354)
CHATS_TAB_POINT = (440, 455)
CONTACTS_ICON_ROI = (422, 342, 32, 26)
CHATS_ICON_ROI = (422, 444, 28, 26)
# -- chats --------------------------------------------------------------------
UNREAD_ROI = (500, 312, 440, 54)
UNREAD_WORD = "未读"
ROWS_ROI = (955, 385, 44, 483)
ROW_X = 740
ROW_NAME_ROI = (628, -34, 312, 32)  # beside the heart, above the last message
LIST_SCROLL_POINT = (740 / 1920, 640 / 1080)
PANE_ROI = (1010, 300, 520, 568)
PANE_SCROLL_POINT = (1270 / 1920, 600 / 1080)
SEND_WORDS = ("传送讯息", "发送消息", "发送讯息", "传送消息")
BAR_BELOW_SEND = 47
GIFT_WORD = "领取礼物"
ANSWER_X = 1268
SAME_ANSWER_DY = 12  # the same bar read twice
# -- contacts -----------------------------------------------------------------
CONTACTS_ROI = (500, 460, 470, 408)
# Section headers (「全新緣分 1」, 「有緣 16」) start at x 522, names at 586.
NAME_MIN_X = 572
HEART_X = 612
HEART_HALF = 16
HEARTS_ROI = (590, 474, 360, 394)
ROW_BELOW_HEART = 18
MESSAGE_BELOW_NAME = 35
# A row cut off by the window's bottom edge: its heart may be out of sight.
ROW_LOWEST_Y = 840
# -- dialogs over everything --------------------------------------------------
DIALOG_ROI = (660, 290, 600, 540)
EVENT_CONFIRM_POINT = (1060, 683)
EVENT_CANCEL_POINT = (858, 683)
SKIP_CONFIRM_POINT = (1044, 779)
SKIP_BUTTON_POINT = (1640, 60)
# The reward is closed by a tap anywhere: on the window's own title bar, so a
# late tap lands where nothing can be pressed.
REWARD_TAP_POINT = (1000, 274)
# 相遇解锁页左下角显示获得的内容，右下角的主页设置按钮只用于识别。
CG_BANNER_ROI = (60, 960, 460, 80)
CG_BANNER_WORDS = ("好感度动画", "好感度特效", "心契之约")
CG_BUTTON_ROI = (1520, 965, 290, 75)
CG_BUTTON_WORDS = ("主界面设置", "主画面设定", "主画面设置", "主界面设定")
CG_BACK_POINT = (173, 49)
CG_BACK_ARROW = TemplateSpec(
    "相遇解锁页返回",
    "TopLeftBackPill.png",
    0.85,
    min_pixel_score=0.75,
    min_zncc_score=0.85,
    relative_roi=(0.0, 0.0, 0.2, 0.18),
    brightness_tolerant=True,
)
# -- 格鲁菲餐厅 ------------------------------------------------------------------
DINER_TITLE = ("格鲁菲餐厅",)
DINER_CARD_WORDS = ("DINER", "GLUPY")
DINER_TALK_POINT = (273, 160)
GUEST_POINT = (168, 283)  # 「有緣之客」, top left
GUEST_BUBBLE_ROI = (170, 232, 60, 44)
GUEST_LOCK_WORD = "有缘之客"
GUEST_LOCK_ROI = (820, 595, 280, 42)
GUEST_LOCK_CLOSE_POINT = (960, 684)
# -- 常客笔记 (繁中 熟客錄), opened from 餐厅 ------------------------------------------
# One card per regular, 「来访次数 n/3」; at 3/3 her 钻石×100 waits for
# 「全部获得」 at the bottom right.  Pill grey median: lit 218, nothing due 84 (繁中
# 2K 2026-12-24); both have no colour, so only the brightness tells them apart.
REGULARS_POINT = (168, 152)
REGULARS_TITLE = ("常客笔记", "熟客录")
REGULARS_WORDS = ("来访次数", "来访奖励")
REGULARS_CARDS_ROI = (380, 120, 1250, 100)
REGULARS_CLAIM_ROI = (1580, 975, 210, 60)
REGULARS_CLAIM_WORDS = ("全部获得", "全部领取")
REGULARS_BACK_POINT = (172, 50)

# 补充弹窗有两个同形按钮。只凭图标识别各自的货币，不预设左右顺序。
REFILL_POINT = (1449, 274)
REFILL_CLOSE_POINT = (1184, 336)
REFILL_MIN_POINT = (804, 552)
REFILL_HEAD_ROI = (800, 308, 320, 118)
REFILL_NUMBER_ROI = (860, 430, 200, 46)
REFILL_NOTE_ROI = (725, 596, 470, 98)
REFILL_BUTTONS_ROI = (725, 694, 470, 100)
REFILL_MONEY_ROI = (1420, 34, 400, 48)
COIN, DIAMOND = "装饰币", "钻石"


SCENE_WINDOW = "window"
SCENE_SKIP = "skip"
SCENE_REWARD = "reward"
SCENE_CG = "cg"
SCENE_EVENT = "event"

# A dialog that names a price is never confirmed.
COST_WORDS = (
    "不足",
    "钻石",
    "装饰币",
    "购买",
    "花费",
    "消耗",
    "补充次数",
    "付费",
    "充值",
    "价格",
    "支付",
    "扣除",
    "金币",
    "银币",
    "￥",
    "¥",
    "$",
    "€",
    "₩",
    "元",
)
COST_WORDS_EN = re.compile(r"\b(?:dias?|diamonds?|purchase|buy|cost|spend)\b", re.IGNORECASE)
# 仅归一化相遇弹窗的 OCR 原字形。禁止将其他行的价格数字拼进次数。
_EVENT_CHARS = str.maketrans("進數鑽購買補費價幣認確裝飾銀緣", "进数钻购买补费价币认确装饰银缘")
_TIMES = re.compile(r"可进行次数[：:]([0-9]{1,2})(?:[+＋]([0-9]{1,2}))?次")
_EVENT_QUESTION = re.compile(r"是否进行相遇事件[?？]?")
_END = re.compile(r"^(?:ep|extra)\W*[\dolis]{1,3}\W*.*(?:结束|完毕)")


def text_of(box) -> str:
    return normalize_ocr_text(str(getattr(box, "name", "") or ""))


def centre(box) -> tuple[int, int]:
    return round(float(box.x) + float(box.width) / 2), round(float(box.y) + float(box.height) / 2)


def joined(boxes) -> str:
    return "".join(text_of(box) for box in boxes or [])


# -- colour -------------------------------------------------------------------


def _hsv(frame, roi):
    """``roi`` (reference pixels) of ``frame`` at 1080p size, in HSV."""
    if frame is None or frame.ndim != 3 or frame.shape[2] < 3 or frame.size == 0:
        return None
    height, width = frame.shape[:2]
    x, y, w, h = roi
    sx, sy = width / 1920, height / 1080
    crop = frame[round(y * sy) : round((y + h) * sy), round(x * sx) : round((x + w) * sx), :3]
    if crop.size == 0:
        return None
    if crop.shape[:2] != (h, w):
        crop = cv2.resize(crop, (w, h), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)


def _mask(hsv, hue, saturation, value):
    return cv2.inRange(hsv, (hue[0], saturation[0], value[0]), (hue[1], saturation[1], value[1]))


def _patches(mask):
    """(x, y, w, h, area) of each connected patch."""
    count, _labels, stats, _centres = cv2.connectedComponentsWithStats(mask, 8)
    return [tuple(int(v) for v in stats[index]) for index in range(1, count)]


def window_lit(frame) -> bool:
    """The window's blue title bar, not dimmed: the window is open with
    nothing over it (lit BGR 155,79,23; under a dialog 38,17,5)."""
    hsv = _hsv(frame, BAR_ROI)
    if hsv is None:
        return False
    return (
        cv2.countNonZero(_mask(hsv, (98, 118), (110, 255), (95, 255)))
        >= 0.95 * hsv.shape[0] * hsv.shape[1]
    )


def answer_bars(frame) -> list[tuple[int, int]]:
    """Centre of each light blue answer bar in the chat, top first."""
    hsv = _hsv(frame, PANE_ROI)
    if hsv is None:
        return []
    found = []
    for x, y, w, h, area in _patches(_mask(hsv, (88, 112), (50, 125), (150, 255))):
        if w >= 300 and 26 <= h <= 90 and area >= 0.6 * w * h:
            found.append((PANE_ROI[0] + x + w // 2, PANE_ROI[1] + y + h // 2))
    return sorted(found, key=lambda point: point[1])


def unread_rows(frame) -> list[int]:
    """Reference y of each chat row with the blue round 「1」, top first."""
    hsv = _hsv(frame, ROWS_ROI)
    if hsv is None:
        return []
    found = []
    for _x, y, w, h, area in _patches(_mask(hsv, (86, 108), (80, 255), (130, 255))):
        if 20 <= w <= 36 and 20 <= h <= 36 and area >= 0.55 * w * h:
            found.append(ROWS_ROI[1] + y + h // 2)
    return sorted(found)


def bought_shown(frame) -> bool:
    """「+N」 in orange beside the count: 相遇 bought with 钻石 or 装饰币."""
    hsv = _hsv(frame, BOUGHT_ROI)
    return hsv is not None and cv2.countNonZero(_mask(hsv, (12, 28), (110, 255), (110, 255))) >= 40


def money_kind(hsv) -> str:
    """The money of the one little picture in ``hsv``: 钻石 is cyan and blue
    only, 装饰币 a gold ring round purple.  "" unless it is clearly one."""
    if hsv is None:
        return ""
    strong = ((70, 255), (70, 255))
    blue = cv2.countNonZero(_mask(hsv, (84, 116), *strong))
    gold = cv2.countNonZero(_mask(hsv, (6, 32), *strong))
    purple = cv2.countNonZero(_mask(hsv, (119, 158), *strong))
    if gold >= 25 and purple >= 25 and blue * 4 <= min(gold, purple):
        return COIN
    if blue >= 50 and (gold + purple) * 4 <= blue:
        return DIAMOND
    return ""


def refill_buttons(frame) -> dict[str, tuple[int, int, int, int]]:
    """{装饰币: box, 钻石: box} (reference pixels) of the two pale buttons.
    Empty unless there are exactly two and one is clearly each: a button is
    never told by its side."""
    hsv = _hsv(frame, REFILL_BUTTONS_ROI)
    if hsv is None:
        return {}
    level = float(np.percentile(hsv[..., 2], 90))
    pale = _mask(hsv, (0, 179), (0, 60), (max(90, int(level * 0.85)), 255))
    found = {}
    pills = [patch for patch in _patches(pale) if patch[2] >= 120 and patch[3] >= 30]
    if len(pills) != 2:
        return {}
    for x, y, w, h, _area in pills:
        if not (185 <= w <= 228 and 36 <= h <= 54):
            return {}
        kind = money_kind(hsv[y : y + h, x : x + w])
        if not kind or kind in found:
            return {}
        found[kind] = (REFILL_BUTTONS_ROI[0] + x, REFILL_BUTTONS_ROI[1] + y, w, h)
    for target, (x, y, w, h) in zip((850, 1070), sorted(found.values())):
        if abs(x + w // 2 - target) > 12 or abs(y + h // 2 - 724) > 12:
            return {}
    return found


def money_places(frame) -> dict[str, tuple[int, int, int, int]]:
    """{装饰币: box, 钻石: box} of the two balances' numbers at the top right,
    each the text behind its own picture.  Empty unless both are clear."""
    hsv = _hsv(frame, REFILL_MONEY_ROI)
    if hsv is None:
        return {}
    left, top, width, height = REFILL_MONEY_ROI
    strong = cv2.morphologyEx(
        _mask(hsv, (0, 179), (70, 255), (90, 255)), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)
    )
    icons = []
    for x, y, w, h, _area in _patches(strong):
        if 15 <= w <= 34 and 12 <= h <= 34:
            kind = money_kind(hsv[y : y + h, x : x + w])
            if kind:
                icons.append((x, w, kind))
    icons.sort()
    if len(icons) != 2 or icons[0][2] == icons[1][2]:
        return {}
    ends = (icons[1][0] - 12, width - 26)
    return {
        kind: (left + x + w + 4, top, end - (x + w + 4), height)
        for (x, w, kind), end in zip(icons, ends)
    }


def price_box(frame, button) -> tuple[int, int, int, int] | None:
    """The number behind the picture on ``button`` (the picture itself can
    read as a digit: 钻石 300 came as 6300)."""
    hsv = _hsv(frame, button)
    if hsv is None:
        return None
    strong = cv2.morphologyEx(
        _mask(hsv, (0, 179), (70, 255), (70, 255)), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8)
    )
    icons = [patch for patch in _patches(strong) if 12 <= patch[2] <= 34 and 10 <= patch[3] <= 34]
    if len(icons) != 1:
        return None
    x, y, w, h = button
    start = icons[0][0] + icons[0][2] + 2
    # Room above and below: 「150」 in a box as high as the button came as 5.
    if not 55 <= w - start - 6 <= 104:
        return None
    return x + start, y - 4, w - start - 6, h + 8


def _icon_light(frame, roi) -> float:
    hsv = _hsv(frame, roi)
    if hsv is None:
        return 0.0
    return float(np.percentile(hsv[..., 2], 90))


def chats_tab_lit(frame) -> bool:
    """The chats icon is white and the contacts icon grey."""
    return _icon_light(frame, CHATS_ICON_ROI) > _icon_light(frame, CONTACTS_ICON_ROI) + 40


def contacts_tab_lit(frame) -> bool:
    return _icon_light(frame, CONTACTS_ICON_ROI) > _icon_light(frame, CHATS_ICON_ROI) + 40


def guest_bubble(frame) -> bool:
    """The pink 「…」 bubble on 「有緣之客」: a character not met yet is in."""
    hsv = _hsv(frame, GUEST_BUBBLE_ROI)
    if hsv is None:
        return False
    pink = _mask(hsv, (140, 175), (50, 255), (120, 255))
    return any(w >= 32 and h >= 22 and area >= 300 for _x, _y, w, h, area in _patches(pink))


def _heart(frame, y: int) -> bool:
    roi = (HEART_X - HEART_HALF, y - HEART_HALF, 2 * HEART_HALF, 2 * HEART_HALF)
    hsv = _hsv(frame, roi)
    if hsv is None:
        return False
    return cv2.countNonZero(_mask(hsv, (155, 179), (90, 255), (130, 255))) >= 120


def half_way_rows(frame) -> list[int]:
    """Reference y (as in unread_rows) of each contact with a pink heart and
    no pink 「MAX」 behind the name: met, still with episodes to come."""
    hsv = _hsv(frame, HEARTS_ROI)
    if hsv is None:
        return []
    left, top = HEARTS_ROI[:2]
    pink = _patches(_mask(hsv, (155, 179), (90, 255), (130, 255)))
    full = [y for _x, y, w, h, area in pink if 48 <= w <= 76 and h >= 8 and area >= 0.4 * w * h]
    found = []
    for x, y, w, h, area in pink:
        if abs(left + x + w // 2 - HEART_X) > 8 or not (
            22 <= w <= 34 and 20 <= h <= 32 and area >= 200
        ):
            continue
        if not any(abs(y - other) <= 8 for other in full):
            found.append(top + y + h // 2 + ROW_BELOW_HEART)
    return sorted(found)


# -- words --------------------------------------------------------------------


def entry_point(boxes) -> tuple[int, int] | None:
    """主页's 格鲁Talk icon, above its label."""
    for box in boxes or []:
        if ENTRY_WORD in text_of(box).lower():
            x, y = _label_x(box), centre(box)[1]
            return x, y - HOME_ICON_ABOVE_LABEL
    return None


def _label_x(box) -> int:
    """Middle of 「GluTalk」 in its line.  The three labels side by side can
    come as one box (「GluTalk Rapport Arcade」, English client 2K 2026-12-22),
    whose own middle is 亲密度."""
    line = str(getattr(box, "game_raw", "") or getattr(box, "name", "") or "")
    found = re.search(r"\S{0,3}?\s?" + ENTRY_WORD, line, re.IGNORECASE)
    if found is None or len(line.strip()) <= len(found.group()) + 1:
        return centre(box)[0]

    def width(text: str) -> float:  # a CJK character is two letters wide
        return sum(2.0 if ord(char) > 0x2E80 else 1.0 for char in text)

    middle = width(line[: found.start()]) + width(found.group()) / 2
    return round(float(box.x) + float(box.width) * middle / width(line))


def meetings_left(digit_text: str, header_text: str) -> int | None:
    """「今日剩餘相遇 | N」: the digit alone when it reads clean, else the
    last digit of the header (its 「|」 can read as a 1; the lone 「1」 is
    missed by the small look)."""
    digit = normalize_ocr_text(digit_text or "")
    if digit.isdigit() and len(digit) == 1:
        return int(digit)
    header = normalize_ocr_text(header_text or "")
    for word in reversed(COUNT_WORDS):
        if word in header:
            header = header.rsplit(word, 1)[1]
            digits = re.findall(r"\d", header)
            return int(digits[-1]) if digits else None
    return None


def free_and_bought(free_text: str, bought_text: str, header_text: str) -> tuple[int, int] | None:
    """(N, M) of 「N +M」, each from its own digit, else from the header."""
    found = re.search(r"(\d)[+＋](\d)", normalize_ocr_text(header_text or ""))
    free = normalize_ocr_text(free_text or "")
    bought = normalize_ocr_text(bought_text or "").lstrip("+＋")
    values = []
    for index, digit in enumerate((free, bought), start=1):
        if digit.isdigit() and len(digit) == 1:
            values.append(int(digit))
        elif found:
            values.append(int(found.group(index)))
        else:
            return None
    return values[0], values[1]


def row_name_roi(row: int) -> tuple[int, int, int, int]:
    x, dy, w, h = ROW_NAME_ROI
    return x, row + dy, w, h


def name_in(name: str, names) -> bool:
    """``name`` is one of ``names``, one misread character apart at most."""
    return any(
        name == other
        or (len(name) == len(other) > 3 and sum(a != b for a, b in zip(name, other)) <= 1)
        for other in names
    )


def unread_count(text: str) -> int | None:
    text = normalize_ocr_text(text or "")
    if UNREAD_WORD not in text:
        return None
    digits = re.findall(r"\d+", text.split(UNREAD_WORD, 1)[1])
    return int(digits[0]) if digits else None


def answer_point(frame, boxes) -> tuple[int, int] | None:
    """Where to press the first answer: its bar, else under 「传送讯息」."""
    bars = answer_bars(frame)
    if bars:
        return bars[0]
    for box in boxes or []:
        if any(word in text_of(box) for word in SEND_WORDS):
            return ANSWER_X, centre(box)[1] + BAR_BELOW_SEND
    return None


def above_answer(y: int) -> tuple[int, int, int, int]:
    """The messages above the answer at ``y`` and its 「传送讯息」 line."""
    left, top, width, _height = PANE_ROI
    return left, top, width, max(40, y - BAR_BELOW_SEND - 18 - top)


def event_button(boxes):
    """「♥2 進行相遇事件」 on an event card (not 「已完成相遇事件」, not
    「重播相遇事件」)."""
    for box in boxes or []:
        text = text_of(box)
        if (
            "进行" in text
            and "事件" in text
            and not any(word in text for word in ("是否", "已", "重播", "重新"))
        ):
            return box
    return None


def gift_button(boxes):
    """「领取礼物」 on a gift card (not the taken one's 「已领取」)."""
    for box in boxes or []:
        text = text_of(box)
        if GIFT_WORD in text and "已" not in text and len(text) <= len(GIFT_WORD) + 1:
            return box
    return None


def has_buttons(boxes) -> bool:
    text = joined(boxes)
    return any(word in text for word in ("取消", "确认", "确定"))


def chat_ended(boxes) -> bool:
    """The last line of the chat is 「EPn. 对话结束」."""
    rows = [box for box in boxes or [] if text_of(box)]
    if not rows:
        return False
    return bool(_END.match(text_of(max(rows, key=lambda box: centre(box)[1])).lower()))


_REFILL_CHARS = str.maketrans("補數裝飾幣無過鑽買購餘爾", "补数装饰币无过钻买购余尔")
_REFILL_HEADER = re.compile(r"(?:今日相遇次数补充|补充今日相遇次数)每日补充次数(.{3})")
_REFILL_EXCLUSION = (
    re.compile(r"使用装饰币或钻石购买的相遇次数[，,]无法用于(.{2,26})服装[。.]?"),
    re.compile(r"(.{2,26})服装无法透过装饰币及钻石补充相遇次数[。.]?"),
)


def exhausted(frame, header, digit) -> bool:
    """补充前须同时核实蓝色标题栏、完整的零次数标题、单个零和不存在 +N。"""
    return (
        window_lit(frame)
        and not bought_shown(frame)
        and joined(digit) == "0"
        and bool(re.fullmatch(r"今日的?剩余相遇[|丨]?0", joined(header).translate(_REFILL_CHARS)))
    )


def refill_used(boxes) -> tuple[int, int] | None:
    """必须同时识别窗口标题和今日已用的 N/3 次，不接受其他弹窗的数字。"""
    match = _REFILL_HEADER.fullmatch(joined(boxes).translate(_REFILL_CHARS))
    if not match:
        return None
    text = match.group(1).replace("／", "/")
    # 消费授权只接受游戏原样显示的 0/3 至 3/3，不接受 OCR 猜测或近似分隔符。
    if text not in ("0/3", "1/3", "2/3", "3/3"):
        return None
    return parse_count(text)


def refill_number(boxes) -> int | None:
    """部分客户端会将「1次」识别成「11次」，仍须用两个按钮的单价交叉验证。"""
    match = re.fullmatch(r"(1|2|3|11)次", joined(boxes))
    return int(match.group(1)[0]) if match else None


def whole_number(boxes) -> int | None:
    """只接受一个完整整数。拒绝符号、带小数的价格、多个数字和混杂文本。"""
    if len(boxes) != 1:
        return None
    box = boxes[0]
    text = text_of(box)
    raw = normalize_ocr_text(getattr(box, "game_raw", "") or text)
    if not re.fullmatch(r"(?:0|[1-9][0-9]{0,8}|[1-9][0-9]{0,2}(?:[,，][0-9]{3}){1,2})", raw):
        return None
    digits = raw.replace(",", "").replace("，", "")
    return int(digits) if digits == text.replace(",", "").replace("，", "") else None


def excluded_costume(boxes) -> str | None:
    """游戏说明中无法使用付费补充次数的服装。未知说明不能授权补充。"""
    text = joined(boxes).translate(_REFILL_CHARS)
    if any(ch.isdigit() or ch in "￥¥$€₩" for ch in text):
        return None
    for rule in _REFILL_EXCLUSION:
        if (match := rule.fullmatch(text)) and known_contact(match.group(1)):
            return match.group(1)
    return None


def known_contact(name: str) -> bool:
    """拒绝对话列表的行号占位符、空白和纯数字。"""
    return len(re.findall(r"[\u4e00-\u9fff]", name)) >= 2 and "max" not in name.lower()


def named_in(name: str, text: str) -> bool:
    """联系人名称可能被截断，排除说明中的同一角色及单字误读。"""
    name = normalize_ocr_text(name).translate(_REFILL_CHARS)
    text = normalize_ocr_text(text).translate(_REFILL_CHARS)
    if len(name) < 2:
        return False
    slack = 1 if len(name) > 3 else 0
    return any(
        sum(a != b for a, b in zip(name, text[start : start + len(name)])) <= slack
        for start in range(len(text) - len(name) + 1)
    )


def event_times(boxes) -> int | None:
    """只接受相遇确认框中部完整的「可进行次数：N次」或「0+N次」。"""
    if costs_something(boxes):
        return None
    questions, counts = [], []
    for box in boxes or ():
        x, y = centre(box)
        if not (700 <= x <= 1220):
            continue
        if 485 <= y <= 535:
            questions.append(box)
        elif 538 <= y <= 575:
            counts.append(box)
        elif 575 < y < 650 and not re.fullmatch(
            r"新的有缘之客只能使用免费补充的次数进行相遇[。.]?",
            text_of(box).translate(_EVENT_CHARS),
        ):
            return None  # 未知说明、额外数字或货币图标

    def row(parts):
        return joined(sorted(parts, key=lambda box: centre(box)[0])).translate(_EVENT_CHARS)

    if not _EVENT_QUESTION.fullmatch(row(questions)) or not counts:
        return None
    if max(centre(box)[1] for box in counts) - min(centre(box)[1] for box in counts) > 12:
        return None
    found = _TIMES.fullmatch(row(counts))
    return int(found.group(1)) + int(found.group(2) or 0) if found else None


def costs_something(boxes) -> bool:
    text = joined(boxes).translate(_EVENT_CHARS)
    raw = " ".join(
        str(getattr(box, "game_raw", "") or getattr(box, "name", "") or "") for box in boxes or []
    )
    return any(word in text for word in COST_WORDS) or bool(COST_WORDS_EN.search(raw))


def event_cancel(boxes) -> tuple[int, int] | None:
    cancels = [centre(box) for box in boxes if text_of(box) == "取消"]
    if len(cancels) == 1 and max(abs(a - b) for a, b in zip(cancels[0], EVENT_CANCEL_POINT)) <= 36:
        return cancels[0]
    return None


def event_confirm(boxes) -> tuple[int, int] | None:
    """只接受相遇弹窗右侧明确标为确认的按钮，拒绝按固定位置猜测。"""
    if dialog_scene(boxes) != SCENE_EVENT or costs_something(boxes) or not event_times(boxes):
        return None
    matches = [
        centre(box) for box in boxes if text_of(box).translate(_EVENT_CHARS) in ("确认", "确定")
    ]
    if len(matches) != 1 or event_cancel(boxes) is None:
        return None
    if any(
        650 <= centre(box)[1] <= 720
        and text_of(box).translate(_EVENT_CHARS) not in ("取消", "确认", "确定")
        for box in boxes
    ):
        return None
    x, y = matches[0]
    cx, cy = EVENT_CONFIRM_POINT
    return (x, y) if abs(x - cx) <= 65 and abs(y - cy) <= 36 else None


def dialog_scene(boxes, banner_text: str = "", button_text: str = "") -> str:
    """先判断中间的弹窗，再检查相遇解锁页底部的标题和设置按钮。"""
    text = joined(boxes).translate(_EVENT_CHARS)
    has_buttons = "取消" in text and ("确认" in text or "确定" in text)
    if "跳过" in text and has_buttons:
        return SCENE_SKIP
    if has_buttons and event_times(boxes) is not None:
        return SCENE_EVENT
    if "好感度奖励" in text:
        return SCENE_REWARD
    banner = normalize_ocr_text(banner_text or "")
    button = normalize_ocr_text(button_text or "")
    if any(word in banner for word in CG_BANNER_WORDS) or any(
        word in button for word in CG_BUTTON_WORDS
    ):
        return SCENE_CG
    return ""


def unmet_names(frame, boxes) -> list[str]:
    """Contacts not met yet: a name with no pink heart before it and no line
    under it (a met one has both)."""
    names = [
        box
        for box in boxes or []
        if float(box.x) >= NAME_MIN_X and len(text_of(box)) >= 2 and centre(box)[1] <= ROW_LOWEST_Y
    ]
    found = []
    for box in names:
        x, y = centre(box)
        if text_of(box).upper() in ("MAX", "MAY", "NEW") or x >= 940:
            continue
        # The name itself, or the line under a name whose heart is above.
        if _heart(frame, y) or _heart(frame, y - MESSAGE_BELOW_NAME):
            continue
        below = [b for b in names if b is not box and 18 <= centre(b)[1] - y <= 50]
        if not below:
            found.append(str(getattr(box, "name", "")).strip())
    return found
