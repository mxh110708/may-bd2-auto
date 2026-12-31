import re
from datetime import datetime
from time import monotonic
from time import time as wall_time

import cv2
from ok.task.exceptions import FinishedException, TaskDisabledException
from qfluentwidgets import FluentIcon

from src.tasks import login_resume
from src.tasks.BaseBD2Task import TEMPLATE_DIR, BaseBD2Task
from src.tasks.map_trade.models import MatchResult, TemplateSpec
from src.tasks.template_matching import DailyTemplateMixin
from src.utils import (
    accounts,
    click_jitter,
    game_day_login,
    game_no_picture,
    game_process,
    login_waiters,
    maintenance_notice,
    ocr_size,
    scheduled_start,
    task_vision,
    terms_dialog,
    title_screen,
    wait_settings,
)
from src.utils.calibration import FHD_1080
from src.utils.colour_check import (
    check_settled,
    distorted_colour_warning,
    last_check,
    remember,
)
from src.utils.game_day import GAME_TZ
from src.utils.game_process import game_running
from src.utils.home_confirmation import (
    HOME_GACHA_OCR_RELATIVE_ROI,
    grey_picture_gain,
    home_confirmation_passes,
    home_gacha_ocr_with_fallback,
    home_temporary_announcement_detected,
    screen_whitest,
)
from src.utils.image_utils import (
    crop_relative,
)
from src.utils.ocr_utils import normalize_ocr_text
from src.utils.stop_exc import reraise_if_stopping
from src.utils.wait_limits import LOADING_MAX_SECONDS, STUCK_SECONDS, HeldFor

REFERENCE_WIDTH = FHD_1080.width
REFERENCE_HEIGHT = FHD_1080.height
# Clear clicks without reaching home before checking whether the game is already in.
CLEAR_CLICKS_BEFORE_RECOVERY = 5
PRELOGIN_STATES = frozenset({"waiting", "browndustx", "waiting_update", "downloading", "terms"})
# The game's 「同意《棕色尘埃2》使用条款」 dialog (全部同意 → 开始游戏): the
# player's own agreement, never pressed for them.  Live 10-10 on the 4K PC the
# tool sat 10 minutes on it logging only "state=browndustx".  One frame with it
# already stops every press; two in a row tell the player.
# Words and message live in src/utils/terms_dialog.py (recovery asks too).
TERMS_WORDS = terms_dialog.TERMS_WORDS
AGREE_WORDS = terms_dialog.AGREE_WORDS
AGREE_ALL_WORDS = terms_dialog.AGREE_ALL_WORDS
TERMS_HITS_NEEDED = 2
TERMS_MESSAGE = terms_dialog.TERMS_MESSAGE
# A swallowed TOUCH TO START press sat in waiting_loading until the 5-min
# budget ran out: the title still showing this long after the press, on 2
# frames, is pressed again (at most this many presses per login).
LOGIN_RECLICK_AFTER_SECONDS = 5.0
# Home never showed after the login this many times in a row (5 min each):
# the waiting 一键日常/周常 is cancelled with the reason, and only the first
# timeout and the give-up notify (audit #39/#72: it waited and notified
# forever).  The login itself keeps trying.
LOGIN_TIMEOUTS_BEFORE_GIVING_UP = 3
LOGIN_RECLICK_HITS = 2
LOGIN_MAX_CLICKS = 3
# After a login timeout the task went back to 'waiting' and could sit there
# forever with a gated batch never released: no login-screen signal this long
# while a batch waits -> check whether the game is already in (once per span).
PRELOGIN_QUIET_RECOVERY_SECONDS = 180.0
IN_GAME_LOOK_SECONDS = 5.0
EARLY_HOME_TRIES = 3
SPECIAL_PAGE_RETRY_SECONDS = 20.0
FISHING_LOOK_SECONDS = 5.0  # s between looks for the fishing boat / 码头 (_already_fishing)
IDLE_REST_QUIET_SECONDS = 60.0
# A run waiting for the login while the game is gone (closed by the player,
# a crash, or it never opened): after the longest the game's opening may take
# plus this, the run is cancelled.  Before, it stayed waiting with the tool
# open, and the next time the player opened the game, hours later, the
# login released it and 一键日常 started by itself (YES-BD2 #70, 2026-11-04).
GAME_GONE_EXTRA_SECONDS = 60
# Leo's 4K 桌面分身 2026-11-20: the game ran but drew nothing (picture size
# 0, flat colours flashing), so no login page or 主页 ever showed and
# 一键日常 waited 21 minutes (game_no_picture.py).  Once proven, the game is
# closed and opened again, this many times for one waiting run; still no
# picture after that cancels the run with the reason.
NO_PICTURE_REOPENS_MAX = 1
NO_PICTURE_REOPEN_NOTE = (
    "{task}正在等待登录，游戏已连续 {s} 秒未显示画面（{proof}），将尝试重启游戏一次。"
)
NO_PICTURE_GIVE_UP_NOTE = (
    "{task}已取消：重启游戏后仍未显示画面（{proof}）。请手动重启游戏，确认画面正常后再开始。"
)
GAME_GONE_NOTE = (
    "{task}已取消：等待登录时游戏已关闭，超过 {m} 分钟仍未重新启动。"
    "下次打开游戏后，请手动开始任务。"
)
# YES-BD2 #75 (2026-11-09): the title up without its TOUCH TO START words
# (a player: after a slow load the title goes into a standby that hides them
# for good).  Once the spinner's 「启动游戏中」 is gone and the words are still
# missing this long (the 10 s stuck limit), the blank upper middle is tapped:
# any tap on the title logs in (live 2K 2026-11-09).  At most this many
# taps, this far apart; then the player is told and the look goes on.
TITLE_WAKE_AFTER_SECONDS = 10.0
TITLE_WAKE_TAP_GAP_SECONDS = 10.0
TITLE_WAKE_TAPS_MAX = 3
# The title gone this soon after a wake tap: that tap started the login.
# Gone means unseen this long (longer than the miss grace): a few misread
# looks are not a login.
TITLE_LEFT_AFTER_TAP_SECONDS = 30.0
TITLE_GONE_AFTER_TAP_SECONDS = 5.0
TITLE_WAKE_FAILED_MESSAGE = (
    "标题画面未显示「TOUCH TO START」。"
    "已尝试唤醒 {n} 次，仍未进入游戏。请手动点击游戏画面，工具将继续登录。"
)
# Two looks at the 公告事项 saying 维护 before the game is closed.
MAINTENANCE_HITS_NEEDED = 2
CONFIRM_WORDS = ("确认", "확인", "ok")
DOWNLOAD_PROGRESS_PATTERN = re.compile(r"(?<!\d)(?:100(?:[.,]0+)?|\d{1,2}(?:[.,]\d+)?)\s*[%％]")


def login_gated_classes() -> tuple:
    """有独立登录恢复流程的任务。"""
    classes = []
    try:
        from src.tasks.DailyBatchTask import DailyBatchTask, WeeklyBatchTask

        classes += [DailyBatchTask, WeeklyBatchTask]
    except ImportError:  # pragma: no cover - 任务注册表缺失时的极端场景
        pass
    try:
        from src.tasks.FishingTask import FishingTask

        classes.append(FishingTask)
    except ImportError:  # pragma: no cover
        pass
    try:
        from src.tasks.SoulWagerTask import SoulWagerTask

        classes.append(SoulWagerTask)
    except ImportError:  # pragma: no cover
        pass
    return tuple(classes)


def single_runs_waiting(executor) -> list[BaseBD2Task]:
    """按总览队列顺序取出在标题画面暂停的普通单项任务。"""
    return [
        task
        for task in list(getattr(executor, "onetime_tasks", None) or ())
        if isinstance(task, BaseBD2Task)
        and task._start_after_login is True
        and task._waits_the_common_way()
    ]


