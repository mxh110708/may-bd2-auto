"""Slow PCs: a cue not seen yet gets 1-2 s more before it counts as absent.

Leo 2026-10-10 09:02-09:04Z, after a B站 player's 活动每日战斗 read its stage
page before the top bar drew: 「然后还有没有其他有可能像这位用户一样 电脑比较慢就会
导致的错误」「都可以适当加个1~2秒等看看」「但不要有已经判断到 又空等的情况」.

Each case is a screen that draws late.  The old code took the first empty
or dim read as final: it skipped and counted the daily as done, or sent an
item to auto-dismantle.  A cue that is read still ends the wait at once.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from src.tasks.map_trade.models import MatchResult
from src.utils.junk_gear import GearItem
from src.utils.press_confirm import press_and_confirm


class Clock:
    """A fake monotonic clock that the task's sleep moves forward."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds, *_args, **_kwargs):
        self.sleeps.append(seconds)
        self.now += seconds


def gear(equipped=False, locked=False):
    # A dismantlable SR is a 3★/4★ exclusive (猎人之弓, 3★ 莉兹内).
    return GearItem(
        name="猎人之弓", rarity="SR", equipped=equipped, locked=locked, enhanced=False,
        owner_line="☆莉兹内",
    )


class JunkDetailTest(unittest.TestCase):
    """烂装: 穿戴中 or the lock drawn late must not send an item to dismantle."""

    def _task(self, reads):
        from src.tasks.JunkGearTask import JunkGearTask

        task = object.__new__(JunkGearTask)
        task.config = {}
        task.info = {}
        task.info_set = lambda key, value: task.info.__setitem__(key, value)
        task.log_info = lambda *a, **k: None
        task.log_warning = lambda *a, **k: None
        task.clock = Clock()
        task.sleep = task.clock.sleep
        task._click_reference = lambda *a, **k: None
        # No frame: the detail ✕ is pressed at its usual place.
        task.capture_frame = lambda: None
        # The SR filter shows an unlocked, unworn SR item: it is opened.
        task._grid_rarity = lambda frame, cell: "SR"
        task._badged_cells = lambda: set()
        task._older_cell_kept = lambda *_a, **_k: ""
        task._wait_detail = lambda open_, timeout=0: True
        task.press_and_confirm = lambda label, do, confirmed, **k: do() or True
        reads = iter(reads)
        task.reads = 0

        def read():
            task.reads += 1
            return next(reads), "专用装备"

        task._read_detail = read
        return task

    def _classify(self, task):
        with mock.patch("src.tasks.JunkGearTask.grid_cell_locked", return_value=False):
            return task._classify_cells(
                [(0, 0)], {"猎人之弓": 3}, np.zeros((1080, 1920, 3)), grade="SR"
            )

    def test_equipped_tag_drawn_late_keeps_the_item(self):
        task = self._task([gear(), gear(equipped=True)])
        self.assertEqual([], self._classify(task))
        self.assertIn("穿戴中", task.info["SR 识别"])

    def test_lock_drawn_late_keeps_the_item(self):
        task = self._task([gear(), gear(locked=True)])
        self.assertEqual([], self._classify(task))

    def test_two_agreeing_reads_are_junk(self):
        task = self._task([gear(), gear()])
        self.assertEqual([(0, 0)], self._classify(task))

    def test_a_kept_item_is_read_once(self):
        task = self._task([gear(equipped=True)])
        self.assertEqual([], self._classify(task))
        self.assertEqual(1, task.reads)
        self.assertEqual([], task.clock.sleeps)


class JunkFilteredGridTest(unittest.TestCase):
    """烂装: the filtered grid drawn late must not count as an empty bag."""

    def test_items_drawn_after_an_empty_look_are_judged(self):
        from src.tasks.JunkGearTask import JunkGearTask

        task = object.__new__(JunkGearTask)
        task.config = {}
        task.info_set = lambda *a: None
        task.log_info = lambda *a, **k: None
        task.log_warning = lambda *a, **k: None
        task.sleep = lambda *a: None
        frame = np.zeros((1080, 1920, 3), np.uint8)
        task._still_grid_frame = lambda: frame
        task._save_filter = lambda _state: None
        task._set_bag_filter = lambda _wanted: True
        judged = []
        task._classify_cells = lambda cells, _stars, _frame, grade="R", fresh=False: judged.append(
            (grade, list(cells))
        ) or []
        # R: an empty look, then the item; SR: empty for good.
        looks = iter([[], [(0, 0)]])
        with (
            mock.patch(
                "src.tasks.JunkGearTask.occupied_cells",
                side_effect=lambda *a: next(looks, []),
            ),
            # The grace ends at once for SR (wait_for still reads at least twice).
            mock.patch("src.tasks.JunkGearTask.SLOW_PC_GRACE_SECONDS", 0),
        ):
            ok, _stage, dismantled = task._dismantle_filtered({}, {"grade": None}, False)
        self.assertTrue(ok)
        self.assertFalse(dismantled)
        self.assertEqual([("R", [(0, 0)])], judged)


