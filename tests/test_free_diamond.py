import unittest
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

from src.tasks.FreeDiamondTask import (
    BUTTON_BELOW_TITLE,
    GRID_ROI,
    PAY_SHOP_LABEL_ROI,
    PAY_SHOP_POINT,
    SHOP_TITLE_KEYWORDS,
    FreeDiamondTask,
    costs_something,
    dialog_choice,
    free_cards,
    free_diamond_card,
    is_free_button,
    is_pack_section_title,
    pay_shop_point,
    section_icon_ys,
)

FIXTURE = Path(__file__).parent / "fixtures" / "free_diamond" / "shop_regular_cn_1220.jpg"


NEW_SECTION = FIXTURE.with_name("shop_paid_dia_cn_1231.jpg")


def boxes(rows, traditional=False):
    return [SimpleNamespace(name=text, x=x, y=y, width=w, height=h) for text, x, y, w, h in rows]


# The real OCR of Leo's 简中 frame 2026-12-20 (1920x1080), first two rows.
GRID_CN = [
    ("Weekly畅玩礼包", 488, 306, 192, 28),
    ("免费钻礼包1", 774, 306, 160, 28),
    ("Weekly抽抽乐券礼包1", 1010, 306, 234, 26),
    ("Weekly抽抽乐券礼包2", 1276, 304, 242, 26),
    ("Weekly抽抽乐券礼包3", 1554, 306, 236, 26),
    ("每周可购买0／1次", 508, 417, 154, 26),
    ("每日可购买0/1次", 780, 421, 152, 20),
    ("每周可购买0／3次", 1052, 417, 154, 26),
    ("每周可购买0／3次", 1324, 417, 154, 26),
    ("每周可购买0／3次", 1596, 417, 154, 26),
    ("购买JP￥1,200", 514, 455, 140, 19),
    ("免费", 834, 455, 42, 21),
    ("购买JP￥2,290", 1056, 455, 142, 19),
    ("购买JP¥5,590", 1330, 455, 140, 19),
    ("购买JP￥11.980", 1592, 455, 156, 19),
    ("初心者装备组礼包1", 476, 677, 212, 32),
    ("初心者装备组礼包2", 748, 677, 216, 32),
    ("日常礼包", 1080, 679, 98, 28),
    ("各账号可购买0/5次", 500, 794, 170, 20),
    ("各账号可购买0/5次", 772, 794, 170, 20),
    ("每日可购买0/1次", 1052, 794, 152, 20),
    ("购买1,500", 518, 830, 136, 20),
    ("购买1,500", 790, 830, 134, 20),
    ("购买JP￥120", 1064, 826, 126, 26),
]
# OCR 读到完整标题的另一组样本。
GRID_ALT = [
    (text.replace("免费钻礼包1", "免费钻石礼包1"), x, y, w, h) for text, x, y, w, h in GRID_CN
]


