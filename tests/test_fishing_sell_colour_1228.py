"""真实背包画面和偏色回放。授权、颜色和贝壳数量任一明确否决都不能出售。"""

import unittest
from unittest import mock

import cv2
import numpy as np

import src.tasks.FishingTask as task_file
from src.tasks.fishing import scene
from tests.test_fishing_task import FIXTURES, GRID_XY, Clock, FakeGame, fake_task


def _full(name):
    frame = np.full((1080, 1920, 3), 235, np.uint8)
    crop = cv2.imread(str(FIXTURES / "bag" / name))
    x, y = GRID_XY
    frame[y : y + crop.shape[0], x : x + crop.shape[1]] = crop
    return frame


def _table(change):
    return np.clip(change(np.arange(256, dtype=np.float32)), 0, 255).astype(np.uint8)


def _lut(change):
    table = _table(change)
    return lambda frame: cv2.LUT(frame, table)


def _warm(blue, green):
    tables = np.dstack(
        [_table(lambda v: v * blue), _table(lambda v: v * green), _table(lambda v: v)]
    )
    return lambda frame: cv2.LUT(frame, tables)


def _pale(frame):
    grey = cv2.cvtColor(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    return cv2.addWeighted(frame, 0.6, grey, 0.4, 0)


COLOURS = {
    "as it is": lambda frame: frame,
    "bright": _lut(lambda v: v * 1.2 + 10),
    "dim": _lut(lambda v: v * 0.7),
    "grey veil": _lut(lambda v: v * 0.62 + 45),
    "washed out": _lut(lambda v: 255 * (v / 255) ** 0.6),
    "gamma": _lut(lambda v: 255 * (v / 255) ** 1.5),
    "warm": _warm(0.7, 0.92),
    "very warm": _warm(0.5, 0.8),
    "pale": _pale,
}
# The colours alone refuse every fish in these (what the player's words fit).
REFUSED_BEFORE = ("grey veil", "washed out", "very warm", "pale")

# Real bags with one kind on screen, before and after 全选.
BAGS = (
    ("grid_normal.jpg", "normal", False),
    ("grid_normal_picked.jpg", "normal", True),
    ("grid_rare.jpg", "rare", False),
    ("grid_rare_live.webp", "rare", False),
    ("grid_rare_live_picked.webp", "rare", True),
)
SIZES = ((1920, 1080), (1280, 720))


class CountedShellsTest(unittest.TestCase):
    def test_counts_never_promote_unknown_cells_to_a_different_kind(self):
        for name, kind, picked in BAGS:
            bag = _full(name)
            for size in SIZES:
                small = cv2.resize(bag, size, interpolation=cv2.INTER_AREA)
                for colour, change in COLOURS.items():
                    with self.subTest(bag=name, size=size, colour=colour):
                        frame = change(small)
                        counted = scene.bag_cells_counted(frame)
                        self.assertFalse(scene.others_picked(counted, kind), counted)
                        # grid_normal 右上方的筛选菜单挡住前两行的最后六个格子。
                        # grid_rare 仅有 33 条，图像右下空白处有压缩噪声。
                        visible = {"grid_normal.jpg": 64, "grid_rare.jpg": 33}.get(name, 70)
                        self.assertEqual(visible, counted.count(kind), counted)
                        if "unknown" in counted:
                            self.assertIn(name, {"grid_normal.jpg", "grid_rare.jpg"})

    def test_the_colours_alone_refused_them(self):
        bag = _full("grid_normal.jpg")
        for colour in REFUSED_BEFORE:
            with self.subTest(colour=colour):
                self.assertFalse(scene.only_kind(scene.bag_cells(COLOURS[colour](bag)), "normal"))

    def test_a_mixed_or_empty_bag_is_no_kind(self):
        # 筛选 全体: 9 传说 (8 locked MAX 美人鱼), 7 稀有 and the 一般.
        for name in ("grid_all.jpg", "grid_all_picked.jpg", "grid_empty.jpg"):
            bag = _full(name)
            for colour, change in COLOURS.items():
                with self.subTest(bag=name, colour=colour):
                    kinds = set(scene.bag_cells_counted(change(bag))) - {"empty", "unknown"}
                    # The locked 传说 can be hard to tell under 全选's wash.
                    self.assertTrue(
                        {"normal", "rare"} <= kinds if "all" in name else not kinds, kinds
                    )

    def test_no_fish_is_taken_for_another_kind(self):
        true = scene.bag_cells(_full("grid_all.jpg"))
        for colour, change in COLOURS.items():
            with self.subTest(colour=colour):
                counted = scene.bag_cells_counted(change(_full("grid_all.jpg")))
                wrong = [(a, b) for a, b in zip(true, counted) if a != b and b != "unknown"]
                self.assertEqual([], wrong)

    def test_only_the_visible_unselected_cells_may_ignore_an_obscured_empty_slot(self):
        frame = _full("grid_normal.jpg")
        colours = scene.bag_cells(frame)
        self.assertEqual("empty", colours[7])
        self.assertEqual("unknown", scene.bag_cells_counted(frame)[7])
        self.assertEqual(colours, scene.checked_shells(frame, "normal", colours))
        self.assertIsNone(scene.checked_shells(frame, "normal", colours, picked=True))

    def test_disagreement_or_an_unread_cell_always_blocks_the_sale(self):
        for last_count, last_colour in (
            ("unknown", "normal"),
            ("normal", "rare"),
            ("rare", "unknown"),
            ("legend", "normal"),
            ("empty", "unknown"),
            ("empty", "normal"),
            ("normal", "legend"),
        ):
            with self.subTest(count=last_count, colour=last_colour):
                counted = ["normal"] * 20 + [last_count]
                with mock.patch.object(scene, "bag_cells_counted", return_value=counted):
                    colours = ["normal"] * 20 + [last_colour]
                    self.assertIsNone(scene.checked_shells(None, "normal", colours))


BAG_FRAMES = {name.rsplit(".", 1)[0]: _full(name) for name, _kind, _picked in BAGS}


class ShiftedGame(FakeGame):
    """The real bags in a picture with its colours changed."""

    def __init__(self, clock, colour="as it is", **kw):
        super().__init__(clock, **kw)
        self.colour = COLOURS[colour]

    def _bag_shot(self):
        name = {"normal": "grid_normal", "rare": "grid_rare_live"}.get(self.filter)
        frame = super()._bag_shot()
        if name and self.on_screen():
            toggle = frame[985:1025, 1500:1640].copy()
            picked = self.state == "select" and self.toggle_on
            frame = BAG_FRAMES[name + ("_picked" if picked else "")].copy()
            if self.state == "select":
                frame[985:1025, 1500:1640] = toggle
        return self.colour(frame)


class SellRunTest(unittest.TestCase):
    def run_sale(self, prepare=None, **kw):
        clock = Clock()
        game = ShiftedGame(clock, bag_full_after=1, **kw)
        task = fake_task(game, clock, count=2, home=False, **{task_file.SELL_RARE_KEY: True})
        lines = []
        task.log_info = task.log_warning = lambda line, *_a, **_k: lines.append(line)
        if prepare:
            prepare(task, game)
        with mock.patch.object(task_file, "monotonic", clock):
            ok = task.run()
        return ok, task, game, lines

    def test_a_sale_requires_agreement_before_and_after_selection(self):
        for colour in ("as it is", "bright", "dim", "warm"):
            with self.subTest(colour=colour):
                ok, task, game, lines = self.run_sale(colour=colour, rare=4)
                self.assertTrue(ok, task.info.get("状态"))
                self.assertEqual(["normal", "rare"], game.sold_kinds)
                self.assertEqual(0, task.recoveries)
                self.assertFalse([line for line in lines if "再试一次" in line])
                self.assertEqual(0, game.legend_sold)

    def test_obscured_cells_and_strong_colour_conflicts_stop_before_selection(self):
        for colour in ("grey veil", "washed out", "pale", "very warm"):
            with self.subTest(colour=colour):
                ok, task, game, _lines = self.run_sale(colour=colour, rare=4)
                self.assertFalse(ok)
                self.assertEqual([], game.sold_kinds)
                self.assertIn("已取消出售", task.info["状态"])
                self.assertEqual(0, task.recoveries)

    def test_rare_read_as_legend_under_the_selection_overlay_stays_in_the_bag(self):
        for colour in ("grey veil", "washed out", "gamma", "pale"):
            with self.subTest(colour=colour):
                ok, task, game, _lines = self.run_sale(colour=colour, rare=4, unlocked=0)
                self.assertFalse(ok)
                self.assertEqual([], game.sold_kinds)
                self.assertIn("传说", task.info["状态"])
                self.assertEqual(0, task.recoveries)

    def test_ambiguous_second_sale_is_not_reported_as_success(self):
        ok, task, game, _lines = self.run_sale(colour="gamma", rare=4)
        self.assertFalse(ok)
        self.assertEqual(["normal"], game.sold_kinds)
        self.assertEqual(4, game.rare)
        self.assertEqual(0, task.recoveries)

    def test_a_clear_colour_never_overrides_another_counted_kind(self):
        with mock.patch.object(scene, "bag_cells_counted", return_value=["rare"] * 70):
            ok, task, game, _lines = self.run_sale()
        self.assertFalse(ok)
        self.assertEqual([], game.sold_kinds)
        self.assertEqual(0, task.recoveries)

    def test_empty_selection_frame_cannot_authorize_a_sale(self):
        original = scene.bag_cells

        def read(frame, picked=False, high=None):
            return ["empty"] * 70 if picked else original(frame, picked, high)

        with (
            mock.patch.object(scene, "bag_cells", side_effect=read),
            mock.patch.object(
                scene, "bag_cells_counted", side_effect=[["normal"] * 70, ["empty"] * 70]
            ),
        ):
            ok, task, game, _lines = self.run_sale()
        self.assertFalse(ok)
        self.assertEqual([], game.sold_kinds)
        self.assertEqual(0, task.recoveries)

    def test_no_retry_when_the_selection_or_final_press_gets_no_response(self):
        for stage in ("bag", "select", "sell_confirm"):
            with self.subTest(stage=stage):
                presses = []

                def block(task, game):
                    original = task._click_reference

                    def click(x, y, **kwargs):
                        if game.state == stage and (
                            stage == "sell_confirm"
                            or (x, y) == scene.SELECT_OK_POINT
                            or stage == "bag" and abs(x - 1682) < 30 and abs(y - 1004) < 30
                        ):
                            presses.append((x, y))
                            return
                        original(x, y, **kwargs)

                    task._click_reference = click

                ok, task, game, _lines = self.run_sale(block)
                self.assertFalse(ok)
                self.assertEqual([], game.sold_kinds)
                self.assertEqual(1, len(presses))
                self.assertEqual(0, task.recoveries)
                self.assertIn("不会重复提交", task.info["状态"])

    def test_select_all_left_on_from_before(self):
        def left_on(task, game):
            game.toggle_on = True
            original = task._click_reference

            def click(x, y, **kwargs):
                if game.state == "select":
                    self.assertNotEqual(scene.SELECT_ALL_POINT, (x, y))
                original(x, y, **kwargs)

            task._click_reference = click

        for colour in ("as it is", "bright", "warm"):
            with self.subTest(colour=colour):
                ok, task, game, _lines = self.run_sale(left_on, colour=colour)
                self.assertTrue(ok, task.info.get("状态"))
                self.assertEqual(["normal"], game.sold_kinds)
                self.assertEqual(0, task.recoveries)
