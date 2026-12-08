"""Before a run the player started: one look at the game's settings, and a
reminder when one is off.

- 画面颜色: HDR or a colour filter changed the picture (colour_check).  The
  run goes on; the reminder says what to turn off.
- 游戏画面大小 is game_size.fix_or_warn's, just before this.
- 账号清单 (accounts_stop): a list that cannot be read cannot tell whose
  records the run would write, so no run starts, not even an item of
  一键日常 (认不准就不按; the tool does not guess account 1).

Only a clear reading counts: a screen that is not home, or OCR that reads
nothing, is no reminder (the run's own checks still decide).
"""

from __future__ import annotations

import time

from ok import Logger
from ok.task.exceptions import FinishedException, TaskDisabledException

from src.tasks.run_history import NOT_STARTED_KEY
from src.utils import accounts, colour_check
from src.utils.home_confirmation import (
    HOME_DIMMED_P95_THRESHOLD_DEFAULT,
    home_left_column_brightness,
)
from src.utils.stop_exc import reraise_if_stopping

logger = Logger.get_logger(__name__)

COLOUR_MESSAGE = (
    "画面颜色和游戏原本的差很多，可能开着 HDR 或显卡的颜色滤镜，有些判断可能不准。"
    "建议关掉后再跑，这次照常执行。"
)
COLOUR_KEY = "画面颜色"
# The popup and the log line; the shorter one under 「没有开始跑」.
ACCOUNTS_TEXTS = {
    accounts.BROKEN: (
        "账号清单文件坏了，工具分不出现在是哪个账号，为免把进度记到别的账号，这次没有开始跑。"
        "坏的文件已另存为 configs/accounts.json.corrupt。请删掉 configs 文件夹里的 "
        "accounts.json；有其他账号的话，到账号页按原来的顺序加回来，"
        "切到游戏里登录的账号，再按开始。",
        "账号清单文件坏了，分不出是哪个账号。删掉 configs/accounts.json，"
        "到账号页加回其他账号，再按开始。",
    ),
    accounts.BUSY: (
        "账号清单文件暂时打不开（可能被防毒软件占用），工具分不出现在是哪个账号，"
        "这次没有开始跑。请稍后再按开始。",
        "账号清单文件暂时打不开，稍后再按开始。",
    ),
}
# The colour reminder once in a while, not before every task of a long day.
NOTIFY_GAP_SECONDS = 600.0
# The gacha label is small at 1080p.
GACHA_OCR_SCALE = 2.0

_last_colour_notice = {"at": 0.0}


def started_alone(task) -> bool:
    """The player started this task itself, not 一键日常 as one of its items."""
    executor = getattr(task, "executor", None)
    return executor is not None and getattr(executor, "current_task", None) is task


def _remind(task, text: str, notify: bool = True) -> None:
    try:
        task.info_set("开跑前检查", text)
    except Exception:
        reraise_if_stopping()
    warn = getattr(task, "log_warning", None)
    if callable(warn):
        warn(text, notify=notify)


def _colour_notify(now: float) -> bool:
    last = _last_colour_notice["at"]
    if last and now - last < NOTIFY_GAP_SECONDS:
        return False
    _last_colour_notice["at"] = now
    return True


def _check_colours(task, frame, now: float, popup_closed: bool = False) -> None:
    # 桌面分身 2026-10-18: the login notice dimmed home (left column 56/185)
    # and the dimmed colours read as HDR; a dimmed home is no colour reading.
    if home_left_column_brightness(frame) < HOME_DIMMED_P95_THRESHOLD_DEFAULT:
        return
    check = colour_check.check_settled(frame, task.next_frame, task.sleep)
    if check.distance is None:
        return  # the home top bar is not on screen, or the colours were off only once
    if check.distorted and not popup_closed and _closed_popup(task):
        # Live 2K 2026-10-22: the 公告 list dimmed the top bar but not the
        # left column (钻石 154.6 against 1.0 once it was gone); colours are
        # read again on the bare home.
        second = task.next_frame()
        if second is not None:
            _check_colours(task, second, now, popup_closed=True)
        return
    colour_check.remember(check)
    try:
        task.info_set(COLOUR_KEY, check.detail)
    except Exception:
        reraise_if_stopping()
    if check.distorted:
        _remind(task, COLOUR_MESSAGE, notify=_colour_notify(now))


def _closed_popup(task) -> bool:
    close = getattr(task, "close_known_popup", None)
    return bool(callable(close) and close("开跑前检查", info_only=True))


def accounts_stop(task) -> str:
    """The notice when the account list cannot be read (nothing may start), else ""."""
    problem = accounts.unreadable()
    if not problem:
        return ""
    message, notice = ACCOUNTS_TEXTS[problem]
    _remind(task, message)
    try:
        task.info_set(NOT_STARTED_KEY, notice)
    except Exception:
        reraise_if_stopping()
    return notice


def look(task, now: float | None = None) -> str:
    """Look at the game before the run; the reminder that stops it, else ""."""
    now = time.monotonic() if now is None else now
    try:
        frame = task.next_frame()
        if frame is None:
            return ""
        _check_colours(task, frame, now)
        _note_game_version(task)
    except (TaskDisabledException, FinishedException):
        raise
    except Exception as exc:  # a check must never break the run itself
        reraise_if_stopping()
        logger.warning(f"setup check failed: {exc}")
    return ""


GAME_VERSION_INFO_KEY = "游戏版本"


def _note_game_version(task) -> None:
    """原版 or 独立客户端 (2026-12-03), for the report when two copies are installed."""
    from src.game_path import installed_games, running_game_label

    if len(installed_games()) < 2:
        return
    label = running_game_label()
    if label:
        task.info_set(GAME_VERSION_INFO_KEY, label)


def reset() -> None:
    _last_colour_notice["at"] = 0.0
