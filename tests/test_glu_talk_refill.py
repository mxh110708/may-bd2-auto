"""真实补充弹窗用于图像与 OCR 验证，交易结果与余额变化由离线执行器模拟。"""

import json
import os
import tempfile
import unittest
from collections import ChainMap
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
from ok.task.exceptions import TaskDisabledException
from PySide6.QtWidgets import QApplication

from src.tasks.BaseBD2Task import BaseBD2Task
from src.tasks.glu_talk import refill, screen
from src.tasks.GluTalkTask import GluTalkTask
from src.tasks.login_resume import Run
from src.ui.shell.config_form import ConfigForm
from src.utils import accounts
from tests import test_glu_talk as base

DIALOG = "refill_used0_cn"
LEFT, RIGHT = (745, 702, 210, 45), (965, 702, 210, 45)
NOTE = "使用装饰币或钻石购买的相遇次数，无法用于{}服装。"
NOTE_TW = "{}服裝無法透過裝飾幣及鑽石補充相遇次數。"


def swapped(picture=None):
    """The dialog with 装饰币 left and 钻石 right."""
    picture = (base.frame(DIALOG) if picture is None else picture).copy()
    (x1, y, w, h), (x2, *_rest) = LEFT, RIGHT
    left = picture[y : y + h, x1 : x1 + w].copy()
    picture[y : y + h, x1 : x1 + w] = picture[y : y + h, x2 : x2 + w]
    picture[y : y + h, x2 : x2 + w] = left
    return picture


def two_the_same(kind):
    """Both buttons carry the picture of ``kind``."""
    picture = base.frame(DIALOG).copy()
    (x1, y, w, h), (x2, *_rest) = (LEFT, RIGHT) if kind == screen.DIAMOND else (RIGHT, LEFT)
    picture[y : y + h, x2 : x2 + w] = picture[y : y + h, x1 : x1 + w]
    return picture


def grey_buttons():
    """Both pictures without their colour."""
    picture = base.frame(DIALOG).copy()
    x, y, w, h = screen.REFILL_BUTTONS_ROI
    grey = cv2.cvtColor(picture[y : y + h, x : x + w], cv2.COLOR_BGR2GRAY)
    picture[y : y + h, x : x + w] = cv2.cvtColor(grey, cv2.COLOR_GRAY2BGR)
    return picture


class PictureTest(unittest.TestCase):
    def test_each_button_is_told_by_its_picture_and_not_its_side(self):
        for size in ((1920, 1080), (2560, 1440), (3840, 2160), (1280, 720)):
            for picture, coin, diamond in (
                (base.frame(DIALOG), RIGHT, LEFT),
                (swapped(), LEFT, RIGHT),
            ):
                with self.subTest(size=size, coin=coin):
                    found = screen.refill_buttons(
                        cv2.resize(picture, size, interpolation=cv2.INTER_AREA)
                    )
                    self.assertEqual({screen.COIN, screen.DIAMOND}, set(found))
                    self.assertAlmostEqual(coin[0], found[screen.COIN][0], delta=4)
                    self.assertAlmostEqual(diamond[0], found[screen.DIAMOND][0], delta=4)

    def test_a_darker_or_brighter_dialog_is_right_or_nothing(self):
        for gain, lift in ((0.6, 0), (0.75, 0), (1.15, 0), (1.3, 10), (0.85, 25), (0.7, 60)):
            for picture, coin in ((base.frame(DIALOG), RIGHT), (swapped(), LEFT)):
                with self.subTest(gain=gain, lift=lift, coin=coin):
                    found = screen.refill_buttons(
                        cv2.convertScaleAbs(picture, alpha=gain, beta=lift)
                    )
                    if found:
                        self.assertAlmostEqual(coin[0], found[screen.COIN][0], delta=4)

    def test_unclear_pictures_give_no_button(self):
        for name, picture in (
            ("two 钻石", two_the_same(screen.DIAMOND)),
            ("two 装饰币", two_the_same(screen.COIN)),
            ("no colour", grey_buttons()),
            ("nothing", None),
        ):
            with self.subTest(name):
                self.assertEqual({}, screen.refill_buttons(picture))

    def test_no_other_page_has_the_two_buttons(self):
        for path in sorted(base.FIXTURES.glob("*.jpg")):
            if not path.stem.startswith("refill_"):
                self.assertEqual({}, screen.refill_buttons(base.frame(path.stem)), path.stem)

    def test_balances_are_told_by_their_pictures(self):
        found = screen.money_places(base.frame(DIALOG))
        self.assertLess(found[screen.DIAMOND][0], found[screen.COIN][0])
        self.assertFalse(screen.window_lit(base.frame(DIALOG)))

    def test_who_is_met_and_not_finished(self):
        self.assertEqual([556], screen.half_way_rows(base.frame("contacts_met_left0_tw")))
        self.assertEqual([], screen.half_way_rows(base.frame("contacts_unmet_tw")))
        self.assertEqual([], screen.half_way_rows(base.frame("contacts_all_max_cn")))