class CardTest(unittest.TestCase):
    def test_finds_the_free_card_on_both_clients(self):
        for rows, traditional in ((GRID_CN, False), (GRID_ALT, True), (GRID_ALT, False)):
            with self.subTest(traditional=traditional, text=rows[1][0]):
                card = free_diamond_card(boxes(rows, traditional))
                self.assertIsNotNone(card)
                self.assertTrue(card.claimable)
                self.assertEqual((834, 455), (card.button.x, card.button.y))
                self.assertEqual((0, 1), (card.bought, card.limit))

    def test_never_a_price_button(self):
        for box in boxes(GRID_CN):
            if box.name != "免费":
                self.assertFalse(is_free_button(box), box.name)
        for price in ("购买JP￥1,200", "购买1,500", "购买 JP¥120", "购买NT$90", "免费 0", "120"):
            self.assertTrue(costs_something(price), price)
        self.assertFalse(costs_something("免费"))
        self.assertFalse(costs_something("购买"))

    def test_used_up_today_is_not_pressed(self):
        rows = [
            row if row[0] != "每日可购买0/1次" or row[2] != 421 else ("每日可购买1/1次",) + row[1:]
            for row in GRID_CN
        ]
        card = free_diamond_card(boxes(rows))
        self.assertTrue(card.used_up)
        self.assertFalse(card.claimable)

    def test_a_button_that_is_not_free_is_not_pressed(self):
        rows = [row if row[0] != "免费" else ("已售罄",) + row[1:] for row in GRID_CN]
        card = free_diamond_card(boxes(rows))
        self.assertIsNone(card.button)
        self.assertFalse(card.claimable)

    def test_a_free_word_in_another_column_is_not_this_card(self):
        # 免费 under 日常礼包 (third column, second row) is not the 免费钻石 button.
        rows = [row for row in GRID_CN if row[0] != "免费"] + [("免费", 1100, 826, 42, 21)]
        card = free_diamond_card(boxes(rows))
        self.assertIsNone(card.button)

    def test_no_free_title_is_no_card(self):
        rows = [row for row in GRID_CN if "免费" not in row[0]]
        self.assertIsNone(free_diamond_card(boxes(rows)))

    def test_an_original_price_survives_roi_and_reference_scaling(self):
        task = object.__new__(FreeDiamondTask)
        task.config = {}
        task.info_set = lambda *_: None
        raw = boxes([("免费", 400, 315, 40, 20)])[0]
        raw.game_raw = "免费 ￥120"
        task.ocr = lambda **_kw: [raw]
        for height in (1080, 1440, 2160):
            with self.subTest(height=height):
                frame = np.zeros((height, height * 16 // 9, 3), np.uint8)
                (button,) = task._reference_boxes(frame, GRID_ROI, "礼包列表")
                self.assertEqual(raw.game_raw, button.game_raw)
                self.assertFalse(is_free_button(button))

    def test_price_split_from_free_on_the_same_button_is_never_an_entry(self):
        card = free_diamond_card(boxes([*GRID_CN, ("￥120", 887, 455, 60, 21)]))
        self.assertFalse(card.claimable)

    def test_a_paid_packs_contents_line_is_not_the_card(self):
        # 4K clone 2026-12-21, 特别礼包 page: a JP¥990 pack's contents line.
        rows = [
            ("卢班希亚至臻皮肤幸运抽抽乐券2／免费钻石500／付费米饭60", 1180, 574, 330, 24),
            ("购买JP￥990", 1290, 700, 120, 22),
        ]
        self.assertIsNone(free_diamond_card(boxes(rows)))
        self.assertIsNone(free_diamond_card(boxes(rows, True)))

    def test_pack_section_title_is_exact(self):
        self.assertTrue(is_pack_section_title("礼包"))
        self.assertTrue(is_pack_section_title("礼包"))
        self.assertTrue(is_pack_section_title("米 礼包"))
        self.assertFalse(is_pack_section_title("特别礼包"))
        self.assertFalse(is_pack_section_title("特别礼包"))
        self.assertFalse(is_pack_section_title("限时礼包"))
        self.assertFalse(is_pack_section_title(""))

    def test_rois_hold_the_measured_controls(self):
        x, y, w, h = GRID_ROI
        for _text, bx, by, bw, bh in GRID_CN:
            self.assertTrue(x <= bx and bx + bw <= x + w and y <= by and by + bh <= y + h, _text)
        lo, hi = BUTTON_BELOW_TITLE
        self.assertTrue(lo <= 455 - 306 <= hi)


# 繁中 client, 2K clone 2026-12-21: three free cards (每日 10 / 每周 50 / 每月
# 100 diamonds) side by side in row 1.
GRID_ALT3 = [
    ("Weekly畅玩礼包", 488, 306, 192, 28),
    ("免费钻石礼包1", 774, 306, 160, 28),
    ("免费钻石礼包2", 1046, 306, 160, 28),
    ("免费钻石礼包3", 1318, 306, 160, 28),
    ("每周可购买0/1次", 508, 417, 154, 26),
    ("每日可购买0/1次", 780, 421, 152, 20),
    ("每周可购买0/1次", 1052, 421, 152, 20),
    ("每月可购买0/1次", 1324, 421, 152, 20),
    ("购买JP￥1,200", 514, 455, 140, 19),
    ("免费", 834, 455, 42, 21),
    ("免费", 1106, 455, 42, 21),
    ("免费", 1378, 455, 42, 21),
]
# The same three claimed, at the end of the list: a big tick and 「购买完成」
# cover the title; the count line and 「免费」 still read (2K clone 1b).
GRID_ALT3_CLAIMED = [
    ("购买完成", 784, 560, 120, 30),
    ("购买完成", 1056, 560, 120, 30),
    ("购买完成", 1328, 560, 120, 30),
    ("每日可购买1/1次", 780, 671, 152, 20),
    ("每周可购买1/1次", 1052, 671, 152, 20),
    ("每月可购买1/1次", 1324, 671, 152, 20),
    ("免费", 834, 705, 42, 21),
    ("免费", 1106, 705, 42, 21),
    ("免费", 1378, 705, 42, 21),
]


class ManyCardsTest(unittest.TestCase):
    def test_three_free_cards_on_the_scaled_grid(self):
        cards = free_cards(boxes(GRID_ALT3, True))
        self.assertEqual(
            ["免费钻石礼包1", "免费钻石礼包2", "免费钻石礼包3"], [card.title_text for card in cards]
        )
        self.assertTrue(all(card.claimable for card in cards))
        self.assertEqual([834, 1106, 1378], [card.button.x for card in cards])

    def test_covered_claimed_cards_are_used_up(self):
        cards = free_cards(boxes(GRID_ALT3_CLAIMED, True))
        self.assertEqual(3, len(cards))
        for card in cards:
            self.assertIsNone(card.title)
            self.assertTrue(card.used_up)
            self.assertFalse(card.claimable)

    def test_tick_alone_or_count_alone_says_claimed(self):
        tick_only = [row for row in GRID_ALT3_CLAIMED if "可购买" not in row[0]]
        count_only = [row for row in GRID_ALT3_CLAIMED if row[0] != "购买完成"]
        for rows in (tick_only, count_only):
            cards = free_cards(boxes(rows, True))
            self.assertEqual(3, len(cards))
            self.assertTrue(all(card.used_up for card in cards))

    def test_a_free_word_with_no_card_around_is_ignored(self):
        self.assertEqual([], free_cards(boxes([("免费", 834, 455, 42, 21)], True)))

    def test_a_count_below_limit_without_title_is_never_pressed(self):
        rows = [("每日可购买0/1次", 780, 421, 152, 20), ("免费", 834, 455, 42, 21)]
        (card,) = free_cards(boxes(rows, True))
        self.assertFalse(card.used_up)
        self.assertFalse(card.claimable)


# 12 月 28 日回放的布局与日志中的点击坐标。正文和 OCR 框为模拟输入。
PURCHASE = [
    ("确定购买", 900, 372, 120, 32),
    ("购买商品将发送至邮箱。", 850, 425, 220, 22),
    ("是否购买？", 910, 457, 100, 22),
    ("免费钻石礼包1", 890, 496, 140, 24),
    ("10", 978, 610, 20, 18),
    ("取消", 834, 694, 40, 20),
    ("购买", 1045, 695, 40, 20),
]


def purchase_frame():
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    frame[320:760, 420:1500] = (50, 42, 37)
    frame[500:518, 890:1030] = (75, 175, 210)
    frame[565:596, 938:981] = (255, 211, 110)
    frame[684:728, 756:952] = frame[684:728, 968:1164] = (210, 218, 222)
    return frame


class DialogTest(unittest.TestCase):
    def test_unread_quantity_needs_the_verified_reward_layout_and_message(self):
        rows = [item for item in PURCHASE if item[0] != "10"]
        self.assertEqual("cancel", dialog_choice(boxes(rows), "免费钻石礼包1")[0])
        for traditional in (False, True):
            with self.subTest(traditional=traditional):
                chars = str.maketrans("费钻礼购买确将发邮", "費鑽禮購買確將發郵")
                actual = [(t.translate(chars) if traditional else t, *p) for t, *p in rows]
                picked = dialog_choice(boxes(actual), "免费钻石礼包1", purchase_layout=True)
                self.assertEqual("confirm", picked[0])
        without_body = rows[:1] + rows[3:]
        self.assertEqual(
            "cancel",
            dialog_choice(boxes(without_body), "免费钻石礼包1", purchase_layout=True)[0],
        )

    def test_only_an_explicit_free_button_for_the_same_pack_is_pressed(self):
        for confirm in ("购买", "确认", "领取", "免费"):
            with self.subTest(confirm=confirm):
                kind, box = dialog_choice(
                    boxes(
                        [
                            ("免费钻石礼包1", 750, 410, 150, 30),
                            ("取消", 760, 800, 60, 28),
                            (confirm, 1100, 800, 60, 28),
                        ],
                        True,
                    ),
                    "免费钻礼包1",
                )
                self.assertEqual("confirm" if confirm == "免费" else "cancel", kind)
                self.assertEqual(1100 if confirm == "免费" else 760, box.x)

    def test_body_price_wrong_pack_and_overlaid_titles_are_never_confirmed(self):
        title = ("免费钻石礼包1", 750, 410, 150, 30)
        buttons = [("取消", 760, 800, 60, 28), ("免费", 1100, 800, 60, 28)]
        for rows in (
            [title, ("￥120", 900, 610, 100, 25)],
            [title, ("30", 900, 610, 100, 25)],
            [title, ("◎", 900, 610, 100, 25)],
            [title, ("免费钻石礼包2", 750, 370, 150, 30)],
            [("免费钻石礼包2", 750, 410, 150, 30)],
            [("免费钻石礼包1", 400, 310, 150, 30)],
            [],
        ):
            with self.subTest(rows=rows):
                self.assertEqual("cancel", dialog_choice(boxes(rows + buttons), title[0])[0])
        self.assertEqual("cancel", dialog_choice(boxes([title, *buttons]))[0])

    def test_a_price_on_the_confirm_button_cancels(self):
        for confirm in ("购买JP￥120", "购买 1,500", "购买 NT$30"):
            with self.subTest(confirm=confirm):
                kind, box = dialog_choice(
                    boxes(
                        [
                            ("免费钻石礼包1", 750, 410, 150, 30),
                            ("取消", 760, 800, 60, 28),
                            (confirm, 1100, 800, 120, 28),
                        ],
                        True,
                    )
                )
                self.assertEqual("cancel", kind)
                self.assertEqual(760, box.x)

    def test_unknown_confirm_word_cancels(self):
        kind, _box = dialog_choice(boxes([("取消", 760, 800, 60, 28), ("前往", 1100, 800, 60, 28)]))
        self.assertEqual("cancel", kind)

    def test_split_price_and_unrelated_purchase_are_rejected(self):
        row = [("取消", 760, 800, 60, 28), ("购买", 1100, 800, 60, 28)]
        self.assertEqual("cancel", dialog_choice(boxes(row))[0])
        row += [("免费钻石礼包1", 750, 400, 150, 30), ("￥120", 1165, 800, 60, 28)]
        self.assertEqual("cancel", dialog_choice(boxes(row))[0])

    def test_no_cancel_is_no_dialog(self):
        self.assertIsNone(dialog_choice(boxes(GRID_CN)))


class EntryTest(unittest.TestCase):
    def test_pay_shop_not_the_plain_shop(self):
        separate = boxes([("商店", 974, 1010, 40, 22), ("付费商店", 1058, 1010, 80, 22)])
        self.assertEqual((1098, 985), pay_shop_point(separate))
        joined = boxes([("商店付费商店", 974, 1010, 164, 22)])
        self.assertEqual((1083, 985), pay_shop_point(joined))
        self.assertEqual((1083, 985), pay_shop_point(boxes([("商店付费商店", 974, 1010, 164, 22)])))
        self.assertIsNone(pay_shop_point(boxes([("商店", 974, 1010, 40, 22)])))
        x, y, w, h = PAY_SHOP_LABEL_ROI
        self.assertTrue(x <= 1058 and 1138 <= x + w and y <= 1010 <= y + h)
        self.assertEqual(1097, PAY_SHOP_POINT[0])


class SectionTest(unittest.TestCase):
    def test_icons_of_both_layouts(self):
        import cv2

        for picture, wanted in (
            (FIXTURE, [152, 247, 346, 440, 535]),
            (NEW_SECTION, [131, 240, 348, 462, 570, 678]),
        ):
            frame = cv2.imread(str(picture))
            for size in ((1920, 1080), (1280, 720), (2560, 1440), (3840, 2160)):
                with self.subTest(picture=picture.name, size=size):
                    found = section_icon_ys(cv2.resize(frame, size, interpolation=cv2.INTER_AREA))
                    self.assertEqual(len(wanted), len(found))
                    self.assertTrue(all(abs(a - b) <= 5 for a, b in zip(wanted, found)), found)
        self.assertEqual([], section_icon_ys(None))

    def page(self, title):
        """The shop's title as read, on the new section's picture."""
        import cv2

        task = object.__new__(FreeDiamondTask)
        task.info_set = lambda *_a: None
        task._roi_boxes = lambda *_a, **_k: [title]
        task._boxes_text = lambda found: found[0]
        return task, cv2.imread(str(NEW_SECTION))

    def test_every_section_says_the_shop_opened(self):
        for title in ("付费钻石商店", "付費鑽石商店", "特别礼包"):
            with self.subTest(title=title):
                task, frame = self.page(title)
                self.assertTrue(task._title_visible(frame, SHOP_TITLE_KEYWORDS, "付费商店"))
                self.assertFalse(is_pack_section_title(task._page_title_text(frame, "付费商店")))

    def test_an_unknown_title_without_the_icons_is_no_shop(self):
        task, frame = self.page("商店")
        self.assertFalse(task._title_visible(frame, SHOP_TITLE_KEYWORDS, "付费商店"))
        frame[:] = 0
        self.assertFalse(task._title_visible(frame, SHOP_TITLE_KEYWORDS, "付费商店"))


class FlowTest(unittest.TestCase):
    def task(
        self,
        grid_rows,
        after_rows=None,
        dialog=None,
        scrolled_rows=None,
        stages=None,
        traditional=False,
        tabs=None,
    ):
        task = object.__new__(FreeDiamondTask)
        task.name = "领取免费钻石"
        task._why = ""
        task.calls = []
        task.config = {}
        task.info_set = lambda *_a: None
        task.log_info = lambda *_a: None
        task.log_warning = lambda *_a: None
        task.sleep = lambda *_a: None
        task.capture_frame = lambda: None
        task._sleep_after_recognition = lambda: None
        task._frame_brightness = lambda _frame: 100.0
        task._page_title_text = lambda _frame, _name: "礼包"
        task._save_flow_diagnostic = lambda name, frame=None: task.calls.append(("diag", name))
        state = {"pressed": False, "presses": 0, "dialog": dialog}
        task.state = state
        tab_rows = tabs or [("限时礼包", 239, 142, 90, 33), ("常规礼包", 244, 216, 84, 28)]

        def grid():
            if stages is not None:
                top, below = stages[min(state["presses"], len(stages) - 1)]
                return boxes(below if state.get("scrolled") else top, traditional)
            rows = after_rows if state["pressed"] and after_rows is not None else grid_rows
            if state.get("scrolled") and scrolled_rows is not None:
                rows = scrolled_rows
            return boxes(rows, traditional)

        def reference_boxes(_frame, roi, _name):
            if roi == GRID_ROI:
                return grid()
            if state["pressed"] and state["dialog"]:
                return boxes(state["dialog"])
            return boxes(tab_rows, traditional)

        task._reference_boxes = reference_boxes
        task._wait_boxes = lambda roi, name, ready, timeout=0, interval=0, reference=False: (
            reference_boxes(None, roi, name)
        )

        def click(box, after_sleep=0.8):
            task.calls.append(("click", box.name))
            if box.name == "免费" and not (state["pressed"] and state["dialog"]):
                state["pressed"] = True
                state["presses"] += 1
            elif box.name in ("免费", "购买", "取消"):
                state["dialog"] = None

        task._click_reference_box = click
        task._click_until_changed = lambda label, press, rois, **_kw: press() or True

        def scroll(_point, amount, **_kw):
            task.calls.append(("scroll",) if amount < 0 else ("scroll-up",))
            state["scrolled"] = amount < 0

        task.scroll_client = scroll

        def press_and_confirm(label, press, confirmed, **_kw):
            press()
            return bool(confirmed())

        task.press_and_confirm = press_and_confirm
        task._settle_after_claim = lambda *_a: task.calls.append(("settle",)) or True
        task.tap_escape = lambda **_kw: task.calls.append(("esc",)) or True
        return task

    def test_numbered_free_pack_uses_purchase_only_on_its_own_panel(self):
        for index, amount, height in ((1, "10", 1080), (2, "50", 1440), (3, "100", 2160)):
            with self.subTest(index=index):
                name = f"免费钻石礼包{index}"
                grid = [(name if text == "免费钻礼包1" else text, *pos) for text, *pos in GRID_CN]
                dialog = [
                    ({"免费钻石礼包1": name, "10": amount}.get(text, text), *pos)
                    for text, *pos in PURCHASE
                ]
                task = self.task(grid, after_rows=[], dialog=dialog)
                frame = cv2.resize(purchase_frame(), (height * 16 // 9, height))
                task.capture_frame = lambda: frame if task.state["dialog"] else None
                self.assertTrue(task._claim_on_shop_page(), task.calls)
                self.assertEqual(
                    [("click", "免费"), ("click", "购买")],
                    [call for call in task.calls if call[0] == "click"],
                )

    def test_rejects_wrong_pack_prices_and_unexplained_numbers_before_cancel(self):
        frame = purchase_frame()
        for dialog in (
            PURCHASE + [("￥120", 880, 610, 78, 22)],
            PURCHASE + [("购买 HK$75.90", 1010, 695, 100, 22)],
            PURCHASE + [("10", 970, 645, 20, 18)],
            PURCHASE + [("消耗钻石", 900, 436, 100, 22)],
            PURCHASE + [("免费钻石礼包2", 940, 495, 150, 24)],
            PURCHASE[:3] + [("免费钻石礼包2", 890, 496, 140, 24)] + PURCHASE[4:],
            PURCHASE[:4] + [("50", 978, 610, 20, 18)] + PURCHASE[5:],
            PURCHASE[1:],
            PURCHASE[:-1] + [("确认", 1045, 695, 40, 20)],
        ):
            with self.subTest(dialog=dialog):
                task = self.task(GRID_CN, dialog=dialog)
                task.capture_frame = lambda: frame
                self.assertIsNone(task._claim_on_shop_page())
                self.assertNotIn(("click", "购买"), task.calls)
                self.assertLess(
                    task.calls.index(("diag", "free_diamond_dialog_cancelled")),
                    task.calls.index(("click", "取消")),
                )
                self.assertTrue(task._no_redo_why)

    def test_purchase_requires_reward_and_two_matching_frames(self):
        for changed in ("missing", "price", "icon", "coin"):
            with self.subTest(changed=changed):
                task = self.task(GRID_CN, dialog=PURCHASE)
                frame = purchase_frame()
                task.capture_frame = lambda: frame
                if changed == "missing":
                    frame[550:630, 915:1005] = 0
                elif changed == "icon":
                    frame[690:715, 992:1016] = (255, 200, 85)
                elif changed == "coin":
                    frame[690:715, 992:1016] = (40, 185, 255)
                else:

                    def change_dialog(_seconds):
                        task.state["dialog"] = PURCHASE + [("￥120", 900, 598, 60, 22)]

                    task.sleep = change_dialog
                self.assertIsNone(task._claim_on_shop_page())
                self.assertNotIn(("click", "购买"), task.calls)

    def test_diagnostic_keeps_the_rejected_frame_and_ocr_before_cancel(self):
        from unittest.mock import patch

        task = self.task(GRID_CN, dialog=PURCHASE + [("￥120", 930, 585, 64, 22)])
        frames, info = [], {}
        task.info_set = info.__setitem__
        task.capture_frame = purchase_frame
        task.diagnostic_frame = lambda: self.fail("应当使用费用判断时的原帧")
        del task._save_flow_diagnostic

        def save(name, frame):
            self.assertTrue(task.state["dialog"])
            self.assertIn("￥120", info["免费钻石确认 OCR"])
            frames.append(frame)

        task.save_frame = save
        with patch("src.tasks.problem_report.note_give_up") as note:
            self.assertIsNone(task._claim_on_shop_page())
        self.assertEqual(1, len(frames))
        self.assertIs(frames[0], note.call_args.args[1])
        self.assertIn(("click", "取消"), task.calls)

    def test_unconfirmed_purchase_is_not_repeated(self):
        task = self.task(GRID_CN, dialog=PURCHASE)
        frame = purchase_frame()
        task.capture_frame = lambda: frame
        # 模拟提交后弹窗仍存在，禁止补点或触发整项重试。
        original = task._click_reference_box

        def click(box, **kwargs):
            original(box, **kwargs)
            if box.name == "购买":
                task.state["dialog"] = PURCHASE

        task._click_reference_box = click
        self.assertIsNone(task._claim_on_shop_page())
        self.assertEqual(1, task.calls.count(("click", "购买")))
        self.assertIn("未能确认弹窗", task._no_redo_why)

    def test_presses_free_once_and_nothing_else(self):
        claimed = [row if row[0] != "免费" else ("已购买",) + row[1:] for row in GRID_CN]
        task = self.task(GRID_CN, after_rows=claimed)
        self.assertTrue(task._claim_on_shop_page())
        clicks = [call for call in task.calls if call[0] == "click"]
        self.assertEqual([("click", "免费")], clicks)

    def test_reordered_pack_is_never_clicked(self):
        task = self.task(GRID_CN)
        task._grid = lambda: []
        self.assertIsNone(task._claim_on_shop_page())
        self.assertFalse(any(call[0] == "click" for call in task.calls))

    def test_confirm_dialog_then_claimed(self):
        claimed = [row for row in GRID_CN if row[0] != "免费"]
        task = self.task(
            GRID_CN,
            after_rows=claimed,
            dialog=[
                ("免费钻石礼包1", 750, 410, 150, 30),
                ("取消", 760, 800, 60, 28),
                ("免费", 1100, 800, 60, 28),
            ],
        )
        self.assertTrue(task._claim_on_shop_page())
        self.assertEqual(
            [("click", "免费"), ("click", "免费")], [c for c in task.calls if c[0] == "click"]
        )

    def test_unrelated_dialog_is_cancelled_even_when_background_title_matches(self):
        for button in ("购买", "免费"):
            task = self.task(
                GRID_CN,
                dialog=[
                    ("免费钻石礼包1", 750, 410, 150, 30),
                    ("￥120", 970, 610, 80, 30),
                    ("取消", 760, 800, 60, 28),
                    (button, 1100, 800, 60, 28),
                ],
            )
            self.assertIsNone(task._claim_on_shop_page())
            self.assertEqual(
                ["免费", "取消"], [name for action, name in task.calls if action == "click"]
            )

    def test_multiple_or_misplaced_cancel_is_never_clicked(self):
        for cancels in (
            [("取消", 1100, 800, 60, 28)],
            [("取消", 765, 400, 60, 28)],
            [("取消", 1100, 800, 60, 28), ("取消", 760, 800, 60, 28)],
        ):
            task = self.task(
                GRID_CN,
                dialog=[
                    ("免费钻石礼包1", 750, 410, 150, 30),
                    *cancels,
                    ("购买", 1100, 800, 60, 28),
                ],
            )
            self.assertIsNone(task._claim_on_shop_page())
            self.assertIn(("esc",), task.calls)
            self.assertEqual([("click", "免费")], [c for c in task.calls if c[0] == "click"])

    def test_priced_dialog_is_cancelled(self):
        task = self.task(
            GRID_CN,
            dialog=[
                ("免费钻石礼包1", 750, 410, 150, 30),
                ("取消", 760, 800, 60, 28),
                ("购买JP￥120", 1100, 800, 120, 28),
            ],
        )
        self.assertIsNone(task._claim_on_shop_page())
        self.assertEqual(
            [("click", "免费"), ("click", "取消")], [c for c in task.calls if c[0] == "click"]
        )

    def test_already_claimed_presses_nothing(self):
        rows = [row if row[2] != 421 else ("每日可购买1/1次",) + row[1:] for row in GRID_CN]
        task = self.task(rows)
        import src.tasks.FreeDiamondTask as module

        notes = []
        original = module.run_report.add_current_note
        module.run_report.add_current_note = notes.append
        try:
            self.assertTrue(task._claim_on_shop_page())
        finally:
            module.run_report.add_current_note = original
        self.assertNotIn(("click", "免费"), task.calls)
        self.assertTrue(notes)

    def test_unread_button_and_count_is_not_already_claimed(self):
        rows = [row for row in GRID_CN if row[0] != "免费" and row[2] != 421]
        task = self.task(rows)
        self.assertIsNone(task._claim_on_shop_page())
        self.assertIn(("diag", "free_diamond_button_unread"), task.calls)
        self.assertNotIn(("click", "免费"), task.calls)

    def sections(self, task, ys, titles, picture, swallowed=()):
        """The shop's far-left icons: pressing one shows its section's title."""
        shown = {"title": titles[0]}
        presses = []

        def press(x, y, after_sleep=0.0):
            presses.append(y)
            task.calls.append(("point", x, y))
            if len(presses) in swallowed:
                return
            near = min(range(len(ys)), key=lambda i: abs(ys[i] - y))
            if abs(ys[near] - y) <= 30:
                shown["title"] = titles[near]

        task._click_reference = press
        task._page_title_text = lambda _frame, _name: shown["title"]
        task.capture_frame = lambda: picture
        return presses

    def test_pack_section_is_found_wherever_events_push_it(self):
        import cv2

        claimed = [row if row[0] != "免费" else ("已购买",) + row[1:] for row in GRID_CN]
        old = ([152, 247, 346, 440, 535], ["特别礼包", "礼包", "券", "月卡", "钻石"], FIXTURE, 1)
        new = (
            [131, 240, 348, 462, 570, 678],
            ["付费钻石商店", "特别礼包", "礼包", "券", "月卡", "钻石"],
            NEW_SECTION,
            2,
        )
        for ys, titles, picture, needed in (old, new):
            for swallowed in ((), (1,)):
                with self.subTest(picture=picture.name, swallowed=swallowed):
                    task = self.task(GRID_CN, after_rows=claimed)
                    presses = self.sections(task, ys, titles, cv2.imread(str(picture)), swallowed)
                    self.assertTrue(task._claim_on_shop_page())
                    self.assertEqual(needed + len(swallowed), len(presses))
                    self.assertEqual(
                        [("click", "免费")], [c for c in task.calls if c[0] == "click"]
                    )

    def test_icons_not_found_uses_both_known_places(self):
        claimed = [row if row[0] != "免费" else ("已购买",) + row[1:] for row in GRID_CN]
        task = self.task(GRID_CN, after_rows=claimed)
        presses = self.sections(
            task, [131, 240, 348, 462], ["付费钻石商店", "特别礼包", "礼包", "券"], None
        )
        self.assertTrue(task._claim_on_shop_page())
        self.assertEqual([247, 348], presses)

    def test_section_never_opens_presses_nothing_in_the_grid(self):
        task = self.task(GRID_CN)
        task._page_title_text = lambda _frame, _name: "特别礼包"
        task._click_reference = lambda x, y, after_sleep=0.0: task.calls.append(("point", x, y))
        self.assertIsNone(task._claim_on_shop_page())
        self.assertEqual([247] * 3 + [348] * 3, [c[2] for c in task.calls if c[0] == "point"])
        self.assertFalse([c for c in task.calls if c[0] == "click"])

    def test_claimed_card_further_down_is_already_claimed(self):
        # 4K clone 2026-12-21: after the claim the card left row 1; a dimmed
        # sold-out card further down reads 每日可购买1/1次.
        top = [row for row in GRID_CN if row[0] not in ("免费钻礼包1", "免费") and row[2] != 421]
        below = [
            ("免费钻石礼包1", 774, 560, 160, 28),
            ("每日可购买1/1次", 780, 675, 152, 20),
            ("已售罄", 820, 712, 70, 21),
        ]
        task = self.task(top, scrolled_rows=below)
        import src.tasks.FreeDiamondTask as module

        original = module.run_report.add_current_note
        module.run_report.add_current_note = lambda *_a: None
        try:
            self.assertTrue(task._claim_on_shop_page())
        finally:
            module.run_report.add_current_note = original
        self.assertIn(("scroll",), task.calls)
        self.assertFalse([c for c in task.calls if c[0] == "click" and c[1] != "常规礼包"])

    def test_tw_regular_tab_is_pressed(self):
        # 2K clone 2026-12-21: the 繁中 tab is 「常态礼包」; the section opened on
        # 限时礼包 (no free card there).
        limited = [("限时礼包A", 488, 306, 192, 28), ("购买JP￥1,200", 514, 455, 140, 19)]
        task = self.task(
            limited,
            traditional=True,
            tabs=[("限时礼包", 239, 142, 90, 33), ("常态礼包", 244, 216, 84, 28)],
        )
        task._claim_on_shop_page()
        self.assertIn(("click", "常态礼包"), task.calls)
        self.assertNotIn(("click", "限时礼包"), task.calls)

    def test_every_free_card_is_claimed_in_one_run(self):
        # 2K clone 2026-12-21: after 礼包1 is claimed it moves to the end and
        # 礼包2 takes the top: that is the next card, not a failed claim.
        claimed_1 = [
            row
            for row in GRID_ALT3
            if row[0] != "免费钻石礼包1" and row[1:3] != (834, 455) and row[1:3] != (780, 421)
        ]
        claimed_12 = [
            row
            for row in claimed_1
            if row[0] != "免费钻石礼包2" and row[1:3] != (1106, 455) and row[1:3] != (1052, 421)
        ]
        paid_only = [row for row in GRID_ALT3 if row[1] < 700]
        task = self.task(
            None,
            traditional=True,
            stages=[
                (GRID_ALT3, []),
                (
                    claimed_1,
                    GRID_ALT3_CLAIMED[:1] + GRID_ALT3_CLAIMED[3:4] + GRID_ALT3_CLAIMED[6:7],
                ),
                (
                    claimed_12,
                    GRID_ALT3_CLAIMED[:2] + GRID_ALT3_CLAIMED[3:5] + GRID_ALT3_CLAIMED[6:8],
                ),
                (paid_only, GRID_ALT3_CLAIMED),
            ],
        )
        self.assertTrue(task._claim_on_shop_page())
        presses = [c for c in task.calls if c[0] == "click" and c[1] != "常规礼包"]
        self.assertEqual([("click", "免费")] * 3, presses)
        self.assertNotIn(("diag", "free_diamond_still_free"), task.calls)

    def test_same_day_rerun_with_covered_cards_is_already_claimed(self):
        # 2K clone 1b: all three claimed at the end of the list, titles covered.
        paid_only = [row for row in GRID_ALT3 if row[1] < 700]
        task = self.task(paid_only, scrolled_rows=GRID_ALT3_CLAIMED, traditional=True)
        import src.tasks.FreeDiamondTask as module

        notes = []
        original = module.run_report.add_current_note
        module.run_report.add_current_note = notes.append
        try:
            self.assertTrue(task._claim_on_shop_page())
        finally:
            module.run_report.add_current_note = original
        self.assertTrue(notes)
        # 2K clone 12-21: the note listed 1/1 nine times (three cards, three scrolls).
        self.assertEqual(1, notes[-1].count("1/1"), notes[-1])
        self.assertFalse([c for c in task.calls if c[0] == "click" and c[1] != "常规礼包"])

    def test_opened_at_bottom_with_claimed_monthly_still_checks_daily_and_weekly(self):
        # 12 月 28 日分身画面。日包、周包只有数量和免费按钮，月包有购买成功遮罩。
        from unittest.mock import patch

        bottom = [
            ("每日可购买0／1次", 780, 166, 156, 20),
            ("每周可购买0／1次", 1051, 166, 156, 20),
            ("免费", 835, 202, 42, 20),
            ("免费", 1108, 202, 42, 20),
            ("购买成功", 1360, 868, 82, 20),
            ("每月可购买11次", 1321, 914, 154, 20),
            ("免费", 1379, 950, 42, 20),
        ]
        top = [row for row in GRID_ALT3 if row[1] < 1250]
        after_daily = [row for row in top if row[1] < 700 or row[1] > 1000]
        paid_only = [row for row in top if row[1] < 700]
        task = self.task(
            None,
            stages=[(top, bottom), (after_daily, bottom), (paid_only, bottom[-3:])],
        )
        task.state["scrolled"] = True
        with patch("src.tasks.run_report.add_current_note") as note:
            self.assertTrue(task._claim_on_shop_page())
        note.assert_not_called()
        self.assertEqual(2, task.calls.count(("click", "免费")))
        self.assertLess(task.calls.index(("scroll-up",)), task.calls.index(("click", "免费")))

    def test_left_scrolled_list_is_read_from_the_top_again(self):
        # After a claim at the end of the list, the next look goes back up.
        below_claimable = [
            ("免费钻石礼包2", 1046, 560, 160, 28),
            ("每周可购买0/1次", 1052, 671, 152, 20),
            ("免费", 1106, 705, 42, 21),
        ]
        paid_only = [row for row in GRID_ALT3 if row[1] < 700]
        task = self.task(
            None,
            traditional=True,
            stages=[
                (paid_only, below_claimable),
                (
                    paid_only,
                    GRID_ALT3_CLAIMED[1:2] + GRID_ALT3_CLAIMED[4:5] + GRID_ALT3_CLAIMED[7:8],
                ),
            ],
        )
        self.assertTrue(task._claim_on_shop_page())
        self.assertEqual(1, sum(1 for c in task.calls if c == ("click", "免费")))
        self.assertIn(("scroll-up",), task.calls)

    def test_same_number_is_not_retried_after_an_ocr_gap_or_a_missing_character(self):
        for gap in (False, True):
            with self.subTest(gap=gap):
                task = self.task(GRID_CN, after_rows=GRID_ALT, dialog=PURCHASE)
                frame = purchase_frame()
                task.capture_frame = lambda: frame if task.state["dialog"] else None
                if gap:
                    task._same_card_claimable = lambda _title: False
                self.assertIsNone(task._claim_on_shop_page())
                self.assertEqual(1, task.calls.count(("click", "免费")))
                self.assertEqual(1, task.calls.count(("click", "购买")))
                self.assertTrue(task._no_redo_why)

    def test_unresponsive_free_button_never_restarts_the_purchase(self):
        task = self.task(GRID_CN, after_rows=GRID_CN)
        self.assertIsNone(task._claim_on_shop_page())
        self.assertEqual(1, task.calls.count(("click", "免费")))
        self.assertTrue(task._no_redo_why)
        self.assertFalse(task.frozen_retry)

    def test_unread_pack_with_remaining_count_is_not_hidden_by_a_claimed_pack(self):
        top = [row for row in GRID_CN if row[0] != "免费"]
        task = self.task(top, scrolled_rows=GRID_ALT3_CLAIMED[2::3])
        self.assertIsNone(task._claim_on_shop_page())
        self.assertIn(("diag", "free_diamond_button_unread"), task.calls)

    def test_monthly_available_at_bottom_does_not_hide_the_two_top_packs(self):
        daily_weekly = [row for row in GRID_ALT3 if row[1] < 1250]
        weekly = [row for row in daily_weekly if row[1] > 1000]
        monthly = [row for row in GRID_ALT3 if row[1] >= 1250]
        task = self.task(
            None,
            stages=[
                (daily_weekly, monthly),
                (daily_weekly, []),
                (weekly, []),
                ([], []),
            ],
        )
        task.state["scrolled"] = True
        self.assertTrue(task._claim_on_shop_page())
        self.assertEqual(3, task.calls.count(("click", "免费")))

    def test_all_three_purchase_dialogs_in_one_run(self):
        task = self.task(
            None,
            stages=[
                ([row for row in GRID_ALT3 if row[1] >= left], []) for left in (0, 1000, 1250, 2000)
            ],
        )
        click = task._click_reference_box
        frame = purchase_frame()
        task.capture_frame = lambda: frame if task.state["dialog"] else None

        def show_dialog(box, **kwargs):
            click(box, **kwargs)
            if box.name == "免费":
                index = task.state["presses"]
                replacements = {
                    "免费钻石礼包1": f"免费钻石礼包{index}",
                    "10": ("10", "50", "100")[index - 1],
                }
                task.state["dialog"] = [
                    (replacements.get(text, text), *pos) for text, *pos in PURCHASE
                ]

        task._click_reference_box = show_dialog
        self.assertTrue(task._claim_on_shop_page())
        self.assertEqual(
            [("click", "免费"), ("click", "购买")] * 3,
            [call for call in task.calls if call[0] == "click"],
        )

    def test_still_free_after_the_press_fails(self):
        task = self.task(GRID_CN, after_rows=GRID_CN)
        # The press "worked" (a reward overlay) but the card still reads 免费.
        task.press_and_confirm = lambda label, press, confirmed, **_kw: press() or True
        self.assertIsNone(task._claim_on_shop_page())
        self.assertIn(("diag", "free_diamond_still_free"), task.calls)


try:
    from onnxocr.onnx_paddleocr import ONNXPaddleOcr  # noqa: F401
except Exception:  # pragma: no cover - the real OCR is optional here
    ONNXPaddleOcr = None


@unittest.skipIf(ONNXPaddleOcr is None, "onnxocr not installed")
class RealFrameTest(unittest.TestCase):
    def test_leos_frame_finds_only_the_free_button(self):
        import cv2

        frame = cv2.imread(str(FIXTURE))
        engine = ONNXPaddleOcr(use_angle_cls=False, use_openvino=True, use_npu=False)
        x, y, w, h = GRID_ROI
        read = []
        for points, (text, score) in engine.ocr(frame[y : y + h, x : x + w])[0] or []:
            xs = [p[0] + x for p in points]
            ys = [p[1] + y for p in points]
            read.append(
                SimpleNamespace(
                    name=text,
                    x=min(xs),
                    y=min(ys),
                    width=max(xs) - min(xs),
                    height=max(ys) - min(ys),
                )
            )
        card = free_diamond_card(read)
        self.assertIsNotNone(card, [box.name for box in read])
        self.assertTrue(card.claimable)
        bx = card.button.x + card.button.width / 2
        self.assertTrue(820 <= bx <= 890, bx)
        self.assertEqual(1, sum(1 for box in read if is_free_button(box)))


if __name__ == "__main__":
    unittest.main()
