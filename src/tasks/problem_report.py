"""问题摘要: what a run looked like, for players to send the author (Leo 2026-10-09).

Players only talk to Leo in comments; they cannot send files and will not
dig for logs.  So each run (一键日常 / 一键周常 or a single task) leaves a
small record: what ran, where it stopped and why, the game window and screen
it ran on, the last log lines of that moment and, when something went wrong,
the game frame of that moment and a few small frames of the seconds before it
(差异化点子 8, Leo 2026-10-10 「做8」: the last frame alone often shows only
where it ended up, not how it got there).  The UI turns a record into a picture or a few
lines of text to paste, or a picture saved to the desktop.

Records live in ``screenshots/problem_report/<game day>/``; the last
``KEEP_DAYS`` game days are kept.  Nothing personal goes in: no account, no
Windows user name, no paths.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import shutil
import threading
import time
from collections import deque
from collections.abc import Sequence
from datetime import datetime
from functools import wraps
from pathlib import Path
from uuid import uuid4

from ok import Logger
from ok.util.file import get_relative_path

from src.compat.safe_json import write_text_atomic
from src.utils import image_io, unified_log
from src.utils.game_day import GAME_TZ
from src.utils.network_delay import NetworkDelay
from src.utils.plain_text import DIAGNOSTIC_PREFIX, plain
from src.utils.stop_exc import reraise_if_stopping

logger = Logger.get_logger(__name__)

ROOT = ("screenshots", "problem_report")
KEEP_DAYS = 7
# Log lines kept in memory for the record of the moment something went wrong.
RING_SIZE = 600
# Lines of a record (repeats folded into one).
LOG_LINES = 6
# A problem keeps more: the lines before the last one are often why (Leo
# 2026-11-05 「常常用户log发过来也找不到原因」: 第18章 kept only the last
# fallback's line, not why the 艾琳 step before it failed).
PROBLEM_LOG_LINES = 12
# What each check read (its info_set: 「卡带选择页 OCR」, 「梦幻广场 0.612」),
# the last value of each, from this long before the problem.
READ_LINES = 12
READ_WINDOW = 120.0
READ_CHARS = 100
# A failure screenshot this soon after the stuck watch fired keeps its step.
STUCK_KEEP_SECONDS = 5.0
# Not readings: where the run is, already shown as 停在.
_NOT_READS = frozenset({"状态", "当前阶段"})
# Readings kept in memory, all threads (oldest dropped).
READS_KEPT = 400
# The whole run's log, kept beside its record as a text file (Leo
# 2026-11-05 「LOG应该要有更好的方式可以看完整的」): the summary keeps a few
# lines, the file every line of the run (the last this many).
FULL_LOG_LINES = 20000
# The steps (当前阶段) the run went through, kept in the record: the trail
# of how it got where it stopped, not just the last step.
STEP_LINES = 15
STEPS_KEPT = 400
# A line of the report: long enough for a run that skipped many cards to
# keep each reason (player 2026-10-19: cut off after 120 characters).
NOTE_CHARS = 320
FRAME_WIDTH = 1920
# The seconds before a problem: one small frame every BEFORE_GAP seconds of
# the run, the last BEFORE_FRAMES of them saved with the problem (about 1 MB
# a problem at most).
BEFORE_FRAMES = 5
BEFORE_GAP = 2.0
BEFORE_WIDTH = 480
# A before-frame this close to the problem is the problem's own frame.
BEFORE_SKIP = 0.5
# ok-script's own line for every task.info_set call.
INFO_SET_PREFIX = "info_set "

# How a run ended, the words of run_report.
DONE = "done"
FAILED = "failed"
ABORTED = "aborted"
STOPPED = "stopped"
ERROR = "error"
# The 开跑前检查 stopped the run before anything was pressed (setup_check).
SETUP = "setup"
PROBLEM_ENDS = (FAILED, ABORTED, STOPPED, ERROR)

ENDED_TEXT = {
    DONE: "全部完成",
    FAILED: "部分任务失败",
    ABORTED: "运行中断",
    STOPPED: "手动停止",
    ERROR: "运行异常",
    SETUP: "未启动",
}

_lock = threading.RLock()
_current: dict | None = None
_depth = threading.local()
_root_override: str | None = None
# (time, small frame) of the running record, oldest first.
_before: deque = deque(maxlen=BEFORE_FRAMES)
# (thread, task, key) -> (time, value): the last value each check read.
_reads: dict = {}


# ------------------------------------------------------------------ logs


class _Ring(logging.Handler):
    """The last log lines of the app (info and up), kept in memory."""

    def __init__(self):
        super().__init__(logging.INFO)
        self.lines: deque = deque(maxlen=RING_SIZE)
        self._seq = 0

    def emit(self, record):
        if record.levelno < logging.INFO:
            return
        try:
            message = record.getMessage()
        except Exception:
            reraise_if_stopping()
            return
        cleaned = _clean(message)
        # The whole run keeps every line, the diagnostics too (they are the
        # evidence); readings come from note_read as 「读到」 lines instead.
        if not cleaned.startswith(INFO_SET_PREFIX):
            _whole_add(record.created, record.levelno, message, record.thread)
        # ok-script logs every info_set as a line; a run going home after a
        # failure wrote enough of them that the summary kept only those and
        # lost the failure itself (YES-BD2 issue #5, 2026-10-09).
        if cleaned.startswith((INFO_SET_PREFIX, DIAGNOSTIC_PREFIX)):
            return
        self._seq += 1
        self.lines.append((self._seq, record.created, record.levelno, record.thread, message))
        # A global executor also exists on UI, IPC and background threads.
        # Only the owning run thread may attribute records to a visual task.
        current = _current
        owned = (
            current is not None and record.thread == current.get("thread")
            and record.created >= current.get("started", 0)
        )
        task = getattr(_depth, "task", None) if owned else None
        label = (_task_name(task) or current["label"]) if owned else ""
        vision = bool(label) or record.name == "src.tasks" or record.name.startswith("src.tasks.")
        unified_log.emit(
            plain(scrub(cleaned)), level=record.levelno, at=record.created,
            source=label or (record.name.rsplit(".", 1)[-1] if vision else "系统"),
            category="vision" if vision else "system",
            run_id=current.get("run_id", "") if owned else "",
        )


def _live_executor():
    from ok import og

    return getattr(og, "executor", None)


def _whole_add(at: float, level: int, message: str, thread: int | None = None) -> None:
    """One line of the run's full log (only lines of the run's own thread)."""
    current = _current
    if current is None:
        return
    if current.get("thread") != (threading.get_ident() if thread is None else thread):
        return
    whole = current.get("whole")
    if whole is not None:
        whole.append((at, level, message))


_ring: _Ring | None = None


def install_log_ring() -> None:
    global _ring
    if _ring is None:
        _ring = _Ring()
    _attach()
    _watch_frames()


def _attach() -> None:
    """Keep the ring attached after ok-script reconfigures its logger."""
    if _ring is None:
        return
    for logger_name in ("ok", "src"):
        log = logging.getLogger(logger_name)
        if logger_name == "src" and log.level == logging.NOTSET:
            log.setLevel(logging.INFO)
        for handler in log.handlers[:]:
            if isinstance(handler, _Ring) and handler is not _ring:
                log.removeHandler(handler)
        if _ring not in log.handlers:
            log.addHandler(_ring)


def _clean(message: str) -> str:
    """Keep the first log line and replace a traceback header with its summary."""
    lines = str(message or "").strip().splitlines()
    text = lines[0] if lines else ""
    head, sep, rest = text.partition(":")
    if sep and head and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", head):
        text = rest
    prefix, traceback, _ = text.partition("Traceback (most recent call last)")
    if traceback and len(lines) > 1:
        text = prefix + lines[-1].strip()
    return text.strip()


# A user name can have spaces; up to the next folder sign or quote.
# The drive letter is optional: _clean can cut 'C:' off a line that starts
# with the path (it reads as a 'logger:' prefix), and the name must still go.
_USER_FOLDER = re.compile(r"(?i)((?:\b[a-z]:)?[\\/]+users[\\/]+)[^\\/\"'\n]+")


def scrub(text: str) -> str:
    """No Windows user name in a record: 'C:\\Users\\<name>\\…' loses the name."""
    return _USER_FOLDER.sub(lambda m: m.group(1) + "<用户>", str(text or ""))


def _shape(text: str) -> str:
    """The line with its numbers blanked, so 'score 0.81' and 'score 0.79' fold."""
    return re.sub(r"\d+(?:\.\d+)?", "#", text)


def fold(lines: list[tuple[float, int, str]]) -> list[dict]:
    """Repeated lines (same words, other numbers) become one with a count.

    ``lines`` are (time, level, text) oldest first; a line repeats when it is
    the same as the one before, or as the one two before (a loop of two
    steps, like 'slide right' / 'slide left').
    """
    folded: list[dict] = []
    for at, level, text in lines:
        shape = _shape(text)
        for back in (1, 2):
            if len(folded) >= back and folded[-back]["shape"] == shape:
                entry = folded[-back]
                entry.update(at=at, text=text, level=max(entry["level"], level))
                entry["count"] += 1
                if back == 2:
                    folded.append(folded.pop(-2))
                break
        else:
            folded.append({"at": at, "level": level, "text": text, "shape": shape, "count": 1})
    return folded


def recent_lines(
    since: float | None, thread: int | None = None, *, after_seq: int = 0
) -> list[tuple[float, int, str]]:
    """Log lines (time, level, text) since ``since`` from one thread, oldest first."""
    if _ring is None:
        return []
    found = []
    for entry in list(_ring.lines):
        if len(entry) == 5:
            seq, at, level, ident, message = entry
            if seq <= after_seq:
                continue
        else:
            at, level, ident, message = entry
        if since is not None and at < since:
            continue
        if thread is not None and ident != thread:
            continue
        text = plain(scrub(_clean(message)))
        if text:
            found.append((at, level, text))
    return found


def recent_log_entries(
    after_seq: int = 0, since: float | None = None, limit: int = 300
) -> list[tuple[int, float, int, str]]:
    """Log entries ``(seq, at, level, text)`` after ``after_seq``, oldest first."""
    if _ring is None:
        return []
    found: list[tuple[int, float, int, str]] = []
    for entry in list(_ring.lines):
        if len(entry) == 5:
            seq, at, level, _ident, message = entry
        else:
            continue
        if seq <= after_seq:
            continue
        if since is not None and at < since:
            continue
        text = plain(scrub(_clean(message)))
        if text:
            found.append((seq, at, level, text))
    return found[-limit:] if limit > 0 else found


def _task_name(task) -> str:
    return str(getattr(task, "_problem_task_name", "") or getattr(task, "name", "") or "")


@contextlib.contextmanager
def attribute_task(task, name: str):
    """Temporarily attribute steps, reads and problem records of ``task`` to ``name``."""
    if task is None or not name:
        yield
        return
    previous = getattr(task, "_problem_task_name", "")
    task._problem_task_name = str(name)
    try:
        yield
    finally:
        if previous:
            task._problem_task_name = previous
        else:
            try:
                delattr(task, "_problem_task_name")
            except AttributeError:
                task._problem_task_name = ""


# ------------------------------------------------------------- readings


def note_read(task, key, value, now: float | None = None) -> None:
    """A task's info_set: what one check read, kept for the 问题摘要.

    Every page check writes what it saw (the OCR text, a picture's score) to
    the task's info; the summary showed none of it, so a player's record
    said where it stopped but not what each way of checking read.
    """
    name = str(key or "")
    if not name or name in _NOT_READS or _current is None:
        return
    try:
        text = plain(scrub(str(value)))
    except Exception:
        reraise_if_stopping()
        return
    text = " ".join(text.split())[:READ_CHARS]
    if not text or text == "-":
        return
    now = time.time() if now is None else now
    where = (threading.get_ident(), _task_name(task), name)
    with _lock:
        last = _reads.pop(where, None)  # re-inserted last: the oldest go first
        _reads[where] = (now, text)
        while len(_reads) > READS_KEPT:
            _reads.pop(next(iter(_reads)))
    # Every new value in the full log (a repeat of the same value is not).
    if last is None or last[1] != text:
        _whole_add(now, logging.INFO, f"读到 {name}：{text}")


def _readings(current: dict, task_name: str, until: float) -> list[dict]:
    """The last value of each check this task read just before ``until``, oldest first."""
    since = max(float(current.get("started") or 0), until - READ_WINDOW)
    thread = current.get("thread")
    with _lock:
        found = [
            {"at": at, "key": key, "text": text}
            for (ident, task, key), (at, text) in _reads.items()
            if ident == thread and task == task_name and since <= at <= until + 0.5
        ]
    found.sort(key=lambda entry: entry["at"])
    return found[-READ_LINES:]


def last_check(
    task, within: float = READ_WINDOW, now: float | None = None
) -> tuple[str, str] | None:
    """(check, what it read) of the last check this task made on this thread.

    Where a run really stopped (Leo 2026-11-09 「报告要写出真正卡在哪」): a
    player's 活动每日战斗 said only 「卡在「启动活动每日战斗」」, its task
    status, because no 当前阶段 was set yet; the check it was making when
    it stuck (「活动页 OCR」 and what it read) names the screen it waited for.
    """
    now = time.time() if now is None else now
    name = _task_name(task)
    thread = threading.get_ident()
    best = None
    with _lock:
        for (ident, task_name, key), (at, text) in _reads.items():
            if ident != thread or task_name != name or at < now - within:
                continue
            if best is None or at >= best[0]:
                best = (at, key, text)
    return None if best is None else (best[1], best[2])


def check_place(key: str) -> str:
    """「活动页 OCR」 -> 「活动页」: the screen or thing a check looks at."""
    text = re.sub(r"\s*(OCR|关键字|关键词|分数|亮度p95)$", "", str(key or "").strip(), flags=re.I)
    return text.strip() or str(key or "").strip()


def note_stuck(task, step: str = "", now: float | None = None) -> None:
    """The stuck watch fired: keep this very moment (frame, reads, step).

    The record used to be taken after the Esc and the trip home, so its
    frame, its 读到 and its 停在 showed 主页 (player v0.3.5 2026-11-09:
    读到 主页亮度p95, 停在 启动活动每日战斗).  The last frame already seen is
    used: a new look would raise the watch again.
    """
    note_give_up(task, _last_frame(getattr(task, "executor", None)), now)
    step = plain(scrub(str(step or ""))).strip()[:READ_CHARS]
    with _lock:
        kept = _current.get("give_up") if _current is not None else None
        if kept is not None and kept.get("task") == _task_name(task):
            kept["stuck"] = True
            if step:
                kept["stage"] = step


# ------------------------------------------------------------- the screen


def environment(executor) -> dict:
    """Game window, screen and tool facts for the record (best effort)."""
    info: dict = {}
    try:
        from src.config import config

        info["version"] = str(config.get("version") or "")
    except Exception:
        reraise_if_stopping()
        info["version"] = ""
    try:
        from src.utils.game_size import current_size

        size = current_size(executor)
    except Exception:
        reraise_if_stopping()
        size = None
    if size:
        info["game_size"] = [int(size[0]), int(size[1])]
    manager = getattr(executor, "device_manager", None)
    window = getattr(manager, "hwnd_window", None)
    hwnd = int(getattr(window, "hwnd", 0) or 0)
    scaling = getattr(window, "scaling", None)
    if isinstance(scaling, (int, float)) and scaling > 0:
        info["scaling"] = round(float(scaling) * 100)
    if hwnd:
        info.update(_window_facts(hwnd))
        try:
            from src.capture.hdr_wgc import display_hdr_white

            hdr, _white, detail = display_hdr_white(hwnd)
            if "failed" not in detail and "no display" not in detail:
                info["hdr"] = bool(hdr)
        except Exception:
            reraise_if_stopping()
    try:
        from src.utils import fps_tools

        tools = fps_tools.running()
        if tools:
            info["fps_tools"] = tools
    except Exception:
        reraise_if_stopping()
    try:
        from src.utils import clone_desktop

        info["clone"] = bool(clone_desktop.in_clone())
    except Exception:
        reraise_if_stopping()
    try:
        from src.utils.ui_language import LANGUAGE_LABELS, language_mode

        mode = language_mode()
        if mode and mode != "auto":
            info["ui_language"] = LANGUAGE_LABELS.get(mode, mode)
    except Exception:
        reraise_if_stopping()
    return info


def _window_facts(hwnd: int) -> dict:
    """窗口化 / 无边框 / 全屏 and the monitor's size (Windows only)."""
    try:
        import win32api
        import win32con
        import win32gui
    except Exception:
        reraise_if_stopping()
        return {}
    facts: dict = {}
    try:
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
        monitor = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
        left, top, right, bottom = win32api.GetMonitorInfo(monitor)["Monitor"]
        facts["monitor"] = [right - left, bottom - top]
        client = win32gui.GetClientRect(hwnd)
        width, height = client[2] - client[0], client[3] - client[1]
        if style & win32con.WS_CAPTION:
            facts["window_mode"] = "窗口化"
        elif (width, height) == (right - left, bottom - top):
            facts["window_mode"] = "全屏"
        else:
            facts["window_mode"] = "无边框"
    except Exception:
        reraise_if_stopping()
    return facts


def _last_frame(executor):
    """The last game frame the tool saw, without waiting for a new one."""
    frame = getattr(executor, "_frame", None)
    if frame is not None:
        return frame
    try:
        method = getattr(getattr(executor, "device_manager", None), "capture_method", None)
        return method.get_frame() if method is not None else None
    except Exception:
        reraise_if_stopping()
        return None


_WATCH_MARKER = "_bd2_problem_report_frames"


def _watch_frames() -> None:
    """Every frame a task waits for also goes to note_frame (once)."""
    try:
        from ok.task.TaskExecutor import TaskExecutor
    except Exception:
        reraise_if_stopping()
        return
    original = TaskExecutor.next_frame
    if getattr(original, _WATCH_MARKER, False):
        return

    @wraps(original)
    def next_frame_noted(self, *args, **kwargs):
        frame = original(self, *args, **kwargs)
        if frame is not None and _current is not None:
            note_frame(frame)
        return frame

    setattr(next_frame_noted, _WATCH_MARKER, True)
    TaskExecutor.next_frame = next_frame_noted


def note_frame(frame, now: float | None = None) -> None:
    """Keep a small copy of a frame of the running record, one per BEFORE_GAP."""
    if _current is None:
        return
    now = time.time() if now is None else now
    if _before and now - _before[-1][0] < BEFORE_GAP:
        return
    try:
        import cv2

        height, width = frame.shape[:2]
        if width <= 0 or height <= 0:
            return
        if width > BEFORE_WIDTH:
            small = cv2.resize(
                frame, (BEFORE_WIDTH, max(1, round(height * BEFORE_WIDTH / width))),
                interpolation=cv2.INTER_AREA,
            )
        else:
            small = frame.copy()
        if small.ndim == 3 and small.shape[2] == 4:
            small = cv2.cvtColor(small, cv2.COLOR_BGRA2BGR)
    except Exception:
        reraise_if_stopping()
        return  # a copy that fails must never break the run
    with _lock:
        if _current is not None:
            _before.append((now, small))


def note_give_up(task, frame, now: float | None = None) -> None:
    """A task gave up a step (``_save_flow_diagnostic``): keep that screen.

    The problem itself is noted after the task went home, so its frame
    showed the home page (a player's 圣石洞穴 问题摘要, 2026-10-10).  If this
    task's run fails, the record shows this screen and the seconds before it.
    """
    if _current is None or frame is None:
        return
    now = time.time() if now is None else now
    try:
        import cv2

        height, width = frame.shape[:2]
        if width > FRAME_WIDTH:  # what _save_frame keeps anyway
            kept = cv2.resize(
                frame, (FRAME_WIDTH, round(height * FRAME_WIDTH / width)),
                interpolation=cv2.INTER_AREA,
            )
        else:
            kept = frame.copy()
    except Exception:
        reraise_if_stopping()
        return  # a copy that fails must never break the run
    with _lock:
        current = _current
        if current is None or current.get("thread") != threading.get_ident():
            return  # another thread's task (a trigger) is not this run
        earlier = current.get("give_up") or {}
        stuck_stage = ""
        task_name = _task_name(task)
        if (
            earlier.get("stuck")
            and earlier.get("task") == task_name
            and now - float(earlier.get("at") or 0) <= STUCK_KEEP_SECONDS
        ):
            # The failure screenshot right after the stuck watch fired: the
            # step it stuck on stays the step (note_stuck).
            stuck_stage = str(earlier.get("stage") or "")
        current["give_up"] = {
            "at": now,
            "task": task_name,
            "frame": kept,
            "before": [(at, small) for at, small in _before if at <= now - BEFORE_SKIP],
            "logs": _logs(current, now, PROBLEM_LOG_LINES),
            "reads": _readings(current, task_name, now),
            "steps": _steps(current, now),
            # Where it was then: after the trip home 当前阶段 may have moved on.
            "stage": stuck_stage or _stage(task),
            "stuck": bool(stuck_stage),
            # Not yet followed by the trip home (note_leaving_step).
            "recovered": False,
        }


def note_skip(task, frame, now: float | None = None) -> None:
    """A task skipped a part and went on (跑图 skips a card): keep that screen.

    The run's record was taken at its end, so a skipped card showed a later
    card's last screen and lines (player v0.2.11 2026-10-23: 第11章 回主城失败
    under 第14章's frame).  Only the first skip of a run is kept; a give-up
    noted later (note_give_up) still wins.
    """
    if _current is None or frame is None:
        return
    now = time.time() if now is None else now
    try:
        import cv2

        height, width = frame.shape[:2]
        if width > FRAME_WIDTH:
            kept = cv2.resize(
                frame, (FRAME_WIDTH, round(height * FRAME_WIDTH / width)),
                interpolation=cv2.INTER_AREA,
            )
        else:
            kept = frame.copy()
    except Exception:
        reraise_if_stopping()
        return  # a copy that fails must never break the run
    with _lock:
        current = _current
        if current is None or current.get("thread") != threading.get_ident():
            return
        if current.get("skip") is not None:
            return
        task_name = _task_name(task)
        current["skip"] = {
            "at": now,
            "task": task_name,
            "frame": kept,
            "before": [(at, small) for at, small in _before if at <= now - BEFORE_SKIP],
            "logs": _logs(current, now, PROBLEM_LOG_LINES),
            "reads": _readings(current, task_name, now),
            "steps": _steps(current, now),
        }


def forget_skip() -> None:
    """The skipped part is tried again: its own outcome is what counts."""
    with _lock:
        if _current is not None and _current.get("thread") == threading.get_ident():
            _current.pop("skip", None)


def note_leaving_step(task, frame, now: float | None = None) -> None:
    """The task starts going home from a screen that is not home: keep it.

    Most failures go home first and say why after (a 认不准就不按 retry from
    主城, a task's own return), so the record's frame and the seconds before
    it showed the way home, not the step that failed (下一批 #2, the gap
    #142 left).  A give-up just noted for this task keeps its own frame:
    this trip home is its recovery.  Dropped again once the task goes on to
    another step (note_stage).
    """
    if _current is None or frame is None:
        return
    with _lock:  # re-entrant: note_give_up takes it too
        current = _current
        if current is None or current.get("thread") != threading.get_ident():
            return
        kept = current.get("give_up")
        if not (
            kept is not None
            and kept.get("task") == _task_name(task)
            and not kept.get("recovered")
        ):
            note_give_up(task, frame, now)
            kept = current.get("give_up")
        if kept is not None:
            kept["recovered"] = True


def note_stage(task, value=None, now: float | None = None) -> None:
    """The task set a new 当前阶段: a trip home before it is not where it stops.

    The step also goes on the run's trail (``steps``), so a record shows how
    the run got where it stopped, not only its last step.
    """
    if _current is None:
        return
    now = time.time() if now is None else now
    name = _task_name(task)
    step = ""
    if value is not None:
        step = plain(scrub(str(value))).strip()
        if name and step.startswith(name):
            step = step[len(name):].lstrip("：: ")
        step = " ".join(step.split()).rstrip("。.")[:READ_CHARS]
    with _lock:
        current = _current
        if current is None or current.get("thread") != threading.get_ident():
            return
        steps = current.get("steps")
        if step and step != "-" and steps is not None:
            if not steps or steps[-1]["task"] != name or steps[-1]["text"] != step:
                steps.append({"at": now, "task": name, "text": step})
                _whole_add(now, logging.INFO, f"步骤 {name}：{step}")
                unified_log.emit(step, source=name or current["label"], category="vision",
                                 run_id=current.get("run_id", ""), at=now)
        kept = current.get("give_up")
        if (
            kept is not None
            and kept.get("recovered")
            and kept.get("task") == name
        ):
            current.pop("give_up", None)


# ------------------------------------------------------------------ files


def set_root(path: str | None) -> None:
    """Keep the records somewhere else (tests); None restores the default."""
    global _root_override
    _root_override = path


def root() -> Path:
    if _root_override:
        return Path(_root_override)
    from src.utils import test_run

    if test_run.active():
        return test_run.scratch().joinpath(*ROOT)
    return Path(get_relative_path(*ROOT))


def _day_key(ts: float) -> str:
    from src.tasks.run_report import game_day_key

    return game_day_key(ts)


def _stamp(ts: float) -> str:
    moment = datetime.fromtimestamp(ts, tz=GAME_TZ)
    return moment.strftime("%H%M%S") + f"-{int(ts * 1000) % 1000:03d}"


def _save_frame(frame, ts: float, suffix: str = "", quality: int = 88) -> str:
    try:
        import cv2

        height, width = frame.shape[:2]
        if width > FRAME_WIDTH:
            frame = cv2.resize(
                frame, (FRAME_WIDTH, round(height * FRAME_WIDTH / width)),
                interpolation=cv2.INTER_AREA,
            )
        if frame.ndim == 3 and frame.shape[2] == 4:
            frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
        folder = root() / _day_key(ts)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{_stamp(ts)}{suffix}.jpg"
        if image_io.write(path, frame, [cv2.IMWRITE_JPEG_QUALITY, quality]):
            return path.name
    except Exception as exc:
        reraise_if_stopping()
        logger.error(f"problem report frame failed: {exc}")
    return ""


def _prune() -> None:
    try:
        days = sorted(p for p in root().iterdir() if p.is_dir())
    except OSError:
        return
    for old in days[:-KEEP_DAYS]:
        shutil.rmtree(old, ignore_errors=True)


def _write(record: dict, whole=(), *, external: bool = False) -> str | None:
    try:
        folder = root() / _day_key(record["finished"])
        folder.mkdir(parents=True, exist_ok=True)
        stamp = _stamp(record["finished"])
        if external:
            stamp = f"{stamp}-{uuid4().hex}"
        path = folder / f"{stamp}.json"
        text = full_log_text(whole) if whole else ""
        if text or external:
            log = path.with_suffix(".log") if external else path.with_name(f"{path.stem}-log.txt")
            log.write_text(text + "\n", encoding="utf-8")
            record["log_file"] = log.name
            if external:
                record["full_log"] = log.name
        write_text_atomic(path, json.dumps(record, ensure_ascii=False, indent=1))
        _prune()
        return str(path)
    except Exception as exc:
        reraise_if_stopping()
        logger.error(f"save problem report failed: {exc}")
        return None


def record_external_run(
    label: str,
    ended: str,
    *,
    reason: str = "",
    logs: Sequence[tuple[float, int, str]] = (),
    steps: Sequence[tuple[float, str]] = (),
    reads: Sequence[tuple[float, str, str]] = (),
    started: float | None = None,
    finished: float | None = None,
) -> Path | None:
    """Save a diagnostic record supplied independently of the current visual task."""
    finished = time.time() if finished is None else finished
    started = finished if started is None else started
    label = plain(scrub(label))
    reason = plain(scrub(reason))[:NOTE_CHARS]
    env = environment(_live_executor())
    whole = [(at, level, scrub(text)) for at, level, text in logs[-FULL_LOG_LINES:]]
    step_rows = [
        {"at": at, "task": label, "text": plain(scrub(text))[:READ_CHARS]}
        for at, text in steps[-STEP_LINES:]
    ]
    read_rows = [
        {"at": at, "key": plain(scrub(key)), "text": plain(scrub(text))[:READ_CHARS]}
        for at, key, text in reads[-READ_LINES:]
    ]
    clean_logs = [(at, level, plain(_clean(text))) for at, level, text in whole]
    log_rows = [
        {
            "at": item["at"],
            "level": item["level"],
            "text": item["text"][:NOTE_CHARS],
            "count": item["count"],
        }
        for item in fold([line for line in clean_logs if line[2]])[-PROBLEM_LOG_LINES:]
    ]
    problem = None
    if ended in (*PROBLEM_ENDS, SETUP):
        problem = {
            "at": finished, "how": {STOPPED: "stop", ERROR: "error"}.get(ended, "fail"),
            "task": label, "stage": step_rows[-1]["text"] if step_rows else "",
            "note": reason, "env": env, "steps": step_rows, "reads": read_rows, "logs": log_rows,
        }
    record = {
        "version": 1, "label": label, "ended": ended, "started": started, "finished": finished,
        "env": env, "problem": problem, "steps": step_rows, "reads": read_rows, "logs": log_rows,
    }
    saved = _write(record, whole, external=True)
    return Path(saved) if saved else None


# The same problem again within this many seconds updates the last record
# instead of adding one (a task the tool retries must not fill the page).
REPEAT_SECONDS = 120
_last_written: dict = {}
# Leo's first 4K test build (10-09) saved 自动登录游戏's every-second checks.
OLD_TRIGGER_LABELS = {"自动登录游戏"}


def _repeat_key(record: dict) -> tuple:
    problem = record.get("problem") or {}
    return (record.get("label"), record.get("ended"), problem.get("task"), problem.get("stage"))


def _save(record: dict, whole=()) -> str | None:
    """Write the record, or fold it into the last one when it is a quick repeat."""
    with _lock:
        last = dict(_last_written)
    key = _repeat_key(record)
    path = last.get("path")
    if (
        path
        and last.get("key") == key
        and 0 <= float(record["finished"]) - float(last.get("finished") or 0) <= REPEAT_SECONDS
    ):
        try:
            earlier = json.loads(Path(path).read_text(encoding="utf-8"))
            earlier["repeats"] = int(earlier.get("repeats") or 1) + 1
            earlier["finished"] = record["finished"]
            write_text_atomic(
                Path(path), json.dumps(earlier, ensure_ascii=False, indent=1)
            )
            for name in _frame_files(record):
                (Path(path).parent / name).unlink(missing_ok=True)
            with _lock:
                _last_written["finished"] = record["finished"]
            return path
        except (OSError, ValueError):
            pass  # the earlier file is gone: write a new one
    saved = _write(record, whole)
    with _lock:
        _last_written.clear()
        if saved:
            _last_written.update(key=key, path=saved, finished=record["finished"])
    return saved


def _frame_files(record: dict) -> list[str]:
    """The image files a record's problem saved (its frame and the ones before)."""
    problem = record.get("problem") or {}
    names = [problem.get("frame")]
    names += [item.get("file") for item in problem.get("before") or [] if isinstance(item, dict)]
    return [str(name) for name in names if name]


def is_trigger(task) -> bool:
    """A task the executor runs by itself every second (自动登录游戏), not one
    the player started: it keeps no record."""
    try:
        from ok import TriggerTask

        if isinstance(task, TriggerTask):
            return True
    except ImportError:
        pass
    if getattr(type(task), "runs_by_itself", False):
        return True
    executor = getattr(task, "executor", None)
    return any(other is task for other in (getattr(executor, "trigger_tasks", None) or []))


def records(limit: int = 60) -> list[dict]:
    """Saved records, newest first; each has ``path`` and, if any, ``frame_path``."""
    found = []
    try:
        files = sorted(root().glob("*/*.json"), reverse=True)
    except OSError:
        return []
    for path in files[: limit * 2]:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict) or not record.get("finished"):
            continue
        if record.get("label") in OLD_TRIGGER_LABELS:
            continue  # written by the first test build; not a run anyone started
        record["path"] = str(path)
        problem = record.get("problem") or {}
        frame = problem.get("frame")
        if frame:
            record["frame_path"] = str(path.parent / frame)
        if record.get("log_file"):
            record["log_path"] = str(path.parent / record["log_file"])
        before = [
            {"at": item.get("at"), "path": str(path.parent / item["file"])}
            for item in problem.get("before") or []
            if isinstance(item, dict) and item.get("file")
        ]
        if before:
            record["before_paths"] = before
        found.append(record)
    found.sort(key=lambda r: r.get("finished") or 0, reverse=True)
    return found[:limit]


