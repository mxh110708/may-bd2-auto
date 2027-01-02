"""每日结算 card (Leo 2026-12-03 「抽抽乐 快速狩猎 公会酒馆 这三个设定和卡片可以
结合成 每日结算」, 「还有任务奖励也是」): one card, one tick, each item still runs
at its own place in 一键日常; 人气投票's card goes away once the event is over
(Leo 「123可以做」)."""

import os
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.ui.shell import data


def _child(key, included=True, task=None):
    return data.Child(key, task, key, key, "mail", "claim", included)


ORDER = (
    "快速狩猎",
    "公会、小屋、酒馆",
    "领取常客圣石",
    "自动PVP",
    "低星装备强化分解",
    "跑商",
    "领取任务奖励",
    "领取通行证",
)


def _children(off=()):
    return [_child(key, key not in off) for key in ORDER]


class CardsTest(unittest.TestCase):
    def test_settle_items_make_one_card_first(self):
        # Leo 2026-12-03 「每日结算先好了」: the card where it starts.
        cards = data.cards_of(_children())
        # Leo 12-03 「里面的 公会酒馆 常客 已经可以都拿掉了」: 公会签到 its own card.
        self.assertEqual(
            [
                "每日结算",
                "公会、小屋、酒馆",
                "领取常客圣石",
                "自动PVP",
                "低星装备强化分解",
                "跑商",
                "领取通行证",
            ],
            [card.key for card in cards],
        )
        card = cards[0]
        self.assertEqual("每日结算", card.short)
        self.assertEqual(data.SETTLE_PARTS, tuple(part.key for part in card.parts))
        # Leo 12-03 「抽抽乐也可以移除了」: 快速狩猎's 一键进行 does it.
        self.assertNotIn("免费抽抽乐", data.SETTLE_PARTS)
        self.assertTrue(card.included)

    def test_live_batch_settlement_matches_card_and_precedes_gear(self):
        from src.tasks.DailyBatchTask import DAILY_BATCH_CHILDREN, SETTLE_CHILD_KEYS

        keys = [child.config_key for child in DAILY_BATCH_CHILDREN]
        self.assertEqual(("快速狩猎", "领取任务奖励"), SETTLE_CHILD_KEYS)
        self.assertEqual(SETTLE_CHILD_KEYS, data.SETTLE_PARTS)
        self.assertLess(keys.index("快速狩猎"), keys.index("低星装备强化分解"))
        self.assertLess(keys.index("跑商"), keys.index("领取任务奖励"))
        self.assertFalse({"免费抽抽乐", "领取常客圣石", "广场女神像"}.intersection(keys))

    def test_card_ticked_while_any_item_is(self):
        off = set(data.SETTLE_PARTS) - {"领取任务奖励"}
        card = data.cards_of(_children(off))[0]
        self.assertTrue(card.included)
        # Leo 12-03 「结算里面的不要给各自关了」: every item counts.
        self.assertEqual(data.SETTLE_PARTS, tuple(p.key for p in data.live_parts(card)))
        card = data.cards_of(_children(set(data.SETTLE_PARTS)))[0]
        self.assertFalse(card.included)
        self.assertEqual(2, len(data.live_parts(card)))

    def test_ticking_the_card_ticks_every_item(self):
        batch = SimpleNamespace(config={})
        data.set_included(batch, "每日结算", False)
        self.assertEqual({key: False for key in data.SETTLE_PARTS}, batch.config)
        data.set_included(batch, "跑商", True)
        self.assertTrue(batch.config["跑商"])
        ticks = data.expand_ticks({"每日结算": True, "跑商": False})
        self.assertEqual(False, ticks["跑商"])
        self.assertTrue(all(ticks[key] for key in data.SETTLE_PARTS))

    def test_counts_and_slot_lists(self):
        self.assertEqual(2, data.count_cards(["快速狩猎", "领取任务奖励", "跑商"]))
        card = data.cards_of(_children())[0]
        self.assertTrue(data.card_on(card, {"领取任务奖励"}))
        self.assertFalse(data.card_on(card, {"公会、小屋、酒馆"}))
        self.assertFalse(data.card_on(card, {"跑商"}))

    def test_done_when_every_item_is(self):
        card = data.cards_of(_children(off={"领取任务奖励"}))[0]
        done = {"快速狩猎"}
        with mock.patch.object(data, "done_today", lambda name: name in done):
            self.assertFalse(data.child_done(card))  # an old lone off counts too
            done.add("领取任务奖励")
            self.assertTrue(data.child_done(card))

    def test_record_and_days_of_the_card(self):
        card = data.cards_of(_children())[0]
        runs = {
            "快速狩猎": {"finished": 100.0, "duration": 30.0, "ok": True},
            "领取任务奖励": {"finished": 200.0, "duration": 12.0, "ok": True},
        }
        with mock.patch.object(data, "last_run", lambda name: runs.get(name)):
            record = data.child_record(card)
            self.assertEqual({"finished": 200.0, "duration": 42.0, "ok": True}, record)
            self.assertEqual(list(data.SETTLE_PARTS), data.child_names(card))
        days = {
            "快速狩猎": [None, True, True, False],
            "领取任务奖励": [None, None, True, True],
        }
        with mock.patch.object(data, "recent_days", lambda name: days[name]):
            self.assertEqual([None, False, True, False], data.child_recent_days(card))


