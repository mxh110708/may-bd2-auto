"""钓鱼商店的商品识别、银币预算、购买保护和实图回归。"""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cv2
import numpy as np

from src.tasks import FishingTask as fishing
from src.tasks.fishing import rods, scene
from tests.test_fishing_rods_1219 import Clock, RodShopGame, _cn_reading, rod_task
from tests.test_page_lookalikes import navigator_with_real_ocr

BAIT_BAR = Path(__file__).parent / "fixtures" / "fishing" / "bait_bar_123.png"


class GridUnderTheBoxGame(RodShopGame):
    """The shop as BUY_BOX_ROI really reads it: the grid's cells are there
    with no box open, and the box takes a moment to come."""

    BOX_COMES_AFTER = 0.8

    def click(self, x, y, *a, **k):
        before = self.box
        super().click(x, y, *a, **k)
        if self.box is not None and before is None:
            self.box_at = self.clock.t + self.BOX_COMES_AFTER

    def boxes(self, frame, roi, name):
        if self.state == "shop" and roi in (scene.BUY_BOX_ROI, scene.BUY_LINE_ROI):
            if self.box is not None and self.clock.t >= self.box_at:
                return super().boxes(frame, roi, name)
            x, y, w, h = roi
            box, self.box = self.box, None
            grid = super().boxes(frame, rods.SHOP_GRID_ROI, name)
            self.box = box
            return [b for b in grid if x <= b.x <= x + w and y <= b.y <= y + h]
        return super().boxes(frame, roi, name)


class RodBuyBoxTest(unittest.TestCase):
    def test_the_grid_alone_is_no_buy_box(self):
        x, y, w, h = scene.BUY_BOX_ROI
        grid = [
            b
            for b in _cn_reading("02_shop_buy_tab_all_owned.png")
            if x <= b.x <= x + w and y <= b.y <= y + h
        ]
        for rod_id in ("rod_high_performance", "rod_classic", "rod_thread_of_fate"):
            names = rods.BY_ID[rod_id].names
            self.assertTrue(any(b.name in names for b in grid), rod_id)  # its cell is in there
        self.assertFalse(scene.buy_button_shown(grid))

    def test_the_button_counts_in_both_clients(self):
        button = SimpleNamespace(name="购买", x=1224.0, y=718.0, width=60.0, height=32.0)
        self.assertTrue(scene.buy_button_shown([button]))
        for text in ("购买成功", "购买完成"):
            self.assertFalse(
                scene.buy_button_shown(
                    [SimpleNamespace(name=text, x=1224.0, y=718.0, width=90.0, height=30.0)]
                )
            )

    def test_every_rod_under_the_box_is_bought_and_worn(self):
        for silver, rod_id in ((6056, "rod_high_performance"), (19070, "rod_classic")):
            with self.subTest(rod_id):
                game = GridUnderTheBoxGame(Clock(), silver=silver)
                task = rod_task(game)
                with mock.patch.object(fishing, "monotonic", game.clock):
                    task.upgrade_rod()
                self.assertEqual([rod_id], game.buy_presses)
                self.assertEqual(rod_id, game.worn, task.warnings)
                self.assertEqual([], task.warnings)
                self.assertFalse(task._rod_off)


