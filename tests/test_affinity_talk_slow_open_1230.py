"""YES-BD2 #208 (2026-12-29, 12-30, 简中 1080p 桌面分身): 亲密度谈心 pressed
确认, the talk opened more than 2 s later and was given up on as 「按了谈心没有
反应」.  The talk then stood at its two answers, which the way home could not
leave, and 16 costumes were looked for on that screen, 33 s each."""

from __future__ import annotations

import json
import unittest
from difflib import SequenceMatcher
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cv2
import numpy as np
from ok.task.exceptions import TaskDisabledException

from src.tasks import story_answers
from src.tasks.affinity import record, screen
from src.tasks.AffinityTalkTask import TALK_UNFINISHED, AffinityTalkTask

FIXTURES = Path(__file__).resolve().parent / "fixtures"
ANSWERS = "affinity/talk_answers_cn_1080p.jpg"


def picture(name: str) -> np.ndarray:
    return cv2.imread(str(FIXTURES / name))


def box(text, x, y, w=140, h=30):
    return SimpleNamespace(name=text, x=x, y=y, width=w, height=h)


class AnswerButtonsTest(unittest.TestCase):
    def test_the_players_answers(self):
        self.assertEqual([y for y, _bottom in story_answers.buttons(picture(ANSWERS))], [451, 556])

    def test_at_other_window_sizes_and_brightness(self):
        frame = picture(ANSWERS)
        for height in (720, 900, 1440, 2160):
            scaled = cv2.resize(frame, (height * 16 // 9, height), interpolation=cv2.INTER_AREA)
            with self.subTest(height=height):
                self.assertEqual(len(story_answers.buttons(scaled)), 2)
        for gain, offset in ((0.7, 0), (0.7, 60), (1.3, 0)):
            lit = np.clip(frame.astype(np.float32) * gain + offset, 0, 255).astype(np.uint8)
            with self.subTest(gain=gain, offset=offset):
                self.assertEqual(len(story_answers.buttons(lit)), 2)

    def test_no_other_page_has_them(self):
        pages = json.loads((FIXTURES / "pages.json").read_text(encoding="utf-8"))["pages"]
        for name, page in pages.items():
            if page == "talk_answers":
                continue
            frame = picture(name)
            with self.subTest(name):
                self.assertEqual(story_answers.buttons(frame), [])

    def test_no_picture(self):
        self.assertEqual(story_answers.buttons(None), [])


class ReadAnswersTest(unittest.TestCase):
    """2K clone 2026-12-30: the buttons' words were read from the wrong place
    (Vision's roi counts in 1440p), so the way home always took the first."""

    def test_the_real_reader_reads_both_answers_at_any_size(self):
        from tests import test_page_lookalikes as pages

        if pages.ONNXPaddleOcr is None:
            self.skipTest("onnxocr missing")
        task = AffinityTalkTask.__new__(AffinityTalkTask)
        task.config = {}
        task.ocr = pages.navigator_with_real_ocr().task.ocr
        task.info_set = lambda *_: None
        for height in (720, 1080, 1440, 2160):
            frame = cv2.resize(
                picture(ANSWERS), (height * 16 // 9, height), interpolation=cv2.INTER_AREA
            )
            with self.subTest(height=height):
                found = task._choices(frame, buttons=story_answers.buttons(frame))
                texts = [row.name for row in found]
                # One wrong character is another PC's OCR, not another place.
                self.assertEqual(len(texts), 2)
                for text, meant in zip(texts, ("温情剧情片", "恐怖惊悚片")):
                    self.assertGreaterEqual(SequenceMatcher(None, text, meant).ratio(), 0.6, texts)


class AnswerInTalkTest(unittest.TestCase):
    def test_an_unread_answer_is_chosen_only_inside_a_started_talk(self):
        for starts in (False, True):
            with self.subTest(starts=starts):
                task = AffinityTalkTask.__new__(AffinityTalkTask)
                task._press_talk = lambda _card: starts
                pressed = []
                task._key = lambda key, **_kw: pressed.append(key) or True
                task._note_why = task.log_info = lambda *_: None
                task._key_result = task.info_set = lambda *_: None
                task._roi_boxes = task._reference_boxes = lambda *_: []
                task.capture_frame = lambda: picture(ANSWERS)
                task._read_detail = lambda **_kw: object() if pressed else None
                task._keys = {}
                card = screen.Card("纯白圣诞", "某人", 16, (0, 0))
                self.assertIs(starts, task._talk_once(card, first_answer=False))
                self.assertEqual(["1"] if starts else [], pressed)

    def test_confirm_requires_talk_words_and_no_payment(self):
        task = AffinityTalkTask.__new__(AffinityTalkTask)
        task.capture_frame = lambda: picture(ANSWERS)
        for title, valid in (
            ("将与某人进行谈心", True),
            ("谈心记录 1/15", True),
            ("确认购买？", False),
            ("消耗钻石进行谈心", False),
            ("￥120 进行谈心", False),
            ("", False),
        ):
            with self.subTest(title=title):
                boxes = [box(title, 900, 480), box("取消", 810, 620), box("确认", 1010, 620)]
                task._reference_boxes = lambda *_: boxes
                self.assertEqual(valid, task._talk_dialog() is not None)

    def test_stop_during_local_wait_is_not_swallowed(self):
        task = AffinityTalkTask.__new__(AffinityTalkTask)
        watch = task._frozen_watch = SimpleNamespace(paused=0, progress=mock.Mock())
        task.log_info = lambda *_: None
        task._talk_dialog = mock.Mock(side_effect=TaskDisabledException())
        with self.assertRaises(TaskDisabledException):
            task._wait_talk_open(SimpleNamespace(costume="纯白圣诞"))
        self.assertEqual(0, watch.paused)
        watch.progress.assert_called_once_with()


class SlowTalkTest(unittest.TestCase):
    """确认, then the talk that takes its time."""

    def confirm(self, opens_after, dialog_closes=True):
        """The dialog goes 1 s after a press, the panel ``opens_after`` s."""
        from src.tasks import AffinityTalkTask as module

        task = AffinityTalkTask.__new__(AffinityTalkTask)
        clock = {"t": 0.0}
        state = {"pressed": None}
        task.clicks, task.logs, task.whys = [], [], []

        def sleep(seconds):
            clock["t"] += max(seconds, 0.05)

        def click(x, y, after_sleep=0.0):
            task.clicks.append((x, y))
            if state["pressed"] is None and dialog_closes:
                state["pressed"] = clock["t"]
            sleep(after_sleep)

        def since():
            return -1.0 if state["pressed"] is None else clock["t"] - state["pressed"]

        task.sleep = sleep
        task._click_reference = click
        task.info_set = lambda *a, **k: None
        task.log_info = lambda line, *a, **k: task.logs.append(line)
        task._talk_dialog = lambda frame=None: box("确认", 1040, 640, 60) if since() < 1.0 else None
        task._read_detail = lambda *a, **k: None if since() >= opens_after else object()
        task._save_flow_diagnostic = lambda name: None
        task.tap_escape = lambda after_sleep=0.0: task.logs.append("esc")
        task._note_why = task.whys.append
        now = lambda: clock["t"]  # noqa: E731
        with mock.patch.object(module, "monotonic", now):
            opened = task._confirm_talk(SimpleNamespace(costume="纯白圣诞"))
        return opened, task, clock["t"]

    def test_a_talk_that_opens_late_is_waited_for_and_confirmed_once(self):
        for seconds in (1.5, 4, 12, 25):
            with self.subTest(seconds):
                opened, task, spent = self.confirm(seconds)
                self.assertTrue(opened)
                self.assertEqual(len(task.clicks), 1)
                self.assertLess(spent, seconds + 2)

    def test_a_talk_that_never_opens_says_so(self):
        opened, task, spent = self.confirm(9999)
        self.assertFalse(opened)
        self.assertEqual(len(task.clicks), 1)
        self.assertLess(spent, 45)
        self.assertIn("仍未进入谈心画面", task._talk_why)
        self.assertNotIn("esc", task.logs)

    def test_a_dialog_that_stays_is_pressed_again_then_closed(self):
        opened, task, _spent = self.confirm(9999, dialog_closes=False)
        self.assertFalse(opened)
        self.assertEqual(len(task.clicks), 3)
        self.assertEqual(task.clicks, [(1070, 655)] * 3)
        self.assertIn("esc", task.logs)
        self.assertIn("确认框", task._talk_why)


class ListLostTest(unittest.TestCase):
    def test_no_costume_is_looked_for_once_the_list_is_lost(self):
        task = AffinityTalkTask.__new__(AffinityTalkTask)
        task.config = {}
        task.logs, task.whys, asked = [], [], []
        task.info_set = lambda *a, **k: None
        task.log_info = task.logs.append
        task._open_list = lambda: True
        cards = [screen.Card(name, "某人", 16, (0, 0)) for name in ("纯白圣诞", "传奇退役", "叛夜")]
        task._read_list = lambda: (cards, 3)
        task._report_keys = lambda: None
        task._go_home = lambda: True
        task._note_why = task.whys.append
        task._claim_fail = lambda step: False

        def talk(card, _waiting):
            asked.append(card.costume)
            task._list_lost = True  # what _back_to_list says when nothing helped
            return TALK_UNFINISHED

        task._daily_talk = talk
        with (
            mock.patch.object(record, "load", return_value=record.TalkRecord()),
            mock.patch.object(record, "save", return_value=True),
        ):
            self.assertFalse(task.run_claim())
        self.assertEqual(len(asked), 1)
        self.assertTrue(task.whys)

    def open_card(self, back):
        task = AffinityTalkTask.__new__(AffinityTalkTask)
        scrolls, backs = [], []
        task._scrolled = 0
        task._grid_cards = lambda: []
        task.capture_frame = lambda: None
        task.log_info = lambda *a: None
        task._list_visible = lambda _frame: False
        task.scroll_client = lambda *a, **k: scrolls.append(a)
        task._back_to_list = lambda: backs.append(1) or back
        found = task._open_card(screen.Card("叛夜", "某人", 16, (0, 0)))
        return found, scrolls, backs

    def test_a_card_is_not_scrolled_for_on_another_screen(self):
        self.assertEqual(self.open_card(back=False), (None, [], [1]))

    def test_back_on_the_list_it_is_looked_for(self):
        _found, scrolls, _backs = self.open_card(back=True)
        self.assertTrue(scrolls)


if __name__ == "__main__":
    unittest.main()
