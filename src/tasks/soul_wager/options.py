"""魂之盘的重置和兑换授权只对当前工具账号生效。"""

from __future__ import annotations

import json

from src.compat.safe_json import write_text_atomic
from src.tasks.task_config import read_settings
from src.utils import accounts

UNAVAILABLE = "无法读取当前账号的魂之盘设置，请检查配置文件后重新加载。"


def load(task) -> dict | None:
    """空字典表示新账号。读取失败时禁止沿用旧授权，也不覆盖损坏的文件。"""
    if task is None or accounts.unreadable():
        return None
    account = accounts.current_id()
    if account == accounts.FIRST_ID:
        config = task.config
        if getattr(config, "clone_reload_failed", False) or getattr(config, "read_only_reason", ""):
            return None
        return config
    try:
        return read_settings(accounts.path("SoulWagerTask.json", account)) or {}
    except (ValueError, OSError):
        return None


def save(task, key: str, value) -> bool:
    account = accounts.current_id()
    config = load(task)
    if config is None or accounts.current_id() != account or accounts.unreadable():
        return False
    config[key] = value
    if account == accounts.FIRST_ID:
        return not getattr(config, "read_only_reason", "") and config.get(key) == value
    path = accounts.path("SoulWagerTask.json", account)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(path, json.dumps(config, ensure_ascii=False, indent=2))
    except OSError:
        return False
    return True
