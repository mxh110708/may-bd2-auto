"""魂之盘's missions: the red mark in the lobby, the page, and taking them all
(Leo's 简中 pictures, 2026-12-27)."""

import unittest
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

from src.tasks import SoulWagerTask as module
from src.tasks.soul_wager import missions, token_shop
from src.tasks.SoulWagerTask import SoulWagerTask
from src.utils.press_confirm import press_and_confirm

FIXTURES = Path(__file__).parent / "fixtures" / "soul_wager"


def picture(name):
    return cv2.imread(str(FIXTURES / name))


class LookTest(unittest.TestCase):
    def test_the_red_mark_on_the_clipboard(self):
        self.assertTrue(missions.badge_lit(picture("lobby_mission_badge_cn.jpg")))
        self.assertTrue(missions.badge_lit(picture("lobby_board1_cleared_cn.jpg")))
        for name in ("lobby_board1_open_cn.jpg", "lobby_board2_locked_cn.jpg"):
            self.assertFalse(missions.badge_lit(picture(name)), name)

    def test_five_lines_wait_on_the_page_and_none_elsewhere(self):
        self.assertEqual(5, missions.waiting(picture("missions_claimable_cn.jpg")))
        self.assertEqual(0, missions.waiting(picture("lobby_mission_badge_cn.jpg")))

    def test_the_pages_after_taking_wait_for_nothing(self):
        for name in ("missions_taken_cn.jpg", "missions_taken_tw.jpg", "missions_reward_cn.jpg"):
            self.assertEqual(0, missions.waiting(picture(name)), name)

    def test_the_reward_layer_by_its_words(self):
        layer = [SimpleNamespace(name="REWARD"), SimpleNamespace(name="获得1种")]
        self.assertTrue(missions.reward_up(layer))
        self.assertTrue(missions.reward_up([SimpleNamespace(name="点击画面即可返回。")]))
        self.assertFalse(missions.reward_up([SimpleNamespace(name="挑战魂之盘战斗1/1")]))

    def test_a_line_taken_is_not_counted(self):
        page = picture("missions_claimable_cn.jpg")
        y = missions.FIRST_ROW_Y + missions.ROW_PITCH
        page[y - 45 : y + 45, missions.ROW_X - 45 : missions.ROW_X + 45] = (40, 35, 30)
        self.assertEqual(4, missions.waiting(page))

    def test_requires_one_button_in_position(self):
        box = SimpleNamespace(name="全部获得", x=1600, y=990, width=120, height=30)
        self.assertEqual((1660, 1005), missions.all_point([box]))
        self.assertIsNone(missions.all_point([]))
        self.assertIsNone(missions.all_point([box, box]))
        self.assertIsNone(missions.all_point([word("全部获得", 1712, 1003)]))
        self.assertIsNone(missions.all_point([word("免费购买", 1662, 1003)]))

    def test_multiple_resolutions_and_blank_frames(self):
        for width in (1280, 1920, 2560, 3840):
            size = width, width * 9 // 16
            self.assertTrue(
                missions.badge_lit(cv2.resize(picture("lobby_mission_badge_cn.jpg"), size))
            )
            self.assertEqual(
                5, missions.waiting(cv2.resize(picture("missions_claimable_cn.jpg"), size))
            )
        self.assertFalse(missions.badge_lit(None))


def word(name, x, y, width=80, height=24):
    return SimpleNamespace(name=name, x=x - width / 2, y=y - height / 2, width=width, height=height)


def near(point, spot, reach=30):
    return abs(point[0] - spot[0]) <= reach and abs(point[1] - spot[1]) <= reach


class Game:
    """The lobby and the missions' page as frames, words and presses."""

    def __init__(self, lit=True, lines=5, popup=True):
        self.page, self.lit, self.lines, self.chips = "lobby", lit, lines, 0
        self.popup, self.with_popup, self.presses = False, popup, []

    def frame(self):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        if self.page == "lobby" and self.lit:
            x, y, w, h = missions.BADGE_ROI
            frame[y : y + h, x : x + w] = (40, 40, 230)
        if self.page == "missions" and not self.popup:
            for row in range(self.lines):
                y = missions.FIRST_ROW_Y + missions.ROW_PITCH * row
                cv2.circle(frame, (missions.ROW_X, y), 36, (170, 90, 255), 8)
        return frame

    def words(self):
        if self.page == "lobby":
            return []
        if self.popup:
            # The title is read through the layer, as in the game.
            return [word("任务", 315, 50), word("点击画面即可返回。", 952, 988, 200)]
        return [
            word("任务", 315, 50),
            word("挑战魂之盘战斗3/3", 970, 365),
            word(f"{self.chips:,}", 1777, 58),
            word("全部获得", 1662, 1003),
        ]

    def click(self, x, y, **_):
        point = (x, y)
        self.presses.append(point)
        if self.page == "lobby":
            if near(point, missions.ICON_POINT):
                self.page = "missions"
        elif self.popup:
            self.popup = False
        elif near(point, missions.ALL_POINT) and self.lines:
            self.chips, self.lines, self.popup = self.chips + 1000 * self.lines, 0, self.with_popup
        elif near(point, missions.BACK_POINT):
            self.page, self.lit = "lobby", bool(self.lines)


