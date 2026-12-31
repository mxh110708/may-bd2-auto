"""狩猎场选中关卡未解锁时不切换目标，不消耗米饭。"""

import unittest
from unittest import mock

import cv2

from src.tasks import settle_quick_hunt as sqh
from src.utils import player_fix
from tests.test_settle_quick_hunt import WindowFlow, frame, inside, read

NAMES = (
    "1.洛雷恩森林", "2.废弃矿山", "3.巨岩峡谷", "4.北部雪原", "5.沉没神殿",
    "6.封印指定室", "7.蜥蜴人祭坛", "8.角斗士竞技场", "9.守山人休息处", "10.黑色沼泽",
)
ROWS_Y = (421, 521, 621, 721)
WINDOW = cv2.resize(frame("settle_1203_cn_menu_hunt"), sqh.REFERENCE_SIZE)
TITLE = [("狩猎场 设置", 886, 252, 150, 32)]
LOCK = "消灭该难度的首领后即可进行"


class StageFlow(WindowFlow):
    """The 狩猎场 window with its list: per-难度 locks, one radio, 确认 grey
    while the chosen stage is locked."""

    def __init__(self, chosen, open_stages, top=0, lock_read=True):
        super().__init__(WINDOW, TITLE, (805, 840))
        self.config = {sqh.HUNTING_GROUND.difficulty_key: "中游"}  # the picture's lit tab
        self.chosen = chosen
        self.open_stages = set(open_stages)
        self.top = top
        self.lock_read = lock_read
        self.logs = []

    def visible(self):
        return list(zip(range(self.top + 1, self.top + 5), ROWS_Y))

    def capture_frame(self):
        if not self.open:
            return self._page
        image = WINDOW.copy()
        for number, y in self.visible():
            colour = (215,) * 3 if number == self.chosen else (31,) * 3
            cv2.circle(image, (sqh.RADIO_X, y), 9, colour, -1)
        if self.chosen not in self.open_stages:
            image[800:845, 970:1175] = 80
        return image

    def _reference_boxes(self, frame, roi, name):
        if not self.open or roi != sqh.LIST_ROI:
            return super()._reference_boxes(frame, roi, name)
        rows = []
        for number, y in self.visible():
            rows.append((NAMES[number - 1], 638, y - 11, 140, 22))
            if number not in self.open_stages and self.lock_read:
                rows.append((LOCK, 965, y - 10, 262, 22))
        return inside(read(rows), roi)

    @staticmethod
    def _boxes_text(boxes):
        return " ".join(box.name for box in boxes)

    def scroll_client(self, _point, notches, after_sleep=0.0):
        self.top = max(0, min(len(NAMES) - 4, self.top + (1 if notches < 0 else -1)))

    def _click_reference(self, x, y, after_sleep=0.0):
        if self.open and x == sqh.RADIO_X:
            self.clicks.append((x, y))
            self.chosen = next(n for n, row_y in self.visible() if abs(row_y - y) < 20)
            return
        if self.open and abs(x - sqh.CANCEL_X) < 40:
            self.open = False
        if self.open and abs(x - sqh.CONFIRM_X) < 40 and self.chosen not in self.open_stages:
            self.clicks.append((x, y))
            return  # grey: nothing happens
        super()._click_reference(x, y, after_sleep)

    def log_info(self, line, *_args, **_kwargs):
        self.logs.append(line)

    def setup(self):
        with mock.patch.object(sqh.run_report, "add_current_note") as note:
            done = self._settle_hunt_setup(sqh.HUNTING_GROUND, 116)
        self.said = [call.args[0] for call in note.call_args_list]
        return done

    def radio_clicks(self):
        return [click for click in self.clicks if click[0] == sqh.RADIO_X]


class LockedStageTest(unittest.TestCase):
    def assert_left_alone(self, flow, chosen):
        self.assertEqual(chosen, flow.chosen)  # Leo 12-30: no other stage instead
        self.assertEqual([], flow.radio_clicks())
        self.assertFalse(any(abs(x - sqh.CONFIRM_X) < 40 for x, _y in flow.clicks), flow.clicks)
        self.assertFalse(flow.open)
        self.assertEqual([], flow.notes)  # skipped, not failed

    def test_locked_choice_stops_and_says_which(self):
        for top in (0, 3, 6):  # wherever the list opens
            with self.subTest(top=top):
                flow = StageFlow(chosen=top + 4, open_stages={1, 2}, top=top)
                self.assertFalse(flow.setup(), flow.logs)
                self.assert_left_alone(flow, top + 4)
                note = flow._settle_row_skip
                self.assertTrue(player_fix.is_fix(note))
                self.assertIn(f"中游难度的「{NAMES[top + 3]}」尚未解锁", note)
                self.assertIn(f"可选关卡：{NAMES[0]}、{NAMES[1]}）", note)

    def test_lock_line_unread_the_grey_confirm_tells(self):
        flow = StageFlow(chosen=9, open_stages={1, 2, 3, 4, 5, 6}, top=6, lock_read=False)
        self.assertFalse(flow.setup(), flow.logs)
        self.assert_left_alone(flow, 9)
        self.assertIn(NAMES[8], flow._settle_row_skip)
        self.assertNotIn("可选关卡：", flow._settle_row_skip)  # the other locks may be unread too

    def test_open_choice_is_kept(self):
        flow = StageFlow(chosen=3, open_stages=range(1, 11), top=1)
        self.assertTrue(flow.setup(), flow.logs)
        self.assertEqual(3, flow.chosen)
        self.assertEqual([], flow.radio_clicks())
        self.assertEqual([], flow.said)

    def test_open_choice_above_the_page_is_kept(self):
        flow = StageFlow(chosen=1, open_stages=range(1, 11), top=5)
        self.assertTrue(flow.setup(), flow.logs)
        self.assertEqual(1, flow.chosen)

    def test_no_choice_takes_the_last_open_stage(self):
        flow = StageFlow(chosen=None, open_stages={1, 2, 3})
        self.assertTrue(flow.setup(), flow.logs)
        self.assertEqual(3, flow.chosen)
        self.assertEqual([], flow.said)

    def test_lock_read_as_part_of_stage_name_is_never_pressed(self):
        flow = StageFlow(chosen=None, open_stages={1, 2, 3}, lock_read=False)
        original = flow._reference_boxes

        def merged(frame, roi, name):
            boxes = original(frame, roi, name)
            if roi == sqh.LIST_ROI:
                for box in boxes:
                    if box.name not in NAMES[:3]:
                        box.name += LOCK
            return boxes

        flow._reference_boxes = merged
        self.assertTrue(flow.setup())
        self.assertEqual(3, flow.chosen)
        self.assertEqual(1, len(flow.radio_clicks()), flow.clicks)

    def test_no_open_stage_never_confirms_if_button_changes_while_cancelling(self):
        flow = StageFlow(chosen=None, open_stages=())
        with mock.patch.object(flow, "_settle_confirm_grey", side_effect=[True, False]):
            self.assertFalse(flow.setup())
        self.assert_left_alone(flow, None)

    def test_nothing_open_is_skipped_not_failed(self):
        flow = StageFlow(chosen=4, open_stages=())
        self.assertFalse(flow.setup())
        self.assertIn("尚未解锁，未消耗米饭", flow._settle_row_skip)
        self.assertEqual([], flow.notes)
        self.assertEqual([], flow.radio_clicks())
        self.assertFalse(flow.open)
        listed = next(line for line in flow.logs if "关卡列表" in line)
        self.assertEqual(len(NAMES), listed.count("未解锁"))