class PurchaseSafetyTest(unittest.TestCase):
    def test_rod_choice_rechecked_at_the_buy_button(self):
        from src.utils import clone_desktop

        for selection in ("不買", "旧选项", "黑曜之楔", "rod_titan_trawl"):
            with self.subTest(selection=selection):
                game = RodShopGame(Clock(), silver=19070)
                task = rod_task(game)

                def reload_settings(config):
                    if game.box is not None:
                        config[fishing.ROD_TIER_KEYS[12500]] = selection
                    return True

                with (
                    mock.patch.object(clone_desktop, "in_clone", return_value=True),
                    mock.patch.object(clone_desktop, "reload_config", side_effect=reload_settings),
                    mock.patch.object(fishing, "monotonic", game.clock),
                ):
                    task.upgrade_rod()
                self.assertEqual([], game.buy_presses)
                self.assertEqual(19070, game.silver)

    def test_unrecognized_switches_do_not_authorize_purchases(self):
        for value in (False, None, "false", "0"):
            game = RodShopGame(Clock())
            task = rod_task(game, **{fishing.BUY_ROD_KEY: value, fishing.BUY_BAIT_KEY: value})
            self.assertFalse(task.upgrade_rod())
            self.assertFalse(task.restock_bait())
            self.assertEqual("scene", game.state)
            self.assertEqual([], game.buy_presses)

    def test_quantity_and_silver_must_match_the_item(self):
        for amount in ("", "1个", "1个 12,499", "2个 12,500", "1个 钻石 12,500"):
            with self.subTest(amount=amount):
                game = RodShopGame(Clock(), silver=19070)
                task = rod_task(game)
                task._words = lambda frame, roi, name: (
                    amount if roi == scene.BUY_LINE_ROI else str(game.silver)
                )
                with mock.patch.object(fishing, "monotonic", game.clock):
                    task.upgrade_rod()
                self.assertEqual([], game.buy_presses)
                self.assertTrue(task._rod_off)
                self.assertEqual(19070, game.silver)

    def test_purchase_and_optional_confirmation_are_each_pressed_at_most_once(self):
        for prompt, expected in (("是否购买？", 1), ("是否购买？消耗钻石", 0), ("是否继续？", 0)):
            with self.subTest(prompt=prompt):
                game = RodShopGame(Clock())
                task = rod_task(game)
                task._click_reference_box = mock.Mock()
                task._click_reference = mock.Mock()

                def word(text, x=1224, y=718):
                    return SimpleNamespace(name=text, x=x, y=y, width=60, height=30)

                def boxes(_frame, roi, _name):
                    return {
                        scene.DIALOG_ROI: [word(prompt, 850, 420), word("确认", 1050, 646)],
                        scene.BUY_BOX_ROI: [word("典藏款", 520, 330), word("购买")],
                        scene.BUY_LINE_ROI: [word("1个 12,500", 640, 620)],
                    }.get(roi, [])

                task._boxes = boxes
                with mock.patch.object(fishing, "monotonic", game.clock):
                    task._submit_purchase(("典藏款",), 1, 12500, switch=fishing.BUY_ROD_KEY)
                self.assertEqual(
                    1, task._click_reference.call_args_list.count(mock.call(*scene.BUY_POINT))
                )
                self.assertEqual(expected, task._click_reference_box.call_count)

    def test_rod_bought_on_slow_close_is_still_worn(self):
        class SlowClose(RodShopGame):
            def click(self, x, y, *args, **kwargs):
                rod = self.box
                super().click(x, y, *args, **kwargs)
                if rod is not None and self._near(x, y, scene.BUY_POINT):
                    self.box = rod  # 商店已扣款，购买框动画仍未结束。

        game = SlowClose(Clock())
        task = rod_task(game)
        with mock.patch.object(fishing, "monotonic", game.clock):
            task.upgrade_rod()
        self.assertEqual(["rod_classic"], game.buy_presses)
        self.assertEqual("rod_classic", game.worn)
        self.assertEqual(17500, game.silver)


