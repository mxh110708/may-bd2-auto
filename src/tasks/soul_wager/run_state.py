"""The run under way, as this tool built it, and how its fights went.

The board on screen shows figures without names, so a run can only be gone on
with when its pieces are known from here.  Saved before and after every move:
a run stopped half way (the player's 停止, a crash) is picked up again, and one
the player started by hand is told apart and left alone.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path

from src.compat.safe_json import read_text_retrying, write_text_atomic
from src.tasks.soul_wager.board import Board, Piece
from src.tasks.soul_wager.teams import season
from src.utils import accounts

RUN_FILE = Path("configs") / "soul_wager_run.json"
FIGHTS_FILE = Path("configs") / "soul_wager_fights.json"
FIGHTS_KEPT = 60
# Which boards the game showed as cleared, for the page: one small file a season.
BOARDS_FILE = Path("configs") / "soul_wager_boards.json"

# What every run of this season starts with.
START_COINS = season()["start"]["coins"]
START = tuple(
    Piece(uid, item_id, at=(x, y))
    for uid, (item_id, x, y) in enumerate(season()["start"]["pieces"], start=1)
)


@dataclass
class Run:
    board: int
    stage: int = 1
    coins: int = START_COINS
    pieces: tuple[Piece, ...] = START
    tries: int = 5  # left; the lobby and every result say it anew
    capped: frozenset[int] = field(default_factory=frozenset)  # items at the costume's cap
    refreshes: int = 0  # of this stage's shop
    # What the coins read as when the board is left and entered again, where
    # that is not ``coins``: the game keeps a sale and an upgrade, but shows
    # the coins from before them until the next move (live 2026-12-26).
    shown: int | None = None
    # The run once the move under way is done.  Stopped in the middle of it,
    # the board on screen says which of the two the game has.
    then: Run | None = None

    def add(self, piece: Piece) -> None:
        uid = max(one.uid for one in self.pieces) + 1
        self.pieces = (*self.pieces, replace(piece, uid=uid))

    def remove(self, uid: int) -> None:
        self.pieces = tuple(one for one in self.pieces if one.uid != uid)

    def set_level(self, uid: int, level: int) -> None:
        self.pieces = tuple(
            replace(one, level=level) if one.uid == uid else one for one in self.pieces
        )

    def units(self) -> str:
        return "、".join(
            one.item.name + (f"+{one.level}" if one.level else "")
            for one in self.pieces
            if one.item.is_unit
        )


def save(run: Run, account_id: str | None = None) -> None:
    path = accounts.scoped(RUN_FILE, account_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = asdict(run)
    data["season"] = season()["season"]
    for one in (data, data["then"] or {}):
        # Found out again with one press: the costume may have been raised since.
        one.pop("capped", None)
    write_text_atomic(path, json.dumps(data, ensure_ascii=False))


def _read(data: dict) -> Run:
    pieces = tuple(
        Piece(**{**one, "at": None if one["at"] is None else tuple(one["at"])})
        for one in data["pieces"]
    )
    if (
        not pieces
        or any(
            piece.at is None
            or len(piece.at) != 2
            or not all(type(pos) is int for pos in piece.at)
            or type(piece.level) is not int
            or not 0 <= piece.level <= len(piece.item.upgrades)
            or type(piece.turns) is not int
            or type(piece.uid) is not int
            for piece in pieces
        )
        or len({piece.uid for piece in pieces}) != len(pieces)
    ):
        raise ValueError("存档中的棋子信息不完整")
    Board(pieces)  # raises when it is not a possible board
    run = Run(
        board=data["board"],
        stage=data["stage"],
        coins=data["coins"],
        pieces=pieces,
        tries=data["tries"],
        refreshes=data["refreshes"],
        shown=data.get("shown"),
        then=_read(data["then"]) if data.get("then") else None,
    )
    boards = list(season()["boards"].values())
    if (
        not all(
            type(value) is int
            for value in (run.board, run.stage, run.coins, run.tries, run.refreshes)
        )
        or not 1 <= run.board <= len(boards)
        or not 1 <= run.stage <= boards[run.board - 1]["stages"]
        or not 1 <= run.tries <= 5
        or run.coins < 0
        or run.refreshes < 0
        or run.shown is not None
        and (type(run.shown) is not int or run.shown < 0)
    ):
        raise ValueError("存档中的关卡进度或魂币无效")
    return run


def load(account_id: str | None = None) -> Run | None:
    try:
        data = json.loads(read_text_retrying(accounts.scoped(RUN_FILE, account_id)))
        if data["season"] != season()["season"]:
            return None
        then = data.get("then")
        if then and (
            then.get("then") or then["board"] != data["board"] or then["stage"] != data["stage"]
        ):
            return None
        return _read(data)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return None


def forget(account_id: str | None = None) -> None:
    accounts.scoped(RUN_FILE, account_id).unlink(missing_ok=True)


def boards_cleared(account_id: str | None = None) -> dict[int, bool]:
    """Board -> cleared, as the game last showed it this season; unseen boards are left out."""
    try:
        data = json.loads(read_text_retrying(accounts.scoped(BOARDS_FILE, account_id)))
        if data["season"] != season()["season"]:
            return {}
        return {int(board): done for board, done in data["boards"].items() if type(done) is bool}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def note_board(board: int, cleared: bool, account_id: str | None = None) -> None:
    known = boards_cleared(account_id)
    if known.get(board) is cleared:
        return
    known[board] = cleared
    path = accounts.scoped(BOARDS_FILE, account_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"season": season()["season"], "boards": {str(k): v for k, v in sorted(known.items())}}
    write_text_atomic(path, json.dumps(data, ensure_ascii=False))


def note_fight(run: Run, won: bool, tries: int, account_id: str | None = None) -> None:
    """Keep the last fights: what was fielded and how it ended."""
    path = accounts.scoped(FIGHTS_FILE, account_id)
    try:
        fights = json.loads(read_text_retrying(path))
        if not isinstance(fights, list):
            fights = []
    except (OSError, ValueError):
        fights = []
    fights.append(
        {
            "time": datetime.now().isoformat(timespec="seconds"),
            "season": season()["season"],
            "board": run.board,
            "stage": run.stage,
            "won": won,
            "tries": tries,
            "units": run.units(),
        }
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(fights[-FIGHTS_KEPT:], ensure_ascii=False, indent=1))