class WordsTest(unittest.TestCase):
    def test_bought_today(self):
        for rows, traditional in (
            ((("今日相遇次数补充", 960, 366), ("每日补充次数 1／3", 960, 400)), False),
            ((("補充今日相遇次數", 960, 366), ("每日補充次數 1/3", 960, 400)), True),
        ):
            self.assertEqual((1, 3), screen.refill_used(base.words(*rows, traditional=traditional)))
        self.assertIsNone(screen.refill_used(base.words(("商店 1/3", 960, 400))))

    def test_costume_the_bought_ones_do_not_work_for(self):
        for note, name, traditional in (
            (NOTE, "夜色流影兔女郎 艾尼尔", False),
            (NOTE_TW, "夜色流影兔女郎 艾尼爾", True),
        ):
            text = screen.joined(base.words((note.format(name), 960, 634), traditional=traditional))
            self.assertTrue(screen.named_in("夜色流影兔女郎艾尼尔", text))
            self.assertFalse(screen.named_in("新进员工内布利斯", text))


@unittest.skipIf(base.ONNXPaddleOcr is None, "onnxocr not installed")
class RealReadTest(unittest.TestCase):
    def view(self, picture):
        task = object.__new__(GluTalkTask)
        task.capture_frame = lambda: picture
        task._reference_boxes = lambda picture, roi, _name: base.read(picture, roi)
        return task._refill_view()

    def test_the_whole_dialog_in_both_chinese_clients(self):
        for name, number, price in (
            (DIALOG, 3, 150),
            ("refill_choose1_cn", 1, 50),  # its 「1次」 came as 11次
            ("refill_choose1_tw", 1, 50),
        ):
            with self.subTest(name):
                view = self.view(base.frame(name))
                self.assertEqual(
                    (0, 3, number, price), (view.used, view.limit, view.number, view.price)
                )
                self.assertEqual((36396, 117555), (view.coins, view.diamonds))
                self.assertAlmostEqual(1070, view.button[0], delta=4)
                self.assertAlmostEqual(724, view.button[1], delta=4)

    def test_the_other_way_round(self):
        view = self.view(swapped())
        self.assertAlmostEqual(850, view.button[0], delta=4)
        self.assertEqual(150, view.price)

    def test_the_costume_in_both_chinese_clients(self):
        for name, costume, other in (
            ("refill_choose1_cn", "夜色流影兔女郎艾尼尔", "战地医疗兵格兰希特"),
            ("refill_choose1_tw", "酷魅兔女郎艾尼尔", "战地医疗兵格兰希特"),
        ):
            with self.subTest(name):
                note = screen.joined(base.read(base.frame(name), screen.REFILL_NOTE_ROI))
                self.assertTrue(screen.named_in(costume, note), note)
                self.assertFalse(screen.named_in(other, note), note)