def find(label: str | None, finished: float | None) -> dict | None:
    """The record of the run that ended at ``finished`` (a batch summary)."""
    if not finished:
        return None
    for record in records(20):
        if abs(float(record.get("finished") or 0) - float(finished)) <= 5 and (
            not label or record.get("label") == label
        ):
            return record
    return None


def delete_record(path: str | Path) -> bool:
    """Delete one saved problem record and its sibling log/screenshot files."""
    if not path:
        return False
    try:
        base = root().resolve()
        target = Path(path).resolve()
    except OSError:
        return False
    if target == base or not target.is_relative_to(base) or target.suffix.lower() != ".json":
        return False
    if not target.is_file():
        return False

    siblings: set[Path] = set()
    try:
        record = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(record, dict):
            if record.get("log_file"):
                siblings.add(target.parent / str(record["log_file"]))
            for name in _frame_files(record):
                siblings.add(target.parent / name)
    except (OSError, ValueError):
        pass

    stem = target.stem
    siblings.add(target.parent / f"{stem}-log.txt")
    siblings.add(target.parent / f"{stem}.jpg")
    for pattern_file in target.parent.glob(f"{stem}-b*.jpg"):
        siblings.add(pattern_file)

    for file_path in siblings:
        try:
            resolved = file_path.resolve()
            if resolved.is_relative_to(base) and resolved.is_file():
                resolved.unlink(missing_ok=True)
        except OSError:
            continue

    try:
        target.unlink(missing_ok=True)
    except OSError:
        return False

    if target.parent != base:
        try:
            if not any(target.parent.iterdir()):
                target.parent.rmdir()
        except OSError:
            pass

    with _lock:
        last_path = _last_written.get("path")
        if last_path:
            try:
                if Path(last_path).resolve() == target:
                    _last_written.clear()
            except OSError:
                if str(last_path) == str(path):
                    _last_written.clear()
    return True


