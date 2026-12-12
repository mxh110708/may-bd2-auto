"""Suppress the capture warning when no visual task needs the game window."""

from __future__ import annotations

import logging
from functools import wraps

logger = logging.getLogger(__name__)
MINIMIZED_NOTIFICATION = "Paused because game window is minimized or out of screen!"


def should_suppress_minimized_warning(*, executor=None) -> bool:
    return getattr(executor, "current_task", None) is None


def _executor():
    from ok import og

    return getattr(og, "executor", None)


def install_minimized_guard(window, *, executor_getter=None) -> None:
    original = getattr(window, "show_notification", None)
    if not callable(original) or getattr(original, "_may_bd2_minimized_guard", False) is True:
        return
    executor_getter = executor_getter or _executor

    @wraps(original)
    def show_notification(message, *args, **kwargs):
        if message == MINIMIZED_NOTIFICATION:
            if should_suppress_minimized_warning(executor=executor_getter()):
                logger.debug("Suppressed the minimized game notification")
                return None
        return original(message, *args, **kwargs)

    show_notification._may_bd2_minimized_guard = True
    window.show_notification = show_notification
