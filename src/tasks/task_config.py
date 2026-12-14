"""Task settings only. Reports and other JSON files can have non-object roots."""

from __future__ import annotations

import json
import logging
import math
from collections import ChainMap
from pathlib import Path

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


def read_settings(path: Path) -> dict:
    """Only a missing file represents a fresh install."""
    try:
        saved = json.loads(read_text_retrying(path))
    except FileNotFoundError:
        return {}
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
            current = None
        if self.verify_config(current, default):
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
        # 0 == 0.0 and False == 0, but the JSON types must also be repaired.
        return not self.read_only_reason and (
            modified
            or saved != current
            or any(type(value) is not type(current[key]) for key, value in saved.items())
        )

    def prepare(self, saved, defaults):
        """Normalize a private copy before the framework fills missing keys."""
        return defaults

    def on_invalid_file(self):
        """Subclasses can disable actions whose defaults would imply consent."""

    def save_file(self):
        if not self.read_only_reason and not getattr(self, "clone_reload_failed", False):
            super().save_file()
