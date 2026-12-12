"""桌面分身 from the buttons: one press runs a task on the clone desktop.

Leo (2026-10-03, 10:28) found it too many steps to open the tool, then the
tool in the clone, then the game, then leave fullscreen; at 10:37 he asked
for no mode switch, just a separate start button on 首页 that reminds first
and then goes in (前往).  前往 opens the clone, starts the tool there and
hands it that one task; the tool in the clone opens the game itself and runs
it.  The tool outside stays open to show progress, reports and settings
(13:04), but does not start tasks while the clone's tool runs.

The start button is the only trigger: the job is a one-shot file that the
tool in the clone reads, and deletes before starting, only within ten minutes
of the press.  A tool opened any other way never starts anything by itself (Leo
removed every auto-run on opening, 2026-10-03).
"""

from __future__ import annotations

import functools
import json
import logging
import math
import os
import threading
import time

from ok import Logger
from PySide6.QtCore import QObject, QTimer

from src.compat.safe_json import write_text_atomic
from src.ui.shell import data
from src.ui.shell.safe import guarded
from src.ui.shell.widgets import shell_buttons, t, tf
from src.utils import clone_desktop, player_call, unified_log

logger = Logger.get_logger(__name__)

# Ten minutes to type the password; a job older than that is dropped.
WAIT_SECONDS = 600
# After the viewer started the tool in the clone, how long until that tool
# shows itself (its status file, or the job taken) before the player is told.
# Only a notice: the job still waits WAIT_SECONDS for a slow tool.
TOOL_OPEN_SECONDS = 120
# The tool in the clone writes its status every second (_publish).
STATUS_FRESH_SECONDS = 10
_SESSION = (os.getpid(), time.time_ns())
SIDECAR_RUN_ACTIONS = frozenset({"start", "read", "connect", "optimize", "write", "refresh", "preview"})


class _Launch(QObject):
    def __init__(self):
        super().__init__()
        self.started_at = 0.0
        self.timer = QTimer(self)
        self.timer.timeout.connect(guarded("clone launch check", self._poll, self.timer.stop))
        self.window = None
        self.scheduled = False
        # Set once the viewer reported 「started」: now waiting for the tool there.
        self.started_wall = 0.0
        self.tool_since: float | None = None
        self.had_job = False
        self.told_slow = False

    def start(self, window, scheduled: bool = False) -> None:
        self.window = window
        self.scheduled = scheduled
        self.started_at = time.monotonic()
        # Wall clock, as the status file's 「at」: only a status written after
        # this start is the new tool (an earlier clone's tool may have left one).
        self.started_wall = time.time()
        self.tool_since = None
        self.told_slow = False
        self.timer.start(1000)

    def active(self) -> bool:
        return self.timer.isActive()

    def _poll(self) -> None:
        if self.tool_since is not None:
            self._wait_for_tool()
            return
        result = clone_desktop.launch_result()
        waited = time.monotonic() - self.started_at
        if result is None:
            if waited > WAIT_SECONDS or (waited > 30 and not clone_desktop.viewer_running()):
                self.timer.stop()
                clone_desktop.clear_job()
                self._scheduled_failed("桌面分身未能正常打开")
            return
        if result.startswith(("started", "running")):
            message(self.window, "任务已在桌面分身中启动，可在此查看实时进度与报表")
            # Started is not running: make sure the tool there really came up.
            self.tool_since = time.monotonic()
            self.had_job = clone_desktop.job_waiting(WAIT_SECONDS)
            return
        self.timer.stop()
        clone_desktop.clear_job()
        message(self.window, launch_failure_text(result), error=True)
        self._scheduled_failed(launch_failure_text(result))

    def _tool_alive(self) -> bool:
        if clone_desktop.read_status(STATUS_FRESH_SECONDS, since=self.started_wall) is not None:
            return True
        # Taken: the job file is gone (its age does not matter here, an
        # expired job is not a taken one).
        return self.had_job and not clone_desktop.job_waiting(float("inf"))

    def _wait_for_tool(self) -> None:
        if self._tool_alive():
            self.timer.stop()
            logger.info("clone: the tool in the clone is up")
            return
        if not clone_desktop.viewer_running():
            # Closed by the player before the tool came up: drop the pending job
            # so buttons are not locked for WAIT_SECONDS, without showing an error.
            self.timer.stop()
            if not clone_desktop.tool_running_in_clone():
                clone_desktop.clear_job()
            return
        now = time.monotonic()
        if not self.told_slow and now - (self.tool_since or now) > TOOL_OPEN_SECONDS:
            # A notice only: the job keeps waiting for a slow tool.
            self.told_slow = True
            logger.warning(f"clone: the tool in the clone is not up after {TOOL_OPEN_SECONDS} s, still waiting")
            message(self.window, tool_slow_text())
        if now - self.started_at <= WAIT_SECONDS:
            return
        # The job's own limit (take_job drops it after WAIT_SECONDS): now it is over.
        self.timer.stop()
        logger.warning(f"clone: the tool in the clone never came up, job dropped after {WAIT_SECONDS} s")
        clone_desktop.clear_job()
        why = tool_not_up_text()
        message(self.window, why, error=True)
        self._scheduled_failed(why)

    def _scheduled_failed(self, why: str) -> None:
        """定时启动 sent it: the 跑完通知 says why nothing ran, now."""
        if not self.scheduled:
            return
        self.scheduled = False
        from src.ui.shell import schedule_ui

        schedule_ui.clone_failed(why)


def tool_slow_text() -> str:
    """The tool in the clone is slow to come up: the job still waits for it."""
    return tf(
        "桌面分身内的程序 {seconds} 秒仍未启动，将继续等待。若长时间未打开，请在分身窗口中手动启动 May BD2 Auto；如仍失败请提供 {folder} 目录下的 viewer.log",
        seconds=str(TOOL_OPEN_SECONDS),
        folder=str(clone_desktop.DATA_DIR),
    )


def tool_not_up_text() -> str:
    """The tool in the clone never came up while the job could wait."""
    return tf(
        "桌面分身内的程序始终未能启动，本次任务未开始运行。请在分身窗口中手动启动 May BD2 Auto 后重试；如仍失败请提供 {folder} 目录下的 viewer.log",
        folder=str(clone_desktop.DATA_DIR),
    )


def launch_failure_text(result: str) -> str:
    """What the player sees when the viewer reports ``failed ...``."""
    kind, code = clone_desktop.launch_failure(result)
    if kind == "noconnect":
        # Windows' own text for 516 talks about remote access and a PC that is
        # off, which told the player nothing (B站 report 2026-10-14).
        return tf(
            "无法连接桌面分身（Windows 错误码 {code}），并非密码问题。请依次尝试：重启程序再试 → 重启电脑再试 → 如仍失败请提供 {folder} 目录下的 viewer.log",
            code=str(code),
            folder=str(clone_desktop.DATA_DIR),
        )
    reason = result.partition(" ")[2]
    # The viewer's words; "the tool did not open" sent players looking in
    # the wrong place when the sign-in itself failed (Leo 2026-10-14).
    if reason in ("未能登录分身", "没有登录分身", "未登录桌面分身"):
        return t("未能登录桌面分身，请参考左侧「桌面分身」页的「登录失败」排查步骤")
    if reason in ("未输入密码", "没有输入密码"):
        return t("未输入密码，已取消打开桌面分身")
    return tf("分身内未能自动启动程序（{reason}），请在分身窗口中手动打开", reason=reason)


_launch: _Launch | None = None


def launching() -> bool:
    return _launch is not None and _launch.active()


def available() -> bool:
    """首页 shows 「在桌面分身跑」 only outside the clone on Windows Pro and up."""
    return clone_desktop.supported() and not clone_desktop.in_clone()


def clone_viewer_open() -> bool:
    return available() and clone_desktop.viewer_running()


def clone_tool_active() -> bool:
    return clone_viewer_open() and clone_desktop.tool_running_in_clone()