def delete_all_records() -> int:
    """Delete all saved problem records and associated files under ``root()``."""
    base = root()
    if not base.exists():
        with _lock:
            _last_written.clear()
        return 0
    try:
        count = sum(1 for _ in base.glob("*/*.json"))
    except OSError:
        count = 0
    try:
        for entry in list(base.iterdir()):
            if entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                try:
                    entry.unlink(missing_ok=True)
                except OSError:
                    pass
    except OSError:
        pass
    with _lock:
        _last_written.clear()
    return count


# --------------------------------------------------------------- the run


def depth() -> int:
    return getattr(_depth, "value", 0)


class run_scope:
    """``with run_scope(task):`` around a task's run; the outermost one keeps a record.

    Only in the app (the log ring installed) and only for ``keep`` runs: a
    trigger task or a test double never writes one.
    """

    def __init__(self, task, keep: bool = True):
        self.task = task
        self.keep = keep
        self.outer = False
        # What the task's run returned (set by the caller), for a single run.
        self.result = None
        # How it ended when the caller knows better than the result (SETUP).
        self.ended = None

    def __enter__(self):
        self.outer = depth() == 0 and self.keep and _ring is not None
        _depth.value = depth() + 1
        if self.outer:
            _attach()
            begin(self.task)
        elif depth() > 1:
            _forget_give_up()  # the next task of a batch starts clean
        self.previous = getattr(_depth, "task", None)
        _depth.task = self.task
        return self

    def __exit__(self, kind, error, _trace):
        _depth.task = self.previous
        _depth.value = max(0, depth() - 1)
        if not self.outer:
            return False
        from ok.task.exceptions import FinishedException, TaskDisabledException

        if kind is not None and issubclass(kind, FinishedException):
            log_control(self.task, "运行结束")
            _drop()
            return False
        if isinstance(error, NetworkDelay):
            end(self.task, ABORTED, str(error))
        elif kind is not None and issubclass(kind, TaskDisabledException):
            end(self.task, STOPPED)
        elif kind is not None:
            end(self.task, ERROR, str(error or ""))
        else:
            end(self.task, self.ended, ok=self.result is not False)
        return False