class _Page:
    pass


class TaskPageTest(unittest.TestCase):
    """任务设定: one row 每日结算, its items' switches and settings in it."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _task(self, name, config=None):
        return SimpleNamespace(
            name=name,
            description="",
            config=dict(config or {}),
            default_config=dict(config or {}),
            config_type={},
            config_description={},
        )

    def setUp(self):
        from ok import og

        from src.ui.shell import task_page

        self.real_children = data.batch_children
        self.tasks = {key: self._task(key) for key in ORDER}
        self.tasks["快速狩猎"] = self._task("快速狩猎", {"狩猎场难度": "极难"})
        self.batch = SimpleNamespace(config={}, name=data.DAILY_BATCH)
        children = lambda batch: [  # noqa: E731
            data.Child(
                key,
                self.tasks[key],
                key,
                key,
                "mail",
                "claim",
                bool(self.batch.config.get(key, True)),
            )
            for key in ORDER
        ]
        for patch in (
            mock.patch.object(data, "task_by_name", lambda name: self.batch),
            mock.patch.object(data, "batch_children", children),
            mock.patch.object(data, "done_today", lambda name: False),
            mock.patch.object(data, "last_run", lambda name: None),
            mock.patch.object(data, "recent_days", lambda name: [None] * 7),
            mock.patch.object(task_page.actions, "can_start", lambda: True),
            mock.patch.object(og, "app", SimpleNamespace(tr=lambda text: text), create=True),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.page = task_page.TaskPage("t", "任务设定", batch_name=data.DAILY_BATCH)
        self.addCleanup(self.page.deleteLater)

    def test_daily_editor_uses_guild_sign_in_name_with_existing_key(self):
        from src.tasks.DailyBatchTask import DailyBatchTask
        from src.tasks.DailyTask import DailyTask

        key = "公会、小屋、酒馆"
        guild = DailyTask(SimpleNamespace(scene=None), None)
        batch = DailyBatchTask(SimpleNamespace(scene=None), None)
        batch.config = {key: True}
        self.assertIn("公会签到", batch.config_description[key])
        with mock.patch.object(data, "onetime_tasks", return_value=[guild]), mock.patch.object(
            data, "batch_children", self.real_children
        ), mock.patch.object(self.page, "batch", return_value=batch):
            self.page.show_overview()
            self.assertEqual("公会签到", self.page._rows[key].name.full_text())

    def test_one_row_one_switch_for_every_item(self):
        # Leo 12-03 「结算里面的不要给各自关了 没意义 而且没有全开 就不能点一键了」.
        self.page.select("每日结算")
        self.assertIn("每日结算", self.page._rows)
        for key in data.SETTLE_PARTS:
            self.assertNotIn(key, self.page._rows)
        self.assertFalse(hasattr(self.page, "_part_toggles"))
        self.page.include_toggle.setChecked(False)
        self.assertTrue(all(self.batch.config[key] is False for key in data.SETTLE_PARTS))
        self.page.include_toggle.setChecked(True)
        self.assertTrue(all(self.batch.config[key] is True for key in data.SETTLE_PARTS))

    def test_an_item_asked_for_opens_the_card_with_its_settings(self):
        self.page.select("快速狩猎")
        self.assertEqual("每日结算", self.page._selected)
        self.assertIs(self.page.form, self.page._part_forms["快速狩猎"])

    def test_run_once_runs_all_its_items(self):
        from src.ui.shell import task_page
        from src.utils import scheduled_start

        self.batch.config["领取任务奖励"] = False
        self.page.select("每日结算")
        self.addCleanup(scheduled_start.set_run_tasks, None)
        with mock.patch.object(task_page.actions, "start", return_value=True) as start:
            self.page.run_one.click()
        start.assert_called_once()
        self.assertEqual(list(data.SETTLE_PARTS), scheduled_start.take_run_tasks())
        # Refused (another run going): nothing left for the next run.
        with mock.patch.object(task_page.actions, "start", return_value=False):
            self.page.run_one.click()
        self.assertIsNone(scheduled_start.take_run_tasks())


class GuildCardTest(unittest.TestCase):
    """Leo 12-03 「把工会签到拆出来一个小卡 预设打开」「不要跑在里面每日结算
    里面 因为他们是不同东西」: the card signs in at the guild, nothing else."""

    def test_guild_card_has_no_independent_substep_switches(self):
        from src.tasks.DailyTask import DailyTask

        task = DailyTask(SimpleNamespace(scene=None), None)
        for key in ("执行公会签到", "执行一键收菜", "执行游戏内容奖励"):
            self.assertNotIn(key, task.default_config)
            self.assertNotIn(key, task.config_type)
            self.assertNotIn(key, task.config_description)

    def test_guild_label_and_old_route_share_one_disabled_setting(self):
        from src.tasks.DailyBatchTask import DailyBatchTask
        from src.tasks.DailyTask import DailyTask
        from src.ui.shell import overview_queue

        key = "公会、小屋、酒馆"
        task = DailyTask(SimpleNamespace(scene=None), None)
        batch = DailyBatchTask(SimpleNamespace(scene=None), None)
        batch.config = {key: False}
        with mock.patch.object(data, "onetime_tasks", return_value=[task]), mock.patch.object(
            data, "trigger_tasks", return_value=[]
        ):
            card = next(item for item in data.batch_cards(batch) if item.key == key)
            self.assertEqual(("公会签到", "公会签到"), (card.name, card.short))
            self.assertFalse(card.included)
            for name in (key, "公会签到"):
                self.assertIs(task, data.task_by_name(name))
                self.assertEqual("task:" + key, overview_queue.task_page(name))

    def test_guild_is_its_own_card_on_by_default(self):
        self.assertEqual("公会签到", data.CHILD_META["公会、小屋、酒馆"][0])
        self.assertNotIn("公会、小屋、酒馆", data.SETTLE_PARTS)
        self.assertNotIn("领取常客圣石", data.SETTLE_PARTS)
        from src.tasks.DailyBatchTask import DAILY_BATCH_CHILDREN, DailyBatchTask

        keys = [child.config_key for child in DAILY_BATCH_CHILDREN]
        self.assertNotIn("领取常客圣石", keys)
        self.assertEqual(["快速狩猎", "公会、小屋、酒馆"], keys[:2])
        task = DailyBatchTask.__new__(DailyBatchTask)
        task._slot_ticks = None
        task.config = {}
        self.assertTrue(task._ticked("公会、小屋、酒馆"))


def _ts(day: str) -> float:
    # 12:00 Beijing on that day: inside its game day.
    return datetime.fromisoformat(f"{day}T04:00:00").replace(tzinfo=timezone.utc).timestamp()


class VoteEventOverTest(unittest.TestCase):
    def test_missing_icon_hides_the_card_only_late_in_the_event(self):
        from src.tasks.RewardClaimTasks import note_vote_entry, vote_event_over

        config = {}
        for day in ("2026-12-10", "2026-12-11", "2026-12-12"):
            note_vote_entry(config, False, _ts(day))
        self.assertFalse(vote_event_over(config, _ts("2026-12-12")))  # a popup, early on
        note_vote_entry(config, True, _ts("2026-12-26"))
        self.assertEqual("", config["_人气投票没入口的日子"])
        note_vote_entry(config, False, _ts("2026-12-30"))
        self.assertFalse(vote_event_over(config, _ts("2026-12-30")))
        note_vote_entry(config, False, _ts("2026-12-30"))  # same day twice: one day
        self.assertFalse(vote_event_over(config, _ts("2026-12-30")))
        note_vote_entry(config, False, _ts("2026-12-31"))
        self.assertTrue(vote_event_over(config, _ts("2026-12-31")))

    def test_gone_for_everybody_from_2027_01_01(self):
        from src.tasks.RewardClaimTasks import vote_event_over

        self.assertFalse(vote_event_over({}, _ts("2026-12-31")))
        self.assertTrue(vote_event_over({}, _ts("2027-01-01")))

    def test_an_ended_vote_is_not_named_as_left_out(self):
        from src.tasks.DailyBatchTask import DailyBatchTask

        for slot in (None, {"领取邮件"}):
            for over in (True, False):
                with self.subTest(slot=slot, over=over):
                    task = DailyBatchTask.__new__(DailyBatchTask)
                    task.config = {"领取人气投票": True}
                    task._slot_ticks = slot
                    lines = []
                    task.log_info = lines.append
                    with mock.patch.object(DailyBatchTask, "_vote_over", return_value=over):
                        task._log_unselected(["领取人气投票", "领取活动奖励"])
                    self.assertIn("领取活动奖励", "".join(lines))
                    self.assertEqual(not over, "人气投票" in "".join(lines))

    def test_ended_event_is_not_shown_nor_run(self):
        from src.tasks.DailyBatchTask import DailyBatchTask

        ended = SimpleNamespace(name="领取人气投票", event_over=lambda: True)
        with (
            mock.patch.object(data, "onetime_tasks", lambda: [ended]),
            mock.patch.object(data, "CHILD_META", data.CHILD_META),
        ):
            batch = SimpleNamespace(
                config={},
                child_tasks=(
                    SimpleNamespace(config_key="领取人气投票", task_class=SimpleNamespace),
                ),
            )
            # type(candidate) is child.task_class: match the stand-in's class.
            batch.child_tasks[0].task_class = SimpleNamespace
            self.assertEqual([], data.batch_children(batch))
        task = DailyBatchTask.__new__(DailyBatchTask)
        task.config = {"领取人气投票": True}
        task._slot_ticks = None
        with mock.patch.object(DailyBatchTask, "_vote_over", lambda self: True):
            self.assertFalse(task._ticked("领取人气投票"))
        with mock.patch.object(DailyBatchTask, "_vote_over", lambda self: False):
            self.assertTrue(task._ticked("领取人气投票"))


class SettleOneSwitchTest(unittest.TestCase):
    def test_an_item_off_alone_still_runs_with_the_card(self):
        from src.tasks.DailyBatchTask import SETTLE_CHILD_KEYS, DailyBatchTask

        self.assertEqual(data.SETTLE_PARTS, SETTLE_CHILD_KEYS)
        task = DailyBatchTask.__new__(DailyBatchTask)
        task._slot_ticks = None
        task.config = {"领取任务奖励": False, "跑商": False}
        self.assertTrue(task._ticked("领取任务奖励"))  # old config: lone off
        self.assertFalse(task._ticked("跑商"))
        task.config = {key: False for key in SETTLE_CHILD_KEYS}
        self.assertFalse(task._ticked("快速狩猎"))
        task._slot_ticks = ["领取任务奖励", "跑商"]  # an old 定时启动 list
        self.assertTrue(task._ticked("快速狩猎"))
        task._slot_ticks = ["跑商"]
        self.assertFalse(task._ticked("领取任务奖励"))


if __name__ == "__main__":
    unittest.main()