class RefillGame(base.Game):
    """0 相遇 left and 「＋」 works.  ``picture_of_dialog``: how it looks."""

    def __init__(self, clock, episodes=3, used=0, coins=36396, dialog=None):
        super().__init__(clock, left=0, episodes=episodes, cg_at=99)
        self.used, self.coins, self.diamonds, self.number = used, coins, 117555, 3
        self.dialog = base.frame(DIALOG) if dialog is None else dialog
        self.refill, self.traditional = False, False
        self.excluded = "全新角色"
        self.after_press = ""  # what the press does instead of buying
        self.paid = []

    def picture(self):
        if self.refill == "unknown":
            return cv2.convertScaleAbs(self.dialog, alpha=0.2)
        if self.refill:
            return self.dialog
        return super().picture()

    def click(self, x, y):
        if not self.refill:
            if self.window and not self.over and abs(x - 1449) <= 14 and abs(y - 274) <= 14:
                self.clicks.append((x, y))
                self.refill, self.number = True, 3
                return
            super().click(x, y)
            return
        self.clicks.append((x, y))
        if self.refill == "unknown":
            return
        if abs(x - 1184) <= 14 and abs(y - 336) <= 14:
            self.refill = False
        elif abs(x - 804) <= 40 and abs(y - 552) <= 20:
            self.number = 1
        elif 702 <= y <= 747:
            # The real picture under the press says what is paid with.
            side = LEFT if x < 960 else RIGHT
            bx, by, w, h = side
            crop = cv2.cvtColor(self.dialog[by : by + h, bx : bx + w], cv2.COLOR_BGR2HSV)
            self.press_button(screen.money_kind(crop))

    def press_button(self, kind):
        self.paid.append((kind, self.number))
        if self.after_press == "nothing":
            return
        if self.after_press == "unknown":
            self.refill = "unknown"
            return
        if self.after_press == "diamonds":
            self.diamonds -= 100
        else:
            self.coins -= 50 * self.number
        self.used += self.number
        self.left += self.number
        self.refill = self.after_press == "stays"

    def key(self, code):
        if self.refill and code == 0x1B:
            self.keys.append(code)
            self.refill = False
            return True
        return super().key(code)

    def words(self, name):
        """What the dialog says at the part called ``name``; None: read it."""
        if self.refill is not True:
            return None
        head = (
            ("補充今日相遇次數", f"每日補充次數 {self.used}/3")
            if self.traditional
            else ("今日相遇次数补充", f"每日补充次数 {self.used}／3")
        )
        said = {
            "今日相遇次数补充": head,
            "补充数量": (f"{self.number}次",),
            "装饰币价格": (str(50 * self.number),),
            "钻石价格": (str(100 * self.number),),
            "装饰币余额": (f"{self.coins:,}",),
            "钻石余额": (f"{self.diamonds:,}",),
            "补充次数说明": ((NOTE_TW if self.traditional else NOTE).format(self.excluded),),
        }.get(name)
        if said is None:
            return None
        return base.words(
            *((text, 960, 366 + 34 * at) for at, text in enumerate(said)),
            traditional=self.traditional,
        )