def active_log_id() -> str:
    return (_current or {}).get("run_id", "")


def log_control(task, action: str) -> None:
    current = _current
    if current and current.get("run_id") and _task_name(task) == current["label"]:
        unified_log.emit(
            action, source=current["label"], category="vision", run_id=current["run_id"]
        )


def begin(task) -> None:
    global _current
    with _lock:
        _before.clear()
        _current = {
            "run_id": unified_log.new_run_id(),
            "start_seq": _ring._seq if _ring is not None else 0,
            "label": str(getattr(task, "name", "") or ""),
            "started": time.time(),
            "thread": threading.get_ident(),
            "problem": None,
            # Every log line of the run (the ring keeps only the last few hundred).
            "whole": deque(maxlen=FULL_LOG_LINES),
            # Every 当前阶段 of the run, oldest first.
            "steps": deque(maxlen=STEPS_KEPT),
        }
        current = _current
    unified_log.emit("开始执行", source=current["label"], category="vision",
                     run_id=current["run_id"], starts_run=True)


def forget_give_up() -> None:
    """The task starts over from 主页: an earlier give-up is not where it stopped."""
    _forget_give_up()


def _forget_give_up() -> None:
    with _lock:
        if _current is not None and _current.get("thread") == threading.get_ident():
            _current.pop("give_up", None)


