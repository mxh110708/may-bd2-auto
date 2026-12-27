"""Who waits for the auto-login besides 一键日常/周常.

A single task sent to the 桌面分身 (回到主页, 自动钓鱼, ...) waits in
clone_flow for the login before it starts.  The auto-login only knew the
waiting 一键日常/周常, so for such a task it stopped looking after a minute
(「暂停识别」, nobody waits) and never went home itself: live 2K 桌面分身
2026-12-18 12:26-12:34, 回到主页 sat on 「等待自动登录完成」 over 主页
covered by the 登入活动 reward popup.

clone_flow registers a probe here; the auto-login asks it.  No state is kept
here, so nothing can stay stale: the probe reads the waiting job each time.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from src.utils.stop_exc import reraise_if_stopping


@dataclass(eq=False)
class Pending:
    """分身等待中的这一次启动，避免旧回调取消下一次同名任务。"""

    account: str
    failure: str = ""


_pending: Callable[[], Pending | None] | None = None

_probes: list[Callable[[], str]] = []


def register(probe: Callable[[], str], pending: Callable[[], Pending | None] | None = None) -> None:
    """``probe`` returns the name of a task waiting for the login, or ""."""
    global _pending
    if pending is not None:
        _pending = pending
    if probe not in _probes:
        _probes.append(probe)


def pending_job() -> Pending | None:
    return _pending() if _pending is not None else None


def waiting_task() -> str:
    """The name of a single task waiting for the login ("" when none)."""
    for probe in list(_probes):
        try:
            name = probe()
        except Exception:
            reraise_if_stopping()
            continue
        if name:
            return str(name)
    return ""
