"""Keep the tool's own files on a player's PC small (Leo 2026-10-05).

Run once at start.  What is already bounded elsewhere:
- logs/ok-script*.log: ok rotates at midnight and keeps 7 days;
- screenshots/: ok keeps 7 days (cleared above 300 MB); the 今日报表
  pictures under screenshots/run_report keep 7 game days, and so do the
  回报问题 records under screenshots/problem_report;
- configs/run_log.json keeps 7 game days.

What only grew, and is trimmed here:
- logs/crash-*.log: one file per start (almost always empty);
- logs/dependency_guard.log: appended on every start;
- probe_outputs/*.png: failure pictures named after the page, so new
  names (each event, each pass) added a 2-4 MB picture each.
"""

from __future__ import annotations

from collections.abc import Iterable
import time
from pathlib import Path

DAY = 86400
RETENTION_DAYS = 15
CRASH_KEEP = 10
GUARD_LOG_MAX_BYTES = 1024 * 1024
PROBE_KEEP_DAYS = 7
PROBE_MAX_BYTES = 150 * 1024 * 1024


def _files(folder: Path, pattern: str) -> list[Path]:
    try:
        return sorted(
            (path for path in folder.glob(pattern) if path.is_file()),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return []


def _remove(path: Path) -> int:
    try:
        size = path.stat().st_size
        path.unlink()
        return size
    except OSError:
        return 0


def trim_crash_logs(logs: Path, current: Path | None = None) -> int:
    """Empty crash logs of earlier starts go; of the rest the newest few stay."""
    freed = 0
    kept = 0
    for path in _files(logs, "crash-*.log"):
        if current is not None and path.resolve() == current.resolve():
            continue
        try:
            empty = path.stat().st_size == 0
        except OSError:
            continue
        if empty or kept >= CRASH_KEEP:
            freed += _remove(path)
        else:
            kept += 1
    return freed


def trim_guard_log(logs: Path) -> int:
    """Keep the last part of an over-long dependency_guard.log."""
    path = logs / "dependency_guard.log"
    try:
        size = path.stat().st_size
        if size <= GUARD_LOG_MAX_BYTES:
            return 0
        with open(path, "rb") as file:
            file.seek(size - GUARD_LOG_MAX_BYTES // 2)
            tail = file.read()
        path.write_bytes(tail)
        return size - len(tail)
    except OSError:
        return 0


def trim_probe_outputs(folder: Path, now: float | None = None) -> int:
    """Failure pictures older than a week go, then the oldest past the cap."""
    now = time.time() if now is None else now
    freed = 0
    total = 0
    for path in _files(folder, "*"):
        try:
            stat = path.stat()
        except OSError:
            continue
        if now - stat.st_mtime > PROBE_KEEP_DAYS * DAY or total + stat.st_size > PROBE_MAX_BYTES:
            freed += _remove(path)
        else:
            total += stat.st_size
    return freed


def trim_expired_files(
    folder: Path,
    *,
    max_age_days: int = RETENTION_DAYS,
    now: float | None = None,
    keep_paths: Iterable[Path] = (),
    keep_names: Iterable[str] = (),
) -> int:
    """Remove files older than ``max_age_days`` recursively and prune empty subdirs."""
    if not folder.is_dir():
        return 0
    now = time.time() if now is None else now
    cutoff = now - max_age_days * DAY
    keep_resolved: set[Path] = set()
    for item in keep_paths:
        if item is None:
            continue
        try:
            keep_resolved.add(Path(item).resolve())
        except OSError:
            pass
    keep_name_set = {name.lower() for name in keep_names}

    freed = 0
    try:
        entries = list(folder.rglob("*"))
    except OSError:
        return 0

    for path in entries:
        if not path.is_file():
            continue
        if path.name.lower() in keep_name_set:
            continue
        try:
            if path.resolve() in keep_resolved:
                continue
            stat = path.stat()
        except OSError:
            continue
        if stat.st_mtime < cutoff:
            freed += _remove(path)

    # Prune empty subdirectories deepest-first (never deleting ``folder`` itself).
    dirs = [path for path in entries if path.is_dir()]
    dirs.sort(key=lambda p: len(p.parts), reverse=True)
    for directory in dirs:
        try:
            if not any(directory.iterdir()):
                directory.rmdir()
        except OSError:
            pass
    return freed


def clean_up(
    root: Path | None = None,
    current_crash_log: Path | None = None,
    now: float | None = None,
) -> int:
    """Bytes freed; never raises (a failed clean-up must not stop the tool)."""
    root = Path.cwd() if root is None else root
    freed = 0
    try:
        logs_dir = root / "logs"
        freed += trim_crash_logs(logs_dir, current_crash_log)
        freed += trim_guard_log(logs_dir)
        freed += trim_probe_outputs(root / "probe_outputs", now=now)
        freed += trim_expired_files(
            logs_dir,
            max_age_days=RETENTION_DAYS,
            now=now,
            keep_paths=(current_crash_log,) if current_crash_log is not None else (),
            keep_names=("startup-error.log",),
        )
        freed += trim_expired_files(
            root / "screenshots",
            max_age_days=RETENTION_DAYS,
            now=now,
        )
    except Exception:
        pass
    return freed
