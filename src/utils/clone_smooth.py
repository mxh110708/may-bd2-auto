"""桌面分身连接前的流畅模式设置，不改动 Windows 的 RDP 策略。"""

from __future__ import annotations

import json
from pathlib import Path

from src.compat.safe_json import write_text_atomic
from src.utils import clone_desktop

SETTINGS_FILE = Path(__file__).resolve().parents[2] / "configs" / "clone_smooth.json"
SMOOTH_KEY = "smooth_view"
VIEWER_FLAG_NAME = "smooth-view.txt"


def enabled() -> bool:
    try:
        saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(saved, dict) and saved.get(SMOOTH_KEY) is True


def set_enabled(on: bool) -> None:
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(SETTINGS_FILE, json.dumps({SMOOTH_KEY: on is True}, indent=2) + "\n")
    sync_viewer()


def sync_viewer() -> None:
    """供窗口启动和手动重连时读取，关闭或配置损坏时清除旧标记。"""
    flag = clone_desktop.DATA_DIR / VIEWER_FLAG_NAME
    if enabled():
        flag.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(flag, "1")
    else:
        flag.unlink(missing_ok=True)