class AutoLoginTask(DailyTemplateMixin, BaseBD2Task):
    # Polled by the executor every second; keeps no 问题摘要 record.
    runs_by_itself = True

    status_keys = [
        "阶段",
        "内部状态",
        "最后动作",
        "状态",
        "BrownDustX",
        "BrownDustX 阈值",
        "BrownDustX 像素",
        "BrownDustX 像素阈值",
        "BrownDustX OCR",
        "BrownDustX Confirm",
        "BrownDustX Confirm 阈值",
        "BrownDustX Confirm 像素",
        "BrownDustX Confirm 像素阈值",
        "BrownDustX Confirm OCR",
        "BrownDustX Confirm 点击",
        "登录页 OCR",
        "更新下载",
        "下载进度",
        "更新下载点击",
        "TOUCH TO START",
        "TOUCH TO START 阈值",
        "加载页面",
        "加载页面阈值",
        "小屋按钮",
        "小屋按钮阈值",
        "小屋按钮遮挡阈值",
        "小屋亮度比例",
        "小屋亮度比例阈值",
        "主页确认 OCR",
        "主页 OCR 阈值",
        "主页 UI 等待宽限秒数",
        "主页连续确认秒数",
        "BDXConfirm 点击 X 百分比",
        "BDXConfirm 点击 Y 百分比",
        "登录按钮点击 X 百分比",
        "登录按钮点击 Y 百分比",
        "小屋按钮点击 X 百分比",
        "小屋按钮点击 Y 百分比",
        "公告清理点击 X 百分比",
        "公告清理点击 Y 百分比",
        "画面颜色",
        "画面",
        "匹配错误",
        "Log",
        "Warning",
        "Error",
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "自动登录游戏"
        self.description = "游戏启动后自动登录游戏"
        self.icon = FluentIcon.ACCEPT
        self.visible = True
        self.trigger_interval = 1.0
        self.default_config.update(
            {
                "_enabled": True,
                "BrownDustX 阈值": 0.82,
                "BrownDustX 像素阈值": 0.86,
                "BrownDustX Confirm 阈值": 0.82,
                "BrownDustX Confirm 像素阈值": 0.86,
                "BrownDustX OCR 阈值": 0.2,
                "TOUCH TO START 阈值": 0.78,
                "加载页面阈值": 0.72,
                "小屋按钮阈值": 0.78,
                "小屋按钮遮挡阈值": 0.62,
                "小屋亮度比例阈值": 0.75,
                "主页 OCR 阈值": 0.2,
                "主页 UI 等待宽限秒数": 15.0,
                "主页连续确认秒数": 3.0,
                "登录后主页总等待秒数": 300.0,
                "登录超时重试间隔秒数": 60.0,
                "BDXConfirm 点击 X 百分比": 50.0,
                "BDXConfirm 点击 Y 百分比": 67.5926,
                "登录按钮点击 X 百分比": 72.2396,
                "登录按钮点击 Y 百分比": 65.0926,
                "小屋按钮点击 X 百分比": 8.6979,
                "小屋按钮点击 Y 百分比": 14.3519,
                "公告清理点击 X 百分比": 8.8020833333,
                "公告清理点击 Y 百分比": 56.9444444444,
            }
        )
        # 点击位置是脚本作者标定的固定值，不属于日常可调项；值保留、行隐藏。
        for key in self.default_config:
            if key.endswith("百分比"):
                self.config_type[key] = {"hidden": True}
        self._init_vision_state()
        self._state = "waiting"
        self._special_page_seen = None
        self._special_page_retry_at = 0.0
        self._special_page_retry_for = None
        self._early_request = None
        self._inside_seen = False
        self._early_home_tries = 0
        self._in_game_look_at = 0.0
        self._recovery_why = ""
        self._home_bright_since: float | None = None
        self._login_clicked_at: float | None = None
        # The title screen's login pressed by this task.  _login_clicked_at is
        # only the start of the wait: clearing a popup on an open game sets it too.
        self._title_pressed_at: float | None = None
        self._waiting_home_since: float | None = None
        self._login_retry_not_before = 0.0
        self._login_timeouts = 0
        self._last_clear_click_at = 0.0
        self._clear_clicks = 0
        self._last_confirm_click_at = 0.0
        self._last_download_click_at = 0.0
        self._no_login_signal_since: float | None = None
        self._login_clicks = 0
        self._touch_still_hits = 0
        self._title_held = HeldFor()
        self._wake_taps = 0
        self._wake_tapped_at: float | None = None
        self._wake_failed_warned = False
        self._finished = False
        self._game_gone_since: float | None = None
        self._terms_hits = 0
        self._terms_warned = False
        self._maintenance_hits = 0
        self._maintenance_warned = False
        self._no_picture = game_no_picture.NoPictureWatch()
        self._no_picture_reopens = 0
        self._rest_pids: frozenset[int] | None = None

    def on_create(self):
        self._enabled = bool(self.config.get("_enabled", True))
        self._set_stage("等待登录页")
        self._set_action("自动登录已启用，等待启动游戏后的画面识别。")

    def enable(self):
        was_enabled = self._enabled
        super().enable()
        self.config["_enabled"] = True
        if not was_enabled and self._finished:
            self._reset_login_state("自动登录已重新启用，等待启动游戏后的画面识别。")

    def disable(self):
        with login_resume.lock:
            super().disable()
            self.config["_enabled"] = False
            self._cancel_login_gated_batches(
                "已关闭自动登录，本次任务未执行。", include_queued=True
            )

    def _release_login_gated_batch(self) -> None:
        """仅在登录完成时恢复等待任务。关闭、超时和停止均不能进入此路径。"""
        with login_resume.lock:
            if getattr(self, "_enabled", True) is False:
                return
            for batch_class in login_gated_classes():
                batch_class.release_after_login(self.executor)
            for task in single_runs_waiting(self.executor):
                type(task).release_after_login(self.executor, task)

    def should_trigger(self):
        # The base class first: it notes when the task last had its turn, and
        # ok-script sleeps until the next one from that.  With 「finished」
        # asked first the note stayed old, the sleep came out as 0 and the
        # tool looped ~860 times a second for as long as it stood open
        # (2026-12-22).
        if not super().should_trigger():
            return False
        if self._finished:
            return False
        if self._resting():
            return False
        if self._game_closed():
            self._special_page_seen = None
            self._inside_seen = False
            self._capture_request = None
            return False
        if getattr(self, "_capture_request", None) is not None:
            self._inside_seen = False
            self._special_page_seen = None  # 上次取帧失败，执行器跳过了 run()
        # ok-script 在取不到首帧时会跳过 run()，必须在下一轮调度前检查上次请求。
        return not self._check_login_frames()

    def _frame_waiters(self):
        executor = getattr(self, "_executor", None)
        tasks = getattr(executor, "onetime_tasks", None) or ()
        waiting = tuple(
            getattr(task, "_login_run", task)
            for task in tasks if getattr(task, "_start_after_login", False) is True
        )
        pending = login_waiters.pending_job()
        if pending is not None and not pending.failure:
            waiting += (pending,)
        return waiting

    def _same_login_request(self, request) -> bool:
        return (
            getattr(self, "_enabled", True)
            and not getattr(self, "_finished", False)
            and self._frame_waiters() == request
        )

    def _valid_login_request(self, request) -> bool:
        """只对原轮次操作。读账号文件、识图和等待时不持有 UI 停止所需的锁。"""
        if not self._same_login_request(request):
            return False
        invalid = []
        for run in request:
            if isinstance(run, login_resume.Run):
                if not run.matches():
                    invalid.append(run)
            elif isinstance(run, login_waiters.Pending):
                if accounts.unreadable() or accounts.current_id() != run.account:
                    invalid.append(run)
            else:
                invalid.append(run)  # 标记缺失，无法核对原账号。
        with login_resume.lock:
            if not self._same_login_request(request):
                return False
            if not invalid:
                return True
            for task in list(getattr(self.executor, "onetime_tasks", None) or ()):
                if (
                    getattr(task, "_start_after_login", False)
                    and getattr(task, "_login_run", task) in invalid
                ):
                    login_resume.reject(task, login_resume.ACCOUNT_CHANGED)
            pending = login_waiters.pending_job()
            if pending is not None and pending in invalid:
                pending.failure = login_resume.ACCOUNT_CHANGED
            if not self._frame_waiters():
                scheduled_start.mark_run_pending(False)
            return False

    def login_recovery_valid(self) -> bool:
        """恢复步骤在每轮及操作前检查。已停止或换号时保留新一轮任务。"""
        request = getattr(self, "_login_recovery_request", None)
        if request is None:
            return True
        if getattr(self, "_login_clicked_at", None) is not None and self._login_wait_timed_out(
            monotonic()
        ):
            self._recovery_why = "登录后等待主页超时"
            return False
        return self._valid_login_request(request)

    def operate(self, func, block=True, restore_cursor=True, cursor=True):
        if getattr(self, "_login_recovery_request", None) is None:
            return super().operate(func, block, restore_cursor, cursor)
        if not self.login_recovery_valid():
            raise TaskDisabledException()

        def guarded():
            # 在等待玩家鼠标空闲或获取输入锁期间，用户也可能停止任务。
            if not self.login_recovery_valid():
                raise TaskDisabledException()
            return func()

        return super().operate(guarded, block, restore_cursor, cursor)

    def _check_login_frames(self) -> bool:
        """返回 True 表示本轮已超时。只追踪有任务等待的请求，收到帧即重置。"""
        waiting = self._frame_waiters()
        now = monotonic()
        if not waiting or now < (getattr(self, "_login_retry_not_before", 0) or 0):
            self._capture_request = None
            return False
        if getattr(self, "_capture_request", None) != waiting:
            self._capture_request = waiting
            self._capture_since = now
            self._capture_restarted = False
            return False
        elapsed = now - self._capture_since
        if elapsed >= LOADING_MAX_SECONDS:
            with login_resume.lock:
                self._capture_request = None
                if self._frame_waiters() != waiting:
                    return False
                message = (
                    f"自动登录连续 {LOADING_MAX_SECONDS:.0f} 秒未获取到游戏画面，"
                    "本次任务已取消。请检查游戏窗口后重试。"
                )
                if self._cancel_login_gated_batches(message):
                    scheduled_start.mark_run_pending(False)
                    self.log_warning(message, notify=True)
                    if not self.config.get("_enabled", False):
                        self._enabled = False
                return True
        if elapsed >= STUCK_SECONDS and not self._capture_restarted:
            self._capture_restarted = True
            from src.compat.windows_graphics import start_again

            manager = getattr(self.executor, "device_manager", None)
            try:
                if start_again(getattr(manager, "capture_method", None), restart=True):
                    self.log_info("自动登录：未获取到游戏画面，已重新建立采集。")
            except Exception as exc:
                reraise_if_stopping()
                self.log_warning(f"自动登录：重新建立采集失败（{exc}）。")
        return False

    def _resting(self) -> bool:
        """Stopped looking (_rest_when_nobody_waits): True while it stays so."""
        rest = getattr(self, "_rest_pids", None)
        if rest is None:
            return False
        if self._run_waits_for_login():
            reason = "有任务等待登录，已恢复登录画面识别。"
        else:
            opened = game_process.game_opened()
            if opened is not None and opened[0] == rest:
                return True
            reason = "游戏已重新启动，已恢复登录画面识别。"
        self.wake_from_rest(reason)
        return False

    def wake_from_rest(self, reason: str = "已开始任务，正在识别登录画面。") -> bool:
        """Look again after _rest_when_nobody_waits; True when it was resting."""
        if getattr(self, "_rest_pids", None) is None:
            return False
        self._rest_pids = None
        self._no_login_signal_since = None
        self._set_stage("等待登录页")
        self._set_action(reason)
        self.log_info(f"自动登录：{reason}")
        return True

    def _rest_when_nobody_waits(self) -> bool:
        """No run waits for a login and the game was opened long ago: stop looking."""
        since = getattr(self, "_no_login_signal_since", None)
        if since is None or monotonic() - since < IDLE_REST_QUIET_SECONDS:
            return False
        if self._run_waits_for_login():
            return False
        opened = game_process.game_opened()
        if opened is None:
            return False
        pids, started = opened
        if not pids or started is None:
            return False
        if wall_time() - started < self._game_gone_limit():
            return False
        self._rest_pids = pids
        self._set_stage("暂停识别")
        self._set_action(
            "暂无任务等待登录。重新启动游戏或开始任务时将恢复识别。"
        )
        self.log_info(
            f"自动登录：{IDLE_REST_QUIET_SECONDS:.0f} 秒内未检测到登录画面，暂无任务等待登录。"
            "已暂停识别，重新启动游戏或开始任务时将恢复。"
        )
        return True

    def _game_closed(self) -> bool:
        """The game is not running: nothing to log into, so no check at all.

        YES-BD2 issue #28 (2026-10-15): with the game closed every check sat
        4 s in ok-script's frame wait as the current task, so 首页 showed
        「正在跑：自动登录游戏」 over and over, and a 开始 pressed then was
        only queued behind it (ok-script's start skips opening the game while
        another task is current): the game never opened.
        """
        if game_running() is not False:  # running, or cannot tell
            self._game_gone_since = None
            return False
        watch = getattr(self, "_no_picture", None)
        if watch is not None:
            # A gone game drew nothing for that process only: the next
            # opening gets its own full time before it is closed again
            # (Codex P2 on #609).
            watch.reset()
        if self._state != "waiting":
            # Closed mid-login: the next opening logs in from the start.
            self._reset_login_state()
        self._set_stage("等待游戏启动")
        self._set_action("游戏没开，按开始会打开游戏并自动登录。")
        self._cancel_run_when_game_stays_gone()
        return True

    def _game_gone_limit(self) -> float:
        """The longest the game's opening may take (设置 → 网络慢时的等待),
        plus a minute: a run opening the game is never cancelled under it."""
        start = wait_settings.get(wait_settings.START_TIMEOUT)
        rounds = 1 + wait_settings.get(wait_settings.START_RETRIES)
        return float(start * rounds + GAME_GONE_EXTRA_SECONDS)

    def _cancel_run_when_game_stays_gone(self) -> None:
        """A run waiting for this login, with the game gone too long: cancel it.

        Nothing else ends that wait while the tool stays open, so the next
        opening of the game, by the player and maybe hours later, logged in
        and started the run with nobody pressing 开始 (YES-BD2 #70).
        """
        if not self._gated_batch_waiting():
            self._game_gone_since = None
            return
        now = monotonic()
        since = getattr(self, "_game_gone_since", None)
        if since is None:
            self._game_gone_since = now
            return
        limit = self._game_gone_limit()
        if now - since < limit:
            return
        self._game_gone_since = None
        label = self._waiting_run_name()
        if self._cancel_login_gated_batches():
            scheduled_start.mark_run_pending(False)
            if not bool(self.config.get("_enabled", False)):
                # It logged in for that run only (自动登录游戏 off): it must
                # not log in when the player opens the game later either.
                self._enabled = False
            self.log_warning(
                f"自动登录：{GAME_GONE_NOTE.format(task=label, m=max(1, round(limit / 60)))}",
                notify=True,
            )

    def run(self):
        if self._finished:
            return False

        if self._login_retry_not_before and monotonic() < self._login_retry_not_before:
            self._special_page_seen = None
            return False

        try:
            frame = self.capture_frame()
        except RuntimeError:
            reraise_if_stopping()
            self._special_page_seen = None
            self._inside_seen = False
            if self._check_login_frames():
                return False
            now = monotonic()
            if (
                getattr(self, "_login_clicked_at", None) is not None
                and self._login_wait_timed_out(now)
            ):
                self._handle_login_wait_timeout(now)
                return False
            if self._state == "waiting":
                self._set_stage("等待游戏启动")
                self._set_action("游戏窗口尚未就绪，等待脚本自动启动游戏。")
            return False

        self._capture_request = None
        if self._game_draws_nothing(frame):
            self._inside_seen = False
            self._special_page_seen = None
            return False
        if self._state in PRELOGIN_STATES:
            confirmed, _button, _spec, _ratio, _gacha_text = self._home_confirmation_signals(frame)
            if confirmed:
                self._check_capture_colours(frame)
                self.mark_logged_in()
                self._finished = True
                self._state = "done"
                self._release_login_gated_batch()
                self._set_stage("已完成")
                self._set_action("主页三项信号已确认，跳过自动登录。")
                self.log_info(
                    "自动登录：主页按钮、亮度和主页入口文字已同时命中，跳过登录流程。",
                    notify=True,
                )
                return False
            if self._clear_covered_home_for_waiting_run(_button, _spec, _ratio, _gacha_text):
                self._special_page_seen = None
                return False

        if self._state in ("clearing", "waiting_loading", "loading", "waiting_home"):
            boxes, _text = self._login_page_ocr(frame)
            if self._terms_dialog_blocks(boxes):
                self._special_page_seen = None
                # Waiting on the player is not the game failing to load.
                if self._login_clicked_at is not None:
                    self._login_clicked_at = monotonic()
                return False
            if self._wordless_title_back(frame, boxes):
                self._special_page_seen = None
                return False
            # 登录后也可能停留在手动战斗或结算页，不能把「继续」当成公告。
            now = monotonic()
            if self._login_wait_timed_out(now):
                self._handle_login_wait_timeout(now)
                return False
            if self._already_in_special_page(frame, boxes) or self._special_page_seen:
                return False

        if self._state == "clearing":
            return self._clear_popups_until_home(frame)
        if self._state in ("waiting_loading", "loading", "waiting_home"):
            return self._wait_loading_then_home(frame)

        return self._wait_browndustx_then_login(frame)

    def mark_logged_in(self) -> None:
        self._no_picture_reopens = 0
        clicked = getattr(self, "_title_pressed_at", None)
        if clicked is not None:
            # In from the title screen, not found already on 主页: the game
            # has the counts of the day this login was pressed on.
            game_day_login.note_login(wall_time() - (monotonic() - clicked))
        super().mark_logged_in()

    def _game_draws_nothing(self, frame) -> bool:
        """The game runs but draws nothing while a run waits for this login
        (game_no_picture.py): open it again once, then give the run up.
        True when this look was handled so.

        Only for tasks waiting locally. A player who just has 自动登录
        on keeps their game untouched.
        """
        watch = getattr(self, "_no_picture", None)
        if watch is None:
            watch = self._no_picture = game_no_picture.NoPictureWatch()
        if not self._gated_batch_waiting():
            watch.reset()
            return False
        if watch.look(frame):
            return self._reopen_game_without_picture(watch)
        if watch.since is not None:
            self.info_set("画面", f"{watch.proof}（{watch.held_for():.0f} 秒）")
        return False

    def _reopen_game_without_picture(self, watch) -> bool:
        """Proven: close the game and open it again, or give the run up."""
        proof, held = watch.proof, watch.held_for()
        label = self._waiting_run_name()
        watch.reset()
        self.info_set("画面", f"游戏未显示画面：{proof}")
        if int(getattr(self, "_no_picture_reopens", 0) or 0) >= NO_PICTURE_REOPENS_MAX:
            self._no_picture_reopens = 0
            if self._cancel_login_gated_batches():
                scheduled_start.mark_run_pending(False)
            self._set_stage("游戏未显示画面")
            self._set_action("重启游戏后仍未显示画面，已取消本次任务。")
            self.log_warning(
                f"自动登录：{NO_PICTURE_GIVE_UP_NOTE.format(task=label, proof=proof)}", notify=True
            )
            return True
        self._no_picture_reopens = int(getattr(self, "_no_picture_reopens", 0) or 0) + 1
        self.log_warning(
            f"自动登录：{NO_PICTURE_REOPEN_NOTE.format(task=label, proof=proof, s=round(held))}",
            notify=True,
        )
        if not game_process.close_game():
            self._no_picture_reopens = 0
            if self._cancel_login_gated_batches():
                scheduled_start.mark_run_pending(False)
            self._set_stage("游戏未显示画面")
            self._set_action("无法关闭游戏，已取消本次任务。")
            self.log_warning(
                f"自动登录：{label}已取消。游戏未显示画面，使用 Alt+F4 未能关闭游戏。"
                "请手动重启游戏，确认画面正常后再开始。",
                notify=True,
            )
            return True
        self._reset_login_state("游戏未显示画面，正在重启游戏并等待登录页。")
        self._set_stage("游戏未显示画面，正在重启")
        self._open_game_again()
        return True

    def _open_game_again(self) -> None:
        """Open the game the way a start does when it is closed."""
        try:
            from ok import og

            og.app.start_controller.start(None)
        except Exception as exc:
            reraise_if_stopping()
            self.log_error("自动登录：重新打开游戏失败。", exc)

    def finish_in_game(self) -> bool:
        """Mark login done when the game is already inside (brought home by
        the batch that was waiting for it); True when it was pending."""
        if self._finished or self._state not in PRELOGIN_STATES:
            return False
        self.mark_logged_in()
        self._finished = True
        self._state = "done"
        self._set_stage("已完成")
        self._set_action("游戏已在游戏内，回到主页后跳过自动登录。")
        self.log_info("自动登录：游戏已在游戏内（不在主页），已回到主页，跳过登录流程。")
        return True

    def _wait_browndustx_then_login(self, frame) -> bool:
        # 条款、下载、标题等其他分支提前返回时，不能沿用更早一帧的判断。
        previous_inside = getattr(self, "_inside_seen", False)
        self._inside_seen = False
        previous = getattr(self, "_special_page_seen", None)
        self._special_page_seen = None
        if self._state not in ("waiting", "browndustx"):
            # A confirm / update / download step was seen: the login screen is up.
            self._no_login_signal_since = None
        boxes, login_text = self._login_page_ocr(frame)
        if self._maintenance_blocks(boxes, login_text):
            return False
        if self._terms_dialog_blocks(boxes):
            return False
        download_button = self._find_update_download_button(boxes)
        if download_button is not None:
            self._handle_update_download_prompt(download_button)
            return False

        progress = self._download_progress_text(boxes)
        if progress:
            self._state = "downloading"
            self.info_set("更新下载", "正在下载")
            self.info_set("下载进度", progress)
            self.info_set("BrownDustX", "-")
            self.info_set("BrownDustX 像素", "-")
            self.info_set("BrownDustX Confirm", "-")
            self.info_set("BrownDustX Confirm 像素", "-")
            self.info_set("BrownDustX Confirm OCR", "-")
            self.info_set("TOUCH TO START", "-")
            self._set_stage("更新下载中")
            self._set_action(f"检测到游戏数据正在下载，当前进度 {progress}，继续等待。")
            self.log_info(f"自动登录：游戏数据正在下载，progress={progress}")
            return False

        browndustx = self._match(frame, BROWNDUSTX_TEMPLATE)
        self.info_set("BrownDustX", f"{browndustx.score:.3f}")
        self.info_set("BrownDustX 像素", f"{browndustx.pixel_score:.3f}")

        # Confirm must be checked independently. The BrownDustX panel contains
        # version-dependent text, so its coarse template cannot gate the stable
        # Confirm button.
        confirm = self._match(frame, CONFIRM_TEMPLATE)
        self.info_set("BrownDustX Confirm", f"{confirm.score:.3f}")
        self.info_set("BrownDustX Confirm 像素", f"{confirm.pixel_score:.3f}")
        if self._is_browndustx_confirm(frame, confirm):
            self._handle_browndustx_confirm_match(confirm)
            return False

        confirm_box = self._find_browndustx_confirm_ocr_box(boxes)
        if confirm_box is not None:
            self.info_set("BrownDustX Confirm OCR", getattr(confirm_box, "name", "CONFIRM"))
            self._handle_browndustx_confirm_ocr(confirm_box)
            return False

        touch_to_start = self._match(frame, TOUCH_TO_START_TEMPLATE)
        self.info_set("TOUCH TO START", f"{touch_to_start.score:.3f}")
        self.info_set("加载页面", "-")
        self.info_set("小屋按钮", "-")
        if self._passes(touch_to_start, TOUCH_TO_START_TEMPLATE):
            self.info_set("更新下载", "-")
            self.info_set("下载进度", "-")
            self._click_login_after_touch(
                touch_to_start
            )  # 不用确认：登录轮询里画面还在会再点（_touch_to_start_still_shown）
            return False

        if self._title_without_touch(frame, boxes):
            return False

        if self._is_browndustx_present(browndustx):
            self._state = "browndustx"
            self.info_set("BrownDustX OCR", login_text or "-")
            self._set_stage("BrownDustX 加载")
            self._set_action("等待 BrownDustX Confirm、更新下载提示或 TOUCH TO START。")
        elif self._state == "downloading":
            self._set_stage("等待更新下载完成")
            self._set_action("当前帧未读取到下载进度，等待下载转场或 TOUCH TO START。")
        elif self._state == "waiting_update":
            self._set_stage("等待更新或登录页")
            self._set_action("Confirm 已处理，等待更新下载提示或 TOUCH TO START。")
        else:
            self._state = "waiting"
            self._set_stage("等待登录页")
            self._set_action("等待 BrownDustX、Confirm、更新下载提示或 TOUCH TO START。")
        if self._state == "waiting" and self._already_fishing(frame):
            return False
        if self._state in ("waiting", "browndustx"):
            self._special_page_seen = previous
            if self._already_in_special_page(frame, boxes) or self._special_page_seen:
                return False  # 同一轮不能再走长时间无登录信号的回主页逻辑。
            self._inside_seen = previous_inside
            if self._already_in_game_page(login_text) or self._inside_seen:
                return False
            if self._quiet_prelogin_recovery() or self._rest_when_nobody_waits():
                return False
        self.log_info(
            "自动登录：登录前等待中，"
            f"browndustx={browndustx.score:.3f}, confirm={confirm.score:.3f}, "
            f"touch={touch_to_start.score:.3f}, state={self._state}"
        )
        return False

    def _maintenance_blocks(self, boxes: list, text: str) -> bool:
        """The 公告事项 says 维护: True while it is handled here.

        Leo 2026-10-22 「看到这视窗 就直接关掉 送通知就好」 (重点字 维护):
        during the maintenance time a run waiting for this login is cancelled,
        the game closed and the player told.  The notice ahead of the day
        (now outside its time) is only closed with 确认, and the login goes on.
        A game the player opened with no run waiting is left open: one note.
        Only on the login screen (Leo 「只有登入画面喔 不要点进去看到弹窗公告也判定」):
        a 公告 inside the game is never looked at here.
        """
        now = datetime.now(GAME_TZ)
        notice = maintenance_notice.read(text, now)
        if notice is None:
            self._maintenance_hits = 0
            return False
        if not notice.now_in(now):
            self._maintenance_hits = 0
            return self._press_notice_confirm(boxes)  # 不用确认：登录轮询里公告还在每 2 秒再按
        self._maintenance_hits = getattr(self, "_maintenance_hits", 0) + 1
        if self._maintenance_hits < MAINTENANCE_HITS_NEEDED:
            return True
        self._no_login_signal_since = None
        self._set_stage("游戏维护中")
        if not self._gated_batch_waiting():
            if not getattr(self, "_maintenance_warned", False):
                self._maintenance_warned = True
                self._set_action(maintenance_notice.waiting_message(notice))
                self.log_warning(
                    f"自动登录：{maintenance_notice.waiting_message(notice)}", notify=True
                )
            return True
        self._close_for_maintenance(notice)
        return True

    def _press_notice_confirm(self, boxes: list) -> bool:
        """A 公告 about a later maintenance: 确认 closes it (harmless).

        True when the 确认 is there (pressed, or pressed a moment ago).
        """
        button = next(
            (
                box
                for box in boxes
                if self._normalize_ocr_text(getattr(box, "name", "")) in CONFIRM_WORDS
            ),
            None,
        )
        if button is None:
            return False
        now = monotonic()
        if now - self._last_confirm_click_at < 2.0:
            return True
        self._set_stage("关闭维护预告")
        self._set_action("公告说的是之后的维护，按确认后接着登录。")
        self.log_info("自动登录：公告事项是之后的维护预告，按确认。")
        if self._click_ocr_box_center(
            button, status_key="公告确认点击", after_sleep=1.0
        ):  # 不用确认：登录轮询里公告还在每 2 秒再按
            self._last_confirm_click_at = now
        return True

    def _close_for_maintenance(self, notice: "maintenance_notice.Notice") -> None:
        """Cancel the waiting run, close the game, and leave a report saying why."""
        from src.tasks import run_report

        label = self._gated_batch_label()
        scheduled = scheduled_start.take_run_pending()
        self._cancel_login_gated_batches()
        try:
            closed = game_process.close_game()
        except Exception as exc:  # pragma: no cover - never let closing hide the notice
            reraise_if_stopping()
            self.log_error("自动登录：维护中关闭游戏失败。", exc)
            closed = False
        note = maintenance_notice.message(notice, closed)
        self._set_action(note)
        if run_report.active() is None:
            # The 结算 page and the 跑完通知 read it like any run's result.
            run_report.begin(label, "游戏维护", [])
            if scheduled:
                run_report.mark("scheduled", True)
            run_report.mark("maintenance", True)
            run_report.set_notice(note)
            run_report.finish(run_report.ENDED_SETUP)
        self.log_warning(f"自动登录：{note}", notify=True)
        self._reset_login_state("游戏维护中，已取消这次执行。")
        self._maintenance_hits = 0

    def _gated_batch_label(self) -> str:
        for batch_class in login_gated_classes():
            batch = self.executor.get_task_by_class(batch_class)
            if batch is not None and getattr(batch, "_start_after_login", False):
                return str(
                    getattr(batch, "batch_label", "")
                    or getattr(batch, "login_wait_label", "")
                    or "一键完成日常"
                )
        singles = single_runs_waiting(self.executor)
        return str(singles[0].name) if singles else "一键完成日常"

    def _terms_dialog_blocks(self, boxes: list) -> bool:
        """The terms dialog is up: press nothing, and say why on 2 frames."""
        if not self._is_terms_dialog(boxes):
            if getattr(self, "_terms_hits", 0) and self._state == "terms":
                self._state = "waiting"
                self.log_info("自动登录：使用条款的窗口已经关掉，接着登录。")
            self._terms_hits = 0
            self._terms_warned = False
            return False
        self._terms_hits = getattr(self, "_terms_hits", 0) + 1
        if self._terms_hits < TERMS_HITS_NEEDED:
            return True
        if self._state in ("waiting", "browndustx", "waiting_update", "downloading"):
            self._state = "terms"
        self._no_login_signal_since = None
        self.info_set("状态", "等你同意使用条款")
        self._set_stage("等你同意使用条款")
        self._set_action(TERMS_MESSAGE)
        if not getattr(self, "_terms_warned", False):
            self._terms_warned = True
            self.log_warning(f"自动登录：{TERMS_MESSAGE}", notify=True)
            self._tell_waiting_batches(f"{TERMS_MESSAGE}按完自动开始。")
        return True

    def _is_terms_dialog(self, boxes: list) -> bool:
        return terms_dialog.shown(boxes)

    def waiting_on_terms(self) -> bool:
        """The terms dialog showed on the last looks (2 in a row) and the
        login waits for the player to agree."""
        if getattr(self, "_finished", False):
            return False
        return int(getattr(self, "_terms_hits", 0) or 0) >= TERMS_HITS_NEEDED

    def _tell_waiting_batches(self, status: str) -> None:
        for batch_class in login_gated_classes():
            batch = self.executor.get_task_by_class(batch_class)
            if batch is not None and getattr(batch, "_start_after_login", False):
                batch.info_set("状态", status)
        for task in single_runs_waiting(self.executor):
            task.info_set("状态", status)

    def _quiet_prelogin_recovery(self) -> bool:
        """No login screen for long while a batch waits: maybe already in game."""
        now = monotonic()
        since = getattr(self, "_no_login_signal_since", None)
        if since is None:
            self._no_login_signal_since = now
            return False
        if now - since < PRELOGIN_QUIET_RECOVERY_SECONDS:
            return False
        request = self._frame_waiters()
        if not self._run_waits_for_login():
            return False
        # Re-armed: at most one check per quiet span, never a loop of presses.
        self._no_login_signal_since = now
        self.log_info(
            f"自动登录：{PRELOGIN_QUIET_RECOVERY_SECONDS:.0f} 秒未识别到登录页，"
            "检查游戏是否已在游戏内。"
        )
        if self._recover_login_request(request):
            return True
        self._no_login_signal_since = monotonic()
        if not self._same_login_request(request):
            return False
        self.log_warning(
            "自动登录：长时间未识别到登录页，也未确认在游戏内；"
            f"{self._waiting_run_name()}仍在等待登录完成，请检查游戏画面。",
            notify=True,
        )
        return False

    def _already_fishing(self, frame) -> bool:
        """The game stands on the fishing boat or the 码头: long past login.

        Live 4K clone 2026-12-11 (自动钓鱼 round 10): the tool was opened
        again while the game stood on the boat; 自动钓鱼 waited the clone's
        full ten minutes for this login (twice).  Those screens have no login
        words, no page title and none of the navigator's pages, so only the
        180 s quiet check with a batch waiting ever looked.  Looked at every
        FISHING_LOOK_SECONDS; a waiting batch is taken home as before, a
        single task (自动钓鱼 starts right there) just goes on."""
        now = monotonic()
        if now < getattr(self, "_fishing_look_at", 0.0):
            return False
        self._fishing_look_at = now + FISHING_LOOK_SECONDS
        from src.tasks import recovery

        try:
            where = recovery.fishing_screen(recovery.Vision(self), frame)
        except (TaskDisabledException, FinishedException):
            raise
        except Exception:
            reraise_if_stopping()
            return False
        if not where:
            return False
        return self._past_login_at("钓鱼码头" if where == "dock" else "钓鱼场景")

    def _already_in_special_page(self, frame, boxes: list) -> bool:
        from src.utils import special_pages

        where = special_pages.name(boxes, frame.shape[0]) if boxes else ""
        request = self._frame_waiters() if where else None
        before = getattr(self, "_special_page_seen", None)
        self._special_page_seen = (where, request) if where else None
        if not where or before != self._special_page_seen:
            return False
        if (
            getattr(self, "_special_page_retry_for", None) == request
            and monotonic() < self._special_page_retry_at
        ):
            return False
        try:
            return self._past_login_at(where, request)
        finally:
            # 战斗可能持续数分钟，退避从本次恢复结束后开始计算。
            ended = monotonic()
            self._special_page_retry_for = request
            self._special_page_retry_at = ended + SPECIAL_PAGE_RETRY_SECONDS
            self._no_login_signal_since = ended

    def _already_in_game_page(self, login_text: str) -> bool:
        """仅有任务等待时，连续两次确认已进入游戏后提前返回主页。"""
        from src.tasks import recovery

        flat = self._normalize_ocr_text(login_text).lower()
        if "browndustx" in flat or "bdx" in flat or not self._run_waits_for_login():
            self._inside_seen = False
            return False
        request = self._frame_waiters()
        if request != getattr(self, "_early_request", None):
            self._early_request = request
            self._early_home_tries = 0
            self._inside_seen = False
            self._in_game_look_at = 0.0
        if monotonic() < self._in_game_look_at or self._early_home_tries >= EARLY_HOME_TRIES:
            return False
        if not self._valid_login_request(request):
            self._inside_seen = False
            return False
        try:
            inside = recovery.in_game_page(self)
        except (TaskDisabledException, FinishedException):
            raise
        except Exception:
            reraise_if_stopping()
            inside = False
        previous, self._inside_seen = self._inside_seen, inside
        if not inside:
            self._in_game_look_at = monotonic() + IN_GAME_LOOK_SECONDS  # 自己等：限制全屏识别频率
            return False
        if not previous:
            return False
        self._inside_seen = False
        self._early_home_tries += 1
        self.log_info("自动登录：已连续确认游戏内页面，尝试返回主页。")
        try:
            return self._recover_login_request(request)
        finally:
            ended = monotonic()
            self._in_game_look_at = ended + SPECIAL_PAGE_RETRY_SECONDS
            self._no_login_signal_since = ended

    def _past_login_at(self, page: str, request=None) -> bool:
        if request is None:
            request = self._frame_waiters()
        self.log_info(f"自动登录：已进入{page}，无需再次登录。")
        if self._gated_batch_waiting():
            return self._recover_login_request(request)
        return self._complete_recovery(request, f"已进入{page}，结束自动登录。")

    def _complete_recovery(self, request, message: str) -> bool:
        if not self._valid_login_request(request):
            return False
        with login_resume.lock:
            if not self._same_login_request(request):
                return False
            self.mark_logged_in()
            self._finished = True
            self._state = "done"
            self._release_login_gated_batch()
        self._login_retry_not_before = 0.0
        self._set_stage("已完成")
        self._set_action(message)
        return True

    def _gated_batch_waiting(self) -> bool:
        for batch_class in login_gated_classes():
            batch = self.executor.get_task_by_class(batch_class)
            if batch is not None and getattr(batch, "_start_after_login", False):
                return True
        return bool(single_runs_waiting(self.executor))

    def _run_waits_for_login(self) -> bool:
        """分身托管的任务也需要持续识别登录页，但取消和超时由分身处理。"""
        return self._gated_batch_waiting() or bool(login_waiters.waiting_task())

    def _waiting_run_name(self) -> str:
        if job := login_waiters.waiting_task():
            return job
        executor = getattr(self, "_executor", None)
        for task in list(getattr(executor, "onetime_tasks", None) or ()):
            if getattr(task, "_start_after_login", False) is True and getattr(task, "name", ""):
                return str(task.name)
        return "一键日常/周常"

    def _clear_covered_home_for_waiting_run(self, button, spec, ratio, gacha_text) -> bool:
        """主页 is up but dimmed under a popup (the day's 登入活动 / 成长支援
        reward popups after a login done elsewhere), and a run waits: clear
        the popups now, the way it does after its own login (True).

        Live 2K 桌面分身 2026-12-18 12:26: 小屋按钮 0.912 and 抽抽乐 read, the
        brightness 0.413 under the 「成长支援30日」 popup; before the login only
        waited for a login screen that never comes, then stopped looking.
        Never with nobody waiting: the player may have that popup open.
        """
        if button is None or spec is None or not self._run_waits_for_login():
            return False
        if not home_temporary_announcement_detected(
            left_hits=int(bool(self._passes(button, spec))),
            required_left_hits=1,
            brightness=ratio,
            brightness_threshold=self._home_ratio_threshold(),
            gacha_ocr_text=gacha_text,
        ):
            return False
        title = self._page_title_over_home()
        if title:
            # A page over the dimmed 主页 (通行证): no popup to clear; the
            # quiet check goes home the recovery way.
            return False
        self._no_login_signal_since = None
        self.log_info(
            f"自动登录：检测到主页被弹窗遮挡（亮度 {ratio:.3f}），"
            f"「{self._waiting_run_name()}」正在等待登录，尝试关闭弹窗。"
        )
        self._clear_home_popup(ratio)
        return True

    def _handle_browndustx_confirm_match(self, confirm: MatchResult) -> None:
        self._state = "waiting_update"
        self._set_stage("BrownDustX 异常确认")
        self._set_action("检测到 BrownDustX Confirm，点击确认按钮。")
        self.log_info(f"自动登录：检测到 BrownDustX Confirm，score={confirm.score:.3f}")
        now = monotonic()
        if now - self._last_confirm_click_at < 2.0:
            return
        self._sleep_after_recognition()
        self._click_match_center(
            confirm, after_sleep=1.0
        )  # 不用确认：登录轮询里确认页还在每 2 秒再按
        self._last_confirm_click_at = now

    def _handle_browndustx_confirm_ocr(self, confirm_box) -> None:
        self._state = "waiting_update"
        self._set_stage("BrownDustX 异常确认")
        self._set_action("模板未命中，但 OCR 检测到 BrownDustX Confirm，点击文字中心。")
        now = monotonic()
        if now - self._last_confirm_click_at < 2.0:
            return
        self.log_info("自动登录：通过 BrownDustX 上下文与精确 CONFIRM OCR 处理确认页。")
        self._sleep_after_recognition()
        if self._click_ocr_box_center(  # 不用确认：登录轮询里确认页还在每 2 秒再按
            confirm_box,
            status_key="BrownDustX Confirm 点击",
            after_sleep=1.0,
        ):
            self._last_confirm_click_at = now

    def _handle_update_download_prompt(self, download_button) -> None:
        self._state = "downloading"
        self.info_set("更新下载", "等待确认")
        self.info_set("下载进度", "-")
        self._set_stage("确认更新下载")
        self._set_action("检测到游戏数据下载确认页，点击右侧“下载”按钮。")
        now = monotonic()
        if now - self._last_download_click_at < 3.0:
            return
        self.log_info("自动登录：检测到游戏数据下载确认页，点击 OCR 下载按钮中心。")
        self._sleep_after_recognition()
        if self._click_ocr_box_center(  # 不用确认：登录轮询里下载页还在每 3 秒再按
            download_button,
            status_key="更新下载点击",
            after_sleep=1.0,
        ):
            self._last_download_click_at = now
            self.info_set("更新下载", "已点击下载")

    def _login_page_ocr(self, frame) -> tuple[list, str]:
        try:
            boxes = list(
                self.ocr(
                    frame=frame,
                    threshold=float(self.config.get("BrownDustX OCR 阈值", 0.2)),
                    target_height=ocr_size.READ_HEIGHT,
                    log=False,
                    name="自动登录页面",
                )
            )
        except Exception as exc:
            reraise_if_stopping()
            self.info_set("登录页 OCR", f"错误：{exc}")
            self.info_set("更新下载", "-")
            self.info_set("下载进度", "-")
            return [], ""

        text = " ".join(str(getattr(box, "name", "")) for box in boxes if getattr(box, "name", ""))
        self.info_set("登录页 OCR", text or "-")
        self.info_set("更新下载", "-")
        self.info_set("下载进度", "-")
        return boxes, text

    def _find_browndustx_confirm_ocr_box(self, boxes: list):
        combined = self._normalize_ocr_text(
            " ".join(str(getattr(box, "name", "")) for box in boxes)
        )
        if "browndustx" not in combined and "bdx" not in combined:
            return None
        return next(
            (
                box
                for box in boxes
                if self._normalize_ocr_text(getattr(box, "name", "")) == "confirm"
            ),
            None,
        )

    def _find_update_download_button(self, boxes: list):
        combined = self._normalize_ocr_text(
            " ".join(str(getattr(box, "name", "")) for box in boxes)
        )
        if "下载容量" not in combined or "可用空间" not in combined:
            return None

        cancel_box = next(
            (box for box in boxes if self._normalize_ocr_text(getattr(box, "name", "")) == "取消"),
            None,
        )
        if cancel_box is None:
            return None
        cancel_center = self._ocr_box_center(cancel_box)
        if cancel_center is None:
            return None

        candidates = []
        for box in boxes:
            if self._normalize_ocr_text(getattr(box, "name", "")) != "下载":
                continue
            center = self._ocr_box_center(box)
            if center is None or center[0] <= cancel_center[0]:
                continue
            row_tolerance = 1.5 * max(
                12.0,
                float(getattr(cancel_box, "height", 0) or 0),
                float(getattr(box, "height", 0) or 0),
            )
            if abs(center[1] - cancel_center[1]) > row_tolerance:
                continue
            candidates.append((abs(center[1] - cancel_center[1]), center[0], box))
        if not candidates:
            return None
        return min(candidates, key=lambda candidate: (candidate[0], candidate[1]))[2]

    def _download_progress_text(self, boxes: list) -> str:
        combined = self._normalize_ocr_text(
            " ".join(str(getattr(box, "name", "")) for box in boxes)
        )
        if not any(word in combined.lower() for word in (
            "正在下载", "下载中", "下載中", "正在下載", "downloading"
        )):
            return ""
        match = DOWNLOAD_PROGRESS_PATTERN.search(combined)
        return match.group(0) if match else ""

    def _click_ocr_box_center(
        self,
        box,
        *,
        status_key: str,
        after_sleep: float,
    ) -> bool:
        point = self._ocr_box_center(box)
        if point is None:
            return False
        x, y = round(point[0]), round(point[1])
        self.info_set(status_key, f"{x},{y}")
        area = None
        if click_jitter.enabled():
            try:
                area = click_jitter.relative_box(
                    box, float(self.width or 0), float(self.height or 0)
                )
            except Exception:
                reraise_if_stopping()
                area = None  # size unknown: the offset stays small, unclamped
        with click_jitter.area(self, area):
            self.operate_click(x, y, after_sleep=after_sleep)
        return True

    def _title_held_for(self) -> HeldFor:
        held = getattr(self, "_title_held", None)
        if held is None:
            held = self._title_held = HeldFor()
        return held

    def _title_without_touch(self, frame, boxes: list) -> bool:
        """The title up without TOUCH TO START: wait, then tap it awake (#75).

        True while this look was about the title (nothing else to do now).
        One misread look does not start the wait over (#528 live 4K: only
        99 of 148 looks read both corner lines; the tap came after 2 min 20 s
        instead of 10 s): the title counts as up until unseen MISS_GRACE_SECONDS.
        """
        now = monotonic()
        held = self._title_held_for()
        shown = title_screen.shown(boxes, frame.shape)
        if shown and title_screen.still_starting(boxes):
            # 「启动游戏中」 read: still starting, the count begins after it.
            held.reset()
            self._no_login_signal_since = None
            self._set_stage("游戏启动中")
            self._set_action("开机画面还在「启动游戏中」，等它载入完。")
            return True
        waited = held.look(shown, now)
        if not held.showing(now):
            tapped_at = getattr(self, "_wake_tapped_at", None)
            gone_for = now - (held.last_seen or now)
            if (
                tapped_at is not None
                and now - tapped_at <= TITLE_LEFT_AFTER_TAP_SECONDS
                and gone_for >= TITLE_GONE_AFTER_TAP_SECONDS
            ):
                # The tap itself started the login (live 2K: black screen,
                # loading logo, home): wait as after a login press.
                self._wake_tapped_at = None
                self.log_info(
                    f"自动登录：点了开机画面后，开机画面已 {gone_for:.0f} 秒未出现，"
                    "开始等待加载和主页。"
                )
                self._enter_login_wait()
                return True
            return False
        # The title is up (or was a moment ago): the game is not already in.
        self._no_login_signal_since = None
        self.info_set("TOUCH TO START", "标题画面未显示登录提示")
        if waited < TITLE_WAKE_AFTER_SECONDS:
            self._set_stage("等待登录页")
            self._set_action(
                f"标题画面未显示 TOUCH TO START，已等待 {waited:.0f}/"
                f"{TITLE_WAKE_AFTER_SECONDS:.0f} 秒。"
            )
            return True
        taps = getattr(self, "_wake_taps", 0)
        if taps >= TITLE_WAKE_TAPS_MAX:
            if not getattr(self, "_wake_failed_warned", False):
                self._wake_failed_warned = True
                self.log_warning(
                    f"自动登录：{TITLE_WAKE_FAILED_MESSAGE.format(n=taps)}", notify=True
                )
            self._set_stage("等待登录页")
            self._set_action(TITLE_WAKE_FAILED_MESSAGE.format(n=taps))
            return True
        tapped_at = getattr(self, "_wake_tapped_at", None)
        if tapped_at is not None and now - tapped_at < TITLE_WAKE_TAP_GAP_SECONDS:
            return True
        self._wake_taps = taps + 1
        self._wake_tapped_at = now
        self._set_stage("唤醒标题画面")
        self._set_action(
            f"标题画面已连续 {waited:.0f} 秒未显示 TOUCH TO START，"
            f"点击画面上方空白处尝试唤醒（第 {taps + 1}/{TITLE_WAKE_TAPS_MAX} 次）。"
        )
        self.log_info(
            "自动登录：未检测到 TOUCH TO START 或「启动游戏中」，"
            f"已等 {waited:.0f} 秒，点击上方空白处尝试唤醒（第 {taps + 1} 次）。"
        )
        self._sleep_after_recognition()
        # Checked by the next look: the words back → the usual login press;
        # the title gone → wait for loading; still wordless → again in 10 s.
        self.operate_click(  # 不用确认：下一次看画面会判断
            title_screen.WAKE_TAP_X, title_screen.WAKE_TAP_Y, after_sleep=1.0
        )
        return True

    def _wordless_title_back(self, frame, boxes: list) -> bool:
        """After a login press, the title without its words still up for
        MISS_GRACE_SECONDS: the press (or tap) did not log in, so back to the
        title's wake taps instead of waiting minutes for a home that never
        comes.  The title with TOUCH TO START is _touch_to_start_still_shown's.
        """
        now = monotonic()
        held = self._title_held_for()
        wordless = title_screen.shown(boxes, frame.shape) and not (
            title_screen.touch_text_read(boxes) or title_screen.still_starting(boxes)
        )
        if held.look(wordless, now) < held.grace:
            return False
        self.log_info("自动登录：点击后仍停留在标题画面，未检测到 TOUCH TO START，正在尝试唤醒。")
        self._state = "waiting"
        self._capture_request = None
        self._login_clicked_at = self._title_pressed_at = None
        self._waiting_home_since = None
        return True

    def _click_login_after_touch(self, touch_to_start: MatchResult, *, retry: bool = False) -> None:
        self._login_clicks = getattr(self, "_login_clicks", 0) + 1 if retry else 1
        self._touch_still_hits = 0
        self._set_stage("点击登录")
        self._set_action("检测到 TOUCH TO START，点击登录按钮。")
        self.log_info(f"自动登录：检测到 TOUCH TO START，score={touch_to_start.score:.3f}")
        self._sleep_after_recognition()
        self.operate_click(
            self._percent_config("登录按钮点击 X 百分比"),
            self._percent_config("登录按钮点击 Y 百分比"),
            after_sleep=2.0,
        )
        self._enter_login_wait()

    def _enter_login_wait(self) -> None:
        """The login was pressed: wait for the loading and then home."""
        self._title_held_for().reset()
        self._state = "waiting_loading"
        self._home_bright_since = None
        self._login_clicked_at = self._title_pressed_at = monotonic()
        self._waiting_home_since = monotonic()
        self._last_clear_click_at = 0.0
        self._login_retry_not_before = 0.0

    def _wait_loading_then_home(self, frame) -> bool:
        now = monotonic()
        if self._login_wait_timed_out(now):
            self._handle_login_wait_timeout(now)
            return False

        self.info_set("TOUCH TO START", "-")

        home_button, home_spec = self._match_home_button(frame)
        self.info_set("小屋按钮", f"{home_button.score:.3f}")
        if self._passes(home_button, home_spec):
            self._state = "clearing"
            # 保留 _login_clicked_at：clearing 仍受登录后总等待预算约束，
            # 否则公告清理可以无界点击、主页永远确认不了（BUG-20260912-04）。
            self._waiting_home_since = None
            self.info_set("加载页面", "-")
            return self._clear_popups_until_home(frame, home_button, home_spec)

        loading = self._match(frame, LOADING_TEMPLATE)
        self.info_set("加载页面", f"{loading.score:.3f}")

        if self._passes(loading, LOADING_TEMPLATE):
            self._state = "loading"
            self._home_bright_since = None
            self._set_stage("登录加载中")
            self._set_action("检测到 UI_loading_black.png，同时等待 home.png 出现。")
            self.log_info(
                f"自动登录：登录加载中，loading={loading.score:.3f}, home={home_button.score:.3f}"
            )
            return False

        if self._touch_to_start_still_shown(frame, now):
            self.log_info("自动登录：点击登录后 TOUCH TO START 仍在，再点一次。")
            return False

        if self._state in ("waiting_loading", "loading"):
            self._state = "waiting_home"

        self._home_bright_since = None
        if self._waiting_home_since is None:
            self._waiting_home_since = now

        grace_seconds = float(self.config.get("主页 UI 等待宽限秒数", 15.0))
        elapsed = now - self._waiting_home_since

        if elapsed >= grace_seconds and self._passes_dimmed_home(home_button):
            self._state = "clearing"
            self._waiting_home_since = None
            self.info_set("加载页面", "-")
            self._set_stage("清理公告")
            self._set_action(f"疑似主页被公告遮挡，home={home_button.score:.3f}，尝试关闭公告。")
            self.log_info(
                "自动登录：疑似主页被公告遮挡，"
                f"home={home_button.score:.3f}, threshold={self._home_dimmed_threshold():.3f}"
            )
            return self._clear_popups_until_home(
                frame,
                home_button,
                home_spec,
                allow_dimmed=True,
            )

        self._set_stage("等待主页 UI")
        self._set_action(f"登录后等待 home.png 出现 {elapsed:.1f}/{grace_seconds:.1f} 秒。")
        self.log_info(f"自动登录：登录后等待小屋按钮出现，home={home_button.score:.3f}")
        return False

    def _touch_to_start_still_shown(self, frame, now: float) -> bool:
        """Re-press login when the title is still up on 2 frames (swallowed press).

        Frames come one per trigger tick (~1 s apart), so 2 hits in a row are
        two separate looks.
        """
        clicked_at = self._login_clicked_at
        if (
            clicked_at is None
            or now - clicked_at <= LOGIN_RECLICK_AFTER_SECONDS
            or getattr(self, "_login_clicks", 1) >= LOGIN_MAX_CLICKS
        ):
            return False
        touch = self._match(frame, TOUCH_TO_START_TEMPLATE)
        if not self._passes(touch, TOUCH_TO_START_TEMPLATE):
            self._touch_still_hits = 0
            return False
        self._touch_still_hits = getattr(self, "_touch_still_hits", 0) + 1
        if self._touch_still_hits < LOGIN_RECLICK_HITS:
            return False
        self._click_login_after_touch(touch, retry=True)  # 不用确认：这就是补点
        return True

    def _login_wait_timed_out(self, now: float) -> bool:
        if self._login_clicked_at is None:
            return False
        total_seconds = wait_settings.saved(wait_settings.LOGIN_HOME_WAIT)
        if total_seconds is None:
            total_seconds = float(self.config.get("登录后主页总等待秒数", 300.0))
        return now - self._login_clicked_at > total_seconds

    def _handle_login_wait_timeout(self, now: float) -> None:
        waited = now - (self._login_clicked_at or 0.0)
        retry_delay = float(self.config.get("登录超时重试间隔秒数", 60.0))
        timeouts = getattr(self, "_login_timeouts", 0) + 1
        self._login_timeouts = timeouts
        self.log_warning(
            f"自动登录：登录后等待主页 UI 超时（第 {timeouts} 次），已等待 {waited:.0f} 秒，"
            f"重置登录流程并延后 {retry_delay:.0f} 秒重试。",
            notify=timeouts == 1,
        )
        self.info_set("状态", "登录后等待主页超时")
        give_up = (
            wait_settings.saved(wait_settings.LOGIN_GIVE_UP) or LOGIN_TIMEOUTS_BEFORE_GIVING_UP
        )
        label = self._waiting_run_name()
        if timeouts >= give_up and self._cancel_login_gated_batches():
            self.log_warning(
                f"{label}启动失败：登录后连续 {timeouts} 次未能进入主页，本次任务已取消。"
                "请检查游戏画面，进入主页后再开始。",
                notify=True,
            )
        self._reset_login_state()
        self._login_retry_not_before = now + retry_delay

    def _cancel_login_gated_batches(
        self, message: str = "自动登录未完成，本次任务未执行。", *, include_queued=False
    ) -> bool:
        """用户关闭登录时也撤回刚排队、尚未开始的恢复任务。"""
        with login_resume.lock:
            executor = self.executor
            tasks = list(getattr(executor, "onetime_tasks", None) or ())
            for cls in login_gated_classes():
                task = executor.get_task_by_class(cls)
                if task is not None and all(task is not one for one in tasks):
                    tasks.append(task)
            pending = login_waiters.pending_job()
            cancelled = pending is not None and not pending.failure
            if cancelled:
                pending.failure = message
            for task in tasks:
                if not getattr(task, "_start_after_login", False) and not (
                    include_queued and login_resume.queued(task)
                ):
                    continue
                task.cancel_resume()
                task.disable()
                if callable(getattr(task, "info_set", None)):
                    task.info_set("状态", message)
                cancelled = True
            return cancelled

    def _clear_popups_until_home(
        self,
        frame,
        home_button: MatchResult | None = None,
        home_spec: TemplateSpec | None = None,
        allow_dimmed: bool = False,
    ) -> bool:
        if home_button is None:
            home_button, home_spec = self._match_home_button(frame)
        elif home_spec is None:
            home_spec = HOME_BUTTON_TEMPLATE
        assert home_spec is not None
        self.info_set("小屋按钮", f"{home_button.score:.3f}")
        home_found = self._passes(home_button, home_spec)
        dimmed_home_found = (
            allow_dimmed or self._state == "clearing"
        ) and self._passes_dimmed_home(home_button)
        if not home_found and not dimmed_home_found:
            if self._state == "clearing":
                ratio = self._home_brightness_ratio(frame)
                self.info_set("小屋亮度比例", f"{ratio:.3f}")
                if ratio < self._home_ratio_threshold():
                    self._clear_home_popup(ratio)
                    return False

            self._home_bright_since = None
            self._state = "waiting_home"
            self._set_stage("等待主页 UI")
            self._set_action("home.png 尚未出现，继续等待。")
            self.log_info(f"自动登录：小屋按钮尚未出现，score={home_button.score:.3f}")
            return False

        ratio = self._home_brightness_ratio(frame)
        self.info_set("小屋亮度比例", f"{ratio:.3f}")
        gacha_text = self._home_gacha_ocr_text(frame)
        self.info_set("主页确认 OCR", gacha_text or "-")

        confirmed = home_confirmation_passes(
            # 模板锚点兼容桥接：登录状态机仍依赖 home 模板出现/压暗语义，
            # 折算为 1 票锚点 + 模板相对亮度（0-1），待后续单独迁移 OCR 三信号。
            left_hits=int(bool(home_found)),
            required_left_hits=1,
            brightness=ratio,
            brightness_threshold=self._home_ratio_threshold(),
            gacha_ocr_text=gacha_text,
        )
        if confirmed:
            now = monotonic()
            if self._home_bright_since is None:
                self._home_bright_since = now
                self._set_stage("主页确认中")
                self._set_action("主页三项信号已命中，开始连续确认。")
                return False

            stable_seconds = float(self.config.get("主页连续确认秒数", 3.0))
            elapsed = now - self._home_bright_since
            self._set_stage("主页确认中")
            self._set_action(f"主页三项信号持续正常 {elapsed:.1f}/{stable_seconds:.1f} 秒。")
            if now - self._home_bright_since >= stable_seconds:
                self._check_capture_colours(frame)
                self.mark_logged_in()
                self._finished = True
                self._state = "done"
                self._release_login_gated_batch()
                self._login_retry_not_before = 0.0
                self._login_timeouts = 0
                self._set_stage("已完成")
                self._set_action("主页三项信号已连续确认，自动登录流程结束。")
                self.log_info(
                    "自动登录：主页按钮、亮度和主页入口文字已连续确认，流程结束。",
                    notify=True,
                )
            return False

        self._home_bright_since = None
        self._clear_home_popup(ratio)
        return False

    def _check_capture_colours(self, frame) -> None:
        """Once per run on the confirmed home screen: warn when the capture's
        colours are off (RTX HDR, Auto HDR, a driver filter), which would make
        colour-based judgements unreliable (Leo 2026-09-30)."""

        if last_check() is not None:
            return
        try:
            check = check_settled(frame, self.next_frame, self.sleep)
        except (TaskDisabledException, FinishedException):
            raise
        except Exception as exc:  # a diagnostic must never stop the login flow
            reraise_if_stopping()
            self.info_set("画面颜色", f"检查失败：{exc}")
            return
        remember(check)
        self.info_set("画面颜色", check.detail)
        if check.distorted:
            self.log_warning(f"画面检查：{distorted_colour_warning(check)}", notify=True)

    def _home_confirmation_signals(
        self,
        frame,
    ) -> tuple[bool, MatchResult, TemplateSpec, float, str]:
        home_button, home_spec = self._match_home_button(frame)
        ratio = self._home_brightness_ratio(frame)
        gacha_text = self._home_gacha_ocr_text(frame)
        self.info_set("小屋按钮", f"{home_button.score:.3f}")
        self.info_set("小屋亮度比例", f"{ratio:.3f}")
        self.info_set("主页确认 OCR", gacha_text or "-")
        confirmed = home_confirmation_passes(
            # 模板锚点兼容桥接：见上方同款注释。
            left_hits=int(bool(self._passes(home_button, home_spec))),
            required_left_hits=1,
            brightness=ratio,
            brightness_threshold=self._home_ratio_threshold(),
            gacha_ocr_text=gacha_text,
        )
        return confirmed, home_button, home_spec, ratio, gacha_text

    def _home_gacha_ocr_text(self, frame) -> str:
        crop = self._crop_relative(frame, HOME_GACHA_OCR_RELATIVE_ROI)
        if crop.size == 0:
            return ""

        def read_text(scale: float) -> str:
            target = crop
            if scale != 1.0:
                target = cv2.resize(
                    crop,
                    None,
                    fx=scale,
                    fy=scale,
                    interpolation=cv2.INTER_CUBIC,
                )
            try:
                boxes = self.ocr(
                    frame=target,
                    threshold=float(self.config.get("主页 OCR 阈值", 0.2)),
                    target_height=ocr_size.READ_HEIGHT,
                    log=False,
                    name=f"主页确认 x{scale:g}",
                    reread=scale == 1.0,
                )
            except Exception as exc:
                reraise_if_stopping()
                self.info_set(f"主页确认 x{scale:g} OCR 错误", str(exc))
                return ""
            return " ".join(box.name for box in boxes if getattr(box, "name", ""))

        result = home_gacha_ocr_with_fallback(read_text)
        self.info_set("主页确认 OCR 尝试", result.trace)
        return result.text

    def _clear_home_popup(self, ratio: float) -> None:
        self._home_bright_since = None
        now = monotonic()
        if now - self._last_clear_click_at < 1.0:
            return

        self._state = "clearing"
        if self._login_clicked_at is None:
            # Entered without a login click (the game was already open): the
            # total wait budget must still end the clearing.
            self._login_clicked_at = now
        self._clear_clicks = getattr(self, "_clear_clicks", 0) + 1
        # Every few rounds, before any press: already inside the game but not
        # on 主页 goes home the recovery way (a popup press that kept
        # answering used to keep this from ever being tried).
        # The field showing goes home at once: live 4K clone 2026-12-06
        # 09:05, the field was up after a card's loading screen and the clear
        # spot was still pressed three times there before the fifth round.
        due = self._clear_clicks % CLEAR_CLICKS_BEFORE_RECOVERY == 0 or self._field_shown()
        if due:
            request = self._frame_waiters()
            if (
                self._recover_login_request(request)
                or not self._same_login_request(request)
                or getattr(self, "_recovery_why", "")
            ):
                return
        self._set_stage("清理公告")

        def tap_clear_spot() -> None:
            clear_x = self._percent_config("公告清理点击 X 百分比")
            clear_y = self._percent_config("公告清理点击 Y 百分比")
            self._set_action(f"主页三项信号未齐全，点击公告清理位置，ratio={ratio:.3f}。")
            self.log_info(
                "自动登录：主页三项信号未齐全，点击公告清理位置，"
                f"ratio={ratio:.3f}, x={clear_x:.2%}, y={clear_y:.2%}"
            )
            self._sleep_after_recognition()
            self.operate_click(clear_x, clear_y, after_sleep=0.2)

        # A dialog with its own button (镜中之战 恭喜晋级 … 确认, live 4K
        # 2026-10-14) ignores the clear spot: 29 clicks until Leo closed it.
        # The other way round too: a popup press that does not close it is
        # followed by the clear spot (player reports 2026-11-23, v0.4.12:
        # 「清理公告」 forever, the spot beside the notice never clicked).
        if self.close_popup_or_tap_blank("自动登录", tap_clear_spot) == "popup":
            self._set_action("画面被弹窗挡住，已按弹窗自己的关法，下一次没关掉就点旁边空白处。")
            self._last_clear_click_at = monotonic()
            return
        self._last_clear_click_at = now

    def _field_shown(self) -> bool:
        from src.tasks import recovery

        try:
            return recovery.field_shown(self)
        except (TaskDisabledException, FinishedException):
            raise
        except Exception:
            reraise_if_stopping()
            return False

    def _recover_login_request(self, request) -> bool:
        self._login_recovery_request = request
        try:
            return self._finish_by_recovery()
        finally:
            self._login_recovery_request = None

    def _finish_by_recovery(self) -> bool:
        """Clearing is not reaching home: if the game is already in, go home that way.

        Live 2026-10-03 (桌面分身): standing in the 广场 sandbox, the H button
        passed as the 小屋 button and the brightness passed, but 抽抽乐 never
        read, so the clear click hit the open plaza every 1.5 s without end.
        """
        from src.tasks import recovery

        try:
            if not self.login_recovery_valid() or not recovery.in_game_page(self):
                return False
            if not self.login_recovery_valid():
                return False
            self.log_info("自动登录：游戏已在游戏内但不在主页，改用回主页流程。")
            if not recovery.recover_to_home(self) or not self.login_recovery_valid():
                return False
        except (TaskDisabledException, FinishedException):
            raise
        except Exception as exc:
            reraise_if_stopping()
            self.log_warning(f"自动登录：回主页失败：{exc}")
            return False
        return self._complete_recovery(
            self._login_recovery_request, "游戏已在游戏内，回到主页后结束自动登录。"
        )

    def _home_brightness_ratio(self, frame) -> float:
        # A grey picture (HDR, a dim filter) is no notice over home: same rule
        # as the left-column check (home_confirmation.relative_to_whitest).
        gain = grey_picture_gain(screen_whitest(frame))
        return gain * max(
            self._home_brightness_ratio_for_template(frame, spec) for spec in HOME_TEMPLATES
        )

    def _home_brightness_ratio_for_template(
        self,
        frame,
        spec: TemplateSpec,
    ) -> float:
        return task_vision.brightness_ratio(
            frame,
            spec,
            (
                self._percent_config("小屋按钮点击 X 百分比"),
                self._percent_config("小屋按钮点击 Y 百分比"),
            ),
            TEMPLATE_DIR,
            cache=self._templates,
        )

    def _match_home_button(self, frame) -> tuple[MatchResult, TemplateSpec]:
        return self._match_best(frame, HOME_BUTTON_TEMPLATES)

    def _passes_strict(self, result: MatchResult, spec: TemplateSpec) -> bool:
        if not self._passes(result, spec):
            return False
        pixel_key = f"{spec.threshold_key.removesuffix('阈值')}像素阈值"
        pixel_threshold = self.config.get(pixel_key)
        if pixel_threshold is None:
            return True
        return result.pixel_score >= float(pixel_threshold)

    def _is_browndustx_present(self, browndustx: MatchResult) -> bool:
        if self._passes_strict(browndustx, BROWNDUSTX_TEMPLATE):
            return True
        pixel_threshold = float(self.config.get("BrownDustX 像素阈值", 0.86))
        return browndustx.pixel_score >= pixel_threshold

    def _is_browndustx_confirm(
        self,
        frame,
        confirm: MatchResult,
    ) -> bool:
        if not self._passes_strict(confirm, CONFIRM_TEMPLATE):
            self.info_set("BrownDustX Confirm OCR", "-")
            return False

        button_text = self._ocr_match_region_text(frame, confirm, name="browndustx_confirm_ocr")
        self.info_set("BrownDustX Confirm OCR", button_text or "-")
        return "confirm" in self._normalize_ocr_text(button_text)

    def _home_ratio_threshold(self) -> float:
        return float(self.config.get("小屋亮度比例阈值", 0.75))

    def _home_dimmed_threshold(self) -> float:
        return float(self.config.get("小屋按钮遮挡阈值", 0.62))

    def _passes_dimmed_home(self, home_button: MatchResult) -> bool:
        return home_button.score >= self._home_dimmed_threshold()

    def _percent_config(self, key: str) -> float:
        return max(0.0, min(1.0, float(self.config[key]) / 100.0))

    def _click_match_center(self, result: MatchResult, after_sleep: float = 0.0) -> None:
        x = round(result.position[0] + result.size[0] / 2)
        y = round(result.position[1] + result.size[1] / 2)
        self.info_set("BrownDustX Confirm 点击", f"{x},{y}")
        self.operate_click(x, y, after_sleep=after_sleep)

    def _reset_login_state(self, action: str = "重新进入自动登录识别。"):
        self._state = "waiting"
        self._special_page_seen = None
        self._special_page_retry_at = 0.0
        self._special_page_retry_for = None
        self._early_request = None
        self._inside_seen = False
        self._early_home_tries = 0
        self._in_game_look_at = 0.0
        self._recovery_why = ""
        self._home_bright_since = None
        self._capture_request = None
        self._login_clicked_at = self._title_pressed_at = None
        self._waiting_home_since = None
        self._last_clear_click_at = 0.0
        self._clear_clicks = 0
        self._last_confirm_click_at = 0.0
        self._last_download_click_at = 0.0
        self._no_login_signal_since = None
        self._rest_pids = None
        self._title_held_for().reset()
        self._wake_taps = 0
        self._wake_tapped_at = None
        self._wake_failed_warned = False
        self._finished = False
        self._set_stage("等待登录页")
        self._set_action(action)

    def _set_stage(self, stage: str) -> None:
        self.info_set("阶段", stage)
        self.info_set("内部状态", self._state)

    def _set_action(self, action: str) -> None:
        self.info_set("最后动作", action)

    def _ocr_match_region_text(self, frame, result: MatchResult, name: str) -> str:
        x, y = result.position
        width, height = result.size
        if width <= 0 or height <= 0:
            return ""

        frame_height, frame_width = frame.shape[:2]
        left = max(0, x)
        top = max(0, y)
        right = min(frame_width, x + width)
        bottom = min(frame_height, y + height)
        if right <= left or bottom <= top:
            return ""

        crop = frame[top:bottom, left:right]
        try:
            boxes = self.ocr(
                frame=crop,
                threshold=float(self.config.get("BrownDustX OCR 阈值", 0.2)),
                target_height=ocr_size.READ_HEIGHT,
                log=False,
                name=name,
            )
        except Exception as exc:
            reraise_if_stopping()
            self.info_set(f"{name} 错误", str(exc))
            return ""

        return " ".join(box.name for box in boxes if getattr(box, "name", ""))

    _normalize_ocr_text = staticmethod(normalize_ocr_text)
    _crop_relative = staticmethod(crop_relative)


BROWNDUSTX_TEMPLATE = TemplateSpec(
    name="browndustx",
    file_name="browndustx.png",
    threshold_key="BrownDustX 阈值",
    default_threshold=0.82,
    candidate_threshold=0.0,
)

CONFIRM_TEMPLATE = TemplateSpec(
    name="browndustx_confirm",
    file_name="browndustx-confirm.png",
    threshold_key="BrownDustX Confirm 阈值",
    default_threshold=0.82,
)

TOUCH_TO_START_TEMPLATE = TemplateSpec(
    name="touch_to_start",
    file_name="touch-to-start.png",
    threshold_key="TOUCH TO START 阈值",
    default_threshold=0.78,
)

LOADING_TEMPLATE = TemplateSpec(
    name="ui_loading_black",
    file_name="image/UI_loading_black.png",
    threshold_key="加载页面阈值",
    default_threshold=0.72,
)

HOME_BUTTON_TEMPLATE = TemplateSpec(
    name="home_button",
    file_name="home.png",
    threshold_key="小屋按钮阈值",
    default_threshold=0.78,
)

HOME_BUTTON_ICE_TEMPLATE = TemplateSpec(
    name="home_button_ice",
    file_name="image/green/MainHomeIceGE.png",
    threshold_key="小屋按钮阈值",
    default_threshold=0.78,
    green_mask=True,
)

HOME_BUTTON_RICE_TEMPLATE = TemplateSpec(
    name="home_button_rice",
    file_name="image/green/MainHomeRIceGE.png",
    threshold_key="小屋按钮阈值",
    default_threshold=0.78,
    green_mask=True,
)

HOME_BUTTON_TEMPLATES = (
    HOME_BUTTON_TEMPLATE,
    HOME_BUTTON_ICE_TEMPLATE,
    HOME_BUTTON_RICE_TEMPLATE,
)

HOME_TEMPLATE = TemplateSpec(
    name="home",
    file_name="home.png",
    threshold_key="小屋亮度比例阈值",
    default_threshold=0.75,
)

HOME_TEMPLATES = (
    HOME_TEMPLATE,
    HOME_BUTTON_ICE_TEMPLATE,
    HOME_BUTTON_RICE_TEMPLATE,
)
