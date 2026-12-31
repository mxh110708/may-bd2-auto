"""每个工具账号单独选择采集地点、时长和结束行为。"""

from __future__ import annotations

import json
from collections import ChainMap

from src.compat.safe_json import write_text_atomic
from src.tasks.task_config import _different, _writer_lock, read_settings
from src.utils import accounts

UNAVAILABLE = "无法读取当前账号的采集设置，请检查配置文件。"


def _primary(task):
    config = task.config
    return config.maps[-1] if isinstance(config, ChainMap) else config


def load(task) -> dict | None:
    from src.tasks.GatherTask import DEFAULTS

    if task is None or accounts.unreadable():
        return None
    account = accounts.current_id()
    config = _primary(task)
    if getattr(config, "clone_reload_failed", False) or getattr(config, "read_only_reason", ""):
        return None
    if account != accounts.FIRST_ID:
        try:
            saved = read_settings(accounts.path("GatherTask.json", account))
        except (ValueError, OSError):
            return None
        config = {**DEFAULTS, **(saved or {})}
    if accounts.unreadable() or accounts.current_id() != account:
        return None
    return config


def save(task, key, value, *, account: str, expected: dict | None) -> bool:
    from src.tasks.GatherTask import DEFAULTS

    if task is None or expected is None or account != accounts.current_id() or key not in DEFAULTS:
        return False

    def unchanged(config):
        return config is not None and not _different(
            config.get(key, DEFAULTS[key]), expected.get(key, DEFAULTS[key])
        )

    if account == accounts.FIRST_ID:
        config = load(task)
        if not unchanged(config) or account != accounts.current_id():
            return False
        config[key] = value
        return not getattr(config, "read_only_reason", "") and not _different(
            config.get(key), value
        )
    path = accounts.path("GatherTask.json", account)
    try:
        with _writer_lock(path.parent):
            latest = read_settings(path) or {}
            if not unchanged(latest) or accounts.unreadable() or accounts.current_id() != account:
                return False
            latest[key] = value
            write_text_atomic(path, json.dumps(latest, ensure_ascii=False, indent=2))
    except (OSError, ValueError, TypeError):
        return False
    return True
