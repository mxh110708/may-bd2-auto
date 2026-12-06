"""Startup prompts shown once when first configuring the tool.

Currently only displays the game-version selection card when no client version
has been chosen yet.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QTimer

from src.ui.shell import data
from src.ui.shell.safe import guarded

RETRY_MS = 30_000


def _ready() -> bool:
    """Wait until no run is active and auto-run countdown is not in progress."""
    from src.ui.shell import autorun

    return not data.busy() and autorun.seconds_left() is None


def show_game_version_card(shell, on_done: Callable[[], None] = lambda: None) -> bool:
    """Show the game-version selection card when no version has been chosen."""
    from src.ui.shell import game_version_picker

    if not game_version_picker.needs_asking():
        return False
    window = getattr(shell, "window", None)
    return game_version_picker.ask(window, lambda _saved: on_done()) is not None


def schedule(shell, delay_ms: int = 2500) -> None:
    from src.compat.quiet_scheduled_open import scheduled

    if scheduled():
        return

    def check() -> None:
        if not _ready():
            QTimer.singleShot(RETRY_MS, guarded("new setting notice", check))
            return
        show_game_version_card(shell)

    QTimer.singleShot(delay_ms, guarded("new setting notice", check))
