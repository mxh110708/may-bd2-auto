"""推剧情通关后的可选操作。未设置时沿用原流程，不自动切换到下一张卡带。"""

from __future__ import annotations

import json
from pathlib import Path

from ok.util.logger import Logger

logger = Logger.get_logger(__name__)

ROOT = Path(__file__).resolve().parents[3]
SETTINGS_FILE = ROOT / "configs" / "main_story.json"
STAY_KEY = "book_stay"
NEXT_KEY = "next_cartridge"


def _read() -> dict:
    try:
        saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


def _save(**values) -> None:
    from src.compat.safe_json import write_text_atomic

    saved = _read()
    saved.update(values)
    try:
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(SETTINGS_FILE, json.dumps(saved))
    except OSError as exc:
        logger.warning(f"main story: setting not saved ({exc})")


def book_stay() -> bool:
    """Press 「继续进行」 on a two-button book instead of going to the shelf."""
    return bool(_read().get(STAY_KEY, False))


def set_book_stay(on: bool) -> None:
    _save(**{STAY_KEY: bool(on)})


def next_cartridge() -> bool:
    """Go on with the next cartridge once all three difficulties are done."""
    return bool(_read().get(NEXT_KEY, False))


def set_next_cartridge(on: bool) -> None:
    _save(**{NEXT_KEY: bool(on)})
