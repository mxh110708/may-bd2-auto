"""Native Simplified Chinese / English UI text lookup via ok-script's translator."""

from __future__ import annotations


def ui_text(text: str) -> str:
    """Translate a label via ok-script's active translator (Simplified Chinese fallback)."""
    try:
        from ok import og

        app = getattr(og, "app", None)
    except Exception:
        app = None
    translate = getattr(app, "tr", None)
    if translate is None:
        return text
    try:
        return translate(text)
    except Exception:
        return text