def _drop() -> None:
    global _current
    with _lock:
        _current = None
        _before.clear()


def note_problem(task, how: str, note: str = "") -> None:
    """A task inside the run failed, threw or was stopped: keep that moment.

    Keep the first problem unless a network timeout terminates the entire run.
    """
    with _lock:
        current = _current
        if current is None or (current.get("problem") is not None and how != "network"):
            return
        try:
            current["problem"] = _capture(task, how, note, current)
        except Exception as exc:  # never let the record break a run
            reraise_if_stopping()
            logger.error(f"problem report note failed: {exc}")


def _stage(task) -> str:
    try:
        from src.tasks.BaseBD2Task import task_info_snapshot

        info = task_info_snapshot(task)
    except Exception:
        reraise_if_stopping()
        return ""
    name = _task_name(task)
    for key in ("当前阶段", "状态"):
        text = str(info.get(key) or "").strip()
        if text and text != "-":
            if name and text.startswith(name):
                text = text[len(name):].lstrip("：: ")
            return plain(text).rstrip("。.")[:60]
    return ""


def _capture(task, how: str, note: str, current: dict) -> dict:
    now = time.time()
    executor = getattr(task, "executor", None)
    name = _task_name(task)
    give_up = current.get("give_up") if how == "fail" else None
    if give_up is not None and give_up.get("task") != name:
        give_up = None
    if give_up is None and how == "fail":
        skip = current.get("skip")
        if skip is not None and skip.get("task") == name:
            give_up = skip
    problem = {
        "at": give_up["at"] if give_up is not None else now,
        "how": how,
        "task": name,
        "stage": (give_up or {}).get("stage") or _stage(task),
        "note": plain(scrub(note))[:NOTE_CHARS],
        "env": environment(executor),
        "logs": (give_up or {}).get("logs") or _logs(current, now, PROBLEM_LOG_LINES),
        "reads": (give_up or {}).get("reads") or _readings(current, name, now),
        "steps": (give_up or {}).get("steps") or _steps(current, now),
    }
    frame = give_up["frame"] if give_up is not None else _last_frame(executor)
    if frame is not None:
        problem["frame"] = _save_frame(frame, now)
    if how != "stop":  # the player pressed stop: they saw it themselves
        before = _save_before(now, give_up["before"] if give_up is not None else None)
        if before:
            problem["before"] = before
    return problem


