import contextlib
import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
from ok.task.exceptions import FinishedException, TaskDisabledException

from src.tasks import DailyBatchTask as daily_batch_mod
from src.tasks import (
    hang_watch,
    problem_report,
    recovery,
    run_history,
    run_report,
    scheduler,
    setup_check,
    weekly_ticks,
)
from src.tasks.BaseBD2Task import BaseBD2Task, PlayerSteppedIn
from src.tasks.DailyBatchTask import (
    DAILY_BATCH_CHILDREN,
    GUILD_CHILD_KEY,
    QUICK_HUNT_KEY,
    RUN_MODE_ALL,
    DailyBatchTask,
)
from src.tasks.DailyTask import DailyTask
from src.tasks.QuickHuntTask import QuickHuntTask
from src.tasks.RewardClaimTasks import MissionRewardTask
from src.utils import game_size, keep_awake, scheduled_start

LEGACY_SETTLE_NAMES = ("一键收菜", "游戏内容奖励")
MISSION_CHILD_KEY = "领取任务奖励"


class _RecordingChild:
    """Minimal child stand-in for settlement tasks and batch scheduling checks."""

    def __init__(self, name: str, calls: list, *, config=None, hook=None):
        self.name = name
        self.calls = calls
        self.config = dict(config or {})
        self.hook = hook
        self._item_limit_seconds = 0
        self.done_already_note = ""

    def info_clear(self) -> None:
        pass

    def run(self):
        self.calls.append(self.name)
        if self.hook is not None:
            return self.hook(self)
        return True