def ready_to_go() -> bool:
    """Set up and signed-in ready: 前往 would go straight into the clone."""
    return (
        not clone_desktop.viewer_removed()
        and clone_desktop.ready()
        and clone_desktop.remote_desktop_service() not in ("disabled", "missing")
        and not clone_desktop.hello_only()
    )


def ask_and_start(window, task, run_mode: str | None = None, stages: list[int] | None = None) -> bool:
    """Leo (2026-10-03, 10:37): remind first, then 前往 goes into the clone.
    ``stages``: 塔洛斯's ticked stages, kept when a fix here opens the clone."""
    from qfluentwidgets import MessageBox

    if task is None or data.busy():
        return False
    # Leo (2026-10-03 14:35): short bullet points.
    intro = "• 纯后台执行：游戏在独立分身窗口中运行，最小化也不中断\n• 正常使用电脑，不占用当前键鼠"
    hello = clone_desktop.hello_only()
    service = clone_desktop.remote_desktop_service()
    if clone_desktop.viewer_removed():
        steps = tf(
            "分身程序文件缺失，可能已被杀毒软件（例如 360、火绒）误删：\n"
            "• 请在杀毒软件中将此文件夹加入信任区：{folder}\n"
            "• 点击「首次配置」重新生成",
            folder=str(clone_desktop.DATA_DIR),
        )
        yes = "首次配置"
    elif not clone_desktop.ready():
        steps = t((
            "首次使用需先完成配置：\n"
            "• 弹出 Windows 权限确认时请点击「是」\n"
            "• 配置完成后再次点击此按钮启动"
        ))
        yes = "首次配置"
    elif service == "missing":
        # Nothing to fix from here: the service itself is gone (B站 2026-10-14).
        steps = t((
            "当前系统不支持桌面分身：\n"
            "• 桌面分身依赖 Windows「远程桌面服务」，本机缺失该服务\n"
            "• 常见于精简版 Windows 或经过系统优化精简的环境\n"
            "• 请改用普通模式运行"
        ))
        yes = "知道了"
    elif service == "disabled":
        steps = t((
            "需先启用一项 Windows 服务：\n"
            "• 桌面分身依赖「远程桌面服务」，当前已被禁用\n"
            "• 点击「一键启用」，并在 Windows 权限弹窗中点击「是」\n"
            "• 仅允许本机回环启动，外部设备无法连接"
        ))
        yes = "一键启用"
    elif hello:
        # Players could not find the Settings switch: Windows hides it when
        # face, fingerprint and PIN are all unavailable (2026-10-12).  Leo
        # chose a button that turns it off for them.
        steps = t((
            "需先关闭一项 Windows 设置：\n"
            "• 桌面分身需要使用账户密码登录，当前系统仅允许 Windows Hello\n"
            "• 点击「一键关闭」，在 Windows 权限弹窗中点击「是」\n"
            "• 首次进入分身需输入账户密码（非 PIN），勾选后将自动记住"
        ))
        yes = "一键关闭"
    else:
        steps = t((
            "点击「前往」后：\n"
            "• 弹出 Windows 权限确认时请点击「是」\n"
            "• 首次需输入账户密码（非 PIN），勾选后将自动记住\n"
            "• 游戏与日常将自动开始，进度可在此页面查看"
        ))
        yes = "前往"
    # Translated in parts: the catalogs hold each part, not the joined text.
    box = MessageBox(t("桌面分身运行"), t(intro) + "\n\n" + steps, window)
    box.yesButton.setText(t(yes))
    box.cancelButton.setText(t("取消"))
    if yes == "知道了":
        box.cancelButton.hide()
    shell_buttons(box)
    if not box.exec():
        return False
    if not clone_desktop.ready():
        clone_desktop.run_setup()
        return False
    if service == "missing":
        return False
    if service == "disabled":
        if not clone_desktop.enable_remote_desktop_service():
            message(window, "「远程桌面服务」未启用（已取消权限确认或系统限制）", error=True)
            return False
        if hello:
            # One fix per press: the next press shows the Hello note.
            message(window, "「远程桌面服务」已启用，请再次点击「桌面分身运行」")
            return False
    if hello and not clone_desktop.turn_off_hello_only():
        return False
    return open_clone(window, task, run_mode, stages=stages)


def _has_live_waiting_job() -> bool:
    """True when pending-run.json is fresh and the clone viewer or tool is still alive.

    If both the viewer and the clone tool are already gone (and no launch is in
    progress), the job file is orphaned and would otherwise keep start buttons
    disabled for WAIT_SECONDS (10 min); clear it immediately.
    """
    if not clone_desktop.job_waiting(WAIT_SECONDS):
        return False
    if clone_desktop.viewer_running() or clone_desktop.tool_running_in_clone():
        return True
    logger.info("clone: cleared orphaned pending-run.json (viewer and clone tool not running)")
    clone_desktop.clear_job()
    return False


def busy_in_clone() -> bool:
    """Outside the clone: a run is going, or about to start, in the clone.

    Only a run blocks a start here: the tool left open in the clone after its
    run stopped does not (Leo 2026-10-07, 继续 was refused after he stopped
    the run in the clone); ``end_idle_clone`` closes that clone instead.
    """
    if clone_desktop.in_clone():
        return False
    return (
        launching()
        or remote_task() is not None
        or remote_sidecar_busy()
        or _has_live_waiting_job()
    )


# Why an automatic start (打开就自动跑 / 定时启动) cannot go to the 桌面分身
# by itself; it then runs on the desktop as before (the run is the goal).
AUTO_NOT_SET_UP = "桌面分身尚未完成配置"
AUTO_NO_SAVED_SIGN_IN = "桌面分身未记住登录凭据，无人值守时无法自动输入密码"
AUTO_NOT_ADMIN = "程序未以管理员身份运行，启动分身需手动确认 Windows 权限弹窗"


def auto_problem(scheduled: bool) -> str | None:
    """None when an automatic start can open the 桌面分身 with nobody at the
    PC; else why not, in player words.

    定时启动 often comes with nobody there: a Windows sign-in box or a
    Windows confirmation would wait for ever, so those must not be needed.
    """
    if not available() or not ready_to_go():
        return AUTO_NOT_SET_UP
    if scheduled and not clone_desktop.saved_sign_in():
        return AUTO_NO_SAVED_SIGN_IN
    if scheduled and not clone_desktop.is_admin():
        return AUTO_NOT_ADMIN
    return None


def auto_start(window, task, run_mode: str | None, scheduled: dict | None = None) -> bool:
    """打开就自动跑 / 定时启动 chose 在桌面分身跑: open it (or hand the run to
    the tool already open there).  ``scheduled``: the slot's own items and
    settings, for the tool in the clone (another process)."""
    auto = {"scheduled": scheduled}
    logger.info(
        f"clone: automatic start of {getattr(task, 'name', task)} in the 桌面分身"
        f"{' (定时启动)' if scheduled is not None else ''}"
    )
    return open_clone(window, task, run_mode, auto)


def hand_to_clone(
    window, task, run_mode: str | None = None, auto: dict | None = None, stages: list[int] | None = None
) -> bool:
    """Outside: the tool is open in the clone and free, so it runs ``task``.

    Leo 2026-10-07: 继续 after a run in the clone stopped should go on there,
    with no question; the game is there anyway.  The tool in the clone takes
    the job within five seconds (``_run_pending_job``).
    """
    if clone_desktop.in_clone() or not clone_desktop.tool_running_in_clone():
        return False
    if clone_outdated():
        return False
    _request_job(window, task, run_mode, auto, stages)
    logger.info(f"clone: handed {task.name} (mode {run_mode or '-'}) to the tool in the clone")
    if window is not None:
        message(window, "已交由桌面分身执行，进度将实时同步至此")
    return True