def _save_before(now: float, frames: list | None = None) -> list[dict]:
    """The small frames of the seconds before ``now`` (or ``frames``), saved next to the record."""
    if frames is None:
        with _lock:
            frames = [(at, small) for at, small in _before if at <= now - BEFORE_SKIP]
    saved = []
    for index, (at, small) in enumerate(frames, start=1):
        name = _save_frame(small, now, suffix=f"-b{index}", quality=80)
        if name:
            saved.append({"at": at, "file": name})
    return saved


def _steps(current: dict, until: float) -> list[dict]:
    """The last steps of the run up to ``until``, oldest first."""
    with _lock:
        found = [dict(step) for step in current.get("steps") or () if step["at"] <= until + 0.5]
    return found[-STEP_LINES:]


def _logs(current: dict, until: float, count: int = LOG_LINES) -> list[dict]:
    lines = [
        line for line in recent_lines(
            current.get("started"), current.get("thread"), after_seq=current.get("start_seq", 0)
        )
        if line[0] <= until + 0.5
    ]
    folded = fold(lines)[-count:]
    return [
        {"at": entry["at"], "level": entry["level"], "text": entry["text"][:NOTE_CHARS],
         "count": entry["count"]}
        for entry in folded
    ]


def end(task, ended: str | None, error: str = "", ok: bool = True) -> dict | None:
    """Close the run's record and save it; ``ended`` None reads it from the run."""
    global _current
    with _lock:
        current = _current
        _current = None
    if current is None:
        return None
    try:
        return _end(task, current, ended, error, ok)
    except Exception as exc:  # never let the record break a run
        reraise_if_stopping()
        logger.error(f"problem report failed: {exc}")
        return None
    finally:
        with _lock:
            if _current is None:
                _before.clear()


