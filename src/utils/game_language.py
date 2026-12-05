"""Game client language state (Simplified Chinese and English only)."""

from __future__ import annotations

INFO_KEY = "游戏语言"
TRADITIONAL_LABEL = "繁体中文"


def looks_traditional(_text: object) -> bool:
    return False


def looks_simplified(text: object) -> bool:
    return bool(str(text or "").strip())


def traditional_home_labels(_text: object) -> int:
    return 0


def note_text(_text: object, now: float | None = None) -> bool:
    return False


def client_is_traditional() -> bool:
    return False


def seen_since(_started: float) -> bool:
    return False


def warn_after_failure(_task, _started: float, now: float | None = None) -> str:
    return ""


def reset() -> None:
    return None
