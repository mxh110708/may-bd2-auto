"""按工具账号保存搓粉清单、一次性启动授权和批次结果。

等级消耗取自 BD2DB 粉末计算器。金币为估算值，粉末以结果页优先。
"""

from __future__ import annotations

import json
import re
from copy import deepcopy
from dataclasses import dataclass, field
from math import isfinite
from pathlib import Path
from time import time
from uuid import uuid4

from src.compat.safe_json import read_text_retrying, write_text_atomic
from src.tasks.task_config import TaskConfig, _writer_lock, read_settings
from src.utils import accounts
from src.utils.ocr_utils import normalize_ocr_text

ICON_DIR = Path(__file__).resolve().parents[2] / "assets" / "ui" / "n_gear"
PROGRESS_FILE = Path("configs") / "powder_progress.json"

PLAN_KEY = "搓粉清单"
START_TIMEOUT = 15 * 60  # 允许分身启动和等待登录，无法用旧记录再次启动。

MIN_LEVEL, MAX_LEVEL, DEFAULT_LEVEL = 1, 9, 5
MIN_COUNT, MAX_COUNT, DEFAULT_COUNT = 1, 99_999, 1_000

# Average gold for one N item to reach +0 … +9, and the powder it gives.
GOLD = (0, 15, 35, 60, 93, 135, 203, 290, 402, 608)
POWDER = (3, 4, 5, 6, 7, 8, 9, 10, 11, 12)


@dataclass(frozen=True)
class Gear:
    id: str
    name: str
    needs: tuple[int, int, int]  # ore, ore, 天赋特效药 for one
    also: tuple[str, ...] = ()  # other names the game shows for it

    @property
    def icon(self) -> Path:
        return ICON_DIR / f"{self.id}.png"


GEARS = (
    Gear("sword", "佣兵剑", (3, 3, 3)),
    Gear("staff", "佣兵手杖", (3, 3, 3), ("佣兵杖",)),
    Gear("armor", "佣兵盔甲", (3, 3, 3)),
    Gear("robe", "佣兵长袍", (3, 3, 3)),
    # 繁中 calls it 傭兵頭盔 (2K clone, 2026-12-22).
    Gear("hat", "佣兵帽", (4, 4, 5), ("佣兵头盔", "佣兵帽子")),
    Gear("circlet", "佣兵环饰", (4, 4, 5), ("佣兵头环",)),
    Gear("ring", "佣兵戒指", (4, 4, 5)),
    Gear("necklace", "佣兵项链", (4, 4, 5)),
    Gear("gloves", "佣兵手套", (4, 4, 5)),
    Gear("bracelet", "佣兵手环", (4, 4, 5), ("佣兵手镯",)),
)
BY_ID = {gear.id: gear for gear in GEARS}


# ---------------------------------------------------------------- the plan


@dataclass(frozen=True)
class Order:
    gear: Gear
    level: int
    count: int