class SettlementGraceTest(unittest.TestCase):
    def test_delayed_reward_and_paid_prompt_both_stop_polling(self):
        from src.tasks import daily_settle
        from src.tasks.RewardClaimTasks import MissionRewardTask

        for paid in (False, True):
            with self.subTest(paid=paid):
                clock = Clock()
                task = object.__new__(MissionRewardTask)
                task.log_info = task._status_set = task._note_why = mock.Mock()
                task.sleep = clock.sleep
                task.capture_frame = lambda: None
                task.press_and_confirm = mock.Mock(return_value=True)
                task._settle_press_cancel = mock.Mock()
                task._save_settle_pictures = mock.Mock()
                task._settle_reward_seen = mock.Mock(side_effect=[
                    (False, False, "进行中"), (False, False, ""),
                    (not paid, paid, "购买" if paid else "REWARD"),
                    (False, False, ""),
                ])
                with (
                    mock.patch.object(daily_settle, "monotonic", clock),
                    mock.patch.object(daily_settle, "one_click_lit", return_value=True),
                ):
                    self.assertIs(task._settle_one_click([]), not paid)
                self.assertEqual(2, clock.now)
                self.assertEqual(int(paid), task._settle_press_cancel.call_count)
                self.assertEqual(int(not paid), task._save_settle_pictures.call_count)
                task.press_and_confirm.assert_called_once()


class RefineGraceTest(unittest.TestCase):
    """每日精炼: no badge after 3 s skipped the refine and counted it done."""

    def _wait(self, drawn_at):
        from src.tasks.GearTasks import DailyRefineTask

        task = object.__new__(DailyRefineTask)
        clock = Clock()
        task.sleep = clock.sleep
        task.capture_frame = lambda: None
        task._grid_boxes = lambda frame: []
        cells = [(0, 1, 12)]
        with (
            mock.patch("src.tasks.GearTasks.monotonic", clock),
            mock.patch(
                "src.tasks.GearTasks.badge_cells",
                side_effect=lambda boxes: cells if clock.now >= drawn_at else [],
            ),
        ):
            return task._wait_for_grid_cells(), clock

    def test_badges_drawn_at_4_seconds_are_refined(self):
        cells, _clock = self._wait(drawn_at=4.0)
        self.assertEqual([(0, 1, 12)], cells)

    def test_badges_read_at_once_end_the_wait(self):
        cells, clock = self._wait(drawn_at=0.0)
        self.assertEqual([(0, 1, 12)], cells)
        self.assertEqual([], clock.sleeps)


class ClaimGraceTest(unittest.TestCase):
    """信箱/任务/通行证: a claim button that draws or fades in late."""

    def _task(self, lit_from, shown_from=0.0):
        from src.tasks.claim_page import ClaimButton
        from src.tasks.RewardClaimTasks import MailRewardTask

        clock = Clock()
        game = {"presses": 0}
        box = SimpleNamespace(name="全部领取", x=1500, y=980, width=200, height=50)

        def capture():
            image = np.zeros((1080, 1920, 3), dtype=np.uint8)
            lit = clock.now >= lit_from and game["presses"] == 0
            image[980:1030, 1500:1700] = 252 if lit else 127
            return image

        def press(_target, **_kwargs):
            game["presses"] += 1

        task = object.__new__(MailRewardTask)
        task.claim_log_name = "test"
        task.info = {}
        task.info_set = lambda key, value: task.info.__setitem__(key, value)
        task.log_info = lambda *_a, **_k: None
        task.sleep = clock.sleep
        task.capture_frame = capture
        task._roi_boxes = lambda *_a: [box] if clock.now >= shown_from else []
        task._click_box = press
        task._sleep_after_recognition = lambda: None
        task._save_flow_diagnostic = lambda *_a: None
        task._settle_after_claim = lambda *_a: True
        task.press_and_confirm = lambda label, do, confirmed, **options: press_and_confirm(
            label, do, confirmed, sleep=task.sleep, log=task.log_info, clock=clock, **options
        )
        button = ClaimButton((1200, 930, 720, 150), ("全部领取",))
        with mock.patch("src.tasks.claim_page.monotonic", clock):
            result = task._claim_all("普通邮箱", button, ("邮箱",))
        return result, game, task

    def test_a_button_still_fading_in_is_claimed(self):
        # Grey on two looks 0.6 s apart, lit on the third.
        result, game, _task = self._task(lit_from=1.0)
        self.assertTrue(result)
        self.assertEqual(1, game["presses"])

    def test_a_button_drawn_at_4_seconds_is_claimed(self):
        result, game, _task = self._task(lit_from=0.0, shown_from=4.0)
        self.assertTrue(result)
        self.assertEqual(1, game["presses"])

    def test_a_button_that_stays_grey_is_nothing_to_claim(self):
        result, game, task = self._task(lit_from=99.0)
        self.assertTrue(result)
        self.assertEqual(0, game["presses"])
        self.assertIn("无可领取", task.info["普通邮箱结果"])


class GuildGraceTest(unittest.TestCase):
    """公会签到: an entry that draws late was taken as "not in a guild"."""

    def test_an_entry_drawn_on_the_fourth_look_is_found(self):
        from src.tasks.DailyTask import DailyTask

        task = object.__new__(DailyTask)
        task.config = {"公会入口阈值": 0.78}
        task.info_set = lambda *a, **k: None
        task.sleep = lambda *a, **k: None
        frames = []
        task.capture_frame = lambda: frames.append(1) or np.zeros((10, 10, 3), dtype=np.uint8)
        task._match = lambda _frame, _spec: (
            MatchResult(0.99, (0, 0), (1, 1), pixel_score=0.99)
            if len(frames) >= 4
            else MatchResult(-1.0, (0, 0), (0, 0))
        )
        found, _frame = task._find_guild_entry()
        self.assertTrue(found)
        self.assertEqual(4, len(frames))


if __name__ == "__main__":
    unittest.main()
