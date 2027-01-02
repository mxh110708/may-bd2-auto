from __future__ import annotations

import os
import subprocess
import time
from collections import ChainMap
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path

from ok import BaseTask
from ok.task.exceptions import FinishedException, TaskDisabledException
from qfluentwidgets import FluentIcon

from src.tasks import GatherTask as gather
from src.tasks import (
    failure_reason,
    login_resume,
    problem_report,
    run_report,
    setup_check,
    weekly_ticks,
)
from src.tasks.AffinityTalkTask import AffinityTalkTask
from src.tasks.CraftGearTask import CraftGearTask
from src.tasks.DailyTask import DailyTask
from src.tasks.DoomBookTask import DoomBookTask
from src.tasks.EventBattleTask import EventBattleTask
from src.tasks.EventRewardTask import EventRewardTask
from src.tasks.FreeDiamondTask import FreeDiamondTask
from src.tasks.GearTasks import DailyRefineTask
from src.tasks.GluTalkTask import GluTalkTask
from src.tasks.JunkGearTask import AFTER_SETTLE_KEY, JunkGearTask
from src.tasks.map_trade.phase_ledger import ONLY_INCOMPLETE_KEY
from src.tasks.MapCollectionTask import MapCollectionTask
from src.tasks.MapTradeTask import MapTradeTask
from src.tasks.PVPTask import PVPTask
from src.tasks.QuickHuntTask import QuickHuntTask
from src.tasks.RedemptionTowerTask import RedemptionTowerTask
from src.tasks.RewardClaimTasks import (
    MailRewardTask,
    MissionRewardTask,
    PassRewardTask,
    VoteRewardTask,
)
from src.tasks.run_history import day_start_ts
from src.tasks.steal import with_map_run
from src.tasks.StealTask import StealTask
from src.tasks.task_config import TaskConfig, config_issue, read_settings
from src.tasks.task_names import GUILD_CHILD_KEY, OPT_IN_DAILIES, task_label, ticked
from src.tasks.task_notifications import (
    log_task_completion,
    suppress_task_completion_notifications,
)
from src.utils import game_process, game_size, keep_awake, scheduled_start
from src.utils.network_delay import NetworkDelay
from src.utils.stop_exc import reraise_if_stopping
from src.utils.task_clock import PauseAware

RUN_MODE_ALL = "all"
RUN_MODE_INCOMPLETE = "incomplete"
_VALID_RUN_MODES = frozenset({RUN_MODE_ALL, RUN_MODE_INCOMPLETE})
# 「执行剩余」等请求的 run_mode 有效期：覆盖冷启动拉起游戏到设备就绪的
# 常规耗时；超时未消费即作废，防止启动失败后的残留模式被手动点击继承。
REQUESTED_RUN_MODE_VALIDITY_SECONDS = 600.0
# 「完成日常后自动关机」的关机倒计时秒数：留出执行 shutdown /a 取消的窗口。
SHUTDOWN_COUNTDOWN_SECONDS = 60
# Leo 2026-10-20: the player may have the game closed once everything is done
# with no failure (off by default); the tool says so once after the update.
CLOSE_GAME_KEY = "完成日常后关闭游戏"
# A player asked (2026-11-02, Leo 「让他选择」): close the game when the run
# ends even if some item failed.  The old rule stays the default.
CLOSE_GAME_WHEN_KEY = "关闭游戏时机"
CLOSE_WHEN_CLEAN = "全部成功才关"
CLOSE_WHEN_ALWAYS = "跑失败也关"
CLOSE_WHEN_OPTIONS = (CLOSE_WHEN_CLEAN, CLOSE_WHEN_ALWAYS)
# Leo 2026-11-08 「桌面分身完成日常后自动关闭桌面分身」: a run in the 桌面分身
# ends the clone (game and tool with it) when done; same 什么时候关 choice.
# Off by default; does nothing for a run on the player's own desktop.
CLOSE_CLONE_KEY = "完成日常后关闭分身"
# Leo 2026-11-08 「像玩家直接关闭视窗那样 关游戏 或是 在桌面程式端重开」: the
# same two ways the clone window's X offers.
CLOSE_CLONE_HOW_KEY = "关闭分身方式"
# A player asked (2026-11-16, Leo forwarded it): 打开就自动跑日常 can run in
# the 桌面分身 instead of on the player's own desktop.  Shown on 首页 under the
# box; 定时启动 has its own choice (scheduled_start.Settings.in_clone).
AUTO_WHERE_KEY = "打开就跑在哪"
AUTO_WHERE_HERE = "在桌面跑"
AUTO_WHERE_CLONE = "在桌面分身跑"
AUTO_WHERE_OPTIONS = (AUTO_WHERE_HERE, AUTO_WHERE_CLONE)
# Shown first on the 桌面分身 window's switch: the clone is left open.
CLOSE_CLONE_KEEP = "不关"
CLOSE_CLONE_JUST = "关闭游戏"
CLOSE_CLONE_MOVE = "在桌面重开"
CLOSE_CLONE_HOW_OPTIONS = (CLOSE_CLONE_JUST, CLOSE_CLONE_MOVE)
CLOSE_CLONE_NOTE = "已完成，已按设置关闭桌面分身"
# The 结算 report and the 跑完通知 go out first.
CLOSE_CLONE_DELAY_SECONDS = 5.0
CLOSE_GAME_NOTE = "全部完成，已按设置关闭游戏"
CLOSE_GAME_FAILED_NOTE = "全部完成，但未能关闭游戏，请手动关闭"
CLOSE_GAME_AFTER_FAIL_NOTE = "运行结束（存在失败项），已按设置关闭游戏"
CLOSE_GAME_AFTER_FAIL_FAILED_NOTE = "运行结束，但未能关闭游戏，请手动关闭"
NEW_DAILIES = ("救赎之塔", "亲密度谈心")
CLONE_NO_SHUTDOWN_NOTE = "已开启完成后自动关机，但本次运行在桌面分身中，已跳过关机"
# 游戏闪退或回到标题画面后最多接着跑几次（同一次开始的一键日常里）；再有就停下。
CRASH_RESTARTS_MAX = 2
# A closed game may be the player's doing (the taskbar, the window's X): this
# long to press 停止 before it is opened again (decision 9 of the 10-10 plan, its default).
REOPEN_COUNTDOWN_SECONDS = 10
CRASH_NOTE = "游戏闪退了"
CRASH_DONE_NOTE = "中断前已经做完"