def end_idle_clone(window) -> bool:
    """Outside: close a clone that runs nothing before a run here; True to go on.

    The game may still be open in the clone, and a start here would open a
    second one, so the clone is closed first, after asking.
    """
    if clone_desktop.in_clone() or not clone_desktop.clone_open():
        return True
    if window is None:
        return False
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from qfluentwidgets import MessageBox

    text = (
        "桌面分身当前处于空闲开启状态。\n"
        "如需在主桌面运行，需先关闭分身（分身内的游戏与程序将一并关闭）。"
    )
    box = MessageBox(t("桌面分身仍处于开启状态"), t(text), window)
    box.yesButton.setText(t("关闭分身并开始"))
    box.cancelButton.setText(t("取消"))
    shell_buttons(box)
    if not box.exec():
        return False
    if busy_in_clone():
        message(window, "桌面分身已开始执行任务，已取消本次主桌面启动", error=True)
        return False
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        ended = clone_desktop.end_clone()
    finally:
        QApplication.restoreOverrideCursor()
    if not ended:
        logger.warning("clone: could not close the idle 桌面分身")
        message(window, "未能关闭桌面分身，请手动点击分身窗口右上角关闭后再试", error=True)
        return False
    logger.info("clone: closed the idle 桌面分身 for a run on this desktop")
    return True


@functools.lru_cache(maxsize=1)
def own_version() -> str:
    try:
        from src.config import runtime_version

        return str(runtime_version())
    except Exception:
        return ""


def clone_outdated() -> bool:
    """Outside: the tool open in the clone is another version than this one.

    The tool updates itself when it is opened again, while the one already
    open in the clone keeps running the old code from the updated folder
    (2026-10-09 review).  An idle one is closed and opened again before a
    task is handed to it.
    """
    if clone_desktop.in_clone():
        return False
    status = clone_desktop.read_status(FRESH_SECONDS)
    theirs = str((status or {}).get("version") or "")
    if not theirs:
        return False  # a tool from before versions were published
    mine = own_version()
    return bool(mine) and theirs != mine


def _request_job(
    window, task, run_mode: str | None, auto: dict | None = None, stages: list[int] | None = None
) -> None:
    """No window is 打开就自动跑 on the desktop: the clone must not take it
    for a press, which skips the wait after a failure (#153).  ``auto``:
    打开就自动跑 / 定时启动 sent it (see :func:`auto_start`)."""
    if stages is None:
        stages = getattr(task, "chosen_stages", None)
    extra = {} if stages is None else {"stages": list(stages)}
    selected_tasks = None
    if window is not None and auto is None and task.name in (data.DAILY_BATCH, data.WEEKLY_BATCH):
        from src.utils import scheduled_start

        selected_tasks = scheduled_start.pending_run_tasks()
        if selected_tasks is not None:
            extra["tasks"] = selected_tasks
    if window is None or auto is not None:
        scheduled = (auto or {}).get("scheduled")
        if scheduled is not None:
            extra["scheduled"] = scheduled
        clone_desktop.request_job(str(task.name), run_mode, by_player=False, **extra)
    else:
        clone_desktop.request_job(str(task.name), run_mode, **extra)
        if selected_tasks is not None:
            scheduled_start.set_run_tasks(None)


def restart_outdated_clone(window, task, run_mode: str | None = None) -> bool:
    """Outside: an idle clone with an older tool is closed and opened again for ``task``."""
    if task is None or not clone_outdated() or busy_in_clone():
        return False
    return open_clone(window, task, run_mode)


def _end_outdated_clone(window) -> bool:
    logger.info("clone: the tool in the 桌面分身 is an older version, closing it")
    if clone_desktop.end_clone():
        return True
    message(window, "未能关闭桌面分身，请手动点击分身窗口右上角关闭后再试", error=True)
    return False


def open_clone(
    window, task=None, run_mode: str | None = None, auto: dict | None = None, stages: list[int] | None = None
) -> bool:
    """Open the clone and start the tool in it; with ``task``, it runs that task.

    ``auto``: 打开就自动跑 / 定时启动 sent it, nobody pressed (:func:`auto_start`).
    ``stages``: 塔洛斯's ticked stages, for the run in the clone."""
    from src.ui.shell import actions

    global _launch
    if not clone_desktop.ready():
        message(window, "桌面分身尚未配置，请先前往「桌面分身」页点击「首次配置」", error=True)
        return False
    if clone_outdated() and not busy_in_clone() and not _end_outdated_clone(window):
        return False
    if (
        task is not None
        and clone_desktop.viewer_running()
        and hand_to_clone(window, task, run_mode, auto, stages)
    ):
        # Already open with the tool in it: opening the viewer again only
        # showed 「桌面分身已经开著了」 (Leo 2026-10-07).
        actions.notify_started()
        return True
    if task is not None:
        _request_job(window, task, run_mode, auto, stages)
    else:
        clone_desktop.clear_job()
    opened = clone_desktop.open_viewer()
    if clone_desktop.open_paused:
        logger.info(
            "clone: startup programs paused for the sign-in "
            f"{clone_desktop.open_paused}" + ("" if opened else ", put back (not opened)")
        )
    if not opened:
        clone_desktop.clear_job()
        if clone_desktop.open_failure.get("why") == "declined":
            message(window, "未打开桌面分身（已取消 Windows 权限确认）", error=True)
        else:
            message(
                window,
                tf(
                    "分身程序启动失败，可能被杀毒软件拦截：请将 {folder} 加入信任区后，前往「桌面分身」页点击「首次配置」",
                    folder=str(clone_desktop.DATA_DIR),
                ),
                error=True,
            )
        return False
    if _launch is None:
        _launch = _Launch()
    _launch.start(window, scheduled=(auto or {}).get("scheduled") is not None)
    if task is not None:
        actions.notify_started()
    return True


_startup_pause_timer: QTimer | None = None


def watch_paused_startup(parent) -> None:
    """Outside and in the clone: put the startup programs paused for the
    clone's sign-in back once it is over, also after a tool that closed
    halfway (Leo 2026-11-25: the clone's Steam made the desktop's quit)."""
    global _startup_pause_timer
    if _startup_pause_timer is not None:
        return
    guarded("clone startup pause", _restore_paused_startup)()
    _startup_pause_timer = QTimer(parent)
    _startup_pause_timer.timeout.connect(
        guarded("clone startup pause", _restore_paused_startup)
    )
    _startup_pause_timer.start(5000)


def _restore_paused_startup() -> None:
    restored = clone_desktop.restore_paused_startup_when_done()
    if restored:
        logger.info(f"clone: startup programs put back after the sign-in {restored}")


_job_timer: QTimer | None = None
_cover_timer: QTimer | None = None


def run_pending_job_soon() -> None:
    """In the clone, watch for a task a start button outside hands over."""
    global _job_timer, _startup_timer, _publish_timer, _cover_timer
    if not clone_desktop.in_clone() or _job_timer is not None:
        return
    logger.info(
        f"clone: tool up in the clone (Administrator={clone_desktop.is_admin()}, "
        f"started with the clone flag={clone_desktop.launched_in_clone()})"
    )
    # Also covers a tool that was already open in the clone when the button was pressed.
    _job_timer = QTimer()
    _job_timer.timeout.connect(guarded("clone job check", _run_pending_job))
    _job_timer.start(5000)
    keep_covered = guarded("clone game cover", _keep_clone_game_covered)
    _cover_timer = QTimer()
    _cover_timer.timeout.connect(keep_covered)
    _cover_timer.start(2500)
    keep_covered()
    # Nothing is ever looked at or operated here: the tool outside shows and
    # controls the run (Leo, 2026-10-03 14:29: the window showed in the clone
    # when it was opened without a job).  Twice, for a slow first paint.
    QTimer.singleShot(1500, guarded("clone minimise", _get_out_of_the_way))
    QTimer.singleShot(5000, guarded("clone minimise", _get_out_of_the_way))
    # The tool outside shows this run and sends pause/stop (Leo, 2026-10-03 13:17).
    _hook_notices()
    _publish_timer = QTimer()
    _publish_timer.timeout.connect(guarded("clone publish", _publish))
    _publish_timer.start(1000)
    # Live preview on Home is disabled to save CPU/disk I/O in the clone.
    _live_timer = None
    # Windows starts the user's startup programs (browser, Steam...) in the
    # clone too; close those there for the first few minutes (Leo, 2026-10-03).
    # Five minutes: live 2026-10-04 SoundSwitch started 125 s after sign-in.
    _startup_sweeps["left"] = 60
    _startup_timer = QTimer()
    _startup_timer.timeout.connect(guarded("clone startup sweep", _close_startup_programs))
    _startup_timer.start(5000)
    guarded("clone startup sweep", _close_startup_programs)()


