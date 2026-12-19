"""Task settings only. Reports and other JSON files can have non-object roots."""

from __future__ import annotations

import json
import logging
import math
import os
import time
from collections import ChainMap
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

import ok.util.config as framework
from ok.util.config import Config
from ok.util.file import get_relative_path

from src.compat.safe_json import backup_corrupt, read_text_retrying

logger = logging.getLogger(__name__)


def seconds_or(value, default):
    if isinstance(value, bool):
        return default
    try:
        seconds = float(value)
    except (ValueError, TypeError, OverflowError):
        return default
    return seconds if math.isfinite(seconds) and seconds >= 0 else default


@contextmanager
def _writer_lock(folder: Path):
    """Serialize cooperating writers across desktop sessions, including first launch."""
    folder.mkdir(parents=True, exist_ok=True)
    # Keep a stable inode across replacements. Closing the handle releases the lock,
    # including when a process crashes. Never delete a lock another writer may use.
    with (folder / ".task-config.lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            def acquire():
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            def acquire():
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

        for attempt in range(11):
            try:
                acquire()
                break
            except OSError:
                if attempt == 10:
                    raise
                time.sleep(0.025)
        yield


def _different(left, right):
    # In JSON, false, 0 and 0.0 are distinct settings.
    return left is not right and (type(left) is not type(right) or left != right)


def _changed(left, right):
    if left is None or right is None:
        return left is not right
    return left.keys() != right.keys() or any(_different(left[k], right[k]) for k in left)


def read_settings(path: Path) -> dict | None:
    """Return None only for a missing file. A JSON null is an invalid root."""
    try:
        saved = json.loads(read_text_retrying(path))
    except FileNotFoundError:
        return None
    except ValueError:
        backup_corrupt(path)
        raise
    if not isinstance(saved, dict):
        raise ValueError("任务配置必须是 JSON 对象")
    return saved


def config_issue(config) -> str:
    if isinstance(config, ChainMap):
        config = config.maps[-1]
    return config.read_only_reason if isinstance(config, TaskConfig) else ""


class TaskConfig(Config):
    """Keep ok-script validation and persistence, but hydrate from one snapshot."""

    read_only_reason = ""
    coupled_keys = frozenset()
    disable_key = None

    def __init__(self, name, default, validator):
        # Config.__init__ resets both missing files and JSON null to defaults
        # before verify_config. Distinguish them here and never rewrite bad input.
        dict.__init__(self)
        self.default = default
        self.validator = validator
        self.config_file = get_relative_path(self.config_folder, f"{name}.json")
        try:
            current = read_settings(Path(self.config_file))
        except (OSError, ValueError):
            modified = self.verify_config(None, default)
        else:
            modified = self.verify_config(current or {}, default)
            if current is None:
                self._source = None
        if modified:
            self.save_file()
        if self.read_only_reason:
            logger.warning("%s：%s", name, self.read_only_reason)

    def verify_config(self, current, default_config):
        self.read_only_reason = ""
        if not isinstance(current, dict):
            self.read_only_reason = "任务配置无法读取或格式错误，已保留原文件，请修复后重试"
            super().verify_config({}, default_config)
            self.on_invalid_file()
            return False
        saved = current.copy()
        defaults = self.prepare(saved, default_config)
        modified = super().verify_config(saved, defaults)
        self._source = deepcopy(current)
        self._baseline = deepcopy(dict(self))
        return not self.read_only_reason and (modified or _changed(saved, current))

    def prepare(self, saved, defaults):
        """Normalize a private copy before the framework fills missing keys."""
        return defaults

    def on_invalid_file(self):
        """Subclasses can disable actions whose defaults would imply consent."""

    def save_file(self):
        if self.read_only_reason or getattr(self, "clone_reload_failed", False):
            return
        path = Path(self.config_file)
        try:
            with _writer_lock(path.parent):
                latest = read_settings(path)
                if _changed(latest, self._source):
                    if latest is None:
                        raise FileNotFoundError(path)
                    if not self._merge_changes(latest):
                        return
                framework.write_json_file(self.config_file, self)
                self._source = self._baseline = deepcopy(dict(self))
        except (OSError, ValueError, TypeError) as exc:
            dict.clear(self)
            dict.update(self, deepcopy(self._baseline))
            self.read_only_reason = "配置保存失败，请检查文件后重新加载"
            logger.warning("%s：%s (%s)", path.name, self.read_only_reason, type(exc).__name__)

    def _merge_changes(self, latest):
        """Refresh stale settings. Reapply only independent edits to unchanged fields."""
        before = self._baseline
        edits = {k: v for k, v in self.items() if _different(before.get(k), v)}
        self.verify_config(latest, self.default)
        if self.read_only_reason:
            logger.warning("%s：%s", Path(self.config_file).name, self.read_only_reason)
            return False
        check = set(edits)
        # A request to turn paid use off remains safe even if the count changed.
        disabling = self.disable_key and edits == {self.disable_key: False}
        if check & self.coupled_keys and not disabling:
            check.update(self.coupled_keys)
        if any(_different(before.get(k), self.get(k)) for k in check):
            logger.warning(
                "%s：另一进程已更改相关配置，保留磁盘设置，请重新确认", Path(self.config_file).name
            )
            return False
        if not edits:
            return False
        dict.update(self, edits)
        return True