def _schedule_system_shutdown(seconds: int) -> bool:
    """Schedule a Windows shutdown via System32 shutdown.exe.

    shutdown.exe 注册计划后立即退出，返回值即计划是否被系统接受；不等待
    倒计时。使用绝对路径防止安装目录内同名可执行文件顶替，并以
    CREATE_NO_WINDOW 避免在 GUI 进程里闪出控制台窗口。
    """
    command = [
        os.path.join(
            os.environ.get("SystemRoot", r"C:\Windows"),
            "System32",
            "shutdown.exe",
        ),
        "/s",
        "/t",
        str(int(seconds)),
    ]
    result = subprocess.run(
        command,
        capture_output=True,
        timeout=10,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return result.returncode == 0


# A stuck reason names the step and what it waited for (「在活动页（挑战战斗15：
# 准备快速战斗） 10 秒没走到下一步…」): longer than a 状态 tail.
FAILURE_NOTE_WHY_CHARS = 80


def failure_note(task) -> str:
    """Why a child returned False, in a few words for the summary page.

    Tasks put their last stage into 状态, mostly as "<name>失败：<why>。" or
    "<name><stage>失败。"; the task name and the generic words are dropped.
    """
    from src.tasks.BaseBD2Task import task_info_snapshot

    info = task_info_snapshot(task)
    text = str(info.get("状态", "") or "").strip().rstrip("。.")
    name = str(getattr(task, "name", "") or "")
    if name and text.startswith(name):
        text = text[len(name) :]
    for prefix in ("失败：", "失败:", "：", ":"):
        if text.startswith(prefix):
            text = text[len(prefix) :]
    text = text.strip()
    if text in {"", "失败", "结束", "完成", "中止", "启动"} or failure_reason.started_only(
        text, name
    ):
        # 状态 still says only that it started (a stuck watch ended the run,
        # player v0.3.23 2026-11-17 「启动活动每日战斗，已回主页」): the reason
        # the run noted is what the summary needs.
        why = str(getattr(task, "_why", "") or "").strip().rstrip("。.")
        return why[:FAILURE_NOTE_WHY_CHARS] if why else "没有做完"
    return text[:40]


@dataclass(frozen=True)
class DailyBatchChild:
    config_key: str
    task_class: type[BaseTask]
    # 周常 in 一键日常 (Leo 2026-10-09): skipped once done this game week.
    weekly: bool = False


@dataclass
class _BatchProgress:
    """保留配置键用于调度与重启，仅在发布进度时转换为显示名。"""

    info_set: Callable[[str, str], None]
    completed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    unselected: list[str] = field(default_factory=list)
    # 运行跨过日界时仍按开始时已完成的项目判定关机，不能重新查询今日记录。
    pre_completed: list[str] = field(default_factory=list)

    def publish(self) -> None:
        self.info_set("完成", "、".join(map(task_label, self.completed)) or "-")
        self.info_set("失败", "、".join(map(task_label, self.failed)) or "-")
        self.info_set("跳过", "、".join(map(task_label, self.skipped)) or "-")

    def skip(self, key: str, *, already_done: bool = False) -> None:
        self.skipped.append(key)
        if already_done:
            self.pre_completed.append(key)
        self.publish()

    def fail(self, key: str) -> None:
        self.failed.append(key)
        self.publish()


# 暂停和等待鼠标的时间不计入单项运行时限。
ITEM_LIMIT_MINUTES = 45
ITEM_LIMIT_MINUTES_BY_KEY = {
    "跑商": 90,
    "每周跑图": 150,  # 7 character cards + event cards, also steals on its way
    "偷窃": 120,
}


def item_limit_seconds(config_key: str) -> float:
    return 60.0 * ITEM_LIMIT_MINUTES_BY_KEY.get(config_key, ITEM_LIMIT_MINUTES)


# 保留配置和旧时段使用的子任务名。游戏内的一键进行由快速狩猎触发。
QUICK_HUNT_KEY = "快速狩猎"

# 偷窃 rides right behind 每周跑图 (ordered_children).
STEAL_CHILD_KEY = "偷窃"
GATHER_CHILD_KEY = gather.LABEL

DAILY_BATCH_CHILDREN = (
    # 先做每日结算，后续分解可处理免费抽取和战斗获得的新装备。
    # 领取任务奖励留在日常后段，补领本轮新完成的任务。公会签到单独控制。
    DailyBatchChild(QUICK_HUNT_KEY, QuickHuntTask),
    DailyBatchChild(GUILD_CHILD_KEY, DailyTask),
    DailyBatchChild("自动PVP", PVPTask),
    DailyBatchChild("活动每日战斗", EventBattleTask),
    # 恶魔城 救赎之塔 快速战斗 (Leo 2026-10-21).
    DailyBatchChild("救赎之塔", RedemptionTowerTask),
    # 周常 run with the daily ones and are skipped once done this week (Leo
    # 2026-10-09, YES-BD2 issue #1: no separate 一键完成周常).
    DailyBatchChild("末日之书", DoomBookTask, weekly=True),
    # On the gear the 抽抽乐 and the battles above just gave.
    DailyBatchChild("低星装备强化分解", JunkGearTask),
    # After 低星装备: refines with what the dismantling gave.  Out of the daily run
    # on 12-03 (Leo 「现在不需要每日精炼了」), back on 12-04 (Leo 「然后把每日
    # 炼制加回来」).
    DailyBatchChild("每日精炼一次", DailyRefineTask),
    # After 低星装备, so the gear just made is never dismantled.
    DailyBatchChild("制作装备", CraftGearTask, weekly=True),
    # Leo 2026-10-21: LV20 costumes talked up to 15/15, three talks a day below.
    DailyBatchChild("亲密度谈心", AffinityTalkTask),
    DailyBatchChild("格鲁Talk", GluTalkTask),
    # 料理 in 跑商 is a weekly mission (12-03 notice), so before 任务奖励.
    DailyBatchChild("跑商", MapTradeTask),
    # 每日结算's last item, kept at the end: missions everything above
    # finished (镜中之战, 料理, 公会签到 ...) are claimed here.
    DailyBatchChild("领取任务奖励", MissionRewardTask),
    # 收尾：通行证（通行证任务依赖每日任务完成数），再收邮件。
    DailyBatchChild("领取通行证", PassRewardTask),
    # 免费礼包发往商品邮箱，领取邮件前先处理。
    DailyBatchChild("领取免费钻石", FreeDiamondTask),
    DailyBatchChild("领取邮件", MailRewardTask),
    # Red-badged 活动 pages after the mail (Leo 2026-10-03), before the long map run.
    DailyBatchChild("领取活动奖励", EventRewardTask),
    # Weekly progress, spread over the days: at most 7 cards a day.  Last of
    # all, after the mail (Leo 2026-10-03), so the long run never holds up
    # the daily rewards.
    # 人气投票 (12-03 to about 12-30, Leo 「最后面多一个人气投票 … 只要点领取就好」):
    # its 投票券任务 count today's missions, 镜中之战 and 料理, so after all
    # the daily items; before the long map run, which it does not need.  It
    # ends at once when the home screen has no 人气投票 icon any more.
    DailyBatchChild("领取人气投票", VoteRewardTask),
    DailyBatchChild(GATHER_CHILD_KEY, gather.GatherTask),
    DailyBatchChild("每周跑图", MapCollectionTask),
    DailyBatchChild(STEAL_CHILD_KEY, StealTask, weekly=True),
)

# 每周跑图 runs last by default; the player can move it to the front on 首页
# (Leo 2026-10-21), so the long map run goes first instead.
MAP_CHILD_KEY = "每周跑图"
# 镜中之战 in 背景模式 (Leo 2026-12-05) goes on at 主页 while the next items
# run.  Before these items (they count today's 镜中之战 once it is finished)
# and at the end, one look: its result is opened only when the icon says 完成
# (Leo 「要看到完成才点开 不然都不用管」); nothing is waited for.
PVP_FINISH_BEFORE_KEYS = ("领取任务奖励", "领取人气投票")
# The 每日结算 card's items (src.ui.shell.data.SETTLE_PARTS): one switch.
SETTLE_CHILD_KEYS = (QUICK_HUNT_KEY, "领取任务奖励")
VOTE_CHILD_KEY = "领取人气投票"
MAP_FIRST_KEY = "每周跑图最先跑"


def ordered_children(children, map_first: bool) -> tuple:
    """``children`` with 每周跑图 moved to the front when ``map_first``; 偷窃
    always right behind it."""
    children = tuple(children)
    pair = tuple(child for child in children if child.config_key == MAP_CHILD_KEY)
    if pair:
        pair += tuple(child for child in children if child.config_key == STEAL_CHILD_KEY)
    rest = tuple(child for child in children if child not in pair)
    if map_first:
        return pair + rest
    if not pair:
        return children
    return rest + pair


class ChildBatchTask(PauseAware, BaseTask):
    """Run selected home-to-home child tasks in a fixed safe order.

    Shared by the daily and weekly batches; neither inherits from the other so
    ``executor.get_task_by_class`` (an isinstance lookup) never confuses them.
    """

    batch_label = "一键完成日常"

    status_keys = [
        "状态",
        "运行模式",
        "当前子任务",
        "完成",
        "失败",
        "跳过",
        "Log",
        "Warning",
        "Error",
    ]
    child_tasks = DAILY_BATCH_CHILDREN

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = self.batch_label
        self.description = (
            "按顺序执行已开启的每日结算（快速狩猎和一键进行，抽抽乐、收菜、常客一起领）、公会签到、PVP、活动战斗、救赎之塔、"
            "末日之书、低星装备强化分解、精炼、制作装备、谈心、跑商，再领任务奖励、通行证和邮件。"
        )
        self.icon = FluentIcon.COMPLETED
        self.group_name = "日常/周常"
        self.group_icon = FluentIcon.CALENDAR
        self.visible = True
        self._requested_run_mode = RUN_MODE_ALL
        self._start_after_login = False

        child_keys = [child.config_key for child in self.child_tasks]
        self.default_config.update(
            {
                "失败后继续": True,
                CLOSE_GAME_KEY: False,
                CLOSE_GAME_WHEN_KEY: CLOSE_WHEN_CLEAN,
                CLOSE_CLONE_KEY: False,
                CLOSE_CLONE_HOW_KEY: CLOSE_CLONE_JUST,
                "完成日常后自动关机": False,
                # Ticked on 首页 (src/ui/shell/autorun.py, Leo 2026-10-09).
                "打开工具时自动开始": False,
                AUTO_WHERE_KEY: AUTO_WHERE_HERE,
                **{key: key not in OPT_IN_DAILIES for key in child_keys},
            }
        )
        self.config_description.update(
            {
                "失败后继续": (
                    "某个子任务失败时，先尝试回到主页（关闭弹窗、按返回、从地图回主页），"
                    "成功回到主页就继续执行后面的子任务；回不到主页才停止。"
                ),
                CLOSE_GAME_KEY: "一键完成日常完成后关闭游戏。",
                CLOSE_CLONE_KEY: (
                    "在桌面分身里跑时，完成关掉桌面分身（分身里的游戏和工具一起关）；"
                    "在自己桌面跑时不做。什么时候关照上面的选择。"
                ),
                CLOSE_CLONE_HOW_KEY: (
                    "关闭游戏：分身和游戏一起关。在桌面重开：关掉分身后在你的桌面打开游戏。"
                ),
                CLOSE_GAME_WHEN_KEY: (
                    "全部成功才关：没有任何一项跑失败、且全部已启用子任务今日均已完成才关。"
                    "跑失败也关：完成就关，有项目跑失败或中途出错停下也关。"
                    "关闭游戏、关闭分身、自动关机都照这个。"
                ),
                "完成日常后自动关机": (
                    "完成后 60 秒倒计时自动关机，什么时候关照上面的选择："
                    "全部成功才关是没有失败且全部已启用子任务今日均已完成"
                    "（含运行前就已完成的项目）；跑失败也关是有项目失败也关机。"
                    "期间在系统命令行执行 shutdown /a 可取消。"
                ),
                "打开工具时自动开始": (
                    "打开工具几秒后自动开始，只跑今天还没做的（周常是本周）；"
                    "游戏没开会自己打开并登录。"
                ),
                **{key: f"是否在{self.batch_label}中执行{task_label(key)}。" for key in child_keys},
            }
        )
        self.config_type.update(
            {
                CLOSE_GAME_WHEN_KEY: {
                    "type": "drop_down",
                    "options": list(CLOSE_WHEN_OPTIONS),
                },
                CLOSE_CLONE_HOW_KEY: {
                    "type": "drop_down",
                    "options": list(CLOSE_CLONE_HOW_OPTIONS),
                },
                AUTO_WHERE_KEY: {
                    "type": "drop_down",
                    "options": list(AUTO_WHERE_OPTIONS),
                },
            }
        )

    def request_run_mode(self, run_mode: str, by_player: bool = False) -> None:
        """Select the next executor-driven run without persisting UI config.

        请求带有效期（覆盖启动器拉起游戏到设备就绪的常规耗时）：启动失败
        （do_start 异步失败、设备无法就绪）时 run() 不会执行、请求无法被
        消费，过期后自动作废，避免残留的「仅执行今日未完成」被之后的
        手动点击静默继承。

        ``by_player``: the player pressed 开始 (not 打开就自动跑, not the run
        after 闪退): an item that just failed runs again instead of waiting.
        """
        self._requested_run_mode = self._validate_run_mode(run_mode)
        self._requested_by_player = bool(by_player)
        self._requested_run_mode_deadline = time.monotonic() + REQUESTED_RUN_MODE_VALIDITY_SECONDS

    def cancel_resume(self) -> None:
        """Forget a run that was to go on after a login (闪退 or the title
        screen): Stop during the wait, or a new start by the player."""
        with login_resume.lock:
            if (
                self.batch_label == "一键完成日常"
                and (getattr(self, "_start_after_login", False) or login_resume.queued(self))
            ):
                scheduled_start.mark_run_pending(False)
            login_resume.cancel(self)
            self._clear_resume_state()

    def _clear_resume_state(self) -> None:
        self._scheduled_run = False
        self._requested_run_mode_deadline = 0.0
        self._resuming_after_crash = False
        self._done_before_crash = set()
        self._crash_restarts = 0

    @staticmethod
    def _validate_run_mode(run_mode: str) -> str:
        if run_mode not in _VALID_RUN_MODES:
            raise ValueError(f"unsupported daily batch run mode: {run_mode}")
        return run_mode

    def _take_run_mode(self, explicit_run_mode: str | None) -> str:
        requested = getattr(self, "_requested_run_mode", RUN_MODE_ALL)
        self._requested_run_mode = RUN_MODE_ALL
        self._started_by_player = (
            getattr(self, "_requested_by_player", False) and explicit_run_mode is None
        )
        self._requested_by_player = False
        if requested != RUN_MODE_ALL and time.monotonic() > getattr(
            self, "_requested_run_mode_deadline", 0.0
        ):
            requested = RUN_MODE_ALL
        return self._validate_run_mode(explicit_run_mode or requested)

    def _delay_child_schedule(
        self, schedule_store, child_name: str, ok: bool, now: float | None = None
    ) -> None:
        """ALAS 式 task_delay：子任务结束后按策略推迟 next_run 并落盘。

        两种运行模式都记录；无调度策略的子任务由账本自行忽略。
        """
        if schedule_store is None:
            return
        try:
            if now is None:
                schedule_store.delay_after_run(child_name, ok=ok)
            else:
                schedule_store.delay_after_run(child_name, ok=ok, now=now)
        except Exception as exc:  # 调度账本失败不影响子任务结果
            reraise_if_stopping()
            self.log_error(f"{self.batch_label}：记录 {child_name} 的调度时间失败。", exc)

    def _auto_login_pending(self) -> bool:
        """自动登录启用且未完成时为 True。

        执行器中 onetime 出队优先于登录 trigger，且 onetime 运行期间 trigger
        不执行：手动点开始且游戏冷启动时立即跑子任务，只会在登录页/公告页上
        把主页确认烧超时并中止整批，登录完成后也没有任何机制重新拉起批次。
        """
        try:
            from src.tasks.trigger.AutoLoginTask import AutoLoginTask
        except ImportError:  # pragma: no cover - 任务注册表缺失时的极端场景
            return False
        login_task = self.executor.get_task_by_class(AutoLoginTask)
        if login_task is None:
            return False
        if not bool(getattr(login_task, "_enabled", True)):
            return False
        return not bool(getattr(login_task, "_finished", False))

    @classmethod
    def release_after_login(cls, executor) -> bool:
        """自动登录落定后放行被门控挂起的批次；返回是否有批次被放行。"""
        batch = executor.get_task_by_class(cls)
        if not login_resume.release(batch, executor):
            return False
        if getattr(batch, "_requested_run_mode", RUN_MODE_ALL) != RUN_MODE_ALL:
            # A long login (patch download) must not expire "执行剩余" into
            # a full run that repeats purchases done today.
            batch._requested_run_mode_deadline = (
                time.monotonic() + REQUESTED_RUN_MODE_VALIDITY_SECONDS
            )
        batch.log_info(f"{cls.batch_label}：自动登录已完成，开始执行。")
        return True

    def _settle_login_in_game(self) -> bool:
        """Started on an in-game page other than home: go home and let the
        pending auto-login count as done instead of waiting for a login
        screen that never comes (live 2026-09-29, started on the event page).
        """
        try:
            from src.tasks.recovery import in_game_page, recover_to_home
            from src.tasks.trigger.AutoLoginTask import AutoLoginTask
        except ImportError:  # pragma: no cover
            return False
        login_task = self.executor.get_task_by_class(AutoLoginTask)
        if login_task is None or getattr(login_task, "_state", "") not in (
            "waiting",
            "browndustx",  # also set by a pixel-only hit on dark in-game frames
        ):
            # A confirm/update/download step already seen: let login finish.
            return False
        try:
            if not in_game_page(login_task) or not recover_to_home(login_task):
                return False
        except (TaskDisabledException, FinishedException):
            raise
        except Exception as exc:
            reraise_if_stopping()
            self.log_error(f"{self.batch_label}：检查是否已在游戏内失败。", exc)
            return False
        return login_task.finish_in_game()

    def run(self, run_mode: str | None = None):
        if not login_resume.begin(self):
            return False
        config = getattr(self, "config", None)
        reason = config_issue(config)
        if isinstance(config, _DailyConfig) and config.clone_reload_failed:
            reason = "分身读取日常配置失败，请检查配置后重试"
        self.player_stepped_in = False  # left by a run stopped while paused
        if not reason and self._auto_login_pending() and not self._settle_login_in_game():
            # 门控期间不消费注入的 run_mode，放行后的正式运行再取。
            with login_resume.lock:
                if not self._auto_login_pending():
                    return login_resume.reject(self, "等待期间自动登录已关闭，本次任务未执行。")
                if not login_resume.wait(self):
                    return False
            self.info_set("状态", "正在等待自动登录，进入主页后将自动开始。")
            self.log_info(f"{self.batch_label}：自动登录未完成，待登录完成后自动开始。")
            return True
        run_mode = self._take_run_mode(run_mode)
        if not getattr(self, "_resuming_after_crash", False):
            # A start by the player: the count of 闪退 restarts begins again.
            self._clear_resume_state()
        elif getattr(self, "_done_before_crash_day", None) != day_start_ts():
            # 08:00 passed while it logged in again: that was yesterday's work.
            self._done_before_crash = set()
        if not getattr(self, "_resuming_after_crash", False):
            # A 定时启动 slot's own items (Leo 2026-10-29); the player's
            # ticks stay as they are.  Kept over a 闪退 restart.
            mine = self.batch_label == "一键完成日常"
            self._slot_ticks = scheduled_start.take_run_tasks() if mine else None
            # And each item's settings for this run only (镜中之战's 倍数 ...).
            self._slot_settings = scheduled_start.take_run_settings() if mine else {}
        self._run_mode = run_mode
        self._resuming_after_crash = False
        self._end_clone_after_run = False
        # No 「允许一键运行」 (启用) switch any more (player 2026-11-05, Leo
        # 「直接移除他」): saved off, every press ended at once with nothing
        # run and no word why.  Pressing the button is the permission.

        # Once for the whole batch: the children then find a fixed size, or a
        # notice still within its gap.  The window is put back as it was when
        # the batch ends (player 2026-11-27).
        # The 问题摘要 record of the whole batch; its children's problems go in it.
        # ok-script's display request is given back however the run ends.
        with (
            nullcontext() if reason else game_size.fixed_for_run(self),
            problem_report.run_scope(self),
            keep_awake.released_after(True),
        ):
            # The 跑完的结算 page reads this report; it is saved however the run
            # ends (Stop and errors included).
            self._begin_report(run_mode, sync_weekly=not reason)
            # 定时启动 started this run (Leo 2026-10-22): its own 做完关闭游戏 /
            # 做完关机 apply too, and the report says so.
            self._scheduled_run = self.batch_label == "一键完成日常" and (
                scheduled_start.take_run_pending()
            )
            if self._scheduled_run:
                run_report.mark("scheduled", True)
            self._report_ended = run_report.ENDED_ERROR
            try:
                if reason:
                    self._why = reason
                    self.info_set("状态", reason)
                    self.log_warning(reason)
                    return False
                if self._setup_stops():
                    return False
                return self._run_children(run_mode)
            except NetworkDelay as exc:
                self._report_ended = run_report.ENDED_ABORTED
                self._why = str(exc)
                self.info_set("状态", self._why)
                return False
            except (TaskDisabledException, FinishedException, SystemExit):
                self._report_ended = run_report.ENDED_STOPPED
                self._record_stopped_progress()
                raise
            except Exception:
                # The tool itself broke off (Leo 2026-11-02 「跑程式失败」):
                # 跑失败也关 still closes the game before the error goes on.
                reraise_if_stopping()
                self._maybe_close_game_after_failures()
                self._maybe_shutdown_after_failures()
                self._plan_close_clone(clean=False)
                raise
            finally:
                run_report.finish(self._report_ended)
                self._close_clone_if_planned()

    def _map_run_steals(self) -> bool:
        """每周跑图 runs in this batch with 跑图时顺便偷窃 on."""
        if not any(child.config_key == MAP_CHILD_KEY for child in self.child_tasks):
            return False
        if not self._ticked(MAP_CHILD_KEY):
            return False
        task = self._child_task(MapCollectionTask)
        own = (getattr(self, "_slot_settings", None) or {}).get(MAP_CHILD_KEY) or {}
        return with_map_run.wanted(ChainMap(own, getattr(task, "config", None) or {}))

    def _steal_child_handles_catch_up(self) -> bool:
        """一键日常中若「偷窃」已勾选且紧随「每周跑图」执行，则由「偷窃」负责补偷未顺路 NPC，
        避免补偷失败错误归因到「每周跑图」或重复执行两次补偷。"""
        return (
            any(child.config_key == STEAL_CHILD_KEY for child in self.child_tasks)
            and self._ticked(STEAL_CHILD_KEY)
            and self._child_task(StealTask) is not None
        )

    def _ticked(self, key: str) -> bool:
        """This run does ``key``: the 定时启动 slot's own list, else the tick."""
        if key == VOTE_CHILD_KEY and self._vote_over():
            return False  # the event is over; its card is gone too
        slot = getattr(self, "_slot_ticks", None)
        if key in SETTLE_CHILD_KEYS:
            # One switch for the 每日结算 card: 一键进行 needs every row (Leo
            # 2026-12-03 「没有全开 就不能点一键了」).  An item switched off
            # alone before that (old config, old slot list) runs with the rest.
            if slot is not None:
                return any(part in slot for part in SETTLE_CHILD_KEYS)
            return any(bool(self.config.get(part, True)) for part in SETTLE_CHILD_KEYS)
        if slot is not None:
            return key in slot
        return ticked(self.config, key)

    def _vote_over(self) -> bool:
        for child in self.child_tasks:
            if child.config_key == VOTE_CHILD_KEY:
                try:
                    task = self._child_task(child.task_class)
                    return bool(task is not None and task.event_over())
                except Exception:
                    reraise_if_stopping()
                    return False
        return False

    def _setup_stops(self) -> bool:
        """One look at the game's settings before the first item (差异化点子 5).

        A reminder only (Leo 2026-10-09 「5提醒就好了」); the tool reads the
        繁中 game too since 繁中 support, so only a look() notice stops it.
        Nor does anything start when the account list cannot be read: whose
        records these are is unknown.
        """
        notice = setup_check.accounts_stop(self)
        reason = "账号清单读不出来"
        if not notice:
            self.info_set("状态", f"{self.batch_label}：开跑前看一眼游戏设定。")
            notice = setup_check.look(self)
            reason = "开跑前检查没过"
        if not notice:
            return False
        run_report.set_notice(notice)
        self.info_set("状态", f"{self.batch_label}中止：{reason}，没有开始跑。")
        self._report_ended = run_report.ENDED_SETUP
        return True

    def _record_stopped_progress(self) -> None:
        """Stop pressed: keep the children done so far so 继续 skips them."""
        from src.tasks.run_history import default_store

        try:
            default_store().record_stopped_batch(self)
        except Exception as exc:  # never let the record hide the Stop
            reraise_if_stopping()
            self.log_error(f"{self.batch_label}：记录停止前已完成的子任务失败。", exc)

    def _begin_report(self, run_mode: str, *, sync_weekly: bool = True) -> None:
        # 周常勾选项先更新，报表和执行清单使用同一份状态。配置读取失败时保留原记录。
        if sync_weekly:
            from src.tasks.run_history import default_store

            self._sync_weekly_ticks(default_store())
        rows = []
        for child in self.child_tasks:
            if not self._ticked(child.config_key):
                continue
            task = self._child_task(child.task_class)
            name = str(getattr(task, "name", None) or child.config_key)
            rows.append((child.config_key, task_label(name)))
        run_report.begin(
            self.batch_label,
            "仅执行今日未完成" if run_mode == RUN_MODE_INCOMPLETE else "全部已启用子任务",
            rows,
        )

    # 一键日常 takes a 周常's tick away once it is done this week (weekly_ticks).
    untick_weekly_done = False

    def _sync_weekly_ticks(self, history) -> list[str]:
        if not self.untick_weekly_done:
            return []
        pairs = []
        for child in self.child_tasks:
            if child.weekly:
                task = self._child_task(child.task_class)
                name = str(getattr(task, "name", None) or child.config_key)
                pairs.append((child.config_key, name))
        if not pairs:
            return []
        changed = weekly_ticks.sync(self.config, pairs, history.last_run)
        for key in changed:
            if self.config.get(key, True):
                self.log_info(f"{self.batch_label}：{key} 新的一周，重新勾选。")
            else:
                self.log_info(f"{self.batch_label}：{key} 本周已做完，取消勾选。")
        return changed

    def _run_children(self, run_mode: str) -> bool:
        only_incomplete = run_mode == RUN_MODE_INCOMPLETE
        from src.tasks import scheduler as task_scheduler
        from src.tasks.run_history import default_store

        history = default_store() if only_incomplete else None
        schedule_store = task_scheduler.default_store()

        progress = _BatchProgress(self.info_set)
        # Crash recovery needs the live list, including every successful child so far.
        self._completed_keys = progress.completed
        done_before_crash = set(getattr(self, "_done_before_crash", None) or ())
        stop_remaining = False
        # Each child's own finish time: run_history stamps children with it,
        # not with the batch's end (a child done at 07:58 is yesterday's).
        self._child_finished: dict[str, float] = {}
        self._child_started: dict[str, float] = {}
        # 周常 items the screen showed done (done_already): their run record
        # counts them done this week, as the unticked box already does
        # (Leo 2026-12-07: 偷窃 「跑图期间已完成本周全部偷窃」 left its card 本周未完成).
        self._week_done_already: dict[str, str] = {}
        quick_hunt_finished = False
        self._title_screen_hit = False
        self._game_crashed = False
        # 闪退 is only told when the game ran at the start: a game that was not
        # open (or a PC where this cannot be told) never counts as one.
        self._game_seen = game_process.game_running() is True

        self.info_set("状态", f"{self.batch_label}启动。")
        self.info_set(
            "运行模式",
            "仅执行今日未完成" if only_incomplete else "全部已启用子任务",
        )

        for child in self.child_tasks:
            label = task_label(child.config_key)
            self._raise_if_stopped()
            if not self._ticked(child.config_key):
                if child.config_key != VOTE_CHILD_KEY or not self._vote_over():
                    progress.unselected.append(child.config_key)
                continue
            if stop_remaining:
                progress.skip(child.config_key)
                run_report.row_ended(child.config_key, run_report.SKIP, self._stopped_note())
                if not self._resume_after_login_set():
                    # Otherwise the auto-scheduler relaunches the aborted
                    # batch 8 s later onto the same stuck screen, over and over.
                    cut_off = self._child_task(child.task_class)
                    if cut_off is not None:
                        self._delay_child_schedule(schedule_store, str(cut_off.name), False)
                continue

            task = self._child_task(child.task_class)
            if task is None:
                progress.fail(child.config_key)
                run_report.row_ended(child.config_key, run_report.FAIL, "找不到这个任务")
                stop_remaining = True
                self.log_error(f"{self.batch_label}：未找到子任务 {label}。")
                continue

            if child.config_key in done_before_crash:
                # Done before the game closed (or went to the title screen):
                # the run after the login goes on from where it was, in the
                # mode the player picked.
                progress.skip(child.config_key, already_done=True)
                run_report.row_ended(child.config_key, run_report.SKIP, CRASH_DONE_NOTE)
                self.log_info(f"{self.batch_label}：{label} 中断前已做完，跳过。")
                continue

            if history is not None and self._completed_this_period(history, str(task.name)):
                progress.skip(child.config_key, already_done=True)
                run_report.row_ended(child.config_key, run_report.SKIP, self.period_done_note)
                self.log_info(f"{self.batch_label}：{label} 本期已完成，跳过。")
                continue

            waiting = only_incomplete and not schedule_store.is_due(str(task.name))
            if (
                waiting
                and getattr(self, "_started_by_player", False)
                and schedule_store.last_run_ok(str(task.name)) is False
            ):
                # The failure wait keeps 打开就自动跑 and the run after a 闪退
                # off a stuck screen; a player's own 跑没跑完的 right after a
                # failure skipped the item for 5 minutes instead (Bilibili
                # 雪见璃, 2026-10-10: 「一键日常还设置了5分钟的cd」).
                waiting = False
                self.log_info(
                    f"{self.batch_label}：{label} 上次失败，这次是你按的开始，现在就再跑一次。"
                )
            if waiting and schedule_store.last_run_ok(str(task.name)) is True:
                # 成功后的调度间隔不能代替完成记录，尤其不能据此触发关机。
                done = child.weekly and history.is_completed_this_week(str(task.name))
                note = "本周已完成" if done else "上次执行成功，尚未到下次执行时间"
                progress.skip(child.config_key, already_done=done)
                run_report.row_ended(child.config_key, run_report.SKIP, note)
                self.log_info(f"{self.batch_label}：{label}（{note}），已跳过。")
                continue
            if waiting:
                remaining = schedule_store.backoff_remaining_minutes(str(task.name))
                progress.skip(child.config_key)
                run_report.row_ended(
                    child.config_key,
                    run_report.SKIP,
                    f"上次失败，约 {remaining:.0f} 分钟后再试",
                )
                self.log_info(
                    f"{self.batch_label}：{label} 调度未到期"
                    f"（约 {remaining:.0f} 分钟后可执行），跳过。"
                )
                continue

            if self._game_closed():
                # Closed after the last child ended: nothing to run it on.
                stop_remaining = True
                self._restart_after_crash()
                progress.skip(child.config_key)
                run_report.row_ended(child.config_key, run_report.SKIP, self._stopped_note())
                continue

            if child.config_key in PVP_FINISH_BEFORE_KEYS:
                self._finish_background_pvp(f"{label}之前")
            self.info_set("当前子任务", label)
            self.log_info(f"{self.batch_label}：开始 {label}。")
            self._child_started[child.config_key] = time.time()
            run_report.row_started(child.config_key)
            original_config = task.config
            try:
                # The switches on this card are authoritative for this run. Keep
                # the child task's persisted configuration unchanged while making
                # its own top-level 启用 gate transparent to the batch runner.
                # 执行剩余 also tells the child to skip its own finished parts
                # (trade phases); a full run redoes everything (user,
                # 2026-09-27: "我选择再点一次就应该再做一次").
                # A 定时启动 slot's own settings for this item come first;
                # the item's saved settings are never written.
                own = (getattr(self, "_slot_settings", None) or {}).get(child.config_key) or {}
                overlay = {**own, ONLY_INCOMPLETE_KEY: only_incomplete}
                for protected in getattr(task, "account_only_keys", ()):
                    overlay.pop(protected, None)
                if child.config_key == GATHER_CHILD_KEY:
                    # 独立页的持续和计时模式不能延长日常，时段覆盖也不能改变这三项。
                    overlay.update({
                        gather.STOP_KEY: gather.STOP_ONCE,
                        gather.HOME_KEY: True,
                        gather.NOTIFY_KEY: False,
                    })
                if child.task_class is JunkGearTask:
                    overlay[AFTER_SETTLE_KEY] = quick_hunt_finished
                if child.task_class is MapCollectionTask:
                    overlay[with_map_run.DEFER_CATCH_UP_KEY] = self._steal_child_handles_catch_up()
                if child.task_class is StealTask:
                    overlay[with_map_run.MAP_RUN_STEALS_KEY] = self._map_run_steals()
                task.config = ChainMap(overlay, original_config or {})
                task._item_limit_seconds = item_limit_seconds(child.config_key)
                task.info_clear()
                task.done_already_note = ""
                task._recovery_saw_title = False
                with suppress_task_completion_notifications(task):
                    child_ok = bool(task.run())
                    if child_ok and child.config_key == QUICK_HUNT_KEY:
                        quick_hunt_finished = True
                    self._raise_if_stopped()
                    self._child_finished[child.config_key] = time.time()
                    if child_ok:
                        self._record_child_success(task, child, progress, schedule_store)
                    else:
                        stop_remaining = self._record_child_failure(
                            task, child, progress, schedule_store
                        )
            except NetworkDelay as exc:
                self._child_finished[child.config_key] = time.time()
                progress.fail(child.config_key)
                run_report.row_ended(child.config_key, run_report.FAIL, str(exc))
                raise
            except (TaskDisabledException, FinishedException):
                # Stop pressed (or the app finishing): never treat it as a
                # child failure, or 失败后继续 would recover and carry on.
                raise
            except Exception as exc:
                reraise_if_stopping()
                self._raise_if_stopped()
                self._child_finished[child.config_key] = time.time()
                stop_remaining = self._record_child_failure(
                    task, child, progress, schedule_store, error=exc
                )
            finally:
                task.config = original_config
                task._item_limit_seconds = 0  # the same task run on its own has no limit
                self.executor.reset_scene(check_enabled=False)

        self.info_set("当前子任务", "-")
        if not self._title_screen_hit and not self._game_crashed and not self._game_closed():
            # Opens a finished 重复战斗's result; one still running is left.
            self._finish_background_pvp(f"{self.batch_label}结束前")
        progress.publish()
        return self._finish_batch(progress, stop_remaining)

    def _record_child_success(
        self, task, child: DailyBatchChild, progress: _BatchProgress, schedule_store
    ) -> None:
        key = child.config_key
        label = task_label(key)
        already = getattr(task, "done_already_note", "")
        if already:
            # A screen-confirmed prior completion counts for shutdown and weekly history.
            if child.weekly:
                self._week_done_already[key] = str(already)
            progress.skip(key, already_done=True)
            run_report.row_ended(key, run_report.SKIP, already)
            self.log_info(f"{self.batch_label}：{label} {str(already).rstrip('。')}，跳过。")
        else:
            progress.completed.append(key)
            progress.publish()
            run_report.row_ended(key, run_report.DONE)
            self.log_info(f"{self.batch_label}：{label} 完成。")

        # Counted for the game day (and week) it started in.
        started = self._child_started[key]
        self._delay_child_schedule(schedule_store, str(task.name), True, now=started)
        if child.weekly and self.untick_weekly_done:
            weekly_ticks.mark_done(self.config, key, self._child_finished[key], started=started)

    def _record_child_failure(
        self,
        task,
        child: DailyBatchChild,
        progress: _BatchProgress,
        schedule_store,
        *,
        error: Exception | None = None,
    ) -> bool:
        progress.fail(child.config_key)
        crashed = self._game_closed()
        if crashed:
            note = CRASH_NOTE
        elif error is not None:
            note = "程序出错"
        else:
            note = failure_note(task)
        run_report.row_ended(child.config_key, run_report.FAIL, note)
        if error is not None:
            self.log_error(f"{self.batch_label}：{task_label(child.config_key)} 异常。", error)
        return self._after_child_failed(task, child, schedule_store, crashed)

    def _finish_batch(self, progress: _BatchProgress, stop_remaining: bool) -> bool:
        completed = progress.completed
        pre_completed = progress.pre_completed
        failed = progress.failed
        skipped = progress.skipped
        if progress.unselected and (
            getattr(self, "_slot_ticks", None) is None or self._scheduled_run
        ):
            self._log_unselected(progress.unselected)
        if self._game_crashed:
            # The status says whether the game is being opened again.
            self._report_ended = run_report.ENDED_ABORTED
            # 一直闪退、不再重开时这次就结束了：跑失败也关照样关机（游戏已经没了）。
            self._maybe_shutdown_after_failures()
            return False
        if failed:
            # 中止 only when the batch really stopped early; with 失败后继续 it
            # ran to the end, and "中止" made users think it broke (2026-09-27).
            if stop_remaining:
                self.info_set("状态", f"{self.batch_label}中止。")
                self._report_ended = run_report.ENDED_ABORTED
            else:
                self.info_set("状态", f"{self.batch_label}完成（{len(failed)}项失败）。")
                self._report_ended = run_report.ENDED_FAILED
            self._maybe_close_game_after_failures()
            self._maybe_shutdown_after_failures()
            self._plan_close_clone(clean=False)
            return False

        self.info_set("状态", f"{self.batch_label}完成。")
        self._report_ended = run_report.ENDED_DONE
        log_task_completion(
            self,
            f"{self.batch_label}完成：已执行 {len(completed)} 项，跳过 {len(skipped)} 项。",
        )
        self._maybe_close_game_after_daily(completed, pre_completed)
        self._maybe_shutdown_after_daily(completed, pre_completed)
        self._plan_close_clone(True, completed, pre_completed)
        return True

    def _log_unselected(self, keys: list[str]) -> None:
        from src.tasks.run_history import default_store

        if VOTE_CHILD_KEY in keys and self._vote_over():
            keys = [key for key in keys if key != VOTE_CHILD_KEY]
        weekly = {c.config_key: c for c in self.child_tasks if c.weekly}
        done = []
        for key in keys:
            child = self._child_task(weekly[key].task_class) if key in weekly else None
            if child is not None and default_store().is_completed_this_week(str(child.name)):
                done.append(key)
        if done:
            self.log_info(f"{self.batch_label}：本周已完成{'、'.join(map(task_label, done))}。")
        left = [key for key in keys if key not in done]
        if not left:
            return
        slot = getattr(self, "_slot_ticks", None) is not None
        source = "本时段" if slot else "任务列表"
        self.log_info(f"{self.batch_label}：{source}未勾选{'、'.join(map(task_label, left))}。")
        if slot:
            home = [task_label(key) for key in left if ticked(self.config, key)]
            if home:
                self.log_info(f"首页已勾选{'、'.join(home)}。如需定时执行，请在对应时段勾选。")

    period_done_note = "今天已经做完"

    @staticmethod
    def _completed_this_period(history, task_name: str) -> bool:
        return history.is_completed_today(task_name)

    def _stopped_note(self) -> str:
        if self._game_crashed:
            if self._resume_after_login_set():
                return "游戏闪退了，重新打开后再跑"
            return "游戏一直闪退，先停下来"
        if self._title_screen_hit:
            return "游戏回到了标题画面，登录后再跑"
        if not bool(self.config.get("失败后继续", True)):
            return "前面有一项失败，设定是失败就停"
        return "前面有一项失败且回不到主页，没有跑"

    def _note_recovery(self, child: DailyBatchChild, stopped: bool) -> None:
        if self._game_crashed:
            if self._resume_after_login_set():
                run_report.add_note(child.config_key, "重新打开游戏，登录后接着跑")
            else:
                run_report.add_note(child.config_key, "游戏一直闪退，先停下来")
        elif self._title_screen_hit:
            run_report.add_note(child.config_key, "游戏回到了标题画面")
        elif stopped and bool(self.config.get("失败后继续", True)):
            run_report.add_note(child.config_key, "回不到主页，后面的停了")
        elif not stopped:
            run_report.add_note(child.config_key, "已回主页")

    def _child_task(self, task_class):
        """The registered instance of exactly ``task_class``.

        ``get_task_by_class`` is an isinstance lookup: JunkGearTask and
        CraftGearTask subclass DailyRefineTask, so asking for the refine task
        could return one of them if the registration order changed.
        """

        executor = self.executor
        for task in list(getattr(executor, "onetime_tasks", None) or []) + list(
            getattr(executor, "trigger_tasks", None) or []
        ):
            if type(task) is task_class:
                return task
        return executor.get_task_by_class(task_class)

    def _finish_background_pvp(self, why: str) -> None:
        """镜中之战 started in 背景模式 this run: open and close its result if
        主页 shows it 完成, else leave it.  Never fails the run."""
        task = self._child_task(PVPTask)
        if task is None or not getattr(task, "background_pending", False):
            return
        self.info_set("当前子任务", "镜中之战（后台结果）")
        try:
            task.finish_background_battle(why)
        except (TaskDisabledException, FinishedException):
            raise
        except Exception as exc:
            reraise_if_stopping()
            self._raise_if_stopped()
            self.log_error(f"{self.batch_label}：收镜中之战后台结果出错。", exc)

    def _raise_if_stopped(self) -> None:
        """Honour Stop even when a child swallowed it.

        ok-script clears the executor's current task before raising
        TaskDisabledException, so a child that catches it with a broad
        ``except Exception`` leaves later sleeps unaware of the Stop; the
        batch's own flag still records it (review 2026-09-26).
        """

        if not getattr(self, "_enabled", True):
            raise TaskDisabledException()

    def _resume_after_login_set(self) -> bool:
        """This run ends early and runs again (what is left) after a login."""
        return bool(getattr(self, "_start_after_login", False)) and (
            self._title_screen_hit or self._game_crashed
        )

    def _after_child_failed(self, task, child: DailyBatchChild, schedule_store, crashed) -> bool:
        """After a child failed: True when the children after it must stop."""
        if crashed:
            stopped = True
            self._restart_after_crash()
        else:
            stopped = not self._continue_after_failure(task, child)
        if not (crashed or self._resume_after_login_set()):
            # 闪退 and the title screen are not the child's fault: no failure
            # wait, so the run after the login does it again.
            self._delay_child_schedule(schedule_store, str(task.name), False)
        self._note_recovery(child, stopped)
        return stopped

    def _game_closed(self) -> bool:
        """The game ran when this run started and is gone now (闪退)."""
        if self._game_crashed or not getattr(self, "_game_seen", False):
            return self._game_crashed
        return game_process.game_running() is False

    def _restart_after_crash(self) -> bool:
        """The game closed by itself (Leo 2026-10-09): open it again, log in,
        then go on from where it was.  True when the restart is on its way.

        At most ``CRASH_RESTARTS_MAX`` times for one start by the player
        (returns to the title screen count too); the run after the login
        comes back here if the game closes again.
        """
        self._game_crashed = True
        if not self._may_resume():
            self.info_set("状态", "游戏一直闪退，先停下来。")
            self.log_warning(
                f"{self.batch_label}：游戏又闪退了"
                f"（已重新打开 {self._crash_restarts} 次），先停下来。"
            )
            return False
        self._count_down_before_reopen()
        with login_resume.lock:
            self._raise_if_stopped()
            if not self._arm_login_after_crash():
                self.log_warning(f"{self.batch_label}：游戏闪退后未找到自动登录，已停止执行。")
                return False
            self._resume_after_login()
            if not self._start_after_login:
                return False
        self.info_set("状态", "检测到游戏闪退，重新登录后将继续执行未完成的任务。")
        self.log_warning(
            f"{self.batch_label}：检测到游戏闪退，第 {self._crash_restarts} 次重新启动游戏。"
        )
        if not self._start_after_login:
            return False
        self._open_game()
        return True

    def _count_down_before_reopen(self) -> None:
        """A closed game cannot be told from a 闪退: give 停止 a visible chance
        first.  Stop raises out of the sleep before anything is armed."""
        message = "游戏关掉了，{left} 秒后重开，按停止取消。"
        self.log_warning(message.format(left=REOPEN_COUNTDOWN_SECONDS), notify=True)
        for left in range(REOPEN_COUNTDOWN_SECONDS, 0, -1):
            self.info_set("状态", message.format(left=left))
            self.sleep(1)
            self._raise_if_stopped()

    def _may_resume(self) -> bool:
        return int(getattr(self, "_crash_restarts", 0) or 0) < CRASH_RESTARTS_MAX

    def _resume_after_login(self) -> None:
        """The game left this run (闪退, or back on the title screen), not
        the child's fault: after the login the run goes on from where it was."""
        self._crash_restarts = int(getattr(self, "_crash_restarts", 0) or 0) + 1
        with login_resume.lock:
            if not self._auto_login_pending() or not login_resume.wait(self):
                self._raise_if_stopped()
                return
            self._resuming_after_crash = True
        # Only what this run did this game day is skipped: one started before
        # 08:00 is yesterday's.
        today = day_start_ts()
        done = set()
        if getattr(self, "_done_before_crash_day", None) == today:
            done = set(getattr(self, "_done_before_crash", None) or ())
        started = getattr(self, "_child_started", None) or {}
        done.update(
            key
            for key in getattr(self, "_completed_keys", None) or ()
            if day_start_ts(started.get(key)) == today
        )
        self._done_before_crash = done
        self._done_before_crash_day = today
        # The mode the player picked, not 跑没跑完的: a 跑勾选的 run must not
        # skip ticked items done earlier today (live 2026-10-10).
        self.request_run_mode(getattr(self, "_run_mode", None) or RUN_MODE_INCOMPLETE)

    def _arm_login_after_crash(self) -> bool:
        """Log in after the restart, even with 自动登录游戏 off: for this
        run only, as a run on the 桌面分身 does (the setting is not saved)."""
        try:
            from src.tasks.trigger.AutoLoginTask import AutoLoginTask
        except ImportError:  # pragma: no cover
            return False
        login = self.executor.get_task_by_class(AutoLoginTask)
        if login is None:
            return False
        login._enabled = True
        reset = getattr(login, "_reset_login_state", None)
        if callable(reset):
            reset("游戏闪退后重新打开，自动登录。")
        else:
            login._finished = False
        return True

    def _open_game(self) -> None:
        """Start the game the way a start does when it is closed; the
        auto-login then logs in and lets this batch run again."""
        try:
            from ok import og

            og.app.start_controller.start(None)
        except Exception as exc:
            reraise_if_stopping()
            self.log_error(f"{self.batch_label}：重新打开游戏失败。", exc)

    def _continue_after_failure(self, task, child: DailyBatchChild) -> bool:
        """Return True when the batch may go on after ``child`` failed."""
        label = task_label(child.config_key)
        go_on = bool(self.config.get("失败后继续", True))
        # 跑图回到标题页时由原账号的自动登录接管。普通失败和消费任务仍遵守停止设置。
        map_login = (
            child.config_key == MAP_CHILD_KEY
            and child.task_class is MapCollectionTask
            and getattr(task, "_recovery_saw_title", False)
            and self._auto_login_pending()
        )
        if not go_on and not map_login:
            self.log_warning(f"{self.batch_label}：{label} 失败，停止后续子任务。")
            return False
        if not map_login and self._recover_home(task):
            self.log_warning(f"{self.batch_label}：{label} 失败，已回到主页，继续后续子任务。")
            return True
        if getattr(task, "_recovery_saw_title", False) and self._auto_login_pending():
            if not self._may_resume():
                self.log_warning(
                    f"{self.batch_label}：游戏又回到了标题画面"
                    f"（已接着跑 {self._crash_restarts} 次），先停下来。"
                )
                return False
            # Back on the title screen: once auto-login reaches home it
            # re-queues this batch, which goes on from where it was.
            self._title_screen_hit = True
            self._resume_after_login()
            if not self._start_after_login:
                self._title_screen_hit = False
                self.log_warning(f"{self.batch_label}：自动登录请求已失效，已停止后续子任务。")
                return False
            self.log_warning(
                f"{self.batch_label}：游戏回到了标题画面，自动登录后继续执行未完成的子任务。"
            )
            return False
        self.log_warning(f"{self.batch_label}：{label} 失败且无法确认回到主页，停止后续子任务。")
        return False

    @staticmethod
    def _recover_home(task) -> bool:
        from src.tasks.BaseBD2Task import BaseBD2Task

        if not isinstance(task, BaseBD2Task):
            return False
        from src.tasks.recovery import recover_to_home

        try:
            return recover_to_home(task)
        except (TaskDisabledException, FinishedException):
            raise
        except Exception as exc:
            reraise_if_stopping()
            task.log_info(f"恢复主页：出错，回不到主页：{exc!r}")
            return False

    def _all_done_today(
        self,
        completed: list[str],
        pre_completed: list[str] | tuple[str, ...],
        action: str,
    ) -> bool:
        """Every ticked child is done today (a 周常 this week); else logs why
        ``action`` is not done.  See _maybe_shutdown_after_daily for the rules."""
        enabled_children = [child for child in self.child_tasks if self._ticked(child.config_key)]
        if not enabled_children:
            self.log_info(f"{self.batch_label}：没有已启用子任务，不执行{action}。")
            return False
        from src.tasks.run_history import default_store

        history = default_store()
        for child in enabled_children:
            if child.config_key in completed or child.config_key in pre_completed:
                continue
            task = self._child_task(child.task_class)
            name = str(getattr(task, "name", None) or child.config_key)
            if child.weekly and history.is_completed_this_week(name):
                continue
            if not history.is_completed_today(name):
                self.log_info(
                    f"{self.batch_label}：{task_label(child.config_key)} 今日未完成，"
                    f"不执行{action}。"
                )
                return False
        return True

    def _others_in_line(self, action: str) -> bool:
        """定时启动 has another 账号 to run right after this one (two 账号 at
        one time): ``action`` waits for the last of them."""
        if not scheduled_start.queued:
            return False
        self.log_info(f"{self.batch_label}：定时启动后面还有别的账号要跑，先不{action}。")
        return True

    def _scheduled_option(self, name: str) -> bool:
        """定时启动's own 做完关闭游戏 / 做完关机, for the run it started."""
        if not getattr(self, "_scheduled_run", False):
            return False
        return getattr(scheduled_start.load(), name, False) is True

    def _close_game_wanted(self) -> bool:
        return self.config.get(CLOSE_GAME_KEY) is True or self._scheduled_option("close_game")

    def _close_even_after_failure(self) -> bool:
        """关闭游戏时机 is 跑失败也关 (定时启动 runs use the same choice)."""
        return self.config.get(CLOSE_GAME_WHEN_KEY, CLOSE_WHEN_CLEAN) == CLOSE_WHEN_ALWAYS

    def _maybe_close_game_after_daily(
        self,
        completed: list[str],
        pre_completed: list[str] | tuple[str, ...] = (),
    ) -> None:
        """Leo 2026-10-20: close the game once everything is done.

        Only called after a run with no failed child, so together with
        _all_done_today this is 「全部完成无异常错误才关」.  With
        跑失败也关 the run ending is enough.
        """
        if not self._close_game_wanted():
            return
        if self._others_in_line("关闭游戏"):
            return
        if not self._close_even_after_failure() and not self._all_done_today(
            completed, pre_completed, "关闭游戏"
        ):
            return
        if self._close_game(CLOSE_GAME_FAILED_NOTE):
            self.info_set("状态", "今日日常已全部完成，已关闭游戏。")
            self.log_info(f"{self.batch_label}：{CLOSE_GAME_NOTE}。")
            run_report.set_notice(CLOSE_GAME_NOTE)

    def _maybe_close_game_after_failures(self) -> None:
        """跑失败也关: the run ended with failed items (stopped early or
        ran to the end) or the tool hit an error.  Not after a 闪退 / title screen that is reopened
        and run again, and never after the player's own Stop."""
        if not getattr(self, "config", None) or not self._close_game_wanted():
            return
        if not self._close_even_after_failure():
            self.log_info(f"{self.batch_label}：有几项失败，设定是全部成功才关，不关闭游戏。")
            return
        if self._resume_after_login_set():
            self.log_info(f"{self.batch_label}：重新登录后还要接着跑，先不关闭游戏。")
            return
        if self._others_in_line("关闭游戏"):
            return
        if self._close_game(CLOSE_GAME_AFTER_FAIL_FAILED_NOTE):
            self.info_set("状态", f"{self.batch_label}已完成，有几项失败，已关闭游戏。")
            self.log_info(f"{self.batch_label}：{CLOSE_GAME_AFTER_FAIL_NOTE}。")
            run_report.set_notice(CLOSE_GAME_AFTER_FAIL_NOTE)

    def _close_game(self, failed_note: str) -> bool:
        # The window the run resized goes back first: the game keeps the
        # size it closes at for its next start (player 2026-11-27).
        game_size.give_back_now(self)
        try:
            closed = game_process.close_game()
        except Exception as exc:
            reraise_if_stopping()
            self.log_error(f"{self.batch_label}：关闭游戏失败。", exc)
            closed = False
        if not closed:
            self.log_warning(f"{self.batch_label}：{failed_note}。")
            run_report.set_notice(failed_note)
        return closed

    def _plan_close_clone(
        self,
        clean: bool,
        completed: list[str] | tuple[str, ...] = (),
        pre_completed: list[str] | tuple[str, ...] = (),
    ) -> None:
        """做完关闭分身: marks this run to end the 桌面分身 once its report is
        saved (_close_clone_if_planned).  Same rules as 做完关闭游戏: with
        全部成功才关 only a clean run with every ticked item done; with
        跑失败也关 also after failures, but never before a re-login that runs
        on, nor after the player's own Stop (that path never gets here)."""
        if not getattr(self, "config", None) or self.config.get(CLOSE_CLONE_KEY) is not True:
            return
        from src.utils import clone_desktop

        if not clone_desktop.in_clone():
            return
        if clean:
            if not self._close_even_after_failure() and not self._all_done_today(
                list(completed), pre_completed, "关闭分身"
            ):
                return
        else:
            if not self._close_even_after_failure():
                self.log_info(f"{self.batch_label}：有几项失败，设定是全部成功才关，不关闭分身。")
                return
            if self._resume_after_login_set():
                self.log_info(f"{self.batch_label}：重新登录后还要接着跑，先不关闭分身。")
                return
        if self._others_in_line("关闭分身"):
            return
        self._end_clone_after_run = True
        self.log_info(f"{self.batch_label}：{CLOSE_CLONE_NOTE}。")
        run_report.set_notice(CLOSE_CLONE_NOTE)

    def _close_clone_if_planned(self) -> None:
        if not getattr(self, "_end_clone_after_run", False):
            return
        self._end_clone_after_run = False
        import threading

        threading.Thread(target=self._end_clone, name="close-clone", daemon=True).start()

    def _end_clone(self) -> None:
        from src.utils import clone_desktop

        time.sleep(CLOSE_CLONE_DELAY_SECONDS)
        try:
            move = self.config.get(CLOSE_CLONE_HOW_KEY) == CLOSE_CLONE_MOVE
            ended = clone_desktop.end_from_inside(
                clone_desktop.END_MOVE_TO_DESKTOP if move else clone_desktop.END_JUST_CLOSE
            )
        except Exception as exc:
            reraise_if_stopping()
            self.log_error(f"{self.batch_label}：关闭桌面分身失败。", exc)
            return
        if not ended:
            self.log_warning(
                f"{self.batch_label}：未能关闭桌面分身，请在分身窗口按右上角的 X 关掉。"
            )

    def _shutdown_wanted(self) -> bool:
        return self.config.get("完成日常后自动关机") is True or self._scheduled_option("shutdown")

    def _maybe_shutdown_after_daily(
        self,
        completed: list[str],
        pre_completed: list[str] | tuple[str, ...] = (),
    ) -> None:
        """全部已启用子任务今日均已完成时按配置执行倒计时关机。

        「今日已完成」= 本轮运行完成（账本记录在 task_done 时才落盘，此刻
        还查不到，故并上 ``completed``）、运行前已有今日完成记录
        （``pre_completed``，由 run() 循环即时采集）或判定时刻的历史记录；
        任一已启用子任务两者皆不满足（含调度未到期跳过）时不关机。
        没有任何已启用子任务时不关机：全称判定对空集合为真，但一次没有
        执行任何日常的成功运行不应触发关机。
        「什么时候关」选跑失败也关时，跑完就关机，和关闭游戏同一个规则。
        """
        if not self._shutdown_wanted():
            return
        if self._others_in_line("自动关机"):
            return
        if self._close_even_after_failure():
            self._shutdown_now(
                f"{self.batch_label}已完成，{SHUTDOWN_COUNTDOWN_SECONDS} 秒后已按设置自动关机。"
            )
            return
        if not self._all_done_today(completed, pre_completed, "自动关机"):
            return
        self._shutdown_now(f"今日日常已全部完成，{SHUTDOWN_COUNTDOWN_SECONDS} 秒后自动关机。")

    def _maybe_shutdown_after_failures(self) -> None:
        """A player asked (2026-11-29): with 跑失败也关 the PC is shut down
        too when some item failed, as the game is closed (they are away and
        cannot do it).  Same rules as _maybe_close_game_after_failures: not
        before a re-login that runs on, never after the player's own Stop
        (that path never gets here) nor a 闪退 that is opened again."""
        if not getattr(self, "config", None) or not self._shutdown_wanted():
            return
        if not self._close_even_after_failure():
            self.log_info(f"{self.batch_label}：有几项失败，设定是全部成功才关，不关机。")
            return
        if self._resume_after_login_set():
            self.log_info(f"{self.batch_label}：重新登录后还要接着跑，先不关机。")
            return
        if self._others_in_line("自动关机"):
            return
        self._shutdown_now(
            f"{self.batch_label}已完成，有几项失败，"
            f"{SHUTDOWN_COUNTDOWN_SECONDS} 秒后已按设置自动关机。"
        )

    def _shutdown_now(self, status: str) -> None:
        from src.utils import clone_desktop

        if clone_desktop.in_clone():
            # 分身里关机关的是整台电脑，而玩家正在外面用电脑（2026-10-09 检查）。
            self.log_info(f"{self.batch_label}：{CLONE_NO_SHUTDOWN_NOTE}。")
            run_report.set_notice(CLONE_NO_SHUTDOWN_NOTE)
            return
        try:
            scheduled = _schedule_system_shutdown(SHUTDOWN_COUNTDOWN_SECONDS)
        except (OSError, subprocess.SubprocessError) as exc:
            self.log_error(f"{self.batch_label}：自动关机调用失败。", exc)
            return
        if not scheduled:
            self.log_error(f"{self.batch_label}：系统拒绝了自动关机计划，本次关机未执行。")
            return
        self.info_set("状态", status)
        self.log_info(
            f"{self.batch_label}：{status.rstrip('。')}；取消请在命令行执行 shutdown /a。",
            notify=True,
        )


class DailyBatchTask(ChildBatchTask):
    """一键完成日常."""

    untick_weekly_done = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Set by the button on the 每周跑图 card on 首页; not shown in the forms.
        self.default_config[MAP_FIRST_KEY] = False
        self.config_description[MAP_FIRST_KEY] = "每周跑图放在一键日常的最前面跑。"

    @property
    def child_tasks(self):
        # A list set on the instance (tests) is kept under the plain name, so it
        # still wins if the instance later becomes another batch class.
        children = self.__dict__.get("child_tasks", DAILY_BATCH_CHILDREN)
        config = self.__dict__.get("config") or {}
        try:
            map_first = bool(config.get(MAP_FIRST_KEY, False))
        except AttributeError:
            map_first = False
        return ordered_children(children, map_first)

    @child_tasks.setter
    def child_tasks(self, value) -> None:
        self.__dict__["child_tasks"] = tuple(value)

    def load_config(self):
        self.config = _DailyConfig(type(self).__name__, self.default_config, self.validate)


class _DailyConfig(TaskConfig):
    clone_reload_failed = False

    def prepare(self, saved, defaults):
        keys = [child.config_key for child in WEEKLY_BATCH_CHILDREN if child.config_key in defaults]
        missing = [key for key in keys if key not in saved]
        if missing:
            try:
                path = Path(self.config_file).with_name("WeeklyBatchTask.json")
                weekly = read_settings(path) or {}
            except (OSError, ValueError):
                # Retry after repair without persisting defaults over missing decisions.
                self.read_only_reason = "旧周常配置无法读取，请修复后重试"
                saved.update(dict.fromkeys(missing, False))
                saved["打开工具时自动开始"] = False
            else:
                for key in missing:
                    if key in weekly:
                        saved[key] = weekly[key]
        for key in keys:
            if key in saved:
                saved[key] = saved[key] is True
        return defaults


WEEKLY_BATCH_CHILDREN = tuple(child for child in DAILY_BATCH_CHILDREN if child.weekly)


class WeeklyBatchTask(ChildBatchTask):
    """一键完成周常: weekly chores, skipped once done in the current game week.

    No longer registered (Leo 2026-10-09: 一键日常 runs the 周常 too); kept so
    old saved runs, its config file and the auto-login gate still resolve.
    """

    batch_label = "一键完成周常"
    child_tasks = WEEKLY_BATCH_CHILDREN

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.description = "按顺序执行已开启的周常：制作装备、末日之书。"
        self.icon = FluentIcon.DATE_TIME
        # Shutdown and auto-run on open are daily-batch features.
        for key in (
            CLOSE_GAME_KEY,
            "完成日常后自动关机",
            "打开工具时自动开始",
            AUTO_WHERE_KEY,
        ):
            self.default_config.pop(key, None)
            self.config_description.pop(key, None)
            self.config_type.pop(key, None)

    period_done_note = "本周已经做完"

    @staticmethod
    def _completed_this_period(history, task_name: str) -> bool:
        return history.is_completed_this_week(task_name)