@unittest.skipIf(base.ONNXPaddleOcr is None, "onnxocr not installed")
class RefillFlowTest(unittest.TestCase):
    FORBIDDEN = ((1660, 1002), (1330, 709))
    setUp = base.FlowTest.setUp
    run_task = base.FlowTest.run_task

    def task(self, game):
        task = base.FlowTest.task(self, game)
        task.config = self.config
        plain = task._reference_boxes

        def boxes(picture, roi, name):
            said = game.words(name)
            return plain(picture, roi, name) if said is None else said

        task._reference_boxes = boxes
        task._region_thumbs = lambda frame, _rois: frame
        task._thumbs_changed = lambda _before, _after: False
        return task

    def play(self, game, on=True, count="3"):
        self.config = {refill.REFILL_ON_KEY: on, refill.REFILL_COUNT_KEY: count}
        task, result = self.run_task(game)
        for kind, number in game.paid:
            self.assertEqual((screen.COIN, 1), (kind, number))
        return task, result

    def test_three_are_bought_with_coins_and_talked(self):
        for traditional in (False, True):
            for picture in (None, swapped()):
                with self.subTest(traditional=traditional, swapped=picture is not None):
                    game = RefillGame(self.clock, episodes=5, dialog=picture)
                    game.traditional = traditional
                    task, result = self.play(game)
                    self.assertTrue(result, task.logs)
                    self.assertEqual(
                        (3, 3, 36396 - 150, 117555),
                        (game.used, game.events, game.coins, game.diamonds),
                    )
                    self.assertIn("用装饰币补充 3 次", task.info["格鲁Talk结果"])

    def test_only_as_many_as_chosen_a_day(self):
        for count, used, bought in (
            ("1", 0, 1),
            ("2", 0, 2),
            ("2", 1, 1),
            ("2", 2, 0),
            ("3", 3, 0),
        ):
            with self.subTest(count=count, used=used):
                game = RefillGame(self.clock, episodes=5, used=used)
                task, result = self.play(game, count=count)
                self.assertTrue(result, task.logs)
                self.assertEqual((bought, bought), (len(game.paid), game.events))

    def test_switched_off_never_opens_it(self):
        game = RefillGame(self.clock)
        task, result = self.play(game, on=False)
        self.assertTrue(result, task.logs)
        self.assertNotIn((1449, 274), game.clicks)

    def test_one_bought_stays_open_after_the_purchase(self):
        game = RefillGame(self.clock, episodes=5)
        game.after_press = "stays"
        task, result = self.play(game, count="2")
        self.assertTrue(result, task.logs)
        self.assertEqual((2, 2), (len(game.paid), game.events))

    def test_unclear_buttons_are_not_pressed(self):
        for name, picture in (
            ("钻石", two_the_same(screen.DIAMOND)),
            ("装饰币", two_the_same(screen.COIN)),
            ("grey", grey_buttons()),
        ):
            with self.subTest(name):
                game = RefillGame(self.clock, dialog=picture)
                task, result = self.play(game)
                self.assertTrue(result, task.logs)
                self.assertEqual([], game.paid)
                self.assertFalse(
                    [p for p in game.clicks if 690 <= p[1] <= 760 and 730 <= p[0] <= 1190]
                )
                self.assertTrue([note for note in self.notes if "未能核实" in note])
                self.notes.clear()

    def test_buttons_that_change_places_between_two_looks_are_not_pressed(self):
        game = RefillGame(self.clock)
        pictures = [game.dialog, swapped()]
        look = game.picture

        def picture():
            if game.refill is True:
                pictures.reverse()
                game.dialog = pictures[0]
            return look()

        game.picture = picture
        task, result = self.play(game)
        self.assertTrue(result, task.logs)
        self.assertEqual([], game.paid)

    def test_not_enough_coins(self):
        game = RefillGame(self.clock, coins=49)
        task, result = self.play(game)
        self.assertTrue(result, task.logs)
        self.assertEqual([], game.paid)
        self.assertTrue([note for note in self.notes if "装饰币不足" in note])

    def test_only_the_new_costume_is_left(self):
        game = RefillGame(self.clock)
        game.excluded = "酷魅兔女郎 艾尼尔"
        task, result = self.play(game)
        self.assertTrue(result, task.logs)
        self.assertEqual([], game.paid)
        self.assertTrue([note for note in self.notes if "不适用" in note])

    def test_everybody_finished_does_not_open_it(self):
        game = RefillGame(self.clock, episodes=0)
        with mock.patch.object(screen, "half_way_rows", lambda _frame: []):
            task, result = self.play(game)
        self.assertTrue(result, task.logs)
        self.assertNotIn((1449, 274), game.clicks)
        self.assertTrue([note for note in self.notes if "没有可用" in note])

    def test_diamonds_that_fell_stop_everything(self):
        game = RefillGame(self.clock, episodes=5)
        game.after_press = "diamonds"
        task, result = self.play(game)
        self.assertFalse(result)
        self.assertEqual((1, 0), (len(game.paid), game.events))
        self.assertIn("钻石从 117555 变成 117455", task.info["状态"])

    def test_a_press_that_buys_nothing_is_not_repeated(self):
        for what in ("nothing", "unknown"):
            with self.subTest(what):
                game = RefillGame(self.clock)
                game.after_press = what
                task, result = self.play(game)
                self.assertFalse(result, task.logs)
                self.assertTrue(task._no_redo_why)
                self.assertEqual(1, len(game.paid))
                self.assertEqual(0, game.events)

    def test_digit_zero_with_a_positive_or_unknown_header_cannot_open_refill(self):
        for value in ("今日剩余相遇|3", "今日剩余相遇|0+1", "0", ""):
            with self.subTest(value=value):
                game = RefillGame(self.clock)
                previous = game.words
                game.words = lambda name: (
                    base.words((value, 1345, 272)) if name == "今日剩余相遇" else previous(name)
                )
                self.play(game)
                self.assertNotIn(screen.REFILL_POINT, game.clicks)
                self.assertEqual([], game.paid)

    def test_bad_price_limit_note_or_balance_never_authorizes_a_press(self):
        for label, texts in (
            ("装饰币价格", ["500"]),
            ("装饰币价格", ["50", "50"]),
            ("装饰币价格", ["￥50"]),
            ("钻石价格", ["50"]),
            ("装饰币余额", ["0"]),
            ("钻石余额", []),
            ("补充次数说明", []),
            ("补充次数说明", ["是否使用钻石购买相遇次数？"]),
            ("今日相遇次数补充", ["今日相遇次数补充", "每日补充次数0/5"]),
            ("补充数量", ["3次"]),
        ):
            with self.subTest(label=label, texts=texts):
                game = RefillGame(self.clock)
                previous = game.words

                def words(name):
                    if game.refill and name == label:
                        return base.words(*((text, 960, 612) for text in texts))
                    return previous(name)

                game.words = words
                self.play(game)
                self.assertEqual([], game.paid)

    def test_raw_prices_and_decimals_are_not_amounts(self):
        for raw in ("￥50", "50.00", "5,0", "钻石50", "80", "50+50"):
            with self.subTest(raw=raw):
                box = base.words(("50", 970, 710))[0]
                box.game_raw = raw
                self.assertIsNone(screen.whole_number([box]))

    def test_second_picture_with_a_different_count_or_revocation_blocks_payment(self):
        for change in ("limit", "off", "used", "price", "balance"):
            with self.subTest(change=change):
                game = RefillGame(self.clock)
                previous = game.words
                reads = []

                def words(name):
                    if game.refill and name == "钻石余额":
                        reads.append(name)
                        if len(reads) == 1:
                            if change == "off":
                                self.config[refill.REFILL_ON_KEY] = False
                            if change == "limit":
                                self.config[refill.REFILL_COUNT_KEY] = "2"
                            if change == "used":
                                game.used = 3
                            if change == "balance":
                                game.coins -= 1
                    if len(reads) == 1 and name == "装饰币价格" and change == "price":
                        return base.words(("500", 1000, 700))
                    return previous(name)

                game.words = words
                self.play(game)
                self.assertEqual([], game.paid)

    def test_unconfirmed_balance_or_wrong_count_never_buys_again(self):
        for change in ("coins", "diamonds", "used"):
            with self.subTest(change=change):
                game = RefillGame(self.clock)
                previous = game.press_button

                def press(kind):
                    previous(kind)
                    setattr(game, change, getattr(game, change) + 1)

                game.press_button = press
                task, result = self.play(game)
                self.assertFalse(result, task.logs)
                self.assertTrue(task._no_redo_why)
                self.assertEqual(1, len(game.paid))
                self.assertEqual(0, game.events)

    def test_displayed_old_day_stops_before_plus(self):
        game = RefillGame(self.clock)
        with mock.patch.object(refill.game_day_login, "on_old_day", return_value=True):
            self.play(game)
        self.assertNotIn(screen.REFILL_POINT, game.clicks)
        self.assertEqual([], game.paid)

    def test_unread_contact_cannot_authorize_payment(self):
        game = RefillGame(self.clock)
        with mock.patch.object(GluTalkTask, "_half_way_names", return_value=["y556", "15", ""]):
            self.play(game)
        self.assertNotIn(screen.REFILL_POINT, game.clicks)
        self.assertEqual([], game.paid)

    def test_a_dialog_that_cannot_be_read_is_closed(self):
        game = RefillGame(self.clock)
        plain = game.words
        game.words = lambda name: [] if plain(name) is not None else None
        task, result = self.play(game)
        self.assertTrue(result, task.logs)
        self.assertEqual([], game.paid)


