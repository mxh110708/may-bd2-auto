"""魂之盘的重置和兑换授权只对当前工具账号生效。"""

from __future__ import annotations

import json

from src.compat.safe_json import write_text_atomic
from src.tasks.task_config import TaskConfig, _different, _writer_lock, read_settings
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
    return save_changes(task, {key: value}, account=accounts.current_id(), expected=load(task))


def save_changes(task, edits: dict, *, account: str, expected: dict | None) -> bool:
    """在同一次写入中切换棋盘并撤销重置授权。仅合并其他进程对独立字段的更改。"""
    from src.tasks.SoulWagerTask import SoulWagerTask

    if (
        task is None
        or expected is None
        or accounts.unreadable()
        or accounts.current_id() != account
    ):
        return False
    checked = set(edits)
    coupled = SoulWagerTask.config_class.coupled_keys
    if checked & coupled:
        checked.update(coupled)

    def unchanged(config):
        return all(not _different(config.get(k), expected.get(k)) for k in checked)

    if account == accounts.FIRST_ID:
        config = load(task)
        if config is None or accounts.current_id() != account or not unchanged(config):
            return False
        if isinstance(config, TaskConfig):
            if not all(config.validate(k, v) for k, v in edits.items()):
                return False
            dict.update(config, edits)
            config.save_file()
        else:
            config.update(edits)
        return not getattr(config, "read_only_reason", "") and all(
            not _different(config.get(k), v) for k, v in edits.items()
        )
    path = accounts.path("SoulWagerTask.json", account)
    try:
        with _writer_lock(path.parent):
            latest = read_settings(path)
            if latest is None and expected:
                return False
            config = latest or {}
            if not unchanged(config) or accounts.unreadable() or accounts.current_id() != account:
                return False
            config.update(edits)
            write_text_atomic(path, json.dumps(config, ensure_ascii=False, indent=2))
    except (OSError, ValueError, TypeError):
        return False
    return True
