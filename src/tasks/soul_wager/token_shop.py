"""魂之盘商店。按赛季清单、限购余量和当前筹码计算兑换计划。

同一商店的多个分页都有金币、精炼粉末等商品。只有魂之盘分页选中且
整页商品均能对应时才允许进入兑换窗口，最终还需单独复核数量和货币。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

from src.tasks.soul_wager.ocr import read_text
from src.tasks.soul_wager.teams import season

BAG_POINT = (1692, 58)  # in the lobby
BACK_POINT = (172, 50)
TITLE_ROI = (220, 30, 260, 50)
TITLE_WORD = "玩法商店"
TAB_ROI = (220, 130, 280, 420)
TAB_WORD = "魂之盘商店"  # 「死魂之盘商店」 on the 繁中 client
TAB_LIT = 200  # a chosen tab's letters are white, the others grey (about 110)
GRID_ROI = (735, 105, 1045, 590)
TOKENS_ROI = (1680, 30, 160, 56)
COLUMN = 172  # one card's width
NAME_TO_LIMIT = (25, 70)  # px from a name's middle down to its limit line
NAME_TO_PRICE = (55, 105)
DONE_WORDS = ("购买成功", "购买完成")

BOX_ROI = (480, 300, 960, 480)
BOX_NAME_BAND = (320, 385)
BOX_AMOUNT_BAND = (596, 638)
BUY_WORD = "购买"
CAN_BUY_WORD = "可购买"
AMOUNT = re.compile(r"(\d+)个(\d[\d,]*)")
MIN_POINT, MAX_POINT = (562, 721), (901, 721)
MORE_POINT = (938, 666)
BUY_POINT = (1311, 728)
CLOSE_POINT = (1419, 325)

# After 「购买」 the game asks nothing more: 「购买完成。」 (繁中 「已完成購買。」) with one
# button comes up over the page and stays until a press (4K clone 2026-12-27,
# the real exchange).  It hides 水圣石, 风圣石 and 光明圣石.
BOUGHT_ROI = (660, 440, 600, 220)
BOUGHT_WORDS = ("购买完成", "已完成购买")
OK_WORD = "确认"

_LIMIT = re.compile(r"限\D*(\d+)次([\d/／]+)")


def wares() -> list[dict]:
    return list(season().get("shop", []))


def names() -> list[str]:
    return [one["name"] for one in wares()]


def selection(wanted) -> list[str]:
    """界面和任务按同一顺序读取。旧账号缺少清单、重名或含未知项时不兑换。"""
    known = set(names())
    if not isinstance(wanted, list) or not all(isinstance(n, str) and n in known for n in wanted):
        return []
    return list(wanted) if len(set(wanted)) == len(wanted) else []


def _known(text: str) -> str | None:
    """season.json's name for what a card or the window is titled."""
    for one in wares():
        if text in (one["name"], *one.get("also", ())):
            return one["name"]
    return None


def _number(text: str) -> int | None:
    if not re.fullmatch(r"\d{1,9}|\d{1,3}(?:[,，.]\d{3}){1,2}", text):
        return None
    return int(re.sub(r"[,，.]", "", text))


def _middle(box) -> tuple[float, float]:
    return box.x + box.width / 2, box.y + box.height / 2


@dataclass(frozen=True)
class Ware:
    name: str
    at: tuple[int, int]  # its name on the card: the press that opens the window
    bought: int | None  # None: its lines were not read on this look
    limit: int
    price: int | None  # None once it is sold out

    @property
    def left(self) -> int:
        if self.price is None or self.bought is None:
            return 0
        return max(0, self.limit - self.bought)


def read_tokens(boxes) -> int | None:
    found = [_number(read_text(box.name)) for box in boxes]
    found = [number for number in found if number is not None]
    return found[0] if len(found) == 1 else None


def on_shop(title_boxes) -> bool:
    return any(TITLE_WORD in read_text(box.name) for box in title_boxes)


def tab_point(tab_boxes) -> tuple[int, int] | None:
    for box in tab_boxes:
        if read_text(box.name).endswith(TAB_WORD):
            x, y = _middle(box)
            return round(x), round(y)
    return None


