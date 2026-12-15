"""桌面分身日志协议。发布七列，兼容四至六列的历史快照。"""

import math
from typing import NamedTuple

from src.utils import unified_log


class _Message(NamedTuple):
    seq: int
    at: float
    level: int
    text: str
    label: str
    run_id: str
    starts_run: bool
    legacy_counter: bool


_log_cursors: dict[str, tuple[tuple, int]] = {}


def publish(category: str) -> list[list]:
    return [
        [entry.seq, entry.at, entry.level, entry.text, entry.source, entry.run_id, entry.starts_run]
        for entry in unified_log.entries(category=category, limit=500)
    ]


def raw_rows(status: dict):
    rows = status.get("logs")
    return rows if isinstance(rows, (list, tuple)) else ()


def _decode_log(entry) -> _Message | None:
    # Legacy rows omit the source, run ID or start marker. Keep their original width.
    if not isinstance(entry, (list, tuple)) or not 4 <= len(entry) <= 7:
        return None
    seq, at, level, text, *source = entry
    if not isinstance(text, str) or not text.strip():
        return None
    if any(not isinstance(field, str) for field in source[:2]):
        return None
    if len(source) == 3 and not isinstance(source[2], bool):
        return None
    if any(type(field) not in (int, str) for field in (seq, level)) or isinstance(at, bool):
        return None
    try:
        seq, at, level = int(seq), float(at), int(level)
    except (TypeError, ValueError, OverflowError):
        return None
    if seq <= 0 or not math.isfinite(at) or at < 0:
        return None
    run_id = source[1] if len(source) > 1 else ""
    return _Message(
        seq,
        at,
        level,
        text.strip(),
        (source and source[0]) or "未标注来源",
        run_id,
        bool(run_id and len(source) == 3 and source[2]),
        len(source) < 2,
    )


def relay(status: dict | None, category: str) -> int:
    if not status:
        return 0
    entries = [row for entry in raw_rows(status) if (row := _decode_log(entry))]
    if not entries:
        return 0
    entries.sort(key=lambda entry: entry.seq)
    identity = status.get("pid"), status.get("session")
    previous, last = _log_cursors.get(category, (identity, 0))
    if identity != previous:
        last = 0
    elif entries[-1].seq < last:
        if not entries[-1].legacy_counter:
            return 0  # Older snapshot of the same publisher, not a new run.
        last = 0  # Legacy publishers reset the counter on a new task.
    count = 0
    for row in entries:
        if row.seq <= last:
            continue
        last = row.seq
        if row.text.startswith(("info_set:", "DEBUG:")):
            continue
        unified_log.emit(
            row.text,
            source=f"{row.label} (分身)",
            level=row.level,
            category=category,
            at=row.at,
            run_id=row.run_id,
            starts_run=row.starts_run,
        )
        count += 1
    _log_cursors[category] = identity, last
    return count
