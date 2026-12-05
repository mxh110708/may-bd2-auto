"""Game OCR text passthrough (Simplified Chinese and English only)."""

from __future__ import annotations

from pathlib import Path

TABLE_PATH = Path(__file__).resolve().parents[2] / "assets" / "game_text" / "zh_tw.json"
OCR_VARIANTS: dict[int, str] = {}


def table_words() -> dict[str, str]:
    return {}


def to_cn_words(text: str) -> str:
    return str(text or "")


def to_tool_text(text: object, traditional_client: bool | None = None) -> str:
    """Return OCR text directly for Simplified Chinese and English clients."""
    return str(text or "")


def note_boxes(boxes) -> None:
    """No-op: only Simplified Chinese and English clients are supported."""
    return None


def fix_boxes(boxes) -> None:
    """No-op: Simplified Chinese and English OCR text needs no Traditional rewriting."""
    return None