def _region(frame, x0, y0, x1, y1):
    height, width = frame.shape[:2]
    return frame[
        round(y0 * height / 1080) : round(y1 * height / 1080),
        round(x0 * width / 1920) : round(x1 * width / 1920),
        :3,
    ]


def tab_selected(frame, boxes) -> bool:
    """其他商店也会显示魂之盘标签，只有白色高亮的标签才是当前分页。"""
    point = tab_point(boxes)
    if point is None:
        return False
    x, y = point
    pixels = _region(frame, x - 50, y - 14, x + 50, y + 14)
    return bool(pixels.size and np.mean(pixels.min(axis=2) > TAB_LIT) > 0.04)


def shows_chip(frame) -> bool:
    """数量与总价之间的铜色筹码，左右两侧是深色底。单价位数会使图标左右偏移。"""
    pixels = _region(frame, 712, 605, 742, 630)
    if not pixels.size:
        return False
    blue, green, red = pixels.astype(np.int16).transpose(2, 0, 1)
    bronze = (red - blue > 23) & (green - blue > 6) & (red - green > 8) & (red < 190) & (red > 70)
    background = (abs(blue - 50) < 12) & (abs(green - 42) < 12) & (abs(red - 37) < 12)
    # 格鲁Talk 购买框中的金币、抽抽乐卡片上的金色装饰，在这里都有更多饱和黄色。
    gold = red - blue > 70
    return bool(np.mean(bronze) > 0.12 and np.mean(background) > 0.2 and np.mean(gold) < 0.08)


def _limits(texts) -> list[tuple[float, float, int, int]]:
    """(x, y, bought, limit) of every limit line.  Live the OCR gave 「0/10」 as
    「010」 and 「0／2」, and two neighbours' lines as one text (4K clone
    2026-12-27, 简中): the limit is written before 「次」 too, so what follows
    it is read as 「bought + limit」 with or without the stroke."""
    found = []
    for box, text in texts:
        lines = list(_LIMIT.finditer(text))
        for index, line in enumerate(lines):
            limit, digits = line[1], re.sub(r"\D", "", line[2])
            if not digits.endswith(limit) or len(digits) == len(limit):
                continue
            bought = int(digits[: -len(limit)])
            if bought > int(limit):
                continue
            x = box.x + box.width * (index + 0.5) / len(lines)
            found.append((x, _middle(box)[1], bought, int(limit)))
    return found


def read_cards(boxes) -> list[Ware] | None:
    """The cards whose names are read.  A sold-out card whose count is not
    read is full (「1/1」 came as 「1/」 on the bought 女神之泪, 4K clone
    2026-12-27, and the whole page was dropped for it); any other card read
    in part is on the page with nothing known to buy, so one unread line
    does not stop the others."""
    texts = [(box, read_text(box.name)) for box in boxes]
    limits = _limits(texts)
    known = {one["name"]: one for one in wares()}
    found: list[Ware] = []
    for box, text in texts:
        name = _known(text)
        if name is None:
            continue
        x, y = _middle(box)
        at = (round(x), round(y))
        counts = {
            (bought, limit)
            for at_x, at_y, bought, limit in limits
            if abs(at_x - x) < COLUMN / 2 and NAME_TO_LIMIT[0] <= at_y - y <= NAME_TO_LIMIT[1]
        }
        count = counts.pop() if len(counts) == 1 else None
        lines = [
            words
            for other, words in texts
            if abs(_middle(other)[0] - x) < COLUMN / 2
            and NAME_TO_PRICE[0] <= _middle(other)[1] - y <= NAME_TO_PRICE[1]
        ]
        price, limit = known[name]["price"], known[name]["limit"]
        done = any(word in line for line in lines for word in DONE_WORDS)
        # The chip before the price is read as a letter or a digit now and
        # then: only the price we know counts.
        priced = any(_number(line) == price for line in lines)
        if done:
            found.append(Ware(name, at, *(count or (limit, limit)), None))
        elif count is not None and count[1] == limit and priced:
            found.append(Ware(name, at, *count, price))
        else:
            found.append(Ware(name, at, None, limit, price))
    return found or None


