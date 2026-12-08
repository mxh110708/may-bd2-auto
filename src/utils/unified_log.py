"""In-process log entries shared by visual tasks, plugins and the application."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

MAX_ENTRIES = 1500
_CATEGORIES = frozenset({"vision", "plugin", "system"})
_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class LogEntry:
    seq: int
    at: float
    level: int
    source: str
    category: str
    text: str


_lock = threading.Lock()
_buffer: deque[LogEntry] = deque(maxlen=MAX_ENTRIES)
_subscribers: dict[object, Callable[[LogEntry], None]] = {}
_seq = 0


def emit(
    text: str,
    *,
    level: int = logging.INFO,
    source: str = "系统",
    category: str = "system",
    at: float | None = None,
) -> LogEntry | None:
    global _seq
    text = text.strip()
    if not text:
        return None
    if category not in _CATEGORIES:
        raise ValueError(f"Unknown log category: {category}")
    with _lock:
        _seq += 1
        entry = LogEntry(_seq, time.time() if at is None else at, level, source, category, text)
        _buffer.append(entry)
        callbacks = tuple(_subscribers.values())
    for callback in callbacks:
        try:
            callback(entry)
        except Exception:
            _logger.debug("Unified log subscriber failed", exc_info=True)
    return entry


def entries(
    *, after_seq: int = 0, category: str | None = None, min_level: int = 0, limit: int = 500
) -> list[LogEntry]:
    """Return the latest matching entries, in sequence order."""
    if limit <= 0:
        return []
    with _lock:
        found = [
            entry for entry in _buffer
            if entry.seq > after_seq and entry.level >= min_level
            and (category is None or entry.category == category)
        ]
    return found[-limit:]


def clear() -> None:
    with _lock:
        _buffer.clear()


def subscribe(callback: Callable[[LogEntry], None]) -> Callable[[], None]:
    key = object()
    with _lock:
        _subscribers[key] = callback

    def unsubscribe() -> None:
        with _lock:
            _subscribers.pop(key, None)

    return unsubscribe
