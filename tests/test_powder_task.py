"""自动搓粉 (YES-BD2 #166): the plan, the record, and a whole run on a fake game."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cv2
import numpy as np

try:
    from onnxocr.onnx_paddleocr import ONNXPaddleOcr
except ImportError:  # pragma: no cover - the tool always ships onnxocr
    ONNXPaddleOcr = None

from src.tasks import PowderTask as task_file
from src.tasks import powder_plan as plan
from src.tasks import powder_screen as screen
from src.tasks.CraftGearTask import (
    BACK_BUTTON_POINT,
    RECIPE_BUTTONS_ROI,
    RECIPE_TITLE_ROI,
    RESULT_CONFIRM_ROI,
    SECTION_HEADER_ROI,
)
from src.tasks.enhance_dialog import (
    AUTO_DISMANTLE_SWITCH_POINT,
    COUNT_ROW_ROI,
    COUNT_STEP_POINTS,
    ENHANCE_CANCEL_POINT,
    ENHANCE_DIALOG_ROI,
    ENHANCE_START_ROI,
    RESULT_ROI,
    TARGET_DIGIT_ROI,
    TARGET_ROW_ROI,
)
from src.utils import accounts, click_jitter


def box(text, cx, cy, width=60, height=30):
    return SimpleNamespace(
        name=text, x=cx - width / 2, y=cy - height / 2, width=width, height=height
    )


class PlanTest(unittest.TestCase):
    def test_only_ticked_rows_with_their_own_level_and_count(self):
        rows = plan.orders(
            {
                "ring": {"on": True, "level": 9, "count": 3},
                "sword": {"on": True, "level": 5, "count": 20},
                "hat": {"on": False, "level": 5, "count": 20},
            }
        )
        self.assertEqual(
            [("sword", 5, 20), ("ring", 9, 3)], [(r.gear.id, r.level, r.count) for r in rows]
        )

    def test_broken_settings_never_authorize_spending(self):
        for bad in (
            None,
            {"sword": 3},
            {"sword": {"on": True, "level": 40, "count": "x"}},
            {"sword": {"on": "false", "level": 1, "count": 100}},
            {"sword": {"on": 1, "level": 1, "count": 100}},
            {"sword": {"on": True}},
            {"sword": on(True, 1)},
            {"sword": on(5, True)},
            {"sword": on(0, 2)},
            {"sword": on(5, 100_000)},
            {"other": on(2, 1)},
        ):
            with self.subTest(bad=bad):
                self.assertEqual([], plan.orders(bad))

    def test_cost_matches_the_live_craft(self):
        # Live 2026-09-26: one +5 佣兵剑 = 135 gold, 精炼粉末×8.
        rows = plan.orders({"sword": {"on": True, "level": 5, "count": 1}})
        self.assertEqual({"gold": 135, "medicine": 3, "powder": 8}, plan.cost(rows))

    def test_every_recipe_has_its_picture(self):
        self.assertEqual(10, len(plan.GEARS))
        for gear in plan.GEARS:
            self.assertTrue(gear.icon.is_file(), gear.icon)


class ReadTest(unittest.TestCase):
    def test_every_name_on_the_simplified_client(self):
        for gear in plan.GEARS:
            self.assertIs(gear, plan.gear_named(gear.name))

    def test_every_name_on_the_traditional_client(self):
        names = {
            "傭兵劍": "sword",
            "傭兵杖": "staff",
            "傭兵盔甲": "armor",
            "傭兵長袍": "robe",
            "傭兵帽子": "hat",
            "傭兵頭盔": "hat",
            "傭兵頭環": "circlet",
            "傭兵戒指": "ring",
            "傭兵項鍊": "necklace",
            "傭兵手套": "gloves",
            "傭兵手鐲": "bracelet",
        }
        for name, gear_id in names.items():
            self.assertEqual(gear_id, plan.gear_named(name).id, name)

    def test_a_misread_character_is_not_enough_to_choose_a_recipe(self):
        for name in ("佣兵项琏", "佣兵盔申", "佣兵头盗", "佣兵手", "佣兵盔", "骑士剑", ""):
            self.assertIsNone(plan.gear_named(name), name)

    def test_title_needs_the_n_letter(self):
        self.assertEqual(
            "sword", task_file.recipe_gear([box("佣兵剑", 306, 104), box("N", 246, 103)]).id
        )
        self.assertEqual(
            "sword", task_file.recipe_gear([box("N 佣兵剑", 300, 104), box("武器", 272, 140)]).id
        )
        self.assertIsNone(task_file.recipe_gear([box("R", 246, 103), box("佣兵剑", 306, 104)]))

    def test_powder_in_both_clients(self):
        self.assertEqual(80, plan.powder_read("分解结果 精炼粉末 ×80"))
        self.assertEqual(1280, plan.powder_read("分解結果 精煉粉末×1,280"))
        self.assertEqual(80, plan.powder_read("強化粉末×80"))
        self.assertIsNone(plan.powder_read("分解结果"))

    def test_the_medicine_total(self):
        for text, amount in (
            ("292,067", 292067),
            ("292.067", 292067),
            ("85", 85),
            ("◆1,024", 1024),
        ):
            self.assertEqual(amount, plan.amount_read(text), text)
        for text in ("", "306,291,429 292,067", "29,2067", "N"):
            self.assertIsNone(plan.amount_read(text), text)

    def test_stock(self):
        self.assertEqual(((1234, 3), (56, 3)), plan.stock_read("1,234/3 56/3"))
        self.assertEqual(18, plan.craftable(((1234, 3), (56, 3))))
        self.assertIsNone(plan.craftable(()))


class CountRowTest(unittest.TestCase):
    def test_small_numbers_require_no_conflict(self):
        # The thin "7" is unseen or "1" in the row read (live 2026-09-26).
        for row, alone, count in (
            (None, "7", 7),
            (1, "7", None),
            (20, "", 20),
            (20, "20", 20),
            (None, "", None),
        ):
            self.assertEqual(count, task_file.count_shown(row, alone), (row, alone))

    def test_big_numbers_need_both_reads(self):
        self.assertEqual(1000, task_file.count_shown(1000, "1,000"))
        for row, alone in ((1000, "100"), (100, "10"), (None, "100"), (1000, "")):
            self.assertIsNone(task_file.count_shown(row, alone), (row, alone))

    def test_malformed_quantity_and_currency_are_not_numbers(self):
        for digits in ("1,2", "1.2", "1钻石", "￥1", "购买", "-1"):
            self.assertIsNone(task_file.count_shown(1, digits))

    def test_buttons(self):
        texts = ["MIN", "最小", "－10", "+10", "＋100", "1,000", "MAX", "最大", "装备"]
        found = [
            (kind, number)
            for kind, number, _box in task_file.count_buttons([box(x, 0, 0) for x in texts])
        ]
        self.assertEqual(
            [
                ("least", 1),
                ("least", 1),
                ("by", -10),
                ("by", 10),
                ("by", 100),
                ("to", 1000),
                ("most", 0),
                ("most", 0),
            ],
            found,
        )


class ProgressFileTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "powder_progress.json"
        self.enterContext(mock.patch.object(plan, "PROGRESS_FILE", self.path))
        self.enterContext(mock.patch.object(accounts, "CONFIG_DIR", self.root))
        self.account = "1"
        self.enterContext(mock.patch.object(accounts, "current_id", lambda: self.account))
        self.enterContext(mock.patch.object(accounts, "unreadable", return_value=""))
        self.choice = {"sword": on(5, 20)}
        self.rows = plan.orders(self.choice)

    def test_saved_and_read_back(self):
        plan.begin_round(self.rows, account="1")
        progress = plan.claim_round(self.rows, account="1")
        progress.cells["sword"] = 0
        progress.add("sword", 10, 9, 72)
        progress.pending = {"id": "sword", "level": 5, "count": 10, "stock": []}
        plan.save_progress(progress, account="1")
        again = plan.load_progress()
        self.assertEqual({"made": 10, "dismantled": 9, "powder": 72}, again.row("sword"))
        self.assertEqual(progress.pending, again.pending)
        self.assertEqual({"sword": 0}, again.cells)
        with self.assertRaises(plan.PendingBatch):
            plan.begin_round(self.rows, account="1")
        prepared = plan.begin_round(
            self.rows, account="1", replace_pending=True, expected_progress=again
        )
        self.assertTrue(plan.cancel_round(prepared, again, account="1"))
        self.assertEqual(progress.pending, plan.load_progress().pending)
        self.assertFalse(plan.load_progress().armed)

    def test_failed_or_taken_start_cannot_reactivate_previous_authorization(self):
        first = plan.begin_round(self.rows, account="1")
        second = plan.begin_round(self.rows, account="1")
        self.assertFalse(plan.cancel_round(first, plan.Progress(), account="1"))
        with self.assertRaises(ValueError):
            plan.begin_round(self.rows, account="1", expected_progress=first)
        consumed = plan.claim_round(self.rows, account="1")
        self.assertFalse(plan.cancel_round(second, first, account="1"))
        with self.assertRaises(ValueError):
            plan.claim_round(self.rows, account="1")
        plan.begin_round(self.rows, account="1")
        with self.assertRaises(ValueError):
            plan.save_progress(consumed, account="1")

    def test_expired_start_is_not_permanent_permission(self):
        from time import time

        with mock.patch.object(plan, "time", return_value=time() - plan.START_TIMEOUT - 5):
            plan.begin_round(self.rows, account="1")
        with self.assertRaises(ValueError):
            plan.claim_round(self.rows, account="1")

    def test_bad_file_is_not_a_new_record(self):
        self.assertFalse(plan.load_progress().error)
        for text in ("{", "[]", '{"done": 3}', '{"pending": {"id": "x"}}', '{"updated":"x"}'):
            self.path.write_text(text, encoding="utf-8")
            self.assertTrue(plan.load_progress().error)
            with self.assertRaises(ValueError):
                plan.begin_round(self.rows, account="1")
            self.assertEqual(text, self.path.read_text(encoding="utf-8"))

    def test_account_and_stale_edit_protection(self):
        task = SimpleNamespace(config={})
        self.assertTrue(plan.save(task, self.choice, account="1", expected={}))
        self.assertEqual(self.choice, plan.load(task))
        plan.begin_round(self.rows, account="1")
        self.account = "2"
        self.assertEqual({}, plan.load(task))
        self.assertFalse(plan.load_progress().armed)
        with self.assertRaises(ValueError):
            plan.claim_round(self.rows, account="1")
        self.assertFalse(plan.save(task, {}, account="1", expected=self.choice))
        self.assertTrue(plan.save(task, self.choice, account="2", expected={}))
        self.assertFalse(plan.save(task, {}, account="2", expected={}))
        self.assertEqual(self.choice, plan.load(task))
        path = accounts.path("PowderTask.json", "2")
        path.write_text("{", encoding="utf-8")
        self.assertIsNone(plan.load(task))
        self.assertFalse(plan.save(task, {}, account="2", expected=self.choice))
        self.assertEqual("{", path.read_text(encoding="utf-8"))

    def test_clone_reload_failed_never_uses_a_stale_plan(self):
        class Config(dict):
            clone_reload_failed = True

        task = SimpleNamespace(config=Config({plan.PLAN_KEY: self.choice}))
        self.assertIsNone(plan.load(task))
        self.assertFalse(plan.save(task, self.choice, account="1", expected=self.choice))


FIXTURES = Path(__file__).resolve().parent / "fixtures" / "craft_gear"


@unittest.skipIf(ONNXPaddleOcr is None, "onnxocr not installed")
class RealPictureTest(unittest.TestCase):
    """2K clone, 2026-12-22, game in English (the row's label is put into the
    language the tool reads; numbers and buttons are the picture's own)."""

    @classmethod
    def setUpClass(cls):
        cls.engine = ONNXPaddleOcr(use_angle_cls=False, use_openvino=True, use_npu=False)

    def game(self, picture):
        frame = cv2.imread(str(FIXTURES / picture))

        def read(crop, x=0, y=0):
            found = []
            for points, (text, _score) in self.engine.ocr(crop)[0] or []:
                (left, top), (right, bottom) = points[0], points[2]
                text = text.replace("Items to Craft", "装备制作数量")
                found.append(
                    box(
                        text,
                        x + (left + right) / 2,
                        y + (top + bottom) / 2,
                        right - left,
                        bottom - top,
                    )
                )
            return found

        def boxes(frame, roi, name):
            x, y, w, h = roi
            return read(frame[y : y + h, x : x + w], x, y)

        game = FakeGame({})
        game.capture_frame = lambda: frame
        game._reference_boxes = game._roi_boxes = boxes
        game.ocr = lambda frame, **_: read(frame)
        game._lone_read = lambda *a: task_file.PowderTask._lone_read(game, *a)
        return game

    def test_materials_and_medicine(self):
        game = self.game("recipe_sword_en_1080.jpg")
        stock = game._stock(plan.BY_ID["sword"])
        self.assertEqual(((480485, 3), (335235, 3), (292067, 3)), stock)
        self.assertEqual(97355, plan.craftable(stock))
        self.assertEqual((), game._stock(plan.BY_ID["hat"]))  # needs 4 and 4

    def test_count_row(self):
        for picture, count in (
            ("settings_one_en_1080.jpg", 1),
            ("settings_most_en_1080.jpg", 2000),
        ):
            game = self.game(picture)
            self.assertEqual(count, game._count_shown(), picture)
            found = task_file.count_buttons(
                game._reference_boxes(game.capture_frame(), task_file.COUNT_BUTTONS_ROI, "")
            )
            self.assertEqual(
                [("least", 1), ("by", -100), ("by", 100), ("most", 0)], [row[:2] for row in found]
            )

    def test_pages_are_told_by_their_buttons(self):
        for picture, page in (
            ("list_n_en_1080.jpg", ""),
            ("recipe_sword_en_1080.jpg", "recipe"),
            ("settings_one_en_1080.jpg", "settings"),
            ("settings_most_en_1080.jpg", "settings"),
        ):
            frame = cv2.imread(str(FIXTURES / picture))
            for size in ((1920, 1080), (2560, 1440), (1280, 720)):
                self.assertEqual(page, screen.page_of(cv2.resize(frame, size)), (picture, size))
            self.assertEqual("", screen.page_of((frame * 0.6).astype(np.uint8)), picture)  # fading
        one, most = (
            cv2.imread(str(FIXTURES / f"settings_{name}_en_1080.jpg")) for name in ("one", "most")
        )
        rows = [
            [screen.picture(frame, row) for frame in (one, most)]
            for row in (screen.LEVEL_ROW, screen.COUNT_ROW)
        ]
        self.assertEqual([True, False], [screen.same_text(*row) for row in rows])

    def test_coin_and_auto_dismantle_are_visible_at_each_size(self):
        recipe = cv2.imread(str(FIXTURES / "recipe_sword_en_1080.jpg"))
        for name in ("settings_one_en_1080.jpg", "settings_most_en_1080.jpg"):
            source = cv2.imread(str(FIXTURES / name))
            for height in (720, 1080, 1440, 2160):
                with self.subTest(picture=name, height=height):
                    frame = cv2.resize(source, (height * 16 // 9, height))
                    before = cv2.resize(recipe, (height * 16 // 9, height))
                    title = screen.picture(before, screen.RECIPE_NAME)
                    self.assertTrue(screen.same_recipe_title(title, frame))
                    self.assertFalse(screen.same_recipe_title(title, np.zeros_like(frame)))
                    self.assertTrue(screen.gold_coin(frame, task_file.GOLD_COIN_ROI))
                    switch = task_file.crop_reference(frame, task_file.AUTO_DISMANTLE_SWITCH_ROI)
                    self.assertGreater(task_file.yellow_ratio(switch), task_file.YELLOW_ON_RATIO)
                    coin = task_file.crop_reference(frame, task_file.GOLD_COIN_ROI)
                    coin[:] = (255, 198, 99)
                    self.assertFalse(screen.gold_coin(frame, task_file.GOLD_COIN_ROI))

    def test_real_craft_costs(self):
        for name, expected in (("one", 135), ("most", 270000)):
            game = self.game(f"settings_{name}_en_1080.jpg")
            boxes = game._roi_boxes(game.capture_frame(), task_file.CRAFT_COST_ROI, "")
            self.assertEqual(expected, task_file._gold_amount(boxes))

    def test_the_same_number_drawn_anew_is_the_same(self):
        # 2K clone, 12-22 and 12-28: +5 and 2,000 each time, the letters' edges
        # differ (41 and 101 pixels); then +9 and 2,000 at its price.
        drawn = cv2.imread(str(FIXTURES / "rows_drawn_anew_tw_1080.png"))
        rows = [np.hsplit(half, 3) for half in np.vsplit(drawn, 2)]
        for first, again, other in rows:
            self.assertFalse(np.array_equal(first, again))
            self.assertTrue(screen.same_text(first, again))
            self.assertFalse(screen.same_text(first, other))
            self.assertFalse(screen.same_text(first, np.zeros_like(first)))

    def test_the_cells_are_where_the_list_has_them(self):
        frame = cv2.imread(str(FIXTURES / "list_n_en_1080.jpg"))
        first = self.game("list_n_en_1080.jpg")._n_section()
        self.assertIsNotNone(first)
        for place in range(len(plan.GEARS)):
            x, y = task_file.cell_point(first, place)
            # Every cell's own green frame lies under the point; the next place has none.
            self.assertGreater(int(frame[y - 50 : y + 50, x - 50 : x + 50].max()), 150, place)
        x, y = task_file.cell_point(first, len(plan.GEARS))
        self.assertLess(int(frame[y - 50 : y + 50, x - 50 : x + 50].max()), 60)


class ToolGone(Exception):
    """The tool, the game or the PC stopped at this moment."""


class FakeGame(task_file.PowderTask):
    """The craft list, recipe page and 强化设置 of a game that counts."""

    ORDER = [gear.id for gear in plan.GEARS]

    def __init__(self, choice):  # no BaseBD2Task set-up
        self.config = {task_file.PLAN_KEY: choice}
        self.name = "自动搓粉"
        self.screen, self.recipe, self.result = "home", None, ""
        self.bag_opened = 0
        self.stock = {gear.id: [10**6] * 3 for gear in plan.GEARS}
        self.game_count, self.game_level = 1, 0
        # One press and the row's buttons as on the 2K clone, 2026-12-22.
        self.game_most = 2000
        self.buttons = ["MIN", "-100", "+100", "MAX"]
        self.presses = 0  # on the count row
        self.switch = False
        self.slider = True
        self.crafted = []  # (id, level, count) per 强化 press
        self.miss = 0  # pieces that do not reach the target, per press
        self.die = ""  # "before" / "after" the game took the press
        self.drop_press = False
        self.stock_text = True
        self.powder_text = True
        self.info, self.logs, self.redo, self.opened = {}, [], [], []
        self.progress = plan.Progress()
        self.ticks = 0

    # the tool's side
    def info_set(self, key, value):
        self.info[key] = value

    def log_info(self, message, *a, **k):
        self.logs.append(("info", message))

    def log_warning(self, message, *a, **k):
        self.logs.append(("warning", message))

    def no_redo(self, why):
        self.redo.append(why)

    def sleep(self, seconds):
        self.ticks += 1

    def look_again(self, look, *a, **k):
        return look()

    # the game's side
    def _open_equipment_bag(self, *, grid_view=True):
        self.screen = "bag"
        self.bag_opened += 1
        return True

    def _open_craft_page(self):
        self.screen = "list"
        return True

    def _craft_back_to_bag(self):
        self.screen = "bag"
        return True

    def _leave_to_home(self, label, title_keywords):
        self.screen = "home"
        return True

    def scroll_client(self, *a, **k):
        pass

    def capture_frame(self):
        frame = np.zeros((270, 480, 3), np.uint8)
        if self.screen != "dialog":  # the dialog stands still
            self.ticks += 1
            frame[:] = self.ticks % 250
        elif self.switch:
            frame[173:181, 316:332] = (5, 178, 215)
            frame[158:165, 150:156] = (20, 157, 215)
        if self.screen in ("recipe", "dialog"):
            frame[19:33, 54:144] = 0  # 标题背景不随模拟加载计数器变色
            cv2.putText(frame, self.recipe, (60, 29), cv2.FONT_HERSHEY_SIMPLEX, 0.3, (200,) * 3)
        return frame

    def _title_text(self):
        return "装备制作" if self.screen in ("list", "recipe") else "装备"

    def _wait_dialog(self):
        return self.screen == "dialog"

    def _auto_dismantle_on(self):
        return self.switch

    def _enable_auto_dismantle(self, *a):
        self.switch = True
        return True

    def _target_value(self):
        return self.game_level

    def _set_target_level(self, target, label):
        self.game_level = target
        return True

    def _lone_read(self, frame, roi, name):
        if roi == TARGET_DIGIT_ROI:
            return str(self.game_level)
        assert roi == task_file.COUNT_DIGIT_ROI
        return f"{self.game_count:,}"

    def _roi_boxes(self, frame, roi, name, enlarge=1.0):
        if roi == task_file.CRAFT_COST_ROI:
            price = plan.GOLD[self.game_level] * self.game_count
            return [box(f"{price:,}", 660, 645)]
        if roi == TARGET_ROW_ROI:
            return [box("单个目标强化值", 664, 340), box(str(self.game_level), 607, 370)]
        if roi == COUNT_ROW_ROI:
            return [box("装备制作数量", 664, 575), box(f"{self.game_count:,}", 607, 610)]
        assert roi in (
            RESULT_ROI,
            task_file.RESULT_TEXT_ROI,
            ENHANCE_DIALOG_ROI,
            task_file.SETTINGS_PANEL,
        )
        if self.screen == "dialog":
            return [box("强化设置 单个目标强化值", 960, 300)]
        return [box(self.result, 960, 400)] if self.screen == "result" else []

    def _reference_boxes(self, frame, roi, name):
        if roi == SECTION_HEADER_ROI:
            return [box("N", 736, 778)] if self.screen == "list" else []
        if roi == RECIPE_BUTTONS_ROI:
            return [box("强化设置", 1500, 1000)] if self.screen == "recipe" else []
        if roi == RECIPE_TITLE_ROI:
            return [box("N", 246, 103), box(plan.BY_ID[self.recipe].name, 306, 104)]
        if roi == task_file.STOCK_ROI:
            if not self.stock_text:
                return []
            pairs = zip(self.stock[self.recipe][:2], plan.BY_ID[self.recipe].needs)
            return [
                box(f"{have}/{need}", 300 + 100 * i, 700) for i, (have, need) in enumerate(pairs)
            ]
        if roi == task_file.MEDICINE_ROI:
            return [box(f"{self.stock[self.recipe][2]:,}", 1740, 58)]
        if roi == task_file.COUNT_BUTTONS_ROI:
            return [box(text, 864 + 130 * i, 632) for i, text in enumerate(self.buttons)]
        if roi == ENHANCE_START_ROI:
            return [box("强化", 1045, 828)]
        if roi == RESULT_CONFIRM_ROI:
            return [box("确认", 958, 799)]
        raise AssertionError(roi)

    def _click_reference(self, x, y, after_sleep=0):
        if self.screen == "list":
            place = round((x - 780) / 126) + 8 * round((y - 863) / 126)
            self.recipe, self.screen = self.ORDER[place], "recipe"
            self.opened.append(self.recipe)
        elif self.screen == "recipe":
            if (x, y) == BACK_BUTTON_POINT:
                self.screen = "list"
            else:
                self.screen, self.game_count, self.switch = "dialog", 1, False
        elif self.screen == "dialog" and (x, y) == AUTO_DISMANTLE_SWITCH_POINT:
            self.switch = not self.switch
        elif self.screen == "dialog" and y < 400:
            self.assert_on_track(x, y)
            self.game_level = 1 + round((x - 860) / 50)
        elif self.screen == "dialog":
            most = min(
                have // need
                for have, need in zip(self.stock[self.recipe], plan.BY_ID[self.recipe].needs)
            )
            self.presses += y < 700
            if y == 632:
                text, now = self.buttons[round((x - 864) / 130)], self.game_count
                wish = {"MIN": 1, "MAX": self.game_most}.get(text) or (
                    now + int(text) if text[0] in "+-" else int(text)
                )
                self.game_count = max(1, min(wish, self.game_most, most))
            elif y == 587:  # the slider jumps there
                if self.slider:
                    self.game_count = max(1, min(5 * (x - 860) + 1, self.game_most, most))
            elif (x, y) == COUNT_STEP_POINTS["plus"]:
                self.game_count = min(max(1, most), self.game_most, self.game_count + 1)
            elif (x, y) == COUNT_STEP_POINTS["minus"]:
                self.game_count = max(1, self.game_count - 1)
            elif (x, y) == ENHANCE_CANCEL_POINT:
                self.screen = "recipe"
            else:
                self._enhance_pressed(most)
        elif self.screen == "result":
            self.screen = "recipe"

    @staticmethod
    def assert_on_track(x, y):
        assert y == 345 and 845 <= x <= 1275, (x, y)

    def _enhance_pressed(self, most):
        if self.die == "before":
            raise ToolGone
        if self.drop_press or most < 1:
            return
        count, gear = self.game_count, plan.BY_ID[self.recipe]
        self.crafted.append((gear.id, self.game_level, count))
        self.stock[gear.id] = [
            have - need * count for have, need in zip(self.stock[gear.id], gear.needs)
        ]
        if self.die == "after":
            raise ToolGone
        good = count - self.miss
        powder = f"精炼粉末×{plan.POWDER[self.game_level] * good}" if self.powder_text else ""
        self.result = (
            f"强化结果 尝试强化制作的{count}个装备中的{count}个 已分解在制作的{count}个装备中，"
            f"已达到目标强化值的{good}个装备。 {powder} 分解结果"
        )
        self.screen = "result"

    def warnings(self):
        return [text for level, text in self.logs if level == "warning"]


class PixelGame(FakeGame):
    """The same game with its pictures: pills, rows and titles are drawn, a
    page takes a few frames to fade in, and every read is counted."""

    FADE = 3

    def __init__(self, choice):
        super().__init__(choice)
        self.drawn, self.fade = self.screen, 0
        self.reads = []  # what was read since the last 强化
        self.reads_by_round = []
        self.early = []  # presses made while a page faded

    def capture_frame(self):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[:] = (20, 11, 1)
        if self.drawn != self.screen:
            self.drawn, self.fade = self.screen, self.FADE
        if self.fade:
            self.fade -= 1
            self.ticks += 1
            frame[:40, :40] = self.ticks % 250
            return frame

        def pill(x, y, w, h):
            frame[y : y + h, x : x + w] = screen.CREAM_BGR

        def text(words, x, y):
            cv2.putText(frame, words, (x, y), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (230, 230, 230), 2)

        if self.screen == "recipe":
            pill(1010, 983, 240, 56)
            pill(1267, 983, 362, 56)
            text(self.recipe, 240, 115)
        elif self.screen == "dialog":
            text(self.recipe, 240, 115)
            if self.switch:
                frame[690:725, 1265:1330] = (5, 178, 215)
                frame[637:660, 605:626] = (20, 157, 215)
            pill(790, 806, 160, 46)
            pill(960, 806, 170, 46)
            text(str(self.game_level), 595, 370)
            text(f"{self.game_count:,}", 595, 612)
            text(f"{135 * self.game_count:,}", 620, 645)
        elif self.screen == "result":
            pill(820, 778, 280, 46)
            text("RESULT", 890, 300)
            frame[-1, -1] = 255
        return frame

    def _click_reference(self, x, y, after_sleep=0):
        if self.fade or self.drawn != self.screen:
            self.early.append((self.screen, x, y))
        super()._click_reference(x, y, after_sleep)

    def _enhance_pressed(self, most):
        self.reads_by_round.append(self.reads)
        self.reads = []
        super()._enhance_pressed(most)

    def _roi_boxes(self, frame, roi, name, enlarge=1.0):
        self.reads.append(name)
        if (frame[-1, -1] == 255).all():  # read off the picture, also after its window closed
            return [box(self.result, 960, 400)]
        return super()._roi_boxes(frame, roi, name, enlarge)

    def _reference_boxes(self, frame, roi, name):
        self.reads.append(name)
        return super()._reference_boxes(frame, roi, name)

    def _lone_read(self, frame, roi, name):
        self.reads.append(name)
        return super()._lone_read(frame, roi, name)

    def _wait_dialog(self):
        self.reads.append("强化设置")
        return super()._wait_dialog()


def on(level, count):
    return {"on": True, "level": level, "count": count}


class RunTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "powder_progress.json"
        self.path = path
        self.enterContext(mock.patch.object(plan, "PROGRESS_FILE", path))
        self.enterContext(mock.patch.object(accounts, "current_id", return_value="1"))
        self.enterContext(mock.patch.object(accounts, "unreadable", return_value=""))
        # The waits run on the fake game's looks, not on the wall clock.
        self.now, self.step = 0.0, 0.5

        def clock():
            self.now += self.step
            return self.now

        for name in ("src.tasks.PowderTask.monotonic", "src.tasks.enhance_dialog.monotonic"):
            patch = mock.patch(name, clock)
            patch.start()
            self.addCleanup(patch.stop)

    def run_plan(self, game):
        rows = plan.orders(game.config[plan.PLAN_KEY])
        if rows:
            plan.begin_round(rows, account="1")
        return game.run_claim()

    def test_missing_or_conflicting_controls_block_before_submission(self):
        for problem in (
            "overlay",
            "raw_price",
            "english",
            "price_change",
            "price_missing",
            "wrong_recipe",
            "extra_count",
            "extra_level",
            "blue",
            "switch",
            "button",
            "quantity",
            "level",
            "bag",
        ):
            with self.subTest(problem=problem):
                game = FakeGame({"sword": on(5, 30)})
                saved = game._confirmed_start
                attempts = []

                def change(level, count):
                    attempts.append(1)
                    capture, roi, ref = game.capture_frame, game._roi_boxes, game._reference_boxes

                    def shot():
                        frame = capture()
                        if problem == "blue":
                            frame[157:166, 148:159] = (255, 211, 90)
                        if problem == "switch":
                            frame[172:183, 315:334] = 0
                        return frame

                    def read(frame, area, label):
                        rows = roi(frame, area, label)
                        if area == task_file.SETTINGS_PANEL:
                            if problem == "overlay":
                                rows.append(box("购买钻石", 960, 520))
                            if problem == "raw_price":
                                rows[0].game_raw = "HK$750"
                            if problem == "english":
                                rows.append(box("Buy 200 Diamonds", 960, 520))
                        if area == task_file.CRAFT_COST_ROI:
                            if problem == "price_change":
                                rows[0].name = "123"
                            if problem == "price_missing":
                                return []
                        if area == COUNT_ROW_ROI and problem == "bag":
                            rows[0].name = "已选择装备"
                        if area == COUNT_ROW_ROI and problem == "extra_count":
                            rows.append(box("1", 580, 611))
                        if area == TARGET_ROW_ROI and problem == "extra_level":
                            rows.append(box("9", 580, 370))
                        return rows

                    def buttons(frame, area, label):
                        values = ref(frame, area, label)
                        if area == ENHANCE_START_ROI and problem == "button":
                            values[0].name = "强化×2"
                        return values

                    if len(attempts) == 2:
                        game.capture_frame, game._roi_boxes, game._reference_boxes = (
                            shot,
                            read,
                            buttons,
                        )
                        if problem == "quantity":
                            game.game_count += 1
                        elif problem == "level":
                            game.game_level = 9
                        elif problem == "wrong_recipe":
                            game.recipe = "staff"
                    return saved(level, count)

                game._confirmed_start = change
                self.assertFalse(self.run_plan(game))
                self.assertEqual([], game.crafted)
                self.assertFalse(plan.load_progress().pending)

    def test_settings_unavailable_after_pending_is_written_never_clicks(self):
        for problem in ("account", "stop", "plan", "stale", "file"):
            with self.subTest(problem=problem):
                self.path.unlink(missing_ok=True)
                game = FakeGame({"sword": on(5, 30)})
                original = game._save_progress

                def save():
                    if game.progress.pending and problem == "file":
                        raise OSError("写入失败")
                    original()
                    if game.progress.pending:
                        if problem == "account":
                            game._account = "2"
                        elif problem == "stop":
                            game._enabled = False
                        elif problem == "plan":
                            game.config[plan.PLAN_KEY] = {}
                        elif problem == "stale":
                            plan.save_progress(plan.load_progress(), account="1")

                game._save_progress = save
                self.assertFalse(self.run_plan(game))
                self.assertFalse(game.crafted)
                self.assertTrue(game.redo)
                self.assertFalse(game.frozen_retry)
                self.assertFalse(game.failure_retry)

    def test_no_click_after_stop_while_waiting_for_input(self):
        game = FakeGame({"sword": on(5, 1)})
        game._orders = plan.orders(game.config[plan.PLAN_KEY])
        start = task_file.StartView(box("强化", 1045, 828), 135, 0.0)
        game._account, game._submitting = "1", (5, 1, start)
        pressed = []

        def acquired(task, func, *_args):
            task._enabled = False
            return func()

        with mock.patch.object(task_file.DailyRefineTask, "operate", acquired):
            with self.assertRaises(task_file.PowderStopped):
                game.operate(lambda: pressed.append(1))
        self.assertFalse(pressed)

    def test_input_lock_delays_expire_old_pictures_and_mouse_waits_refresh_them(self):
        for change in ("live", "expired", "refresh", "changed"):
            with self.subTest(change=change):
                game = FakeGame({"sword": on(5, 1)})
                game._orders = plan.orders(game.config[plan.PLAN_KEY])
                game._account = "1"
                plan.begin_round(game._orders, account="1")
                game.progress = plan.claim_round(game._orders, account="1")
                game.progress.pending = {"id": "sword", "level": 5, "count": 1}
                game._save_progress()
                button = box("强化", 1045, 828)
                fresh = task_file.StartView(button, 135, 100.0)
                old = task_file.StartView(button, 135, 95.0)
                game._submitting = (5, 1, fresh if change == "live" else old)
                game._confirmed_start = mock.Mock(
                    return_value=task_file.StartView(button, 1350, 100.0)
                    if change == "changed"
                    else fresh
                )
                waited = 5.0 if change in ("refresh", "changed") else 0.0
                click = mock.Mock()

                def acquired(task, func, *_args):
                    task._wait_player_mouse()
                    return func()

                with (
                    mock.patch.object(task_file.DailyRefineTask, "operate", acquired),
                    mock.patch.object(
                        task_file.DailyRefineTask, "_wait_player_mouse", return_value=waited
                    ),
                    mock.patch.object(task_file, "real_time", return_value=100.0),
                ):
                    if change in ("live", "refresh"):
                        game.operate(click)
                        click.assert_called_once()
                    else:
                        with self.assertRaises(task_file.PowderStopped):
                            game.operate(click)
                        click.assert_not_called()
                game.progress.pending = None
                game._save_progress()

    def test_result_with_paid_raw_text_keeps_pending_without_confirming(self):
        game = FakeGame({"sword": on(5, 1)})
        read = game._roi_boxes

        def price(frame, roi, name):
            boxes = read(frame, roi, name)
            if game.screen == "result" and roi == RESULT_ROI:
                boxes[0].game_raw = "付款 RMB 120"
            return boxes

        game._roi_boxes = price
        self.assertFalse(self.run_plan(game))
        self.assertEqual([("sword", 5, 1)], game.crafted)
        self.assertEqual("result", game.screen)
        self.assertTrue(plan.load_progress().pending)

    def test_unverified_result_keeps_pending_and_blocks_later_orders(self):
        for result in (
            "强化结果 分解结果",
            "强化结果 已分解在制作的1个装备中，已达到目标强化值的2个装备",
            "强化结果 已分解在制作的10个装备中，已达到目标强化值的9个装备",
            "强化结果 是否购买钻石",
            "分解结果 ￥120 确认",
        ):
            with self.subTest(result=result):
                self.path.unlink(missing_ok=True)
                game = FakeGame({"sword": on(5, 1), "ring": on(7, 2)})
                original = game._enhance_pressed

                def replace(most):
                    original(most)
                    game.result = result

                game._enhance_pressed = replace
                self.assertFalse(self.run_plan(game))
                self.assertEqual([("sword", 5, 1)], game.crafted)
                self.assertEqual(0, plan.load_progress().made("sword"))
                self.assertEqual("sword", plan.load_progress().pending["id"])
                self.assertEqual("result", game.screen)

    def test_a_recipe_already_open_is_begun_right_there(self):
        # Leo 2026-12-28 「假設我已經進這個頁面了」
        self.step = 0.03
        for page, shown, opened, homes in (
            ("recipe", "sword", [], 0),
            ("recipe", "staff", ["sword"], 0),
            ("dialog", "sword", ["sword"], 1),  # a window over it: from home
            ("home", None, ["sword"], 1),
        ):
            with self.subTest(page=page, shown=shown):
                game = PixelGame({"sword": on(5, 2000)})
                game.screen = game.drawn = page
                game.recipe, went = shown, []

                def go_home(task):
                    went.append(1)
                    task.screen = "home"

                with mock.patch.object(task_file.DailyRefineTask, "_go_home_before_run", go_home):
                    game._go_home_before_run()
                self.assertTrue(self.run_plan(game))
                self.assertEqual([("sword", 5, 2000)], game.crafted)
                self.assertEqual((opened, homes, homes), (game.opened, game.bag_opened, len(went)))

    def test_sliders_are_pressed_where_the_number_is(self):
        # 2K 2026-12-28: 点击随机偏移 put 150 at 171, 21 times − took 11 s.
        game = PixelGame({"sword": on(7, 150)})
        self.step = 0.03
        press, exact = game._click_reference, {}

        def click(x, y, after_sleep=0):
            exact.setdefault(y, set()).add(bool(getattr(game, click_jitter.EXACT_ATTR, False)))
            press(x, y, after_sleep)

        game._click_reference = click
        self.assertTrue(self.run_plan(game))
        self.assertEqual({True}, exact.pop(345) | exact.pop(587))
        self.assertEqual({True}, exact.pop(828))
        self.assertEqual({False}, set.union(*exact.values()))

    def test_several_recipes_each_with_its_level_and_count(self):
        game = FakeGame({"sword": on(5, 4025), "ring": on(9, 3)})
        self.assertTrue(self.run_plan(game))
        self.assertEqual(
            [("sword", 5, 2000), ("sword", 5, 2000), ("sword", 5, 25), ("ring", 9, 3)], game.crafted
        )
        saved = plan.load_progress()
        self.assertEqual({"made": 4025, "dismantled": 4025, "powder": 32200}, saved.row("sword"))
        self.assertEqual({"made": 3, "dismantled": 3, "powder": 36}, saved.row("ring"))
        self.assertIsNone(saved.pending)
        self.assertEqual("home", game.screen)

    def test_tens_of_thousands_take_the_games_most_each_time(self):
        # Leo 2026-12-22 「真的要搓粉都是用個幾萬件的」
        game = FakeGame({"sword": on(5, 30050)})
        self.assertTrue(self.run_plan(game))
        self.assertEqual([("sword", 5, 2000)] * 15 + [("sword", 5, 50)], game.crafted)
        self.assertLess(game.presses, 70)
        self.assertEqual(30050, plan.load_progress().made("sword"))

    def test_every_repeated_batch_still_rechecks_the_dialog(self):
        # Leo 2026-12-28: 2,000 pieces within 5 s; reading took a third of a round.
        self.step = 0.03
        game = PixelGame({"sword": on(7, 12000)})
        self.assertTrue(self.run_plan(game))
        self.assertEqual([("sword", 7, 2000)] * 6, game.crafted)
        self.assertEqual(
            {"made": 12000, "dismantled": 12000, "powder": 120000},
            plan.load_progress().row("sword"),
        )
        for reads in game.reads_by_round[2:]:
            self.assertGreaterEqual(reads.count("强化按钮"), 2)
            self.assertGreaterEqual(reads.count("装备制作数量"), 2)
        self.assertEqual([], game.early)

    def test_the_last_smaller_round_and_the_next_recipe_are_set_anew(self):
        self.step = 0.03
        game = PixelGame({"sword": on(5, 6150), "ring": on(9, 4000)})
        self.assertTrue(self.run_plan(game))
        self.assertEqual(
            [("sword", 5, 2000)] * 3 + [("sword", 5, 150)] + [("ring", 9, 2000)] * 2, game.crafted
        )

    def test_a_dropped_press_on_most_is_never_taken_for_the_same_settings(self):
        self.step = 0.03
        game = PixelGame({"sword": on(5, 8000)})
        press, dropped = game._click_reference, []

        def flaky(x, y, after_sleep=0):
            if len(game.crafted) == 2 and y == 632 and not dropped:
                dropped.append((x, y))
                return
            press(x, y, after_sleep)

        game._click_reference = flaky
        self.assertTrue(self.run_plan(game))
        self.assertEqual(1, len(dropped))
        self.assertEqual([("sword", 5, 2000)] * 4, game.crafted)

    def test_materials_that_end_in_the_middle_are_seen_in_time(self):
        self.step = 0.03
        game = PixelGame({"sword": on(5, 20000)})
        game.stock["sword"] = [3 * 9100, 10**6, 10**6]
        self.assertFalse(self.run_plan(game))
        self.assertEqual(9100, plan.load_progress().made("sword"))
        self.assertIn("还差 10900 件", game.info["状态"])

    def test_a_hundred_is_one_step_past_and_back(self):
        # 2K 2026-12-22: 99 presses on + took 87 s.
        game = FakeGame({"sword": on(5, 100)})
        self.assertTrue(self.run_plan(game))
        self.assertEqual([("sword", 5, 100)], game.crafted)
        self.assertLess(game.presses, 8)

    def test_any_count_takes_a_few_presses(self):
        # 2K 2026-12-28: 237 took 18 s with + 36 times.
        for count in (2, 50, 150, 237, 1003, 1999):
            with self.subTest(count=count):
                game = FakeGame({"sword": on(5, count)})
                self.assertTrue(self.run_plan(game))
                self.assertEqual([("sword", 5, count)], game.crafted)
                self.assertLess(game.presses, 7)

    def test_without_a_most_button_the_limit_is_looked_for_once(self):
        game = FakeGame({"sword": on(5, 3000)})
        game.game_most, game.buttons = 100, ["-10", "+10"]
        self.assertTrue(self.run_plan(game))
        self.assertEqual([100] * 30, [count for _id, _level, count in game.crafted])
        self.assertLess(game.presses, 30 * 20 + 200)

    def test_the_count_is_reached_whatever_buttons_the_row_has(self):
        for buttons in (
            [],
            ["+10", "+100"],
            ["1", "10", "50", "100"],
            ["MIN", "MAX"],
            ["MIN", "-100", "+100", "MAX"],
        ):
            for most, slider in ((10, True), (100, False), (2000, False), (2000, True)):
                with self.subTest(buttons=buttons, most=most, slider=slider):
                    game = FakeGame({"sword": on(5, 237)})
                    game.buttons, game.game_most, game.slider = buttons, most, slider
                    self.assertTrue(self.run_plan(game))
                    self.assertEqual(237, sum(count for _id, _level, count in game.crafted))
                    self.assertEqual(min(most, 237), game.crafted[0][2])

    def test_a_number_that_reads_two_ways_crafts_nothing(self):
        game = FakeGame({"sword": on(5, 500)})
        game._lone_read = lambda *a: str(game.game_count)[:2]
        self.assertFalse(self.run_plan(game))
        self.assertEqual([], game.crafted)

    def test_other_cell_order_is_found_by_name_and_remembered(self):
        game = FakeGame({"ring": on(5, 1)})
        game.ORDER = list(reversed(FakeGame.ORDER))
        self.assertTrue(self.run_plan(game))
        self.assertEqual([("ring", 5, 1)], game.crafted)
        again = FakeGame({"ring": on(5, 2)})
        again.ORDER = game.ORDER
        self.assertTrue(self.run_plan(again))
        self.assertEqual(["ring"], again.opened)

    def test_recipe_not_in_the_list_crafts_nothing(self):
        game = FakeGame({"ring": on(5, 1)})
        game.ORDER = ["sword"] * 10
        self.assertFalse(self.run_plan(game))
        self.assertEqual([], game.crafted)
        self.assertIn("佣兵戒指：未在制作列表中识别到该装备", game.info["状态"])

    def test_interrupted_batch_is_never_retried_automatically(self):
        for at in ("before", "after"):
            with self.subTest(at=at):
                self.path.unlink(missing_ok=True)
                first = FakeGame({"sword": on(5, 20)})
                first.game_most, first.die = 10, at
                with self.assertRaises(ToolGone):
                    self.run_plan(first)
                self.assertEqual(10, plan.load_progress().pending["count"])
                second = FakeGame({"sword": on(5, 20)})
                self.assertFalse(second.run_claim())
                self.assertEqual([], second.crafted)
                with self.assertRaises(plan.PendingBatch):
                    self.run_plan(second)
                self.assertFalse(FakeGame({"ring": on(5, 1)}).run_claim())

    def test_a_finished_round_cannot_be_started_implicitly(self):
        self.assertTrue(self.run_plan(FakeGame({"sword": on(5, 5)})))
        again = FakeGame({"sword": on(5, 8)})
        self.assertFalse(again.run_claim())
        self.assertEqual([], again.crafted)
        self.assertTrue(self.run_plan(again))
        self.assertEqual([("sword", 5, 8)], again.crafted)

    def test_short_of_materials_makes_what_it_can_and_says_so(self):
        game = FakeGame({"sword": on(5, 20), "ring": on(5, 2)})
        game.stock["sword"] = [40, 900, 900]
        self.assertFalse(self.run_plan(game))
        self.assertEqual(13, plan.load_progress().made("sword"))
        self.assertEqual(2, plan.load_progress().made("ring"))
        self.assertIn("还差 7 件", game.info["状态"])
        self.assertTrue(game.redo)

    def test_unread_stock_is_not_permission_to_spend(self):
        game = FakeGame({"sword": on(5, 20)})
        game.stock_text = False
        self.assertFalse(self.run_plan(game))
        self.assertEqual([], game.crafted)

    def test_pieces_below_the_target_are_counted_as_staying_in_the_bag(self):
        game = FakeGame({"sword": on(9, 10)})
        game.miss = 2
        self.assertTrue(self.run_plan(game))
        self.assertEqual(
            {"made": 10, "dismantled": 8, "powder": 96}, plan.load_progress().row("sword")
        )
        self.assertTrue(any("2 件未达到 +9" in text for text in game.warnings()))

    def test_the_result_of_the_real_run_is_read(self):
        # 2K clone 2026-12-22, 繁中 client: 1,900 swords in one press.
        text = (
            "强化结果制作的1900个装备中，尝试强化1900个。制作的1900个装备中，"
            "已分解达到目标强化值的1900件装备。分解结果15,200总消耗费用256.5K"
        )
        self.assertEqual((1900, 1900), task_file.parse_craft_result(text))
        self.assertEqual(15200, plan.powder_read(text))
        missed = text.replace("强化值的1900件", "强化值的1897件")
        self.assertEqual((1900, 1897), task_file.parse_craft_result(missed))
        self.assertIsNone(plan.powder_read("分解结果总消耗费用256.5K"))

    def test_a_powder_number_that_cannot_be_is_worked_out(self):
        game = FakeGame({"sword": on(5, 10)})
        for shown, taken in (("80", 80), ("8", 80), ("8000", 80), ("120", 120)):
            game._account = "1"
            rows = plan.orders(game.config[plan.PLAN_KEY])
            plan.begin_round(rows, account="1")
            game.progress = plan.claim_round(rows, account="1")
            text = (
                "制作的10个装备中，尝试强化10个。制作的10个装备中，"
                f"已分解达到目标强化值的10件装备。分解结果{shown}"
            )
            game._count_result(plan.orders({"sword": on(5, 10)})[0], 10, text)
            self.assertEqual(taken, game.progress.row("sword")["powder"], shown)

    def test_unread_powder_is_worked_out_from_the_level(self):
        game = FakeGame({"sword": on(5, 10)})
        game.powder_text = False
        self.assertTrue(self.run_plan(game))
        self.assertEqual(80, plan.load_progress().row("sword")["powder"])

    def test_a_dropped_press_is_not_made_again_and_not_counted(self):
        game = FakeGame({"sword": on(5, 10)})
        game.drop_press = True
        self.assertFalse(self.run_plan(game))
        self.assertEqual([], game.crafted)
        saved = plan.load_progress()
        self.assertEqual(0, saved.made("sword"))
        self.assertEqual(10, saved.pending["count"])

    def test_nothing_chosen_says_what_to_do(self):
        game = FakeGame({})
        self.assertFalse(self.run_plan(game))
        self.assertIn("搓粉清单为空", game.info["状态"])


if __name__ == "__main__":
    unittest.main()