class GuildSettleContractsTest(unittest.TestCase):
    def _isolate_runtime(self, *, recover_to_home=None):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(run_report, "_report_file", str(tmp / "reports.json")))
        for module, store in (
            (run_history, run_history.RunHistoryStore(str(tmp / "history.json"))),
            (scheduler, scheduler.TaskScheduleStore(str(tmp / "scheduler.json"))),
        ):
            self.enterContext(
                mock.patch.multiple(module, _default_store=store, _default_store_own=False)
            )
        self.enterContext(
            mock.patch.multiple(
                scheduled_start, _run_pending=False, _run_tasks=None, _run_settings={}
            )
        )
        self.enterContext(mock.patch.object(weekly_ticks, "STATE_FILE", tmp / "weekly_ticks.json"))
        self.enterContext(
            mock.patch.object(
                scheduled_start,
                "load",
                return_value=scheduled_start.Settings(close_game=False, shutdown=False),
            )
        )
        self.enterContext(
            mock.patch.object(
                problem_report,
                "run_scope",
                side_effect=lambda *_a, **_kw: contextlib.nullcontext(
                    SimpleNamespace(ended=None, result=None)
                ),
            )
        )
        self.enterContext(mock.patch.object(problem_report, "note_problem"))
        self.enterContext(mock.patch.object(problem_report, "forget_give_up"))
        self.enterContext(
            mock.patch.object(
                game_size, "fixed_for_run", side_effect=lambda *_a, **_kw: contextlib.nullcontext()
            )
        )
        self.enterContext(
            mock.patch.object(
                keep_awake,
                "released_after",
                side_effect=lambda *_a, **_kw: contextlib.nullcontext(),
            )
        )
        self.enterContext(mock.patch.object(setup_check, "accounts_stop", return_value=""))
        self.enterContext(mock.patch.object(setup_check, "look", return_value=""))
        self.enterContext(mock.patch.object(hang_watch, "start"))
        self.enterContext(mock.patch.object(hang_watch, "stop"))

        recover_mock = self.enterContext(
            mock.patch.object(
                recovery, "recover_to_home", return_value=True, side_effect=recover_to_home
            )
        )
        self.enterContext(
            mock.patch.object(daily_batch_mod.game_process, "game_running", return_value=True)
        )
        close_game = self.enterContext(
            mock.patch.object(daily_batch_mod.game_process, "close_game", return_value=True)
        )
        shutdown = self.enterContext(
            mock.patch.object(daily_batch_mod, "_schedule_system_shutdown", return_value=False)
        )
        self.enterContext(mock.patch.object(DailyBatchTask, "_close_clone_if_planned"))

        return SimpleNamespace(
            recover_mock=recover_mock,
            close_game=close_game,
            shutdown=shutdown,
        )

    def _make_daily_task(self, *, config_overrides: dict | None = None):
        task = DailyTask(SimpleNamespace(scene=None, current_task=None), None)
        task.config = dict(task.default_config)
        if config_overrides:
            task.config.update(config_overrides)
        info_events: list[tuple[str, object]] = []
        orig_info_set = task.info_set

        def record_info(key, value):
            info_events.append((key, value))
            return orig_info_set(key, value)

        task.info_set = record_info
        logs = []
        task.log_info = lambda msg, *args, **kwargs: logs.append(str(msg))
        task.log_warning = mock.Mock()
        task.log_error = mock.Mock()
        task.sleep = mock.Mock(return_value=True)
        return task, info_events, logs

    def _make_batch(self, child_specs, children_by_cls: dict, *, config_overrides=None):
        resets: list[dict] = []
        executor = SimpleNamespace(
            scene=None,
            onetime_tasks=list(children_by_cls.values()),
            trigger_tasks=[],
            get_task_by_class=lambda cls: children_by_cls.get(cls),
            reset_scene=lambda **kw: resets.append(kw),
            current_task=None,
        )
        batch = DailyBatchTask(executor, None)
        batch._enabled = True
        batch.child_tasks = tuple(child_specs)
        batch.config = dict(batch.default_config)
        if config_overrides:
            batch.config.update(config_overrides)
        self.enterContext(mock.patch.object(batch, "log_info"))
        self.enterContext(mock.patch.object(batch, "log_warning"))
        self.enterContext(mock.patch.object(batch, "log_error"))
        return batch, resets

    @staticmethod
    def _production_children(*keys: str):
        wanted = set(keys)
        return tuple(c for c in DAILY_BATCH_CHILDREN if c.config_key in wanted)

    def _assert_no_legacy_settle_events(self, task, info_events, logs) -> None:
        done_text = str(task.info.get("完成", ""))
        started_names = [str(v) for k, v in info_events if k == "当前任务"]
        start_logs = [line for line in logs if "开始" in line]
        for legacy_name in LEGACY_SETTLE_NAMES:
            self.assertNotIn(legacy_name, done_text)
            self.assertNotIn(legacy_name, started_names)
            self.assertFalse(any(legacy_name in line for line in start_logs))

    def test_legacy_config_load_runs_only_guild_sign_in(self):
        self._isolate_runtime()
        base_defaults = dict(DailyTask(SimpleNamespace(scene=None), None).default_config)
        legacy_swapped = {
            **base_defaults,
            "执行公会签到": False,
            "执行一键收菜": True,
            "执行游戏内容奖励": True,
        }
        missing_legacy = {
            k: v
            for k, v in base_defaults.items()
            if k not in ("执行公会签到", "执行一键收菜", "执行游戏内容奖励")
        }

        cases = (
            ("legacy_swapped", legacy_swapped, 1),
            ("missing_legacy_keys", missing_legacy, 1),
            ("repeated_load", legacy_swapped, 2),
        )

        for label, loaded_payload, load_times in cases:
            with self.subTest(case=label):
                task, info_events, logs = self._make_daily_task()
                sign_in = self.enterContext(
                    mock.patch.object(task, "run_guild_sign_in", return_value=True)
                )
                click_mock = self.enterContext(mock.patch.object(task, "operate_click"))
                capture_mock = self.enterContext(mock.patch.object(task, "capture_frame"))
                home_mock = self.enterContext(
                    mock.patch.object(task, "_wait_for_home_confirmation")
                )

                with mock.patch.object(
                    BaseBD2Task,
                    "load_config",
                    lambda obj: setattr(obj, "config", dict(loaded_payload)),
                ):
                    for _ in range(load_times):
                        task.load_config()
                self.assertTrue(task.run())
                sign_in.assert_called_once_with()
                self.assertIn("公会签到", str(task.info.get("完成", "")))
                self.assertNotIn("公会签到", str(task.info.get("失败", "")))
                self.assertEqual(task._why, "")
                started_tasks = [str(v) for k, v in info_events if k == "当前任务"]
                self.assertEqual(started_tasks, ["公会签到"])
                self.assertTrue(any("公会签到" in line for line in logs))
                self._assert_no_legacy_settle_events(task, info_events, logs)
                click_mock.assert_not_called()
                capture_mock.assert_not_called()
                home_mock.assert_not_called()

    def test_retry_once_and_succeed(self):
        env = self._isolate_runtime(recover_to_home=[True])
        task, _events, _logs = self._make_daily_task()
        attempts = []

        def fail_then_succeed():
            attempts.append(1)
            if len(attempts) == 1:
                return task._step_failed("首次未见公会页")
            return True

        self.enterContext(
            mock.patch.object(task, "run_guild_sign_in", side_effect=fail_then_succeed)
        )
        home_check = self.enterContext(
            mock.patch.object(task, "_wait_for_home_confirmation", return_value=True)
        )

        self.assertTrue(task.run())
        self.assertEqual(len(attempts), 2)
        self.assertEqual(home_check.call_count, 1)
        self.assertEqual(env.recover_mock.call_count, 1)  # pre-run only
        self.assertEqual(task._why, "")
        self.assertIn("公会签到", str(task.info.get("完成", "")))
        self.assertNotIn("公会签到", str(task.info.get("失败", "")))

    def test_retry_twice_fails_keeps_last_reason(self):
        env = self._isolate_runtime(recover_to_home=[True, False, False])
        task, _events, _logs = self._make_daily_task()
        attempts = []

        def fail_twice():
            attempts.append(1)
            if len(attempts) == 1:
                return task._step_failed("首次失败原因")
            return task._step_failed("二次有效原因")

        self.enterContext(mock.patch.object(task, "run_guild_sign_in", side_effect=fail_twice))
        self.enterContext(mock.patch.object(task, "_wait_for_home_confirmation", return_value=True))

        self.assertFalse(task.run())
        self.assertEqual(len(attempts), 2)
        self.assertIn("二次有效原因", task._why)
        self.assertNotIn("首次失败原因", task._why)
        self.assertIn("公会签到", str(task.info.get("失败", "")))
        self.assertNotIn("公会签到", str(task.info.get("完成", "")))
        self.assertGreaterEqual(env.recover_mock.call_count, 2)

    def test_no_retry_when_home_unconfirmed(self):
        self._isolate_runtime(recover_to_home=[True, False, False])
        task, _events, _logs = self._make_daily_task()
        attempts = []

        def fail_once():
            attempts.append(1)
            return task._step_failed("页面异常")

        self.enterContext(mock.patch.object(task, "run_guild_sign_in", side_effect=fail_once))
        home_check = self.enterContext(
            mock.patch.object(task, "_wait_for_home_confirmation", return_value=False)
        )

        self.assertFalse(task.run())
        self.assertEqual(len(attempts), 1)
        self.assertEqual(home_check.call_count, 1)
        self.assertIn("页面异常", task._why)
        self.assertIn("公会签到", str(task.info.get("失败", "")))

    def test_outer_recovery_distinct_from_step_retry(self):
        env = self._isolate_runtime(recover_to_home=[True, True])
        task, _events, _logs = self._make_daily_task()
        attempts = []

        def fail_then_succeed_outer():
            attempts.append(1)
            if len(attempts) == 1:
                return task._step_failed("外层恢复对照")
            return True

        self.enterContext(
            mock.patch.object(task, "run_guild_sign_in", side_effect=fail_then_succeed_outer)
        )
        home_check = self.enterContext(
            mock.patch.object(task, "_wait_for_home_confirmation", return_value=False)
        )

        self.assertTrue(task.run())
        self.assertEqual(len(attempts), 2)
        self.assertEqual(home_check.call_count, 1)  # inner step did not retry
        self.assertEqual(env.recover_mock.call_count, 2)  # pre-run + outer recovery
        self.assertEqual(task._why, "")

    def test_no_guild_entry_on_home_skips_without_retry(self):
        dummy_frame = np.zeros((16, 16, 3), dtype=np.uint8)
        self._isolate_runtime(recover_to_home=[True])
        task, _events, _logs = self._make_daily_task()
        home_check = self.enterContext(
            mock.patch.object(task, "_wait_for_home_confirmation", return_value=True)
        )
        find_entry = self.enterContext(
            mock.patch.object(task, "_find_guild_entry", return_value=(False, dummy_frame))
        )
        self.enterContext(mock.patch.object(task, "_frame_confirms_home", return_value=True))

        self.assertTrue(task.run())
        self.assertEqual(find_entry.call_count, 1)
        self.assertEqual(home_check.call_count, 1)
        self.assertIn("公会签到", str(task.info.get("跳过", "")))
        self.assertNotIn("公会签到", str(task.info.get("完成", "")))
        self.assertNotIn("公会签到", str(task.info.get("失败", "")))
        self.assertEqual(task._why, "")

    def test_no_guild_entry_off_home_fails_counterexample(self):
        dummy_frame = np.zeros((16, 16, 3), dtype=np.uint8)
        self._isolate_runtime(recover_to_home=[True, False, False])
        task, _events, _logs = self._make_daily_task()
        self.enterContext(
            mock.patch.object(task, "_wait_for_home_confirmation", side_effect=[True, False])
        )
        self.enterContext(
            mock.patch.object(task, "_find_guild_entry", return_value=(False, dummy_frame))
        )
        self.enterContext(mock.patch.object(task, "_frame_confirms_home", return_value=False))

        self.assertFalse(task.run())
        self.assertIn("公会签到", str(task.info.get("失败", "")))
        self.assertNotIn("公会签到", str(task.info.get("跳过", "")))
        self.assertNotIn("公会签到", str(task.info.get("完成", "")))
        self.assertTrue(bool(task._why))

    def test_late_home_recovery_does_not_repeat_completed_sign_in(self):
        # Initial home succeeds, immediate return fails, outer recovery succeeds.
        env = self._isolate_runtime(recover_to_home=[True, False, True, True])
        task, _, _ = self._make_daily_task()
        with mock.patch.object(
            task, "run_guild_sign_in", side_effect=lambda: task._home_after_done("公会签到")
        ) as sign_in:
            result = task.run()
        sign_in.assert_called_once_with()
        self.assertFalse(result)
        self.assertIn("公会签到", task.info["完成"])
        self.assertIn("主页", task._why)
        self.assertEqual(env.recover_mock.call_count, 3)

    def test_sign_in_done_but_return_home_failed(self):
        dummy_frame = np.zeros((16, 16, 3), dtype=np.uint8)
        self._isolate_runtime(recover_to_home=[True, False, False, False])
        task, _events, _logs = self._make_daily_task()
        self.enterContext(mock.patch.object(task, "_wait_for_home_confirmation", return_value=True))
        self.enterContext(
            mock.patch.object(task, "_find_guild_entry", return_value=(True, dummy_frame))
        )
        self.enterContext(mock.patch.object(task, "_guild_entry_marked", return_value=False))
        self.enterContext(mock.patch.object(task, "_sleep_after_recognition"))
        self.enterContext(
            mock.patch.object(task, "_wait_guild_page", return_value=("page", "公告事项 公会商店"))
        )
        press_confirm = self.enterContext(
            mock.patch.object(
                task,
                "press_and_confirm",
                side_effect=lambda _name, _press, confirm, **_kw: bool(confirm()),
            )
        )
        self.enterContext(mock.patch.object(task, "_return_home_from_guild", return_value=False))

        self.assertFalse(task.run())
        self.assertEqual(press_confirm.call_count, 1)
        self.assertIn("公会签到", str(task.info.get("完成", "")))
        self.assertNotIn("公会签到", str(task.info.get("失败", "")))
        self.assertIn("主页", task._why)

    def test_batch_guild_child_and_legacy_slot_override_restore(self):
        env = self._isolate_runtime()
        guild_specs = self._production_children(GUILD_CHILD_KEY)
        self.assertEqual([c.config_key for c in guild_specs], [GUILD_CHILD_KEY])

        # 1. Real DailyTask.run wired through DailyBatchTask.run with legacy slot switches.
        with self.subTest(case="real_guild_run_with_legacy_slot_override"):
            guild_task, info_events, logs = self._make_daily_task(
                config_overrides={"公会签到成功等待秒数": 8.0}
            )
            original_config = guild_task.config
            original_snapshot = dict(original_config)
            waits = []

            def observe_sign_in():
                waits.append(guild_task.config["公会签到成功等待秒数"])
                return True

            self.enterContext(
                mock.patch.object(guild_task, "run_guild_sign_in", side_effect=observe_sign_in)
            )
            click_mock = self.enterContext(mock.patch.object(guild_task, "operate_click"))
            batch, resets = self._make_batch(
                guild_specs,
                {DailyTask: guild_task},
                config_overrides={GUILD_CHILD_KEY: True},
            )

            slot_settings = {
                GUILD_CHILD_KEY: {
                    "执行公会签到": False,
                    "执行一键收菜": True,
                    "执行游戏内容奖励": True,
                    "公会签到成功等待秒数": 15.0,
                }
            }
            slot_snapshot = copy.deepcopy(slot_settings)
            scheduled_start.mark_run_pending(True, tasks=[GUILD_CHILD_KEY], settings=slot_settings)

            self.assertTrue(batch.run(RUN_MODE_ALL))
            self.assertEqual(waits, [15.0])
            self.assertEqual(batch.info["完成"], "公会签到")
            batch.log_info.assert_any_call("一键完成日常：开始 公会签到。")
            self.assertNotIn(GUILD_CHILD_KEY, str(batch.log_info.call_args_list))
            self._assert_no_legacy_settle_events(guild_task, info_events, logs)
            click_mock.assert_not_called()
            self.assertIs(guild_task.config, original_config)
            self.assertEqual(guild_task.config, original_snapshot)
            self.assertEqual(guild_task._item_limit_seconds, 0)
            self.assertEqual(slot_settings, slot_snapshot)
            self.assertEqual(resets, [{"check_enabled": False}])

            # Subsequent normal run: slot override does not leak, original config intact.
            self.assertTrue(batch.run(RUN_MODE_ALL))
            self.assertEqual(waits, [15.0, 8.0])
            self._assert_no_legacy_settle_events(guild_task, info_events, logs)
            self.assertIs(guild_task.config, original_config)
            self.assertEqual(guild_task.config, original_snapshot)
            env.close_game.assert_not_called()
            env.shutdown.assert_not_called()

        # 2. Recording stand-in confirms batch tick stays off after slot run.
        with self.subTest(case="slot_tick_does_not_leak_to_normal_batch_ticks"):
            seen: list[object] = []
            stand_in = _RecordingChild(
                GUILD_CHILD_KEY,
                [],
                config={"自定义项": "base"},
                hook=lambda child: seen.append(child.config.get("自定义项")) or True,
            )
            orig_cfg = stand_in.config
            batch, _resets = self._make_batch(
                guild_specs,
                {DailyTask: stand_in},
                config_overrides={GUILD_CHILD_KEY: False},
            )
            scheduled_start.mark_run_pending(
                True,
                tasks=[GUILD_CHILD_KEY],
                settings={GUILD_CHILD_KEY: {"自定义项": "slot"}},
            )

            self.assertTrue(batch.run(RUN_MODE_ALL))
            self.assertEqual(seen, ["slot"])
            self.assertIs(stand_in.config, orig_cfg)
            self.assertEqual(stand_in.config, {"自定义项": "base"})
            self.assertFalse(batch.config[GUILD_CHILD_KEY])

            self.assertTrue(batch.run(RUN_MODE_ALL))
            self.assertEqual(seen, ["slot"])  # skipped on normal run

    def test_guild_and_settle_card_independence_and_counterexamples(self):
        self._isolate_runtime()
        subset = self._production_children(QUICK_HUNT_KEY, GUILD_CHILD_KEY, MISSION_CHILD_KEY)
        self.assertEqual(
            tuple(c.config_key for c in subset),
            (QUICK_HUNT_KEY, GUILD_CHILD_KEY, MISSION_CHILD_KEY),
        )

        def run_subset(batch_ticks: dict, *, slot_tasks: list[str] | None = None) -> list[str]:
            executed: list[str] = []
            guild_task, _events, _logs = self._make_daily_task()
            self.enterContext(
                mock.patch.object(
                    guild_task,
                    "run_guild_sign_in",
                    side_effect=lambda: executed.append(GUILD_CHILD_KEY) or True,
                )
            )
            children = {
                QuickHuntTask: _RecordingChild(QUICK_HUNT_KEY, executed),
                DailyTask: guild_task,
                MissionRewardTask: _RecordingChild(MISSION_CHILD_KEY, executed),
            }
            batch, _resets = self._make_batch(subset, children, config_overrides=batch_ticks)
            if slot_tasks is not None:
                scheduled_start.mark_run_pending(True, tasks=slot_tasks)
            self.assertTrue(batch.run(RUN_MODE_ALL))
            return executed

        with self.subTest(case="guild_only_does_not_run_settle"):
            self.assertEqual(
                run_subset(
                    {
                        QUICK_HUNT_KEY: False,
                        MISSION_CHILD_KEY: False,
                        GUILD_CHILD_KEY: True,
                    }
                ),
                [GUILD_CHILD_KEY],
            )

        # Counterexample ruling out "all settlement disabled": ticking a single settle member
        # in a legacy slot runs BOTH settle members in production order and skips guild.
        for slot_pick in (QUICK_HUNT_KEY, MISSION_CHILD_KEY):
            with self.subTest(case="legacy_slot_single_settle_member", slot_pick=slot_pick):
                self.assertEqual(
                    run_subset(
                        {
                            QUICK_HUNT_KEY: False,
                            MISSION_CHILD_KEY: False,
                            GUILD_CHILD_KEY: True,
                        },
                        slot_tasks=[slot_pick],
                    ),
                    [QUICK_HUNT_KEY, MISSION_CHILD_KEY],
                )

        with self.subTest(case="both_cards_enabled_run_in_production_order"):
            self.assertEqual(
                run_subset(
                    {
                        QUICK_HUNT_KEY: True,
                        MISSION_CHILD_KEY: True,
                        GUILD_CHILD_KEY: True,
                    }
                ),
                [QUICK_HUNT_KEY, GUILD_CHILD_KEY, MISSION_CHILD_KEY],
            )

        with self.subTest(case="single_settle_member_in_config_runs_both_settle_only"):
            self.assertEqual(
                run_subset(
                    {
                        QUICK_HUNT_KEY: False,
                        MISSION_CHILD_KEY: True,
                        GUILD_CHILD_KEY: False,
                    }
                ),
                [QUICK_HUNT_KEY, MISSION_CHILD_KEY],
            )

    def test_guild_stop_exceptions_propagate(self):
        stop_cases = (
            ("stop", TaskDisabledException("stop")),
            ("finish", FinishedException("done")),
        )

        # Real DailyTask.run (guarded_run) propagates TaskDisabled / Finished directly.
        for label, exc in stop_cases:
            with self.subTest(layer="daily_guarded_run", exc=label):
                env = self._isolate_runtime(recover_to_home=[True])
                task, _events, _logs = self._make_daily_task()
                calls = []

                def raise_in_guild(_e=exc):
                    calls.append(1)
                    raise _e

                self.enterContext(
                    mock.patch.object(task, "run_guild_sign_in", side_effect=raise_in_guild)
                )
                home_check = self.enterContext(
                    mock.patch.object(task, "_wait_for_home_confirmation")
                )

                with self.assertRaises(type(exc)) as ctx:
                    task.run()
                self.assertIs(ctx.exception, exc)
                self.assertEqual(len(calls), 1)
                home_check.assert_not_called()
                self.assertEqual(env.recover_mock.call_count, 1)  # pre-run only

        # Explicit outer transformation of PlayerSteppedIn in BaseBD2Task.guarded_run.

    def test_daily_guarded_run_takeover_cannot_go_home(self):
        self._isolate_runtime(recover_to_home=[True, False, False, False])
        task, _events, _logs = self._make_daily_task()
        calls = []

        def raise_takeover():
            calls.append(1)
            raise PlayerSteppedIn("takeover")

        self.enterContext(mock.patch.object(task, "run_guild_sign_in", side_effect=raise_takeover))
        home_check = self.enterContext(mock.patch.object(task, "_wait_for_home_confirmation"))

        self.assertFalse(task.run())
        self.assertEqual(len(calls), 1)
        home_check.assert_not_called()
        self.assertIn("动了游戏", str(task.info.get("状态", "")))

    def test_daily_guarded_run_takeover_restarts_from_home(self):
        env = self._isolate_runtime(recover_to_home=[True, True])
        task, _events, _logs = self._make_daily_task()
        calls = []

        def takeover_then_ok():
            calls.append(1)
            if len(calls) == 1:
                raise PlayerSteppedIn("takeover")
            return True

        self.enterContext(
            mock.patch.object(task, "run_guild_sign_in", side_effect=takeover_then_ok)
        )
        home_check = self.enterContext(mock.patch.object(task, "_wait_for_home_confirmation"))

        self.assertTrue(task.run())
        self.assertEqual(len(calls), 2)
        home_check.assert_not_called()
        self.assertEqual(env.recover_mock.call_count, 2)  # pre-run + _home_after_step_in

    def test_network_timeout_aborts_even_if_continue_on_failure_is_enabled(self):
        from src.utils.network_delay import TIMEOUT_MESSAGE
        from tests.test_network_delay import sample

        real_scope = problem_report.run_scope
        env = self._isolate_runtime()
        guild, _, _ = self._make_daily_task()
        original = guild.config
        later = []
        batch, resets = self._make_batch(
            self._production_children(GUILD_CHILD_KEY, MISSION_CHILD_KEY),
            {
                DailyTask: guild,
                MissionRewardTask: _RecordingChild(MISSION_CHILD_KEY, later),
            },
            config_overrides={"失败后继续": True, GUILD_CHILD_KEY: True, MISSION_CHILD_KEY: True},
        )

        now = [0.0]
        guild.sleep.side_effect = lambda seconds: now.__setitem__(0, now[0] + seconds)

        def delayed_sign_in():
            # 启动前仅回主页一次，超时之后不允许再次恢复。
            env.recover_mock.assert_called_once_with(guild)
            return guild.capture_frame()

        with (
            mock.patch.object(problem_report, "run_scope", real_scope),
            mock.patch.object(problem_report, "_ring", None),
            mock.patch.object(game_size, "keep_fixed", return_value=False),
            mock.patch("src.utils.network_delay.monotonic", side_effect=lambda: now[0]),
            mock.patch.object(
                guild.executor, "next_frame", create=True, return_value=sample("mail")
            ) as capture,
            mock.patch.object(guild, "run_guild_sign_in", side_effect=delayed_sign_in),
        ):
            self.assertFalse(batch.run(RUN_MODE_ALL))
        self.assertEqual(39, capture.call_count)
        self.assertEqual(60, now[0])
        self.assertIs(guild.config, original)
        self.assertEqual([{"check_enabled": False}], resets)
        self.assertEqual([], later)
        self.assertEqual(run_report.ENDED_ABORTED, batch._report_ended)
        rows = run_report.load(batch.batch_label)["rows"]
        self.assertEqual(run_report.FAIL, rows[0]["state"])
        self.assertEqual(TIMEOUT_MESSAGE, rows[0]["note"])
        env.recover_mock.assert_called_once_with(guild)
        env.close_game.assert_not_called()
        env.shutdown.assert_not_called()

    def test_batch_stop_restores_original_config(self):
        stop_cases = (
            ("stop", TaskDisabledException("stop")),
            ("finish", FinishedException("done")),
        )
        # DailyBatchTask mid-run stop on real DailyTask restores config & zeroes limit.
        pair_specs = self._production_children(GUILD_CHILD_KEY, MISSION_CHILD_KEY)
        for label, exc in stop_cases:
            with self.subTest(layer="batch_real_guild_stop", exc=label):
                env = self._isolate_runtime()
                guild_task, _events, _logs = self._make_daily_task(
                    config_overrides={"公会签到成功等待秒数": 8.0}
                )
                original_config = guild_task.config
                original_snapshot = dict(original_config)
                observed = {}
                guild_calls = []
                mission_calls: list[str] = []

                def stop_mid_guild(_e=exc):
                    guild_calls.append(1)
                    observed["is_overlay"] = guild_task.config is not original_config
                    observed["wait"] = guild_task.config.get("公会签到成功等待秒数")
                    observed["limit"] = guild_task._item_limit_seconds
                    raise _e

                self.enterContext(
                    mock.patch.object(guild_task, "run_guild_sign_in", side_effect=stop_mid_guild)
                )
                batch, resets = self._make_batch(
                    pair_specs,
                    {
                        DailyTask: guild_task,
                        MissionRewardTask: _RecordingChild(MISSION_CHILD_KEY, mission_calls),
                    },
                    config_overrides={
                        "失败后继续": True,
                        GUILD_CHILD_KEY: True,
                        MISSION_CHILD_KEY: True,
                    },
                )
                scheduled_start.mark_run_pending(
                    True,
                    tasks=[GUILD_CHILD_KEY, MISSION_CHILD_KEY],
                    settings={GUILD_CHILD_KEY: {"公会签到成功等待秒数": 19.0}},
                )

                with self.assertRaises(type(exc)) as ctx:
                    batch.run(RUN_MODE_ALL)
                self.assertIs(ctx.exception, exc)
                self.assertTrue(observed["is_overlay"])
                self.assertEqual(observed["wait"], 19.0)
                self.assertGreater(observed["limit"], 0)
                self.assertIs(guild_task.config, original_config)
                self.assertEqual(guild_task.config, original_snapshot)
                self.assertEqual(guild_task._item_limit_seconds, 0)
                self.assertEqual(resets, [{"check_enabled": False}])
                self.assertEqual(len(guild_calls), 1)
                self.assertEqual(mission_calls, [])
                self.assertEqual(batch._report_ended, run_report.ENDED_STOPPED)
                env.close_game.assert_not_called()
                env.shutdown.assert_not_called()

    def test_batch_takeover_restores_original_config(self):
        pair_specs = self._production_children(GUILD_CHILD_KEY, MISSION_CHILD_KEY)
        # Batch child boundary propagates PlayerSteppedIn directly and cleans up.
        with self.subTest(layer="batch_child_takeover_stop"):
            env = self._isolate_runtime()
            takeover_exc = PlayerSteppedIn("batch takeover")
            observed = {}
            mission_calls = []

            def raise_takeover_in_child(child):
                observed["is_overlay"] = child.config is not orig_child_cfg
                observed["limit"] = child._item_limit_seconds
                raise takeover_exc

            child_stand_in = _RecordingChild(
                GUILD_CHILD_KEY,
                [],
                config={"保留": 1},
                hook=raise_takeover_in_child,
            )
            orig_child_cfg = child_stand_in.config
            batch, resets = self._make_batch(
                pair_specs,
                {
                    DailyTask: child_stand_in,
                    MissionRewardTask: _RecordingChild(MISSION_CHILD_KEY, mission_calls),
                },
                config_overrides={
                    "失败后继续": True,
                    GUILD_CHILD_KEY: True,
                    MISSION_CHILD_KEY: True,
                },
            )

            with self.assertRaises(PlayerSteppedIn) as ctx:
                batch.run(RUN_MODE_ALL)
            self.assertIs(ctx.exception, takeover_exc)
            self.assertTrue(observed["is_overlay"])
            self.assertGreater(observed["limit"], 0)
            self.assertIs(child_stand_in.config, orig_child_cfg)
            self.assertEqual(child_stand_in.config, {"保留": 1})
            self.assertEqual(child_stand_in._item_limit_seconds, 0)
            self.assertEqual(resets, [{"check_enabled": False}])
            self.assertEqual(mission_calls, [])
            self.assertEqual(batch._report_ended, run_report.ENDED_STOPPED)
            env.close_game.assert_not_called()
            env.shutdown.assert_not_called()


if __name__ == "__main__":
    unittest.main()
