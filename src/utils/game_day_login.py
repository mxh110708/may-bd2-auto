"""Whether the open game is still on yesterday's counts.

The game reads the day's counts when it logs in.  Left open over the 08:00
reset it goes on showing yesterday's: 2K 桌面分身, 2026-12-25, game open since
02:08: at 08:08 and 08:30 格鲁Talk still said 今日剩余相遇 0 and 快速狩猎 had
免费米饭 0/90 and 免费火把 0/120.  A new login turned them into 3, 90/90 and
120/120.  Every item then found 「nothing left to do」 and was counted as done.

The day counter of 主页's 付费商店 moves on by itself, so it proves nothing:
only the time of the login does.  That is the time of the game process, or a
later login from the title screen that the auto-login saw (``note_login``).
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from src.compat.safe_json import read_text_retrying, write_text_atomic
from src.utils import game_process

OLD_DAY_WHY = "游戏在早上 8 点前已启动，今日次数可能尚未刷新。请重新登录游戏后再试"

LOGIN_FILE = Path("configs") / "game_logins.json"
LOGINS_KEPT = 4  # 主桌面和分身使用不同的游戏进程
SAME_START_SECONDS = 2.0

_login: dict | None = None


def _kept_logins() -> list[dict]:
    try:
        entries = json.loads(read_text_retrying(LOGIN_FILE))
    except (OSError, ValueError):
        return []
    if not isinstance(entries, list):
        return []
    return [entry for entry in entries[-LOGINS_KEPT:] if isinstance(entry, dict)]


def _same_opening(entry: dict, pids: frozenset[int], started: float) -> bool:
    # Windows 会复用 PID，同时核对进程启动时间。
    try:
        return (
            entry.get("pids") == sorted(pids)
            and abs(entry["started"] - started) <= SAME_START_SECONDS
        )
    except (KeyError, TypeError, OverflowError):
        return False


def note_login(at: float | None = None) -> None:
    """The auto-login went in from the title screen at ``at`` (time.time())."""
    global _login
    opened = game_process.game_opened()
    if not opened or not opened[0] or opened[1] is None:
        return
    pids, started = opened
    _login = {
        "pids": sorted(pids),
        "started": started,
        "login": time.time() if at is None else float(at),
    }
    others = [entry for entry in _kept_logins() if not _same_opening(entry, pids, started)]
    try:
        LOGIN_FILE.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(LOGIN_FILE, json.dumps([*others, _login][-LOGINS_KEPT:]))
    except OSError:
        pass  # 文件不可写时，本次运行仍可使用内存记录。


def reset() -> None:
    global _login
    _login = None


def opening_on_old_day(now: float | None = None) -> tuple[frozenset[int], float] | None:
    """(the game's pids, today's 08:00) when the open game last logged in
    before today's 08:00; None when it did not, or when it cannot be told."""
    from src.tasks.run_history import day_start_ts

    opened = game_process.game_opened()
    if not opened or not opened[0] or opened[1] is None:
        return None
    pids, started = opened
    now = time.time() if now is None else now
    today = day_start_ts(now)
    if started >= today:
        return None

    def logged_in_today(record: dict) -> bool:
        logged_in = record.get("login")
        return (
            _same_opening(record, pids, started)
            and isinstance(logged_in, (int, float))
            and today <= logged_in <= now
        )

    if (_login and logged_in_today(_login)) or any(map(logged_in_today, _kept_logins())):
        return None
    return pids, today


def on_old_day(now: float | None = None) -> bool:
    return opening_on_old_day(now) is not None