def _keep_clone_game_covered() -> None:
    from src.utils.game_size import ensure_clone_screen_covered

    ensure_clone_screen_covered()


_startup_timer: QTimer | None = None
_startup_sweeps = {"left": 0}


def _close_startup_programs() -> None:
    _startup_sweeps["left"] -= 1
    if _startup_sweeps["left"] <= 0 and _startup_timer is not None:
        _startup_timer.stop()
    closed = clone_desktop.close_startup_programs()
    if closed:
        logger.info(f"clone: closed startup programs {closed}")


_waiting_job: dict = {}
_waiting_sidecar_job: dict = {}
LOGIN_WAIT_SECONDS = 600
# A started job whose game never came up (live 2026-10-10 02:19: the game
# closed itself in the clone right after opening; the start timed out and the
# clone sat there with nothing running).  Past ok's start timeout (120 s) with
# no game and nothing run, the start is tried again, at most this many times.
_started_job: dict = {}
START_CHECK_SECONDS = 150
START_RETRIES = 2


# 停止 while ok's start_controller is still opening the game for a started
# job: it enables the task once the game is up, after the press (live 4K
# 2026-10-10: stopped 13:43:18, 领取常客圣石 started 13:43:42).  That task is
# stopped as soon as it shows up enabled, for as long as a start can take.
_cancelled_start: dict = {}
# 暂停 pressed while the clone is still opening the game / waiting for login /
# waiting for ok's executor to pick up the one-time task: hold the start (or
# pause the task as soon as it becomes current) instead of dropping the press.
_pending_pause: dict = {"on": False}


def _has_pending_start() -> bool:
    if _waiting_job or _started_job:
        return True
    return any(
        bool(getattr(task, "enabled", False)) or bool(getattr(task, "_start_after_login", False))
        for task in data.onetime_tasks()
    )


def drop_waiting_job() -> bool:
    """停止: forget the task waiting here for the login, and the start that
    would be tried again; True when a task was waiting."""
    waited = bool(_waiting_job)
    _waiting_job.clear()
    _started_job.clear()
    _pending_pause["on"] = False
    return waited


def _login_pending() -> bool:
    login = _login_task()
    if login is None or not getattr(login, "_enabled", False):
        return False
    return not getattr(login, "_finished", False)


def _login_task():
    try:
        from src.tasks.trigger.AutoLoginTask import AutoLoginTask

        return data.executor().get_task_by_class(AutoLoginTask)
    except Exception:
        return None


def _login_waits_on_terms() -> bool:
    """The auto-login stands on the game's 使用条款 dialog, waiting for the
    player to agree (it never presses there)."""
    login = _login_task()
    waits = getattr(login, "waiting_on_terms", None)
    try:
        return bool(callable(waits) and waits())
    except Exception:
        return False