class TakeTest(unittest.TestCase):
    def task(self, game):
        clock = [0.0]
        task = object.__new__(SoulWagerTask)
        task.config = {}
        task.logged = []
        task.sleep = lambda seconds=0: clock.__setitem__(0, clock[0] + seconds)
        task.info_set = lambda *_: None
        task.log_info = task.logged.append
        task._save_flow_diagnostic = task.logged.append
        task.capture_frame = game.frame
        task._reference_boxes = lambda _frame, roi, _name: [
            box
            for box in game.words()
            if roi[0] <= box.x + box.width / 2 <= roi[0] + roi[2]
            and roi[1] <= box.y + box.height / 2 <= roi[1] + roi[3]
        ]

        def click(x, y, after_sleep=0.0):
            game.click(x, y)
            task.sleep(after_sleep)

        task._click_reference = click
        task._lobby = lambda: True if game.page == "lobby" else None
        task.press_and_confirm = lambda label, press, confirmed, **options: press_and_confirm(
            label, press, confirmed, sleep=task.sleep, log=task.logged.append, **options
        )
        return task

    def test_all_five_are_taken_and_it_comes_back(self):
        for popup in (True, False):
            with self.subTest(popup=popup):
                game = Game(popup=popup)
                words = self.task(game)._take_missions()
                self.assertEqual((5000, 0, "lobby"), (game.chips, game.lines, game.page))
                self.assertIn("5000", words)
                backs = [point for point in game.presses if near(point, missions.BACK_POINT)]
                self.assertEqual(1, len(backs))  # the layer is closed first, not by 「返回」

    def test_no_red_mark_no_press(self):
        game = Game(lit=False)
        self.assertEqual("", self.task(game)._take_missions())
        self.assertEqual([], game.presses)

    def test_a_mark_with_nothing_behind_it_presses_no_button(self):
        game = Game(lines=0)
        self.assertIn("暂无可领取", self.task(game)._take_missions())
        self.assertFalse(any(near(point, missions.ALL_POINT) for point in game.presses))
        self.assertEqual("lobby", game.page)

    def test_missing_button_never_uses_a_fixed_position(self):
        game = Game()
        original = game.words
        game.words = lambda: [box for box in original() if box.name != "全部获得"]
        self.assertIn("未能核实", self.task(game)._take_missions())
        self.assertEqual([missions.ICON_POINT, missions.BACK_POINT], game.presses)

    def test_traditional_ocr_and_no_unverified_dismissal(self):
        game = Game()
        game.page = "missions"
        game.words = lambda: [
            word("任務", 315, 50),
            word("死魂之盤挑戰戰鬥3/3", 970, 365),
            word("全部獲得", 1662, 1003),
        ]
        task = self.task(game)
        self.assertEqual(missions.ALL_POINT, task._mission_page().point)
        game.words = lambda: [word("任务", 315, 50), word("全部获得", 1662, 1003)]
        self.assertIsNone(task._mission_page(dismiss_reward=True))
        self.assertEqual([], game.presses)

    def test_taken_before_the_shop_so_it_can_be_spent(self):
        order = []
        task = object.__new__(SoulWagerTask)
        task.config = {module.SHOP_KEY: True, module.WARES_KEY: ["金币"]}
        task.info_set = lambda *_: None
        task._open_lobby = lambda: True
        task._play_boards = lambda cleared: True
        task._take_missions = lambda: order.append("missions") or "领了任务奖励 5000 筹码"
        task._exchange = lambda: order.append("shop") or "换了金币×10"
        task._go_home = lambda: True
        self.assertTrue(task.run_claim())
        self.assertEqual(["missions", "shop"], order)
        self.assertIn("金币", token_shop.names())
        order.clear()
        task.config[module.SHOP_KEY] = False
        self.assertTrue(task.run_claim())
        self.assertEqual(["missions"], order)
        task._play_boards = lambda cleared: False
        task._claim_fail = lambda *_: False
        order.clear()
        self.assertFalse(task.run_claim())
        self.assertEqual([], order)


if __name__ == "__main__":
    unittest.main()