class SettingsTest(unittest.TestCase):
    def test_off_by_default_and_three_a_day(self):
        task = object.__new__(GluTalkTask)
        task.config = {}
        self.assertEqual(0, task._refill_wanted())
        for value, wanted in (("1", 1), ("3", 3), ("9", 0), (None, 0)):
            task.config = {refill.REFILL_ON_KEY: True, refill.REFILL_COUNT_KEY: value}
            self.assertEqual(wanted, task._refill_wanted())
        task.config = {refill.REFILL_ON_KEY: True}
        self.assertEqual(0, task._refill_wanted())

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.current = self.enterContext(
            mock.patch.object(accounts, "current_id", return_value="1")
        )
        self.broken = self.enterContext(mock.patch.object(accounts, "unreadable", return_value=""))
        self.enterContext(mock.patch.object(refill.GluTalkConfig, "config_folder", str(self.root)))
        self.task = GluTalkTask(SimpleNamespace(scene=None), SimpleNamespace())
        self.task.load_config()
        self.config = self.task.config

    def test_form_keeps_bool_and_limit_in_separate_account_files(self):
        app = QApplication.instance() or QApplication([])
        form = ConfigForm(self.task)
        self.addCleanup(form.close)
        app.processEvents()
        _, toggle, _ = form._rows[refill.REFILL_ON_KEY]
        _, control, _ = form._rows[refill.REFILL_COUNT_KEY]
        self.assertFalse(toggle.isChecked())
        self.assertTrue(control.isHidden())
        toggle.click()
        self.assertFalse(control.isHidden())
        self.assertEqual(3, self.task._refill_wanted())
        self.current.return_value = "2"
        self.assertEqual(0, self.task._refill_wanted())
        form.sync()
        self.assertFalse(toggle.isChecked())
        toggle.click()
        form._set(refill.REFILL_COUNT_KEY, "1")
        self.assertEqual(1, self.task._refill_wanted())
        self.current.return_value = "1"
        form.sync()
        self.assertTrue(toggle.isChecked())
        self.assertEqual(3, self.task._refill_wanted())
        form.reset()
        self.assertEqual(0, self.task._refill_wanted())
        self.current.return_value = "2"
        self.assertEqual(1, self.task._refill_wanted())

    def test_revoking_or_resetting_during_daily_run_updates_the_saved_account(self):
        app = QApplication.instance() or QApplication([])
        form = ConfigForm(self.task)
        self.addCleanup(form.close)
        app.processEvents()
        toggle = form._rows[refill.REFILL_ON_KEY][1]
        for account in ("1", "2"):
            with self.subTest(account=account):
                self.current.return_value = account
                form.sync()
                toggle.click()
                self.task._start_refills()
                self.assertEqual(3, self.task._refill_limit)
                overlay = {"仅执行未完成": True}
                self.task.config = ChainMap(overlay, self.config)
                toggle.click()
                self.assertFalse(toggle.isChecked())
                self.assertEqual(0, self.task._refill_wanted())
                toggle.click()
                form._set(refill.REFILL_COUNT_KEY, "1")
                self.assertEqual(1, self.task._refill_wanted())
                form.reset()
                self.assertEqual(0, self.task._refill_wanted())
                self.assertFalse(self.task.account_only_keys.intersection(overlay))
                self.task.config = self.config
                self.assertFalse(self.config[refill.REFILL_ON_KEY])

    def test_write_failure_never_shows_a_successful_revoke_or_allows_local_spending(self):
        from src.tasks import task_config

        app = QApplication.instance() or QApplication([])
        form = ConfigForm(self.task)
        self.addCleanup(form.close)
        app.processEvents()
        toggle = form._rows[refill.REFILL_ON_KEY][1]
        self.current.return_value = "2"
        form.sync()
        toggle.click()
        self.assertEqual(3, self.task._refill_wanted())
        with mock.patch.object(task_config.framework, "write_json_file", side_effect=OSError):
            toggle.click()
            toggle.click()
        self.assertTrue(toggle.isChecked())
        self.assertFalse(form.account_warning.isHidden())
        self.assertEqual(0, self.task._refill_wanted())
        self.current.return_value = "1"
        form.sync()
        self.assertTrue(form.account_warning.isHidden())
        self.assertFalse(toggle.isChecked())
        self.current.return_value = "2"
        form.sync()
        self.assertFalse(form.account_warning.isHidden())
        self.assertEqual(0, self.task._refill_wanted())

    def test_stale_account_click_and_delayed_start_do_not_authorize(self):
        self.assertFalse(self.config[refill.REFILL_ON_KEY])
        self.current.return_value = "2"
        self.config[refill.REFILL_ON_KEY] = True
        self.assertFalse(self.config[refill.REFILL_ON_KEY])
        self.assertEqual(0, self.task._refill_wanted())
        self.task.config = ChainMap(
            {refill.REFILL_ON_KEY: True, refill.REFILL_COUNT_KEY: "3"}, self.config
        )
        self.assertEqual(0, self.task._refill_wanted())

    def test_invalid_settings_disable_refill_at_load(self):
        for enabled, count in ((True, "4"), (True, 0), (True, None), ("true", "3"), (1, "3")):
            with self.subTest(enabled=enabled, count=count):
                path = Path(self.config.config_file)
                path.write_text(
                    json.dumps(
                        {
                            refill.REFILL_ON_KEY: enabled,
                            refill.REFILL_COUNT_KEY: count,
                        }
                    ),
                    encoding="utf-8",
                )
                self.task.load_config()
                self.assertFalse(self.task.config[refill.REFILL_ON_KEY])
                self.assertEqual(0, self.task._refill_wanted())

    def test_unreadable_or_failed_reload_cannot_use_saved_authorization(self):
        self.config[refill.REFILL_ON_KEY] = True
        self.assertEqual(3, self.task._refill_wanted())
        self.config.clone_reload_failed = True
        self.assertEqual(0, self.task._refill_wanted())
        self.config.clone_reload_failed = False
        self.broken.return_value = accounts.BUSY
        self.assertEqual(0, self.task._refill_wanted())
        self.broken.return_value = ""
        with mock.patch.object(refill, "read_settings", side_effect=OSError):
            self.assertEqual(0, self.task._refill_wanted())

    def test_last_moment_revocation_switch_and_timeout_stop_before_click(self):
        for change in ("revoked", "switched", "elapsed", "new_day"):
            with self.subTest(change=change):
                self.current.return_value = "1"
                self.task.info_set = mock.Mock()
                self.task.config[refill.REFILL_ON_KEY] = True
                self.task._start_refills()
                self.task._pending_refill = refill.monotonic()
                clicked = mock.Mock()

                def waiting(func, *_args):
                    if change == "switched":
                        self.current.return_value = "2"
                    elif change == "revoked":
                        self.task.config[refill.REFILL_ON_KEY] = False
                    elif change == "new_day":
                        self.task._refill_day -= 86400
                    return func()

                if change == "elapsed":
                    self.task._pending_refill -= 10
                with (
                    mock.patch.object(BaseBD2Task, "operate", side_effect=waiting),
                    mock.patch.object(refill.game_day_login, "on_old_day", return_value=False),
                    self.assertRaises((TaskDisabledException, refill.RefillStopped)),
                ):
                    self.task.operate(clicked)
                clicked.assert_not_called()

    def test_only_the_live_run_can_submit_after_waiting_for_input(self):
        self.task.info_set = mock.Mock()
        self.task.config[refill.REFILL_ON_KEY] = True
        for change in ("live", "disabled", "cancelled", "new_run", "new_runner", "ended"):
            with self.subTest(change=change):
                # 批任务正在运行时，子任务自己的开关和旧登录请求都不代表本轮状态。
                self.task._enabled = False
                self.task._login_run = Run("1", cancelled=True)
                runner = SimpleNamespace(_enabled=True, _login_run=Run("1"))
                self.task._executor.current_task = runner
                self.task._start_refills()
                self.task._pending_refill = refill.monotonic()
                click = mock.Mock()

                def acquired(func, *_args):
                    if change == "disabled":
                        runner._enabled = False
                    elif change == "cancelled":
                        runner._login_run.cancelled = True
                    elif change == "new_run":
                        runner._login_run = Run("1")
                    elif change == "new_runner":
                        self.task._executor.current_task = SimpleNamespace(**vars(runner))
                    elif change == "ended":
                        self.task._executor.current_task = None
                    return func()

                with (
                    mock.patch.object(BaseBD2Task, "operate", side_effect=acquired),
                    mock.patch.object(refill.game_day_login, "on_old_day", return_value=False),
                ):
                    if change == "live":
                        self.task.operate(click)
                        click.assert_called_once()
                    else:
                        with self.assertRaises(TaskDisabledException):
                            self.task.operate(click)
                        click.assert_not_called()


if __name__ == "__main__":
    unittest.main()