def _whole(value, low: int, high: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(low, min(high, number))


def level_of(row) -> int:
    row = row if isinstance(row, dict) else {}
    return _whole(row.get("level"), MIN_LEVEL, MAX_LEVEL, DEFAULT_LEVEL)


def count_of(row) -> int:
    row = row if isinstance(row, dict) else {}
    return _whole(row.get("count"), MIN_COUNT, MAX_COUNT, DEFAULT_COUNT)


def _valid(row) -> bool:
    return (
        isinstance(row, dict)
        and type(row.get("on")) is bool
        and type(row.get("level")) is int
        and MIN_LEVEL <= row["level"] <= MAX_LEVEL
        and type(row.get("count")) is int
        and MIN_COUNT <= row["count"] <= MAX_COUNT
    )


def _valid_plan(rows) -> bool:
    return isinstance(rows, dict) and all(key in BY_ID and _valid(row) for key, row in rows.items())


def orders(plan) -> list[Order]:
    """执行时不沿用显示用的默认等级或数量，损坏的数据不能授权制作。"""
    if not _valid_plan(plan):
        return []
    return [
        Order(gear, plan[gear.id]["level"], plan[gear.id]["count"])
        for gear in GEARS
        if gear.id in plan and plan[gear.id]["on"]
    ]


def _available(task, account: str) -> bool:
    config = getattr(task, "config", None)
    return (
        config is not None
        and not getattr(config, "read_only_reason", "")
        and not getattr(config, "clone_reload_failed", False)
        and not accounts.unreadable()
        and accounts.current_id() == account
    )


def load(task) -> dict | None:
    """主账号使用 TaskConfig，其他账号使用独立文件，读取失败不回退到主账号。"""
    account = accounts.current_id()
    if not _available(task, account):
        return None
    try:
        if account == accounts.FIRST_ID:
            config = task.config
            if isinstance(config, TaskConfig):
                disk = read_settings(Path(config.config_file))
                if disk is None and config.get(PLAN_KEY):
                    return None
                disk_rows = (disk or {}).get(PLAN_KEY, {})
                if not _valid_plan(disk_rows) or disk_rows != config.get(PLAN_KEY, {}):
                    return None
        else:
            config = read_settings(accounts.path("PowderTask.json", account)) or {}
    except (OSError, ValueError):
        return None
    rows = config.get(PLAN_KEY, {})
    if not _valid_plan(rows):
        return None
    return deepcopy(rows) if _available(task, account) else None


def save(task, rows: dict, *, account: str, expected: dict | None) -> bool:
    """只保存页面读取之后未被其他桌面改过的同一账号清单。"""
    if expected is None or not _available(task, account) or not _valid_plan(rows):
        return False
    if account == accounts.FIRST_ID:
        if load(task) != expected or not _available(task, account):
            return False
        config = task.config
        if isinstance(config, TaskConfig) and not config.validate(PLAN_KEY, rows):
            return False
        config[PLAN_KEY] = deepcopy(rows)
        return _available(task, account) and load(task) == rows
    path = accounts.path("PowderTask.json", account)
    try:
        with _writer_lock(path.parent):
            latest = read_settings(path) or {}
            current = latest.get(PLAN_KEY, {})
            if not _valid_plan(current) or current != expected or not _available(task, account):
                return False
            latest[PLAN_KEY] = rows
            write_text_atomic(path, json.dumps(latest, ensure_ascii=False, indent=2))
    except (OSError, TypeError, ValueError):
        return False
    return True


def cost(rows, progress: "Progress | None" = None) -> dict:
    """What the whole list gives and takes (medicine = 天赋特效药); with
    ``progress``, what this round gave and took so far."""
    gold = medicine = powder = 0
    for order in rows:
        pieces = order.count if progress is None else progress.made(order.gear.id)
        gold += GOLD[order.level] * pieces
        medicine += order.gear.needs[2] * pieces
        powder += (
            POWDER[order.level] * pieces
            if progress is None
            else progress.row(order.gear.id)["powder"]
        )
    return {"gold": gold, "medicine": medicine, "powder": powder}


# ---------------------------------------------------------------- reading the game

_NAMES = str.maketrans("傭劍長頭環飾項鍊鐲", "佣剑长头环饰项链镯")


def gear_named(text: str) -> Gear | None:
    """配方名必须精确匹配，避免将只差一个字的手杖、手套和手环认错。"""
    name = normalize_ocr_text(text).translate(_NAMES).removeprefix("n")
    return next((gear for gear in GEARS if name in (gear.name, *gear.also)), None)


POWDER_PATTERN = re.compile(r"(?:精炼粉末|强化粉末|分解结果)[^\d]{0,3}(\d[\d,.]*)")


def powder_read(text: str) -> int | None:
    """「分解结果 15,200」 in the result dialog."""
    match = POWDER_PATTERN.search(
        normalize_ocr_text(text).translate(str.maketrans("煉強結", "炼强结"))
    )
    return int(re.sub(r"\D", "", match.group(1))) if match else None


# 不是次数：素材的「拥有/需要」，需要对不上配方就整组不用
STOCK_PATTERN = re.compile(r"(\d[\d,.]*)\s*/\s*(\d{1,3})(?!\d)")


def stock_read(text: str) -> tuple[tuple[int, int], ...]:
    """Every 「拥有/需要」 pair of the recipe page, left to right."""
    pairs = []
    for have, need in STOCK_PATTERN.findall(str(text).replace("／", "/")):
        have = re.sub(r"\D", "", have)
        if have and int(need) > 0:
            pairs.append((int(have), int(need)))
    return tuple(pairs)


def amount_read(text: str) -> int | None:
    """「292,067」 of the top right corner; None when anything else is there."""
    match = re.fullmatch(r"\D{0,2}(\d{1,3}(?:[,.]\d{3})+|\d+)", "".join(str(text).split()))
    return int(re.sub(r"\D", "", match.group(1))) if match else None


def craftable(stock) -> int | None:
    """How many the owned materials are enough for; None when not read."""
    return min((have // need for have, need in stock), default=None)


# ---------------------------------------------------------------- progress


class PendingBatch(ValueError):
    """上一批可能已消耗材料，必须核对后再主动开始新一轮。"""


def _as_asked(rows) -> list:
    return [[order.gear.id, order.level, order.count] for order in rows]


@dataclass
class Progress:
    """进度按轮记录。下一批提交前必须先原子写入 pending。"""

    done: dict = field(default_factory=dict)  # id -> {made, dismantled, powder}
    pending: dict | None = None  # {id, level, count, stock}
    cells: dict = field(default_factory=dict)  # id -> place in the N section
    asked: list = field(default_factory=list)  # this round's [id, level, count]
    updated: float = 0.0
    revision: str = ""
    armed: bool = False
    error: str = ""

    def begin(self, rows) -> None:
        """A new round for these orders: everything counted from 0."""
        self.done, self.pending, self.asked = {}, None, _as_asked(rows)

    def is_for(self, rows) -> bool:
        """Are these numbers what came of this very list?"""
        return bool(self.asked) and self.asked == _as_asked(rows)

    def row(self, gear_id: str) -> dict:
        row = self.done.get(gear_id)
        row = row if isinstance(row, dict) else {}
        return {key: _whole(row.get(key), 0, 10**9, 0) for key in ("made", "dismantled", "powder")}

    def made(self, gear_id: str) -> int:
        return self.row(gear_id)["made"]

    def left(self, order: Order) -> int:
        return max(0, order.count - self.made(order.gear.id))

    def add(self, gear_id: str, made: int, dismantled: int, powder: int) -> None:
        row = self.row(gear_id)
        self.done[gear_id] = {
            "made": row["made"] + made,
            "dismantled": row["dismantled"] + dismantled,
            "powder": row["powder"] + powder,
        }
        self.pending = None


def progress_path(account: str | None = None) -> Path:
    return Path(accounts.scoped(PROGRESS_FILE, account))


def load_progress(path: Path | None = None) -> Progress:
    path = path or progress_path()
    try:
        raw = json.loads(read_text_retrying(path))
        if not isinstance(raw, dict):
            raise ValueError
        progress = Progress(**raw)
        if (
            not isinstance(progress.done, dict)
            or not isinstance(progress.cells, dict)
            or not isinstance(progress.asked, list)
            or not isinstance(progress.revision, str)
            or not isinstance(progress.armed, bool)
            or any(
                not isinstance(row, list)
                or len(row) != 3
                or row[0] not in BY_ID
                or not _valid({"on": True, "level": row[1], "count": row[2]})
                for row in progress.asked
            )
            or not isfinite(progress.updated)
            or progress.error
            or any(
                k not in BY_ID or type(v) is not int or not 0 <= v < len(GEARS)
                for k, v in progress.cells.items()
            )
            or any(
                k not in BY_ID or not isinstance(v, dict) or progress.row(k) != v
                for k, v in progress.done.items()
            )
        ):
            raise ValueError
        pending = progress.pending
        if pending is not None and (
            not isinstance(pending, dict)
            or pending.get("id") not in BY_ID
            or not _valid({**pending, "on": True})
        ):
            raise ValueError
        return progress
    except FileNotFoundError:
        return Progress()
    except (OSError, ValueError, TypeError, OverflowError):
        return Progress(error="搓粉进度无法读取，请核对记录后再开始。")


def _write(progress: Progress, path: Path) -> None:
    updated, revision = time(), uuid4().hex
    data = dict(vars(progress), updated=updated, revision=revision)
    write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=1))
    progress.updated, progress.revision = updated, revision


def _check_account(account: str) -> None:
    if accounts.unreadable() or accounts.current_id() != account:
        raise ValueError("工具账号已变化或无法读取，已停止搓粉。")


def begin_round(
    rows: list[Order],
    *,
    account: str,
    replace_pending: bool = False,
    expected_progress: Progress | None = None,
) -> Progress:
    """仅由显式开始按钮调用。主桌面和分身可见同一份一次性授权。"""
    _check_account(account)
    if not rows or rows != orders(
        {row.gear.id: {"on": True, "level": row.level, "count": row.count} for row in rows}
    ):
        raise ValueError("请检查搓粉清单中的装备、等级和制作数量。")
    path = progress_path(account)
    with _writer_lock(path.parent):
        previous = load_progress(path)
        if previous.error:
            raise ValueError(previous.error)
        if expected_progress is not None and previous != expected_progress:
            raise ValueError("搓粉进度已更新，请刷新后再开始。")
        if previous.pending and (replace_pending is not True or expected_progress is None):
            raise PendingBatch("上一批制作结果尚未确认，请先核对背包。")
        progress = Progress(cells=previous.cells, armed=True)
        progress.begin(rows)
        _check_account(account)
        _write(progress, path)
        return progress


def cancel_round(progress: Progress, previous: Progress, *, account: str) -> bool:
    """入队失败时恢复原有进度，不能覆盖已经启动或被另一进程修改的记录。"""
    if not str(account).isdigit() or previous.error or not progress.revision:
        return False
    path = progress_path(account)
    try:
        with _writer_lock(path.parent):
            current = load_progress(path)
            if not current.armed or current.revision != progress.revision:
                return False
            restored = deepcopy(previous)
            restored.armed = False
            _write(restored, path)
    except (OSError, ValueError):
        return False
    return True


def claim_round(rows: list[Order], *, account: str) -> Progress:
    """进入任务时先消费授权，重复入队、卡屏重试和陈旧请求均不能重新制作。"""
    _check_account(account)
    path = progress_path(account)
    with _writer_lock(path.parent):
        progress = load_progress(path)
        if (
            progress.error
            or not progress.armed
            or not progress.revision
            or not progress.is_for(rows)
            or progress.pending
            or progress.done
            or not 0 <= time() - progress.updated <= START_TIMEOUT
        ):
            raise ValueError(progress.error or "本轮搓粉未获授权或清单已变化，请重新开始。")
        _check_account(account)
        progress.armed = False
        _write(progress, path)
        return progress


def save_progress(progress: Progress, *, account: str) -> None:
    """批次进度采用版本校验，不能覆盖另一个进程已写入的新一轮。"""
    _check_account(account)
    path = progress_path(account)
    with _writer_lock(path.parent):
        current = load_progress(path)
        if current.error or not current.revision or current.revision != progress.revision:
            raise ValueError("搓粉进度已变化或无法读取，请核对背包。")
        _check_account(account)
        _write(progress, path)