def terms_job_text(task_name: str) -> str:
    """The clone job given up on the terms dialog: what the player reads."""
    return tf(
        "「{task}」未启动：游戏停留在《棕色尘埃2》使用条款确认界面，等待 {minutes} 分钟仍未同意。"
        "该界面需本人手动确认，工具不会代为点击或按 Esc（按 Esc 会直接关闭游戏）。"
        "请在桌面分身中勾选「全部同意」并点击「开始游戏」，然后重新启动任务",
        task=data.tr(task_name),
        minutes=str(LOGIN_WAIT_SECONDS // 60),
    )


def _drop_job_on_terms(task) -> None:
    """The job is not started on the terms dialog: say why and end a 定时启动 run."""
    name = str(getattr(task, "name", "") or "")
    why = terms_job_text(name)
    logger.warning(f"clone job: {name} not started, the game waits on its terms dialog")
    _started_job.clear()
    try:
        from src.utils import scheduled_start

        scheduled_start.mark_run_pending(False)
    except Exception:
        pass
    try:
        from ok.core.events import communicate

        communicate.notification.emit(why, data.tr(name) or None, True, True, "start", None, None)
    except Exception as error:
        logger.warning(f"clone job: the terms notice was not sent ({error})")


def _run_pending_job() -> None:
    from src.ui.shell import actions

    if _check_started_job():
        return
    if data.busy():
        return
    if _waiting_sidecar_job:
        waiting = _login_pending() or not actions.game_running()
        if waiting and time.time() < _waiting_sidecar_job["until"]:
            return
        cmd = _waiting_sidecar_job.pop("sidecar", None)
        _waiting_sidecar_job.clear()
        if isinstance(cmd, dict) and not (waiting and _login_waits_on_terms()):
            _dispatch_sidecar_command(cmd)
        return
    if _waiting_job:
        task, run_mode = _waiting_job["task"], _waiting_job["run_mode"]
        by_player = _waiting_job.get("by_player", True)
        if _pending_pause.get("on"):
            _waiting_job["until"] = max(_waiting_job["until"], time.time() + LOGIN_WAIT_SECONDS)
            return
        waiting = _login_pending() or not actions.game_running()
        if waiting and time.time() < _waiting_job["until"]:
            return
        _waiting_job.clear()
        if waiting and _login_waits_on_terms():
            _drop_job_on_terms(task)
            return
    else:
        if not clone_desktop.JOB_FILE.exists():
            return
        job = clone_desktop.take_job(WAIT_SECONDS)
        if job is None:
            return
        sidecar_cmd = job.get("sidecar")
        if isinstance(sidecar_cmd, dict):
            _prepare_sidecar_job(sidecar_cmd)
            return
        task = data.task_by_name(job.get("task", ""))
        if task is None:
            logger.warning(f"clone job: no task named {job.get('task')!r}")
            return
        _pending_pause["on"] = False
        run_mode = job.get("run_mode")
        by_player = job.get("by_player", True) is not False
        _take_stages(task, job.get("stages"))
        _take_scheduled(job.get("scheduled"))
        if isinstance(job.get("tasks"), list):
            from src.utils import scheduled_start

            scheduled_start.set_run_tasks(job["tasks"])
        _reload_settings()
        log_in_this_run()
        actions.rearm_login_for_closed_game()
        actions.wake_login()
        # A batch waits for the login itself; a single task would start on the
        # title screen (live 2026-10-04: 跑图路线测试 failed 进入卡带失败).
        single = task.name not in (data.DAILY_BATCH, data.WEEKLY_BATCH)
        opening = single and not actions.game_running()
        if opening:
            # Nothing opens the game before the task starts, so the login
            # waited its full ten minutes and the task then started on the
            # title screen (live 4K 2026-10-09).  Open the game now; the
            # auto-login runs once it is up.  The task waits here, not in
            # ok's start, so 停止 meanwhile cancels it (finding 43).
            logger.info(f"clone job: opening the game before {task.name}")
            _open_game_only()
        if single and (opening or _login_pending()):
            _waiting_job.update(
                task=task,
                run_mode=run_mode,
                by_player=by_player,
                until=time.time() + LOGIN_WAIT_SECONDS,
            )
            logger.info(f"clone job: {task.name} waits for the game and the auto-login")
            return
    logger.info(f"clone job: starting {task.name}")
    _get_out_of_the_way()
    _cancelled_start.clear()
    _started_job.clear()
    _started_job.update(
        task=task, run_mode=run_mode, by_player=by_player, at=time.time(), tries=0, seen=False
    )
    # A press on the desktop, unless 打开就自动跑 there handed it over.
    actions.start(task, None, run_mode, by_player=by_player)


def _take_stages(task, stages) -> None:
    """塔洛斯 started from its page outside: the stages ticked there (Leo
    2026-11-19 「这个也要能在桌面分身跑」).  None: the stages not cleared."""
    if not hasattr(task, "chosen_stages"):
        return
    if isinstance(stages, list) and all(isinstance(stage, int) for stage in stages) and stages:
        task.chosen_stages = sorted(stages)
    else:
        task.chosen_stages = None


def _take_scheduled(scheduled) -> None:
    """定时启动 sent this job from outside: its own items, settings and
    做完关闭游戏 / 做完关机 apply to the run here, as on the desktop."""
    if not isinstance(scheduled, dict):
        return
    from src.utils import scheduled_start

    tasks = scheduled.get("tasks")
    settings = scheduled.get("settings")
    scheduled_start.mark_run_pending(
        True,
        tasks=list(tasks) if isinstance(tasks, list) else None,
        settings=settings if isinstance(settings, dict) else None,
    )
    try:
        scheduled_start.queued = max(0, int(scheduled.get("queued") or 0))
    except (TypeError, ValueError):
        scheduled_start.queued = 0
    logger.info("clone job: started by 定时启动")


def _check_started_job() -> bool:
    """True when the started job was just tried again."""
    from src.ui.shell import actions

    if not _started_job:
        return False
    task = _started_job["task"]
    running = (
        data.busy() or data.waiting_for_login() or task in data.onetime_tasks() and task.enabled
    )
    # A task that ran and ended between two checks (5 s) was never seen
    # running: 回到主页 on the home screen takes about a second, and the tool
    # here then said 「正在打开游戏」 for ten minutes (live 4K clone
    # 2026-12-06 09:50).  ok stamps start_time when it picks the task up.
    if running or _ran_since_started(task):
        _started_job["seen"] = True
    if running:
        return False
    if _started_job["seen"]:
        _started_job.clear()  # it ran and ended
        return False
    if time.time() - _started_job["at"] < START_CHECK_SECONDS or actions.game_running():
        return False
    if _started_job["tries"] >= START_RETRIES:
        logger.warning(f"clone job: the game did not open, {task.name} not started")
        _started_job.clear()
        return False
    _started_job["tries"] += 1
    _started_job["at"] = time.time()
    logger.warning(
        f"clone job: the game did not open, trying again ({_started_job['tries']}) {task.name}"
    )
    log_in_this_run()
    actions.start(
        task, None, _started_job["run_mode"], by_player=_started_job.get("by_player", True)
    )
    return True


def _ran_since_started(task) -> bool:
    """ok's executor stamps start_time when it picks the task up: a stamp
    from after this start means it ran, even if it already ended."""
    try:
        return float(getattr(task, "start_time", 0) or 0) >= float(_started_job.get("at") or 0)
    except (TypeError, ValueError):
        return False


def _open_game_only() -> None:
    """Start the game (and the trigger tasks, the auto-login among them)
    without a one-time task."""
    try:
        data.og().app.start_controller.start(None)
    except Exception as error:
        logger.warning(f"clone job: opening the game failed: {error}")


def _reload_settings() -> None:
    """Take the settings the tool outside saved before running its job here."""
    configs = [getattr(task, "config", None) for task in data.onetime_tasks() + data.trigger_tasks()]
    global_config = getattr(data.executor(), "global_config", None)
    configs += list((getattr(global_config, "configs", None) or {}).values())
    for config in configs:
        if config is None:
            continue
        try:
            clone_desktop.reload_config(config)
        except Exception as error:
            logger.warning(f"clone job: reloading {getattr(config, 'config_file', '?')} failed: {error}")


def _get_out_of_the_way() -> None:
    """Minimise this tool's windows in the clone so the game is the front window.

    Live 2026-10-03: with the tool's window over the game in the clone, wheel,
    drag and key input went to the tool (低星装备分解, 精炼, 镜中之战 and 跑商
    failed), and Leo wants to watch the run outside anyway.
    """
    from PySide6.QtWidgets import QApplication

    for widget in QApplication.topLevelWidgets():
        if widget.isWindow() and widget.isVisible() and not widget.isMinimized():
            widget.showMinimized()


_publish_timer: QTimer | None = None
_clone_running = {"running": False}


def _game_window() -> int | None:
    import win32gui

    found: list[int] = []

    def visit(hwnd, _):
        if not (
            win32gui.IsWindowVisible(hwnd) and win32gui.GetClassName(hwnd) == "UnityWndClass"
        ):
            return
        # By title, or by the game's exe for clients whose title differs
        # (Leo 2026-10-06: it must work on other players' PCs too).
        if win32gui.GetWindowText(hwnd) == "BrownDust II" or _is_game_process(hwnd):
            found.append(hwnd)

    win32gui.EnumWindows(visit, None)
    return found[0] if found else None


def _is_game_process(hwnd) -> bool:
    try:
        import psutil
        import win32process

        _thread, pid = win32process.GetWindowThreadProcessId(hwnd)
        return psutil.Process(pid).name().lower() == "browndust ii.exe"
    except Exception:
        return False


# No Alt+Enter in the clone any more (player 2026-12-05: 「怎么会把我游戏搞全屏，
# 怎么设置都换不回来窗口化」): it changed the game's own 画面模式, put it back
# to fullscreen after the player chose 窗口模式, and the game most likely keeps
# it on the normal desktop too (the clone signs in as the same Windows user).  A windowed game that does not fit the clone's screen is laid
# over it only while a run goes, and given back after
# (game_size.cover_clone_screen).


_play_games_check = {"at": 0.0}


def _close_play_games_error() -> None:
    """Once the game window is up, close Play Games' SE102 launcher in the clone."""
    if time.time() - _play_games_check["at"] < 5 or _game_window() is None:
        return
    _play_games_check["at"] = time.time()
    was_waiting = clone_desktop.play_games_waiting
    closed = clone_desktop.close_play_games_launcher()
    if closed:
        logger.info(f"clone: closed Google Play Games launcher (SE102) {closed}")
    if clone_desktop.play_games_waiting and not was_waiting:
        logger.info("clone: Google Play Games is still starting the game, left open for now")


_remote_tool_check = {"at": 0.0}


def _close_remote_tools() -> None:
    """In the clone, close remote-control programs started there, so a remote
    view of this PC stays on the real desktop (player via Leo 2026-12-04)."""
    if time.time() - _remote_tool_check["at"] < 5:
        return
    _remote_tool_check["at"] = time.time()
    closed = clone_desktop.close_remote_tools()
    if closed:
        logger.info(
            f"clone: closed remote-control programs started in the clone {closed},"
            " so remote control stays on the real desktop"
        )


def _publish() -> None:
    """In the clone: write the run state for the tool outside."""
    try:
        _close_play_games_error()
    except Exception as exc:
        logger.debug(f"clone Play Games check failed: {exc}")
    try:
        _close_remote_tools()
    except Exception as exc:
        logger.debug(f"clone remote-control check failed: {exc}")
    try:
        _apply_control()
        _apply_sidecar_command()
        _publish_sidecar_status()
        status = run_status()
        clone_desktop.STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(clone_desktop.STATUS_FILE, json.dumps(status, ensure_ascii=False))
        _clone_running["running"] = status["running"]
    except Exception as exc:
        logger.debug(f"clone publish failed: {exc}")
    if _clone_running.get("running"):
        try:
            _keep_game_in_front()
        except Exception as exc:
            logger.debug(f"clone front check failed: {exc}")


_front_check = {"at": 0.0}


def _keep_game_in_front() -> None:
    """In the clone during a run: nothing else stays in front of the game.

    Wheel, drag and key input are real input there and go to the front
    window; a window over the game (the tool itself, a startup program, an
    updater, Play Games' SE102) made them miss (live 2026-10-03/04).  Each of
    those was fixed one by one; this catches whatever comes next.  Nobody
    works inside the clone, so taking the front back is always safe.
    """
    if time.time() - _front_check["at"] < 2.0:
        return
    _front_check["at"] = time.time()
    if _login_pending():
        return  # signing in may need the launcher or a browser in front
    import win32gui
    import win32process

    game = _game_window()
    if game is None:
        return
    front = win32gui.GetForegroundWindow()
    root = win32gui.GetAncestor(front, 2) if front else 0  # GA_ROOT
    if root == game:
        return
    if front:
        _thread, pid = win32process.GetWindowThreadProcessId(front)
        _thread, game_pid = win32process.GetWindowThreadProcessId(game)
        if pid == game_pid:
            return  # the game's own window (a dialog of it)
        name = ""
        try:
            import psutil

            name = psutil.Process(pid).name()
        except Exception:
            pass
        if name.lower() == "browndust2starter.exe":
            return  # the game's launcher, e.g. while it updates
        seen = (name or pid, win32gui.GetWindowText(front))
        if _front_check.get("seen") != seen:
            _front_check["seen"] = seen
            logger.info(f"clone: {seen[0]} 「{seen[1]}」 was in front of the game, game brought back")
    from src.tasks.BaseBD2Task import _set_foreground_attached

    _set_foreground_attached(game)


# ------------------------------------------------------- notices from the clone
#
# A run's notification (「要你自己做」, 卡住了, 战斗输了…) is a Windows toast in
# the session that shows it: in the clone that is the clone's own desktop,
# which nobody looks at (player 2026-12-03 「桌面分身推剧情卡住了需要手操不会推送
# 通知」).  The tool in the clone keeps its last few in the status it
# publishes; the tool outside shows each new one once, as its own.

NOTICE_KEEP_SECONDS = 300.0
NOTICE_MAX = 5
_notices: list[dict] = []
_notices_lock = threading.Lock()
_notices_hooked = {"on": False}


def remember_notice(message, title=None, error=False, tray=False, *_rest) -> None:
    """In the clone: a notification the run sent (ok's communicate.notification).

    Only the tray ones: those are the ones a task sends with notify=True; the
    small in-window notes (开始/暂停成功) stay in the clone."""
    if not tray or not str(message or "").strip():
        return
    from src.tasks import problem_report

    with _notices_lock:
        now = time.time()
        if _notices and now <= _notices[-1]["at"]:
            now = _notices[-1]["at"] + 0.001  # each one its own time, the key outside
        _notices.append(
            {"at": now, "message": str(message), "title": str(title or ""),
             "error": bool(error), "run_id": problem_report.active_log_id()}
        )
        del _notices[:-NOTICE_MAX]


def recent_notices(now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    with _notices_lock:
        return [dict(n) for n in _notices if now - n["at"] < NOTICE_KEEP_SECONDS]


def _hook_notices() -> None:
    if _notices_hooked["on"]:
        return
    try:
        from ok.core.events import communicate

        communicate.notification.connect(remember_notice)
        _notices_hooked["on"] = True
    except Exception as exc:
        logger.warning(f"clone: notices not hooked ({exc})")


def run_status() -> dict:
    from src.tasks import problem_report, run_report
    from src.tasks.BaseBD2Task import task_info_snapshot

    report = run_report.active()
    current = data.current_task()
    if any(current is trigger for trigger in data.trigger_tasks()):
        current = None
    running_current = current
    onetime = data.onetime_tasks()
    shown = current
    if report is not None:
        key = report.get("current")
        for child in data.batch_children(data.task_by_name(report.get("label") or "")):
            if child.key == key:
                shown = child.task
                break
    info = task_info_snapshot(shown) if shown is not None else {}
    stage = ""
    for key in ("当前阶段", "状态"):
        text = str(info.get(key) or "").strip()
        if text and text != "-":
            stage = text
            break
    # A started batch waits, not current, while the auto-login runs first;
    # the tool outside should already show the run then.
    queued = next((task for task in onetime if task.enabled), None)
    if current is None and report is None and queued is not None:
        current = queued
    if current is None and report is None and _waiting_job:
        current = _waiting_job["task"]
        stage = stage or "等待自动登录完成"
    if current is None and report is None:
        # Between the auto-login's checks nothing is current: the run outside
        # went "ended" and back, and its PC was let sleep (live 2026-10-10).
        waiting = next(
            (task for task in onetime if getattr(task, "_start_after_login", False)),
            None,
        )
        if waiting is not None:
            current = waiting
            stage = stage or "等待自动登录完成"
    if current is None and report is None and _started_job:
        # The game is opening (or opened again): the run is on its way.
        current = _started_job["task"]
        stage = stage or "正在打开游戏"
    pending_pause = bool(_pending_pause.get("on")) and current is not None
    if pending_pause and running_current not in onetime:
        if stage in ("等待自动登录完成", "正在打开游戏"):
            stage = f"已暂停（{stage}）"
        else:
            stage = "已暂停，点击「继续」后开始"
    recent = _published_logs("vision")
    sidecar_busy = False
    sidecar_feature = None
    try:
        from src.utils import sidecar_client

        sidecar_busy = sidecar_client.is_busy()
        sidecar_feature = sidecar_client.active_feature()
    except Exception:
        pass
    return {
        "at": time.time(),
        "version": own_version(),
        "pid": _SESSION[0],
        "session": _SESSION[1],
        "visual": current is not None or report is not None,
        "waiting_for_login": [
            task.name for task in onetime if getattr(task, "_start_after_login", False)
        ],
        "visual_pending": running_current is None and report is None and current is not None,
        "queued": [
            task.name for task in onetime if task is not running_current
            and (task.enabled or getattr(task, "_start_after_login", False))
        ],
        "running": current is not None or report is not None or sidecar_busy,
        "report": report,
        "log_run_id": problem_report.active_log_id(),
        "task": str(getattr(current, "name", "") or (sidecar_feature or "")),
        "paused": bool(getattr(current, "paused", False)) or pending_pause,
        # 推剧情 waits for the player without a pause (their step, a lost
        # battle): the tool outside keeps its 「需要你」 card up meanwhile.
        "waiting": bool(getattr(current, "waiting_for_player", False)),
        "started": getattr(current, "start_time", 0) or None,
        "stage": stage,
        "log": str(info.get("Log") or "").strip(),
        "logs": recent,
        "notices": recent_notices(),
    }


def _stop_cancelled_start() -> None:
    from src.ui.shell import actions

    task = _cancelled_start.get("task")
    if task is None:
        return
    if time.time() > _cancelled_start["until"]:
        _cancelled_start.clear()
    elif task.enabled:
        logger.info(f"clone: {task.name} came up after 停止, stopped")
        _cancelled_start.clear()
        actions.stop(task)


def _apply_control() -> None:
    from src.ui.shell import actions

    _stop_cancelled_start()
    command = clone_desktop.take_control()
    current = data.current_task()
    onetime = data.onetime_tasks()
    if command is not None:
        logger.info(f"clone: {command} from the tool outside")
    if command == "stop":
        _waiting_sidecar_job.clear()
        _pending_pause["on"] = False
    elif command == "resume" and _pending_pause.get("on"):
        _pending_pause["on"] = False
        logger.info("clone: queued pause cleared by resume")
        if current not in onetime:
            if _job_timer is not None and _waiting_job:
                _run_pending_job()
            return
    if _pending_pause.get("on"):
        if current in onetime:
            _pending_pause["on"] = False
            if not current.paused:
                logger.info(f"clone: applying pending pause to {current.name}")
                actions.toggle_pause(current)
        elif not _has_pending_start():
            _pending_pause["on"] = False
    if command is None:
        return
    if command == "stop":
        starting = _started_job.get("task")
        actions.stop(current if current in onetime else next((task for task in onetime if task.enabled), None))
        for task in onetime:
            if task is not current and (task.enabled or getattr(task, "_start_after_login", False)):
                actions.stop(task)
        if data.waiting_for_login():
            actions.cancel_login_wait()
        if starting is not None and starting is not current and not starting.enabled:
            _cancelled_start.update(task=starting, until=time.time() + START_CHECK_SECONDS)
        return
    if current not in onetime:
        if command == "pause" and _has_pending_start():
            _pending_pause["on"] = True
            logger.info("clone: pause queued while task is starting")
        else:
            logger.info(f"clone: {command} ignored, nothing is running yet")
        return
    if (command == "pause" and not current.paused) or (command == "resume" and current.paused):
        actions.toggle_pause(current)


# ------------------------------------------------------------ outside the clone

FRESH_SECONDS = 5.0


class RemoteTask:
    """The task running in the clone, shaped like a task for the pages outside."""

    def __init__(self, status: dict):
        self.status = status
        self.name = status.get("task") or ""
        self.paused = bool(status.get("paused"))
        self.start_time = status.get("started") or 0
        self.info = {"状态": status.get("stage") or "", "Log": status.get("log") or ""}
        self.remote_logs = list(status.get("logs") or [])
        self.remote = True

    def info_snapshot(self) -> dict:
        return dict(self.info)


def remote_task() -> RemoteTask | None:
    """Outside the clone: the run in the clone while it is going, else None."""
    if clone_desktop.in_clone():
        return None
    status = clone_desktop.read_status(FRESH_SECONDS)
    if status is None or not status.get("running") or status.get("visual") is False:
        return None
    return RemoteTask(status)


def active_run() -> tuple[dict | None, object]:
    """(report, task) of the run in this tool, else of the run in the 桌面分身."""
    from src.tasks import run_report

    report, task = run_report.active(), data.current_task()
    if report is None and task is None:
        remote = remote_task()
        if remote is not None:
            return remote.status.get("report"), remote
    return report, task


_notice_watch: dict = {"timer": None, "since": None}
NOTICE_CHECK_MS = 1000


def new_notices(status: dict | None, since: float) -> list[dict]:
    """The clone's notices after ``since``, oldest first."""
    found = []
    for notice in (status or {}).get("notices") or []:
        try:
            at = float(notice.get("at", 0))
        except (AttributeError, TypeError, ValueError):
            continue
        if at > since and str(notice.get("message") or "").strip():
            found.append(notice)
    return sorted(found, key=lambda notice: float(notice["at"]))


def relay_notices(window) -> int:
    """Outside: show the clone's new notices here (toast + note), each once.

    Notices from before this tool started watching are not shown again."""
    if clone_desktop.in_clone():
        return 0
    since = _notice_watch["since"]
    if since is None:
        since = _notice_watch["since"] = time.time()
    shown = 0
    status = clone_desktop.read_status(FRESH_SECONDS) or {}
    active_id = status.get("log_run_id")
    for notice in new_notices(status, since):
        _notice_watch["since"] = max(_notice_watch["since"], float(notice["at"]))
        if active_id and notice.get("run_id") and notice["run_id"] != active_id:
            # A delayed player call for the previous run must not interrupt this one.
            continue
        text = str(notice["message"])
        logger.info(f"clone: notice from the 桌面分身 shown here: {text}")
        call = player_call.is_call(notice.get("title"))
        if window is not None:
            title = f"{t('桌面分身')} · {t(player_call.CALL_TITLE)}" if call else notice.get("title") or t("桌面分身")
            window.show_notification(text, title, error=bool(notice.get("error")), tray=True)
        if call:
            # The run in the clone waits for the player: sound + card here.
            from src.ui.shell import player_call_card

            player_call_card.call_from_clone(text)
        shown += 1
    return shown


_log_cursors: dict[str, tuple[tuple, int]] = {}


def _published_logs(category: str) -> list[list]:
    return [
        [entry.seq, entry.at, entry.level, entry.text, entry.source, entry.run_id, entry.starts_run]
        for entry in unified_log.entries(category=category, limit=500)
    ]


def _relay_logs(status: dict | None, category: str) -> int:
    if not status:
        return 0
    entries = []
    for entry in status.get("logs") or ():
        try:
            seq, at, level, text, *source = entry
            at = float(at)
            seq = int(seq)
            if seq > 0 and math.isfinite(at) and at >= 0:
                entries.append((seq, at, int(level), str(text or "").strip(), source))
        except (TypeError, ValueError):
            continue
    if not entries:
        return 0
    entries.sort(key=lambda entry: entry[0])
    identity = status.get("pid"), status.get("session")
    previous, last = _log_cursors.get(category, (identity, 0))
    if identity != previous:
        last = 0
    elif entries[-1][0] < last:
        if len(entries[-1][4]) > 1:
            return 0  # Older snapshot of the same publisher, not a new run.
        last = 0  # Legacy publishers reset the counter on a new task.
    count = 0
    for seq, at, level, text, source in entries:
        if seq <= last:
            continue
        last = seq
        if not text or text.startswith(("info_set:", "DEBUG:")):
            continue
        label = (source and source[0]) or "未标注来源"
        run_id = source[1] if len(source) > 1 and isinstance(source[1], str) else ""
        starts_run = bool(run_id and len(source) > 2 and source[2] is True)
        unified_log.emit(text, source=f"{label} (分身)", level=level, category=category,
                         at=at, run_id=run_id, starts_run=starts_run)
        count += 1
    _log_cursors[category] = identity, last
    return count


def relay_clone_logs() -> int:
    """Replay the clone's visual and plugin logs once per process and sequence."""
    if clone_desktop.in_clone():
        return 0
    return (
        _relay_logs(clone_desktop.read_status(FRESH_SECONDS), "vision")
        + _relay_logs(remote_sidecar_status(), "plugin")
    )


def watch_clone_notices(window) -> None:
    """Outside: every second, show what the run in the clone notified."""
    if clone_desktop.in_clone() or _notice_watch["timer"] is not None:
        return
    _notice_watch["since"] = time.time()
    timer = QTimer(window)
    timer.timeout.connect(guarded("clone notices", lambda: relay_notices(window)))
    timer.timeout.connect(guarded("clone logs", relay_clone_logs))
    timer.start(NOTICE_CHECK_MS)
    _notice_watch["timer"] = timer


def remote_control(command: str) -> None:
    clone_desktop.send_control(command)


def log_remote_press(command: str, source) -> None:
    """Which press sent a 暂停/停止 to the run in the clone (button or key)."""
    logger.info(f"clone: {command} sent to the 桌面分身 ({source if isinstance(source, str) else 'button'})")


# ------------------------------------------------------- sidecar across clone


def _dispatch_sidecar_command(cmd: dict) -> None:
    """In the clone: execute a Sidecar plugin command on a daemon worker thread."""
    feature = str(cmd.get("feature") or "").strip()
    action = str(cmd.get("action") or "").strip()
    payload = cmd.get("payload") if isinstance(cmd.get("payload"), dict) else {}
    if not feature or not action:
        return
    if action in ("stop", "pause") and (_waiting_sidecar_job.get("sidecar") or {}).get("feature") == feature:
        _waiting_sidecar_job.clear()
        return

    def run():
        try:
            from src.utils import sidecar_client

            client = sidecar_client.get_sidecar_client()
            settings = payload.get("settings")
            if isinstance(settings, dict) and action in SIDECAR_RUN_ACTIONS:
                if feature == "soul":
                    client.configure_soul(settings["workers"], settings["candidates"])
                elif feature in ("lastnight", "fishing", "territory", "territorydefense"):
                    getattr(client, f"configure_{feature}")(settings)
            if feature == "practice":
                jobs = payload.get("jobs")
                if action in ("queue", "start") and isinstance(jobs, list):
                    client.set_practice_queue(jobs)
                if action == "refresh":
                    client.refresh_practice()
                elif action == "start":
                    client.start_practice()
                elif action == "stop":
                    client.stop_practice()
            elif feature == "soul":
                if action == "start":
                    client.start_soul(resume=bool(payload.get("resume", True)))
                elif action in ("pause", "stop"):
                    client.pause_soul()
            elif feature == "lastnight":
                if action == "read":
                    client.read_lastnight()
                elif action == "optimize":
                    client.optimize_lastnight()
                elif action in ("write", "save"):
                    client.save_lastnight()
                elif action == "stop":
                    client.stop_lastnight()
            elif feature == "fishing":
                if action == "connect":
                    client.connect_fishing()
                elif action == "start":
                    client.start_fishing()
                elif action == "stop":
                    client.stop_fishing()
            elif feature == "territory":
                if action == "connect":
                    client.connect_territory()
                elif action == "preview":
                    client.territory_layout_preview(int(payload.get("clear_mode", 0)))
                elif action == "start":
                    client.start_territory()
                elif action == "stop":
                    client.stop_territory()
            elif feature == "territorydefense":
                if action == "connect":
                    client.connect_territorydefense()
                elif action == "start":
                    client.start_territorydefense()
                elif action == "stop":
                    client.stop_territorydefense()
        except Exception as exc:
            from src.utils.sidecar_client import FEATURE_TITLES

            unified_log.emit(
                str(exc) or "扩展插件操作失败",
                source=FEATURE_TITLES.get(feature, feature), level=logging.ERROR, category="plugin",
            )

    threading.Thread(target=run, name=f"clone-sidecar-{feature}-{action}", daemon=True).start()


def _prepare_sidecar_job(cmd: dict) -> None:
    from src.ui.shell import actions

    _reload_settings()
    log_in_this_run()
    actions.rearm_login_for_closed_game()
    actions.wake_login()
    opening = not actions.game_running()
    if opening:
        logger.info(f"clone job: opening the game before sidecar {cmd.get('feature')}")
        _open_game_only()
    if opening or _login_pending():
        _waiting_sidecar_job.update(sidecar=cmd, until=time.time() + LOGIN_WAIT_SECONDS)
        return
    _get_out_of_the_way()
    _dispatch_sidecar_command(cmd)


def _apply_sidecar_command() -> None:
    cmd = clone_desktop.take_sidecar_command()
    if cmd is None:
        return
    action = cmd.get("action")
    logger.info(f"clone: sidecar command {cmd.get('feature')}.{action} from outside")
    if action in ("connect", "read", "refresh", "start"):
        _prepare_sidecar_job(cmd)
    else:
        _dispatch_sidecar_command(cmd)


def _publish_sidecar_status() -> None:
    """In the clone: publish Sidecar snapshots only when Sidecar has been loaded."""
    try:
        from src.utils import sidecar_client

        client = sidecar_client.loaded_sidecar_client()
        if client is None and not _waiting_sidecar_job:
            return
        features = {}
        for key in sidecar_client.FEATURE_TITLES:
            if client is not None:
                features[key] = client.feature_snapshot(key)
        clone_desktop.write_sidecar_status(
            {
                "pid": _SESSION[0],
                "session": _SESSION[1],
                "logs": _published_logs("plugin"),
                "pending": _waiting_sidecar_job.get("sidecar", {}).get("feature"),
                "busy": sidecar_client.is_busy() or bool(_waiting_sidecar_job),
                "active_feature": sidecar_client.active_feature(),
                "features": features,
            }
        )
    except Exception as exc:
        logger.debug(f"clone sidecar publish failed: {exc}")


def remote_sidecar_status() -> dict | None:
    if clone_desktop.in_clone():
        return None
    return clone_desktop.read_sidecar_status(FRESH_SECONDS * 2)


def remote_sidecar_snapshot(feature: str) -> dict | None:
    data_map = remote_sidecar_status()
    if not isinstance(data_map, dict):
        return None
    features = data_map.get("features")
    if not isinstance(features, dict):
        return None
    snap = features.get(feature)
    return snap if isinstance(snap, dict) else None


def remote_sidecar_busy(feature: str | None = None) -> bool:
    data_map = remote_sidecar_status()
    if not isinstance(data_map, dict):
        return False
    if feature is None:
        return bool(data_map.get("busy"))
    if data_map.get("active_feature") == feature and bool(data_map.get("busy")):
        return True
    snap = remote_sidecar_snapshot(feature)
    if not isinstance(snap, dict):
        return False
    status = snap.get("status") if isinstance(snap.get("status"), dict) else {}
    return bool(snap.get("running") or snap.get("busy") or status.get("busy")
                or status.get("busyOp") or status.get("running"))


def send_sidecar_in_clone(feature: str, action: str, payload: dict | None = None) -> bool:
    if clone_desktop.in_clone():
        return False
    clone_desktop.send_sidecar_command(feature, action, payload)
    logger.info(f"clone: sent sidecar command {feature}.{action} to 桌面分身")
    if action in SIDECAR_RUN_ACTIONS:
        from src.ui.shell import actions

        actions.notify_started()
    return True


def start_sidecar_in_clone(
    window, feature: str, action: str = "start", payload: dict | None = None
) -> bool:
    """Outside: launch or reuse 桌面分身 and run a Sidecar feature command inside it."""
    if clone_desktop.in_clone():
        return False
    if not clone_desktop.ready():
        message(window, "桌面分身尚未配置，请先前往「桌面分身」页点击「首次配置」", error=True)
        return False
    if clone_desktop.viewer_running() and clone_desktop.tool_running_in_clone():
        sent = send_sidecar_in_clone(feature, action, payload)
        if sent:
            message(window, "已交由桌面分身执行，状态将实时同步至此")
        return sent
    sidecar_job = {"feature": feature, "action": action, "payload": dict(payload or {})}
    clone_desktop.request_job("", None, sidecar=sidecar_job)
    opened = clone_desktop.open_viewer()
    if not opened:
        clone_desktop.clear_job()
        message(window, "未能打开桌面分身，请检查分身配置后重试", error=True)
        return False
    global _launch
    if _launch is None:
        _launch = _Launch()
    _launch.start(window, scheduled=False)
    from src.ui.shell import actions

    actions.notify_started()
    return True


def route_sidecar_operation(window, feature: str, action: str, payload: dict | None = None) -> bool:
    """Route a main plugin button to the open clone, when present."""
    if clone_tool_active():
        send_sidecar_in_clone(feature, action, payload)
        return True
    if clone_viewer_open() and action in SIDECAR_RUN_ACTIONS:
        start_sidecar_in_clone(window, feature, action, payload)
        return True
    return False


def front_is_ours() -> bool:
    """This tool's window or the 桌面分身 viewer is in front.

    The run in the clone leaves the PC free for other apps, and the 暂停/停止
    keys are global: pressed in another app they paused the run unseen (live
    4K 2026-10-23, 活动每日战斗 sat paused 10 minutes).  While the run is in
    the clone, the keys count only with the tool or the viewer in front."""
    try:
        import os

        import psutil
        import win32gui
        import win32process

        front = win32gui.GetForegroundWindow()
        if not front:
            return False
        _thread, pid = win32process.GetWindowThreadProcessId(front)
        if pid == os.getpid():
            return True
        return psutil.Process(pid).name().lower() == clone_desktop.VIEWER.name.lower()
    except Exception:
        return True  # cannot tell: the key works as before


def log_in_this_run() -> None:
    """The tool opens the game itself in the clone, so it must also log in.

    Turns 自动登录游戏 on for this run only; the saved setting stays as the
    user left it (live 2026-10-03: with it off, the run stopped on the title
    screen).
    """
    try:
        from src.tasks.trigger.AutoLoginTask import AutoLoginTask

        login = data.executor().get_task_by_class(AutoLoginTask)
    except Exception:
        return
    if login is None or getattr(login, "_enabled", False):
        return
    login._enabled = True
    if getattr(login, "_finished", False):
        login._reset_login_state("桌面分身：这次由工具自动登录。")
    logger.info("clone job: auto-login on for this run")


def message(window, text: str, error: bool = False) -> None:
    if window is None:
        # An automatic start: no window to show it in, the log keeps it.
        (logger.warning if error else logger.info)(f"clone: {text}")
        return
    from qfluentwidgets import InfoBar, InfoBarPosition

    show = InfoBar.warning if error else InfoBar.success
    show(
        t("桌面分身"),
        t(text),
        parent=window,
        position=InfoBarPosition.TOP,
        duration=8000 if error else 3000,
    )