def _end(task, current: dict, ended: str | None, error: str, ok: bool) -> dict:
    now = time.time()
    record = {
        "label": current["label"],
        "started": current["started"],
        "finished": now,
        "problem": current.get("problem"),
    }
    whole = list(current.get("whole") or ())
    report = None
    if getattr(task, "child_tasks", None):
        try:
            from src.tasks import run_report

            report = run_report.load(current["label"])
        except Exception:
            reraise_if_stopping()
            report = None
        if report and abs(float(report.get("finished") or 0) - now) > 30:
            report = None  # an older run's report
    if report:
        record["finished"] = float(report.get("finished") or now)
        rows = report.get("rows") or []
        record["counts"] = {
            state: sum(1 for row in rows if row.get("state") == state)
            for state in ("done", "skip", "fail")
        }
        ended = ended if ended in (STOPPED, ERROR) else report.get("ended") or ended
        if record["problem"] is None:
            row = _problem_row(rows)
            if row is not None and ended in PROBLEM_ENDS:
                record["problem"] = _capture(task, "fail", "", current)
                record["problem"]["task"] = str(row.get("name") or "")
                record["problem"]["note"] = plain(str(row.get("note") or ""))
        elif rows:
            row = next(
                (r for r in rows if r.get("name") == record["problem"].get("task")), None
            )
            if row is not None and row.get("note") and not record["problem"].get("note"):
                record["problem"]["note"] = plain(str(row["note"]))
    if ended is None:
        ended = DONE if ok else FAILED
    record["ended"] = ended
    result = ENDED_TEXT.get(ended, "运行结束")
    if error:
        result += "：" + plain(scrub(error))[:NOTE_CHARS]
    level = (
        logging.ERROR
        if ended == ERROR
        else logging.WARNING
        if ended in (FAILED, ABORTED, SETUP)
        else logging.INFO
    )
    unified_log.emit(result, source=current["label"], category="vision", level=level,
                     run_id=current.get("run_id", ""), at=now)
    if ended in PROBLEM_ENDS and record["problem"] is None:
        how = {STOPPED: "stop", ERROR: "error"}.get(ended, "fail")
        record["problem"] = _capture(task, how, error, current)
    if record["problem"] is None:
        # A run that went fine still keeps its screen facts and last lines
        # (「没失败但觉得不对劲」), without a frame.
        record["env"] = environment(getattr(task, "executor", None))
        record["logs"] = _logs(current, now)
    _save(record, whole)
    return record


def full_log_text(lines) -> str:
    """The run's log lines as text, one per line, with no account or user name."""
    out = []
    for at, level, message in lines:
        text = plain(_clean(scrub(message)))
        if not text:
            continue
        mark = "!" if level >= logging.WARNING else " "
        out.append(f"{datetime.fromtimestamp(at):%H:%M:%S}{mark} {text}")
    return "\n".join(out)


def _problem_row(rows: list[dict]) -> dict | None:
    for row in rows:
        if row.get("state") == "fail":
            return row
    for row in rows:
        if row.get("started") and str(row.get("note") or "").startswith("手动停止"):
            return row
    return None


def env_of(record: dict) -> dict:
    problem = record.get("problem") or {}
    return problem.get("env") or record.get("env") or {}


def reads_of(record: dict) -> list[dict]:
    """What each check read just before the problem (none for a run that went fine)."""
    return list((record.get("problem") or {}).get("reads") or record.get("reads") or [])


def steps_of(record: dict) -> list[dict]:
    """The steps the run went through before the problem, oldest first."""
    return list((record.get("problem") or {}).get("steps") or record.get("steps") or [])


def logs_of(record: dict) -> list[dict]:
    problem = record.get("problem") or {}
    return problem.get("logs") or record.get("logs") or []