def read_wares(boxes) -> list[Ware] | None:
    """The whole page, or None (then nothing is bought on this look): under
    the 「购买完成」 window seven of the ten cards were read as if that were the
    page (4K clone 2026-12-27)."""
    found = read_cards(boxes)
    if found is None or len(found) != len(wares()) or {card.name for card in found} != set(names()):
        return None
    return found


def bought_point(boxes) -> tuple[int, int] | None:
    """The button of the 「购买完成」 window while it is up.  The words alone are
    a sold-out card's too on the 繁中 client, so the button must be there."""
    texts = [(box, read_text(box.name)) for box in boxes]
    if not any(
        abs(_middle(box)[1] - 515) <= 30 and word in text
        for box, text in texts
        for word in BOUGHT_WORDS
    ):
        return None
    for box, text in texts:
        x, y = _middle(box)
        if text == OK_WORD and abs(x - 960) <= 48 and abs(y - 593) <= 24:
            return round(x), round(y)
    return None


@dataclass(frozen=True)
class Box:
    """The amount window."""

    name: str
    amount: int
    total: int
    most: int  # 「可购买N个」


def box_up(boxes) -> bool:
    """Is the amount window up, read in full or not?"""
    texts = [read_text(box.name) for box in boxes]
    return any(text in ("min", "max") or text.startswith(CAN_BUY_WORD) for text in texts)


def read_box(boxes, *, chip_visible: bool = False) -> Box | None:
    texts = [(box, read_text(box.name)) for box in boxes]
    titles = [
        _known(text)
        for box, text in texts
        if _middle(box)[0] <= 850
        and BOX_NAME_BAND[0] <= _middle(box)[1] <= BOX_NAME_BAND[1]
        and _known(text)
    ]
    if len(titles) != 1:
        return None
    # 「1个」和「500」可能读成分开的两个词。排除底层货架的限购和价格。
    row = sorted(
        (_middle(box)[0], text, box.width)
        for box, text in texts
        if 610 <= _middle(box)[0] <= 850
        and BOX_AMOUNT_BAND[0] <= _middle(box)[1] <= BOX_AMOUNT_BAND[1]
        and not (_middle(box)[0] >= 800 and _LIMIT.search(text))
    )
    # 图标可能单独读成「8」。仅在同一帧确认铜色筹码，且数字恰好位于图标内时忽略。
    if chip_visible and len(row) == 3:
        x, text, width = row[1]
        if 712 <= x <= 742 and width <= 32 and re.fullmatch(r"\d", text):
            row.pop(1)
    if not (len(row) == 1 or len(row) == 2 and row[0][1].endswith("个")):
        return None
    line = AMOUNT.fullmatch("".join(text for _x, text, _width in row))
    if line is None or not any(
        text == BUY_WORD
        and abs(_middle(box)[0] - BUY_POINT[0]) < 55
        and abs(_middle(box)[1] - BUY_POINT[1]) < 20
        for box, text in texts
    ):
        return None
    limits = [
        _number(text.removeprefix(CAN_BUY_WORD).removesuffix("个"))
        for box, text in texts
        if text.startswith(CAN_BUY_WORD) and abs(_middle(box)[1] - 689) < 20
    ]
    amount, total = _number(line[1]), _number(line[2])
    if not amount or not total or len(limits) != 1 or not limits[0] or amount > limits[0]:
        return None
    return Box(titles[0], amount, total, limits[0])


def plan(shown: list[Ware], tokens: int, wanted) -> list[tuple[Ware, int]]:
    """按用户的选择顺序安排兑换，跳过已售罄或筹码不足的道具。"""
    by_name = {ware.name: ware for ware in shown}
    buys: list[tuple[Ware, int]] = []
    for name in selection(wanted):
        ware = by_name.get(name)
        if ware is None or not ware.left or not ware.price:
            continue
        amount = min(ware.left, tokens // ware.price)
        if amount > 0:
            buys.append((ware, amount))
            tokens -= amount * ware.price
    return buys
