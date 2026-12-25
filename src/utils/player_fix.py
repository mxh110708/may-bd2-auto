"""在问题摘要中优先显示需要玩家处理的提示。"""

from __future__ import annotations

PREFIX = "【需要你处理】"


def text(what: str, todo: str) -> str:
    """「【需要你处理】<what>。<todo>」: what is wrong, then what to do."""
    what = what.strip().rstrip("。.")
    todo = todo.strip()
    if todo and not todo.endswith(("。", "！", "？", "）")):
        todo += "。"
    return f"{PREFIX}{what}。{todo}"


def mark(line: str) -> str:
    """An existing whole message that already says the cause and what to do
    (「商店里的商品全是灰星…请在游戏里…」), marked as the player's part.
    Marking twice changes nothing."""
    line = str(line or "")
    return line if PREFIX in line else f"{PREFIX}{line}"


def is_fix(line: str) -> bool:
    """A marked line, also one a task put its own name in front of
    (「买：【需要你处理】…」)."""
    return PREFIX in str(line or "")


def strip(line: str) -> str:
    """The line as the player reads it (no marker)."""
    return str(line or "").replace(PREFIX, "", 1)