class BaitMoneyTest(unittest.TestCase):
    def _order(
        self, silver, have=1, low=20, high=100, rod_on=False, owned=("rod_classic",), read=None
    ):
        task = object.__new__(fishing.FishingTask)
        task.config = {
            fishing.BUY_BAIT_KEY: True,
            fishing.BAIT_MIN_KEY: low,
            fishing.BAIT_MAX_KEY: high,
            fishing.BUY_ROD_KEY: rod_on,
        }
        task._buy_off = task._rod_off = False
        task._rod_owned = set(owned)
        task.baits_bought = 0
        task.lines, ordered, count = [], [], [have]
        task.log_info = task.log_warning = lambda text, *_a, **_k: task.lines.append(text)
        task.info_set = lambda *_a: None
        task.next_frame = lambda: None
        task.sleep = lambda *_a: None
        task.bait_count = lambda frame=None: count[0]
        words = ((f"●{silver:,}", 850), (f"匯{have}", 1022)) if read is None else read
        task._boxes = lambda _f, roi, _n: (
            [
                SimpleNamespace(name=text, x=float(x), y=42.0, width=60.0, height=28.0)
                for text, x in words
            ]
            if roi == scene.IDLE_COINS_ROI
            else []
        )
        task._back_from_shop = lambda: None

        def buy(want):
            ordered.append(want)
            if want * scene.BAIT_PRICE <= silver:
                count[0] += want
            return True

        task._buy_bait = buy
        clock = Clock()
        task.sleep = lambda s: setattr(clock, "t", clock.t + s)
        with mock.patch.object(fishing, "monotonic", clock):
            task.restock_bait()
            task.restock_bait()
        return ordered, task

    def test_enough_silver_buys_all_as_before(self):
        ordered, task = self._order(silver=40000)
        self.assertEqual([99], ordered)
        self.assertFalse(task._buy_off)

    def test_too_little_silver_buys_what_it_pays_for(self):
        ordered, task = self._order(silver=1056)  # the player's 1,056 for 99 × 300
        self.assertEqual(3, ordered[0])
        self.assertFalse(task._buy_off)

    def test_no_silver_does_not_go_to_the_shop_and_says_it_once(self):
        ordered, task = self._order(silver=250)
        self.assertEqual([], ordered)
        self.assertFalse(task._buy_off)
        self.assertEqual(1, len(task.lines), task.lines)
        self.assertIn("250", task.lines[0])

    def test_silver_saved_for_a_rod_is_left_alone(self):
        ordered, task = self._order(silver=8016, rod_on=True, owned=("rod_high_performance",))
        self.assertEqual([], ordered)
        self.assertIn("鱼竿", task.lines[0])
        # every wanted rod owned: the bait may have it
        ordered, _task = self._order(silver=8016, rod_on=True)
        self.assertEqual(26, ordered[0])

    def test_the_coins_are_never_glued_to_the_bait(self):
        def read(*words):
            return scene.idle_silver(
                [
                    SimpleNamespace(name=t, x=float(x), y=42.0, width=60.0, height=28.0)
                    for t, x in words
                ]
            )

        self.assertEqual(1056, read(("匯1", 1022), ("1,056", 860)))
        self.assertEqual(2701657, read(("2,701,657109", 1600)))  # one box, after 出航
        self.assertEqual(2702632, read(("2.702,632109", 1600)))
        self.assertEqual(850, read(("● 850", 860), ("匯9", 1022)))
        self.assertIsNone(read(("匯109", 1022), ("圓", 1690)))

    def test_silver_not_read_orders_as_before(self):
        for read in ((), (("匯1", 1022),)):  # nothing, or only the bait's own number
            with self.subTest(read=read):
                self.assertEqual(99, self._order(silver=40000, read=read)[0][0])


class BaitCountOnceTest(unittest.TestCase):
    """The bar shows 123; read 1231 at all 10 looks on the 4K clone."""

    def _read(self, *boxes):
        task = fishing.FishingTask.__new__(fishing.FishingTask)
        task._boxes = lambda *_a: [
            SimpleNamespace(name=name, x=x, y=y, width=width, height=height)
            for name, x, y, width, height in boxes
        ]
        return task.bait_count("frame")

    def test_a_digit_read_again_inside_the_number_does_not_count(self):
        self.assertEqual(123, self._read(("123", 1048, 45, 41, 22), ("1", 1050, 46, 9, 20)))
        self.assertEqual(123, self._read(("1", 1054, 46, 10, 20), ("123", 1046, 45, 45, 22)))
        self.assertEqual(12, self._read(("12", 1048, 45, 28, 22), ("1", 1050, 46, 9, 20)))

    def test_the_real_bar(self):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[:100, 780:1140] = cv2.imread(str(BAIT_BAR))
        vision = navigator_with_real_ocr().vision
        task = fishing.FishingTask.__new__(fishing.FishingTask)
        raw = []

        def boxes(picture, roi, name):
            x, y, w, h = roi
            got = vision.ocr_boxes(
                picture, name, relative_roi=(x / 1920, y / 1080, (x + w) / 1920, (y + h) / 1080)
            )
            raw.append([(box.name, box.x, box.width) for box in got])
            return got

        task._boxes = boxes
        self.assertEqual(123, task.bait_count(frame), raw)

    def test_words_beside_each_other_or_on_another_line_stay(self):
        def boxes(*items):
            return [SimpleNamespace(name=n, x=x, y=y, width=w, height=20) for n, x, y, w in items]

        for kept in (
            boxes(("11", 1000, 40, 20), ("1", 1030, 40, 9)),
            boxes(("10个", 1000, 40, 60), ("1", 1010, 80, 9)),
            boxes(("1", 1000, 40, 9), ("1", 1000, 40, 9)),
            [],
        ):
            self.assertEqual(kept, scene.outer_boxes(kept))
