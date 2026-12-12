"""Offline settings and the optional sidecar's JSONL client."""

from __future__ import annotations

import json
import logging
import math
import re
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future
from contextlib import suppress
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from src.compat.safe_json import write_text_atomic
from src.tasks import problem_report
from src.utils import game_size, plugin_manager, plugin_progress, portable_updater, unified_log

logger = logging.getLogger(__name__)

SOLVER_CANDIDATE_OPTIONS = (1000, 3000, 10000, 30000)
DEFAULT_WORKER_LIMIT = 3
DEFAULT_CHAPTER_CANDIDATES = (3000, 3000, 3000, 10000, 3000)
SOUL_START_BLOCKED = "当前已有日常/脚本任务正在运行，请先停止后再启动魂之盘"
task_start_lock = threading.Lock()
FEATURE_TITLES = {
    feature.key: feature.title
    for feature in plugin_manager.PLUGIN_CATALOG[plugin_manager.DOTNET_SIDECAR_ID].features
}
FEATURE_TITLES["practice"] = "天赋技能练习（扩展）"
_LOG_TITLES = {**FEATURE_TITLES, "territory.layout": "领地布局"}
_LAYOUT_START_COMMANDS = {
    "territory.layout.preview",
    "territory.layout.craft",
    "territory.layout.apply",
}
_START_COMMANDS = {
    "soul.start",
    "lastnight.read",
    "lastnight.optimize",
    "lastnight.save",
    "fishing.connect",
    "fishing.start",
    "territory.connect",
    "territory.start",
    "territorydefense.connect",
    "territorydefense.start",
    "practice.refresh",
    "practice.start",
    *_LAYOUT_START_COMMANDS,
}
_STATE_COMMANDS = {"state", "get_state"}
_STOP_COMMANDS = {"stop", "pause"}
_STATUS_TEXT = {
    "ready": "就绪", "idle": "空闲", "starting": "正在启动", "connecting": "正在连接游戏",
    "connected": "已连接游戏", "reconnecting": "正在重新连接游戏", "disconnected": "游戏连接已断开",
    "loading": "正在加载", "preparing": "正在准备", "entering": "正在进入关卡",
    "planning": "正在计算阵容", "applying": "正在应用方案", "refreshing": "正在刷新商店",
    "running": "正在运行", "battle": "正在战斗", "battling": "正在战斗", "entering-battle": "正在进入战斗",
    "settling": "正在结算", "claiming": "正在领取奖励", "returning-prep": "正在返回准备页面",
    "advancing": "正在进入下一波", "next-stage": "正在进入下一关", "won": "战斗胜利", "lost": "本波战斗失败",
    "defeated": "本关挑战失败", "retrying": "正在重试", "restarting-stage": "正在重新挑战本关",
    "restarting-farm": "正在开始新一轮刷取", "resuming": "正在恢复进度", "resumed": "已恢复当前进度",
    "pausing": "正在暂停", "paused": "已暂停", "stopping": "正在停止", "stopped": "已停止",
    "complete": "已完成", "completed": "已完成", "done": "已完成", "cancelled": "已取消", "canceled": "已取消",
    "progression-complete": "全部关卡已通关", "treasure-complete": "野外宝藏已收集完毕",
    "treasure-needs-diff2": "请先解锁难度 2，再收集野外宝藏", "stage-locked": "关卡尚未解锁",
    "needs-entry": "请先进入领地保卫战", "switching-stage": "正在切换关卡", "selecting-stage": "正在选择关卡",
    "selecting-character": "正在选择角色", "collecting-drops": "正在拾取掉落物", "dismantling": "正在分解装备",
    "equipping-gear": "正在更换装备", "upgrading-gear": "正在强化装备", "upgrading-skill": "正在升级技能",
    "farming-boss5-gear": "正在刷取第 5 关首领装备", "farming-stamina-set": "正在刷取耐力套装",
    "merging": "正在合成", "pending": "正在等待确认", "observation-wait": "正在等待游戏状态更新",
    "error": "操作失败", "failed": "操作失败", "faulted": "操作失败", "runtime-error": "运行出错",
    "read": "正在读取数据", "reading": "正在读取数据", "optimize": "正在计算配装",
    "optimizing": "正在计算配装", "save": "正在保存", "saving": "正在保存",
}


def _status_text(value: str, fallback: str) -> str:
    value = value.strip()
    return _STATUS_TEXT.get(value.lower(), fallback) if re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_.-]*", value) else value


def _game_window_identity() -> tuple[int, int, bool] | None:
    """Identify the game even when its client size cannot be read while minimized."""
    try:
        import win32process

        from src.ui.manual_resolution import Win32WindowBackend
        from src.ui.shell.clone_flow import _game_window

        hwnd = _game_window()
        backend = Win32WindowBackend()
        if hwnd and backend.is_window(hwnd):
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            return hwnd, pid, backend.is_minimized(hwnd)
    except Exception:
        logger.debug("Could not identify the game window", exc_info=True)
    return None


def _read_game_window() -> tuple[int, int, tuple[int, int]] | None:
    """Read the live client rectangle directly, independent of visual capture."""
    try:
        from src.ui.manual_resolution import Win32WindowBackend, covers_monitor, physical_window_coordinates

        identity = _game_window_identity()
        if identity is None or identity[2]:
            return None
        hwnd, pid, _ = identity
        with physical_window_coordinates():
            backend = Win32WindowBackend()
            if covers_monitor(hwnd, backend):
                return None
            size = backend.get_client_size(hwnd)
            if min(size) > 0:
                game_size.note_window_size(hwnd, size)
                return hwnd, pid, size
    except Exception:
        logger.debug("Could not inspect the game window", exc_info=True)
    return None


def _command_feature(name: str) -> str:
    return "territory.layout" if name.startswith("territory.layout.") else name.partition(".")[0]


def _pause_idle_executor() -> None:
    try:
        from ok import og

        executor = getattr(og, "executor", None)
        if getattr(executor, "current_task", None) is None and not getattr(executor, "paused", True):
            executor.paused = True
    except Exception:
        logger.debug("Could not silently pause the idle visual executor", exc_info=True)


def sidecar_data_root(root: Path | None = None) -> Path:
    base = Path(root) if root is not None else portable_updater.app_root()
    return base / "configs" / "sidecar_data"


def normalize_soul_settings(worker_limit: int, chapter_candidates: Sequence[int]) -> dict[str, Any]:
    workers = worker_limit if type(worker_limit) is int else DEFAULT_WORKER_LIMIT
    candidates = list(DEFAULT_CHAPTER_CANDIDATES)
    if isinstance(chapter_candidates, Sequence):
        for index, value in enumerate(chapter_candidates[: len(candidates)]):
            if type(value) is int and value in SOLVER_CANDIDATE_OPTIONS:
                candidates[index] = value
    return {"workerLimit": min(3, max(1, workers)), "chapterCandidates": candidates}


def soul_settings_path(root: Path | None = None) -> Path:
    return sidecar_data_root(root) / "tools" / "soul" / "settings.json"


def load_soul_settings(root: Path | None = None) -> dict[str, Any]:
    try:
        settings = json.loads(soul_settings_path(root).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        settings = {}
    if not isinstance(settings, dict):
        settings = {}
    return normalize_soul_settings(
        settings.get("workerLimit", settings.get("WorkerLimit", DEFAULT_WORKER_LIMIT)),
        settings.get("chapterCandidates", settings.get("ChapterCandidates", ())),
    )


def save_soul_settings(
    worker_limit: int, chapter_candidates: Sequence[int], root: Path | None = None
) -> dict[str, Any]:
    settings = normalize_soul_settings(worker_limit, chapter_candidates)
    stored = {
        "WorkerLimit": settings["workerLimit"],
        "ChapterCandidates": settings["chapterCandidates"],
    }
    _write_settings(soul_settings_path(root), stored)
    return settings


def _write_settings(path: Path, stored: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(stored, indent=2) + "\n")


def _settings_path(feature: str, root: Path | None) -> Path:
    return sidecar_data_root(root) / "tools" / feature / "settings.json"


def _setting(settings: Mapping[str, Any], key: str, default: Any) -> Any:
    native_key = key[0].upper() + key[1:]
    return settings.get(key, settings.get(native_key, default))


def _integer(settings: Mapping[str, Any], key: str, default: int, low: int, high: int) -> int:
    value = _setting(settings, key, default)
    return min(high, max(low, value)) if type(value) is int else default


def _switch(settings: Mapping[str, Any], key: str, default: bool = True) -> bool:
    value = _setting(settings, key, default)
    return value if type(value) is bool else default


def _native_keys(settings: Mapping[str, Any]) -> dict[str, Any]:
    return {key[0].upper() + key[1:]: value for key, value in settings.items()}


def normalize_lastnight_settings(settings: Mapping[str, Any]) -> dict[str, Any]:
    intensity = _setting(settings, "intensity", "balanced")
    return {
        "minutes": _integer(settings, "minutes", 5, 1, 1440),
        "threads": _integer(settings, "threads", 0, 0, 32),
        "intensity": intensity if intensity in ("light", "full") else "balanced",
        "applyMainOptions": _setting(settings, "applyMainOptions", False) is True,
    }


def load_lastnight_settings(root: Path | None = None) -> dict[str, Any]:
    return normalize_lastnight_settings(
        plugin_manager._read_json_object(_settings_path("lastnight", root))
    )


def save_lastnight_settings(
    settings: Mapping[str, Any], root: Path | None = None
) -> dict[str, Any]:
    normalized = normalize_lastnight_settings(settings)
    _write_settings(_settings_path("lastnight", root), normalized)
    return normalized


def normalize_fishing_settings(settings: Mapping[str, Any]) -> dict[str, Any]:
    gauge = _setting(settings, "castGauge", 0.9)
    if type(gauge) is not int and (type(gauge) is not float or not math.isfinite(gauge)):
        gauge = 0.9
    retention = _setting(settings, "retention", None)
    if not isinstance(retention, dict):
        retention = {"keepLegendary": _setting(settings, "keepLockedOnly", False) is not True}
    return {
        "nextCastMilliseconds": _integer(settings, "nextCastMilliseconds", 1000, 0, 60000),
        "castGauge": min(0.95, max(0.05, gauge)),
        "preferWeak": _switch(settings, "preferWeak"),
        "autoApproach": _switch(settings, "autoApproach"),
        "autoSell": _switch(settings, "autoSell"),
        "keepLegendary": _switch(settings, "keepLegendary", _switch(retention, "keepLegendary")),
        "keepLocked": _switch(settings, "keepLocked", _switch(retention, "keepLocked")),
        "keepUnknown": _switch(settings, "keepUnknown", _switch(retention, "keepUnknown")),
        "autoBait": _switch(settings, "autoBait"),
        "autoMapRenewal": _switch(settings, "autoMapRenewal"),
        "targetMapGroupId": _integer(settings, "targetMapGroupId", 0, 0, 10000),
    }


def load_fishing_settings(root: Path | None = None) -> dict[str, Any]:
    return normalize_fishing_settings(
        plugin_manager._read_json_object(_settings_path("fishing", root))
    )


def save_fishing_settings(settings: Mapping[str, Any], root: Path | None = None) -> dict[str, Any]:
    normalized = normalize_fishing_settings(settings)
    path = _settings_path("fishing", root)
    existing = plugin_manager._read_json_object(path).get("Retention")
    retention = existing if isinstance(existing, dict) else {}
    stored = _native_keys(normalized)
    stored["Retention"] = {
        "KeepLegendary": stored.pop("KeepLegendary"),
        "KeepLocked": stored.pop("KeepLocked"),
        "KeepUnknown": stored.pop("KeepUnknown"),
        "SizeLegendary": _switch(retention, "sizeLegendary"),
        "SizeLocked": _switch(retention, "sizeLocked"),
        "SizeRules": retention.get("SizeRules") or [],
    }
    _write_settings(path, stored)
    return normalized


def normalize_territory_settings(settings: Mapping[str, Any]) -> dict[str, Any]:
    int_max = 2**31 - 1
    recipe = _setting(settings, "recipeId", 3)
    return {
        "mining": _switch(settings, "mining"),
        "logging": _switch(settings, "logging"),
        "minimumTreeStage": _integer(settings, "minimumTreeStage", 0, 0, int_max),
        "farming": _switch(settings, "farming"),
        "fixedCrop": _switch(settings, "fixedCrop", False),
        "fixedSeedId": _integer(settings, "fixedSeedId", 0, 0, int_max),
        "recipeId": min(recipe, int_max) if type(recipe) is int and recipe > 0 else 3,
        "cooking": _switch(settings, "cooking", False),
        "cookingBatch": _integer(settings, "cookingBatch", 100, 1, 1000),
        "sellCookingBatches": _switch(settings, "sellCookingBatches"),
        "sellCookingForPlanting": _switch(settings, "sellCookingForPlanting"),
        "sellThreshold": _integer(settings, "sellThreshold", 9900, 100, 9900),
        "intervalMs": _integer(settings, "intervalMs", 500, 100, 60000),
        "plantingBudget": _integer(settings, "plantingBudget", 0, 0, 10000000),
        "useVehicle": _switch(settings, "useVehicle"),
        "dashRecovery": _switch(settings, "dashRecovery"),
    }


def load_territory_settings(root: Path | None = None) -> dict[str, Any]:
    stored = plugin_manager._read_json_object(_settings_path("territory", root))
    if (
        stored.get("PlantingBudget") == 1400
        and stored.get("PlantingBudgetDefaultsApplied") is not True
    ):
        stored["PlantingBudget"] = 0
    return normalize_territory_settings(stored)


def save_territory_settings(
    settings: Mapping[str, Any], root: Path | None = None
) -> dict[str, Any]:
    normalized = normalize_territory_settings(settings)
    path = _settings_path("territory", root)
    existing = plugin_manager._read_json_object(path)
    stored = _native_keys(normalized)
    stored.update(
        AutoSell=True,
        CookingSaleBatch=_integer(existing, "cookingSaleBatch", 100, 1, 9900),
        PlantingBudgetDefaultsApplied=True,
    )
    _write_settings(path, stored)
    return normalized


_TERRITORY_DEFENSE_MODES = ("Progression", "BossRush", "FullClear", "FieldFarm", "Boss5Farm")


def normalize_territorydefense_settings(settings: Mapping[str, Any]) -> dict[str, Any]:
    mode = _setting(settings, "mode", "Progression")
    char_id = _setting(settings, "characterId", 0)
    return {
        "mode": mode if mode in _TERRITORY_DEFENSE_MODES else "Progression",
        "stageId": _integer(settings, "stageId", 0, 0, 15),
        "characterId": char_id if type(char_id) is int and char_id in (0, 101, 102) else 0,
        "maxRounds": _integer(settings, "maxRounds", 0, 0, 1000),
        "lootingType": _integer(settings, "lootingType", -1, -1, 2),
        "fieldTreasureHunt": _switch(settings, "fieldTreasureHunt", False),
        "progressionFieldClear": _integer(settings, "progressionFieldClear", 0, 0, 2),
        "autoDismantle": _switch(settings, "autoDismantle", False),
        "excessAction": _integer(settings, "excessAction", 0, 0, 1),
        "dismantleGrade1": _switch(settings, "dismantleGrade1", True),
        "dismantleGrade2": _switch(settings, "dismantleGrade2", False),
    }


def load_territorydefense_settings(root: Path | None = None) -> dict[str, Any]:
    return normalize_territorydefense_settings(
        plugin_manager._read_json_object(_settings_path("territorydefense", root))
    )


def save_territorydefense_settings(
    settings: Mapping[str, Any], root: Path | None = None
) -> dict[str, Any]:
    normalized = normalize_territorydefense_settings(settings)
    _write_settings(_settings_path("territorydefense", root), normalized)
    return normalized


_LOAD_SETTINGS = {
    "soul": load_soul_settings,
    "lastnight": load_lastnight_settings,
    "fishing": load_fishing_settings,
    "territory": load_territory_settings,
    "territorydefense": load_territorydefense_settings,
}


def _check_ok_script_idle(feature_title: str) -> None:
    from src.ui.shell import clone_flow, data
    from src.utils import clone_desktop

    controller = getattr(getattr(data.og(), "app", None), "start_controller", None)
    if (
        data.busy()
        or getattr(controller, "starting", False) is True
        or (not clone_desktop.in_clone() and clone_flow.busy_in_clone())
    ):
        if feature_title == FEATURE_TITLES["soul"]:
            raise RuntimeError(SOUL_START_BLOCKED)
        raise RuntimeError(f"当前已有日常/脚本任务正在运行，请先停止后再启动{feature_title}")


@dataclass
class _FeatureState:
    status: dict[str, Any] = field(default_factory=dict)
    settings: dict[str, Any] | None = None
    running: bool = False
    revision: int = 0

    def update(self, event: dict[str, Any]) -> None:
        if isinstance(event.get("status"), dict):
            self.status = event["status"]
        if isinstance(event.get("settings"), dict):
            self.settings = event["settings"]
        if isinstance(event.get("running"), bool):
            self.running = event["running"]
            self.revision += 1

    def busy(self) -> bool:
        return self.running or bool(
            self.status.get("busyOp") or self.status.get("busy") or self.status.get("running")
        )


@dataclass
class _PendingRequest:
    response: Future[dict[str, Any]]
    start_revision: int | None


@dataclass
class _FeatureRun:
    action: str
    run_id: str = field(default_factory=unified_log.new_run_id)
    started: float = field(default_factory=time.time)
    logs: deque[tuple[float, int, str]] = field(
        default_factory=lambda: deque(maxlen=problem_report.FULL_LOG_LINES)
    )
    steps: deque[tuple[float, str]] = field(
        default_factory=lambda: deque(maxlen=problem_report.STEPS_KEPT)
    )
    stopping: bool = False
    process: _Process | None = None
    window: tuple[int, int, tuple[int, int]] | None = None


@dataclass
class _Process:
    child: subprocess.Popen[str]
    ready: Future[dict[str, Any]] = field(default_factory=Future)
    pending: dict[str, _PendingRequest] = field(default_factory=dict)
    stopping: bool = False

    def alive(self) -> bool:
        return self.child.poll() is None


class SidecarClient:
    """Serialize writes and resolve requests by id while draining both output pipes.

    Status callbacks receive the protocol envelope. Log, exit and error callbacks
    receive (level, message), the exit code and the error message, respectively.
    Callbacks run on background threads and should return without waiting for commands.
    """

    def __init__(
        self,
        root: Path | None = None,
        *,
        on_status: Callable | None = None,
        on_log: Callable | None = None,
        on_exit: Callable | None = None,
        on_error: Callable | None = None,
    ):
        self.root = (Path(root) if root is not None else portable_updater.app_root()).resolve()
        self._lock = threading.Lock()
        self._settings_lock = threading.Lock()
        self._shutdown_lock = threading.Lock()
        self._process: _Process | None = None
        self._features = {key: _FeatureState() for key in FEATURE_TITLES}
        self._layout = _FeatureState()
        self._starting: str | None = None
        self._runs: dict[str, _FeatureRun] = {}
        self._last_supported_window: tuple[int, int, tuple[int, int]] | None = None
        self._last_log: dict[str, tuple[int, str]] = {}
        self._last_status_log: dict[str, tuple[int, str]] = {}
        self._soul_echo: tuple[str, int] | None = None
        self._listeners: dict[object, dict[str, Callable | None]] = {}
        self.subscribe(on_status=on_status, on_log=on_log, on_exit=on_exit, on_error=on_error)

    def subscribe(
        self,
        *,
        on_status: Callable | None = None,
        on_log: Callable | None = None,
        on_exit: Callable | None = None,
        on_error: Callable | None = None,
    ) -> Callable[[], None]:
        key = object()
        with self._lock:
            self._listeners[key] = {
                "status": on_status,
                "log": on_log,
                "exit": on_exit,
                "error": on_error,
            }

        def unsubscribe() -> None:
            with self._lock:
                self._listeners.pop(key, None)

        return unsubscribe

    def _emit(self, name: str, *args: Any) -> None:
        with self._lock:
            callbacks = [listener[name] for listener in self._listeners.values()]
        for callback in callbacks:
            if callback is not None:
                try:
                    callback(*deepcopy(args))
                except Exception:
                    logger.exception("Sidecar %s callback failed", name)

    def _begin_run(self, feature: str, action: str, payload: dict[str, Any] | None = None) -> _FeatureRun:
        with self._lock:
            run = self._runs.get(feature)
            if run is None:
                self._runs[feature] = run = _FeatureRun(action)
                self._last_log.pop(feature, None)
                self._last_status_log.pop(feature, None)
                if feature == "soul":
                    self._soul_echo = None
            if action in _STOP_COMMANDS:
                run.stopping = True
        label = plugin_progress.COMMAND_NAMES.get(action, action)
        if feature == "soul" and action == "start":
            label = "继续当前进度" if (payload or {}).get("resume") else "重新开始五关"
        self._record_feature(feature, f"操作：{label}", step=True, run=run,
                             starts_run=f"{feature}.{action}" in _START_COMMANDS)
        return run

    def _record_feature(
        self, feature: str, text: str, *, level: int = logging.INFO, step: bool = False,
        ended: str | None = None, run: _FeatureRun | None = None, status: bool = False,
        starts_run: bool = False,
    ) -> None:
        text = problem_report.scrub(text).strip()
        at = time.time()
        with self._lock:
            current = self._runs.get(feature)
            if run is not None and current is not run:
                return
            line = (level, text)
            duplicate_status = status and self._last_status_log.get(feature) == line
            if status:
                self._last_status_log[feature] = line
            fresh = bool(text) and not duplicate_status and self._last_log.get(feature) != line
            if fresh:
                self._last_log[feature] = line
            if current is None and fresh and ended == problem_report.ERROR and feature in _LOG_TITLES:
                # A connection can fail after its successful connect operation was saved.
                current = _FeatureRun("error", started=at)
            if current is not None:
                if fresh:
                    current.logs.append((at, level, text))
                if step and text and (not current.steps or current.steps[-1][1] != text):
                    current.steps.append((at, text))
                if ended is not None:
                    self._runs.pop(feature, None)
        title = _LOG_TITLES.get(feature, "增强扩展引擎")
        if fresh:
            unified_log.emit(text, level=level, source=title, category="plugin", at=at,
                             run_id=current.run_id if current else "", starts_run=starts_run)
        if ended is not None and current is not None:
            self._restore_run_window(feature, current)
            self._save_run(title, current, ended, text, at)

    @staticmethod
    def _restore_run_window(feature: str, run: _FeatureRun) -> None:
        if run.window is None:
            return
        try:
            from ok import og

            from src.ui.manual_resolution import resize_game_window
            from src.utils.clone_desktop import in_clone

            if in_clone():
                return
            hwnd, pid, size = run.window
            current = _read_game_window()
            if current is None:
                if _game_window_identity() == (hwnd, pid, True):
                    game_size.request_drift_restore(hwnd, size)
                return
            if current[:2] != (hwnd, pid) or game_size.supported(*current[2]):
                return
            if getattr(getattr(og, "executor", None), "current_task", None) is not None:
                game_size.request_drift_restore(hwnd, size)
                return
            result = resize_game_window(getattr(og, "device_manager", None), size, hwnd=hwnd,
                                        executor=None)
            game_size.clear_drift_restore(hwnd)
            game_size.note_window_size(hwnd, size, fullscreen=getattr(result, "borderless", False))
            if result.changed:
                text = f"已将游戏窗口恢复为 {size[0]}×{size[1]}。"
                at = time.time()
                run.logs.append((at, logging.INFO, text))
                unified_log.emit(text, source=_LOG_TITLES[feature], category="plugin", at=at, run_id=run.run_id)
        except Exception:
            logger.warning("Could not restore the game window after a sidecar run", exc_info=True)

    @staticmethod
    def _save_run(title: str, run: _FeatureRun, ended: str, reason: str, at: float) -> None:
        try:
            problem_report.record_external_run(
                title, ended, reason=reason, logs=tuple(run.logs), steps=tuple(run.steps),
                started=run.started, finished=at,
            )
        except Exception:
            logger.exception("Could not save Sidecar run feedback")

    def _log_feature(self, event: dict[str, Any]) -> str:
        feature = event.get("feature")
        if isinstance(feature, str) and feature in _LOG_TITLES:
            return feature
        if event.get("code") == "soul_run_failed":
            return "soul"
        # Unattributed diagnostics belong to the engine, never the last active plugin.
        return ""

    def _record_status(self, process: _Process, feature: str, event: dict[str, Any]) -> None:
        status = event.get("status")
        if not isinstance(status, dict):
            return
        state = str(status.get("state") or "").lower()
        reason = str(status.get("reason") or "")
        error = str(status.get("error") or "")
        busy = bool(event.get("running") or status.get("running") or status.get("busy") or status.get("busyOp"))
        failed = bool(
            state in ("error", "failed", "faulted") or status.get("faulted")
            or (not busy and (error or reason in ("disconnected", "游戏连接已断开", "操作失败")))
        )
        stopped = state in ("stopped", "paused", "cancelled", "canceled") or reason in (
            "stopped", "已停止", "游戏控制已停止",
        )
        fallback = "操作失败" if failed else "正在处理" if busy else "状态已更新"
        text = _status_text(str(status.get("message") or reason or status.get("busyOp") or state), fallback)
        if feature == "territorydefense":
            text = plugin_progress.DEFENSE_STATES.get(reason or state, text)
        elif feature == "fishing" and not reason:
            text = plugin_progress.FISHING_STATES.get(status.get("state"), text)
        if error:
            localized_error = _status_text(error, "操作失败")
            if localized_error != text:
                text = f"{text}：{localized_error}" if text else localized_error
        warning = bool(error) or state in ("defeated", "lost", "reconnecting", "retrying")
        level = logging.ERROR if failed else logging.WARNING if warning else logging.INFO
        with self._lock:
            if self._process is not process:
                return
            run = self._runs.get(feature)
            if feature == "soul":
                self._soul_echo = (text, level)
        text = plugin_progress.progress_text(feature, status, text, busy)
        ended = None
        async_run = run is not None and f"{feature}.{run.action}" in _START_COMMANDS
        if failed and (run is None or run.process is process):
            ended = problem_report.ERROR
        elif run is not None and run.process is process and (async_run or run.stopping) and not busy:
            ended = problem_report.STOPPED if stopped or run.stopping else problem_report.DONE
        self._record_feature(
            feature, text or ("操作结束" if ended else ""),
            level=level, step=True, ended=ended, run=run, status=True,
        )

    def is_process_alive(self) -> bool:
        with self._lock:
            return self._process is not None and self._process.alive()

    def is_running_task(self) -> bool:
        return self.active_feature() is not None

    def any_active(self) -> bool:
        with self._lock:
            return (
                self._process is not None
                and self._process.alive()
                and (
                    self._starting is not None
                    or self._layout.busy()
                    or any(
                        state.busy() or state.status.get("connected")
                        for state in self._features.values()
                    )
                )
            )

    def is_feature_busy(self, feature: str) -> bool:
        with self._lock:
            state = self._features.get(feature)
            return feature == self._starting or (
                state is not None
                and self._process is not None
                and self._process.alive()
                and (state.busy() or (feature == "territory" and self._layout.busy()))
            )

    def active_feature(self) -> str | None:
        with self._lock:
            if self._starting is not None:
                return self._starting
            if self._process is not None and self._process.alive():
                if self._layout.busy():
                    return "territory"
                return next((key for key, state in self._features.items() if state.busy()), None)
            return None

    def snapshot(self) -> dict[str, Any]:
        """Read cached state without sending a command or starting the sidecar."""
        return self.feature_snapshot("soul")

    def feature_snapshot(self, feature: str) -> dict[str, Any]:
        """Read a feature's state and settings without starting the sidecar."""
        with self._lock:
            state = self._features[feature]
            alive = self._process is not None and self._process.alive()
            status = deepcopy(state.status) if alive else {}
            settings = deepcopy(state.settings) if alive else None
            running = alive and state.running
            run = self._runs.get(feature)
            if feature == "territory":
                run = self._runs.get("territory.layout", run)
        if not status and feature in ("soul", "lastnight", "practice"):
            status = {"state": "ready"}
        if settings is None:
            load_settings = _LOAD_SETTINGS.get(feature)
            settings = load_settings(self.root) if load_settings else {}
        return {
            "type": f"{feature}.state",
            "log_run_id": run.run_id if run else "",
            "status": status,
            "settings": settings,
            "running": running,
        }

    def _launch_command(self, entry: Path) -> list[str]:
        return [str(entry), "--serve", "--root", str(sidecar_data_root(self.root))]

    def ensure_started(self, timeout: float = 10.0) -> dict[str, Any]:
        # Uninstall and replacement take the same lock before stopping the process.
        with plugin_manager._lifecycle_lock, self._lock:
            process = self._process
            if process is not None and process.stopping:
                raise RuntimeError("扩展引擎正在关闭，请稍后重试")
            if process is None or not process.alive():
                plugin = plugin_manager.inspect_plugin(plugin_manager.DOTNET_SIDECAR_ID, self.root)
                if not (
                    plugin.installed and plugin.healthy and plugin.enabled and plugin.entry_path
                ):
                    raise RuntimeError("请先在扩展插件中安装并启用增强扩展引擎")
                child = subprocess.Popen(
                    self._launch_command(plugin.entry_path),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                process = self._process = _Process(child)
                self._features = {key: _FeatureState() for key in FEATURE_TITLES}
                self._layout = _FeatureState()
                for name, read in (("stdout", self._read_stdout), ("stderr", self._read_stderr)):
                    threading.Thread(
                        target=read, args=(process,), name=f"sidecar-{name}", daemon=True
                    ).start()
        try:
            return deepcopy(process.ready.result(timeout))
        except TimeoutError as exc:
            self._stop_process(process, 0)
            raise TimeoutError("等待扩展引擎启动超时") from exc

    def _read_stdout(self, process: _Process) -> None:
        try:
            with process.child.stdout as stream:
                for line in stream:
                    try:
                        event = json.loads(line)
                        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                            raise ValueError
                    except (ValueError, RecursionError):
                        message = "扩展引擎返回了无效的消息"
                        self._record_feature(self._log_feature({}), message, level=logging.ERROR)
                        self._emit("error", message)
                        continue
                    self._receive(process, event)
        except OSError:
            logger.exception("Could not read sidecar stdout")
        finally:
            self._finish(process, process.child.wait())

    def _read_stderr(self, process: _Process) -> None:
        try:
            with process.child.stderr as stream:
                for line in stream:
                    logger.debug("sidecar stderr: %s", line.rstrip())
        except OSError:
            logger.exception("Could not read sidecar stderr")

    def _receive(self, process: _Process, event: dict[str, Any]) -> None:
        kind = event["type"]
        feature = _command_feature(kind)
        part = kind[len(feature) + 1:]
        state_event = feature in self._features and part in ("status", "state")
        layout_event = kind == "territory.layout.status"
        with self._lock:
            if self._process is not process:
                return
            if state_event:
                self._features[feature].update(event)
            if layout_event:
                self._layout.update(event)
            if kind == "ready":
                self._features["soul"].update(event)
                for key, state in self._features.items():
                    if key != "soul" and isinstance(event.get(key), dict):
                        state.update(event[key])
                if not process.ready.done():
                    process.ready.set_result(event)
            request_id = event.get("id")
            pending = process.pending.pop(request_id, None) if isinstance(request_id, str) else None
            cmd = event.get("cmd")
            if (
                kind == "ack"
                and isinstance(cmd, str)
                and cmd in _START_COMMANDS
                and event.get("ok") is True
            ):
                state = self._command_state(cmd)
                # A fast connect or read may already have published its final status.
                if pending is not None and state.revision == pending.start_revision and not (
                    cmd.endswith(".connect") and state.status.get("connected")
                ):
                    state.running = True
            if pending is not None:
                if kind == "error":
                    pending.response.set_exception(
                        RuntimeError(event.get("message") or "扩展引擎命令失败")
                    )
                else:
                    pending.response.set_result(event)
        # State requests and settings replies only update the UI cache.
        if (state_event or layout_event) and part == "status":
            self._record_status(process, feature, event)
        if state_event or layout_event or kind == "ready":
            self._emit("status", event)
        elif kind == "log":
            name = str(event.get("level", "info"))
            level = logging.getLevelName(name.upper())
            message = str(event.get("message") or "")
            message = _STATUS_TEXT.get(message.lower(), message)
            origin = self._log_feature(event)
            # The Soul server mirrors status.Message as a second log envelope.
            with self._lock:
                mirrored = origin == "soul" and self._soul_echo == (message, level)
                self._soul_echo = None
            if not mirrored:
                self._record_feature(origin, message, level=level if isinstance(level, int) else logging.INFO)
            self._emit("log", name, message)
        elif kind == "error":
            message = str(event.get("message") or "扩展引擎命令失败")
            if pending is None and not request_id:
                self._record_feature(self._log_feature(event), message, level=logging.ERROR, ended=problem_report.ERROR)
            self._emit("error", message)

    def _finish(self, process: _Process, code: int) -> None:
        with self._lock:
            was_current = self._process is process
            runs = [(key, run) for key, run in self._runs.items() if run.process is process]
            for key, _run in runs:
                self._runs.pop(key)
            if was_current:
                self._process = None
            with suppress(OSError):
                process.child.stdin.close()
            error = RuntimeError("扩展引擎已退出")
            if not process.ready.done():
                process.ready.set_exception(error)
            for request in process.pending.values():
                request.response.set_exception(error)
            process.pending.clear()
        stopped = process.stopping
        message = "扩展引擎已关闭" if stopped else f"扩展引擎已退出（退出代码 {code}）"
        level = logging.INFO if stopped else logging.ERROR
        ended = problem_report.STOPPED if stopped else problem_report.ERROR
        at = time.time()
        for feature, run in runs:
            title = _LOG_TITLES[feature]
            run.logs.append((at, level, message))
            unified_log.emit(message, level=level, source=title, category="plugin", at=at, run_id=run.run_id)
            self._restore_run_window(feature, run)
            self._save_run(title, run, ended, message, at)
        if was_current:
            if code != 0 and not process.stopping:
                error_message = f"扩展引擎异常退出（退出代码 {code}）"
                if not runs:
                    unified_log.emit(error_message, level=logging.ERROR, source="增强扩展引擎", category="plugin")
                self._emit("error", error_message)
            self._emit("exit", code)

    def _request(
        self, process: _Process, cmd: str, payload: dict[str, Any] | None, timeout: float
    ) -> dict[str, Any]:
        request_id = uuid4().hex
        request = {**(payload or {}), "id": request_id, "cmd": cmd}
        line = json.dumps(request, ensure_ascii=False, allow_nan=False) + "\n"
        pending: Future[dict[str, Any]] = Future()
        with self._lock:
            if self._process is not process or not process.alive():
                raise RuntimeError("扩展引擎未运行")
            if process.stopping and cmd != "shutdown":
                raise RuntimeError("扩展引擎正在关闭，请稍后重试")
            revision = self._command_state(cmd).revision if cmd in _START_COMMANDS else None
            process.pending[request_id] = _PendingRequest(pending, revision)
            try:
                process.child.stdin.write(line)
                process.child.stdin.flush()
            except (OSError, ValueError) as exc:
                process.pending.pop(request_id, None)
                raise RuntimeError("无法向扩展引擎发送命令") from exc
        try:
            return deepcopy(pending.result(timeout))
        except TimeoutError as exc:
            raise TimeoutError("等待扩展引擎响应超时") from exc
        finally:
            with self._lock:
                process.pending.pop(request_id, None)

    def _command_state(self, cmd: str) -> _FeatureState:
        return self._layout if cmd in _LAYOUT_START_COMMANDS else self._features[cmd.split(".")[0]]

    def send_command(
        self, cmd: str, payload: dict[str, Any] | None = None, timeout: float = 10.0
    ) -> dict[str, Any]:
        feature = _command_feature(cmd)
        action = cmd[len(feature) + 1:]
        known = feature in _LOG_TITLES
        run = self._begin_run(feature, action, payload) if known and action not in _STATE_COMMANDS else None
        try:
            if cmd in _START_COMMANDS:
                _pause_idle_executor()
            with self._lock:
                process = self._process
                if run is not None and self._runs.get(feature) is run:
                    run.process = process
            if process is None:
                raise RuntimeError("扩展引擎未运行")
            result = self._request(process, cmd, payload, timeout)
            if result.get("ok") is False:
                raise RuntimeError(result.get("message") or "扩展引擎命令失败")
        except (RuntimeError, OSError, ValueError) as exc:
            if known:
                if run is None:
                    run = self._begin_run(feature, action, payload)
                self._record_feature(feature, str(exc), level=logging.ERROR, ended=problem_report.ERROR, run=run)
            raise
        if run is not None:
            if cmd in _START_COMMANDS or action in _STOP_COMMANDS:
                with self._lock:
                    state = self._layout if feature == "territory.layout" else self._features[feature]
                    busy = state.busy()
                ended = None if busy else problem_report.STOPPED if action in _STOP_COMMANDS else problem_report.DONE
            else:
                # Synchronous settings or layout operations can share an existing run.
                ended = problem_report.DONE if run.action == action else None
            if ended is not None:
                message = str(result.get("message") or ("已停止" if ended == problem_report.STOPPED else "操作完成"))
                self._record_feature(feature, message, step=True, ended=ended, run=run)
        return result

    def _ensure_feature_started(self, cmd: str, timeout: float, payload: dict[str, Any] | None = None) -> None:
        feature = _command_feature(cmd)
        action = cmd[len(feature) + 1:]
        run = self._begin_run(feature, action, payload) if action not in _STATE_COMMANDS else None
        if cmd in _START_COMMANDS and run is not None:
            window = _read_game_window()
            identity = window[:2] if window is not None else _game_window_identity()
            if identity is not None:
                hwnd, pid = identity[:2]
                live = game_size.matching_supported_size(*window[2]) if window is not None else None
                with self._lock:
                    last = self._last_supported_window
                    target = live or game_size.known_supported_size(hwnd)
                    if target is not None:
                        self._last_supported_window = (hwnd, pid, target)
                    if target is None and last is not None and last[:2] == (hwnd, pid):
                        target = last[2]
                    if target is None and (saved := game_size.saved_size()) is not None:
                        target = game_size.matching_supported_size(*saved)
                    if target is not None and self._runs.get(feature) is run:
                        run.window = (hwnd, pid, target)
        try:
            self.ensure_started(timeout)
        except (RuntimeError, OSError, ValueError) as exc:
            if run is None:
                run = self._begin_run(feature, action, payload)
            self._record_feature(feature, str(exc), level=logging.ERROR, ended=problem_report.ERROR, run=run)
            raise

    def get_state(self, timeout: float = 10.0, *, auto_start: bool = False) -> dict[str, Any]:
        if auto_start:
            self.ensure_started(timeout)
        return (
            self.send_command("soul.get_state", timeout=timeout)
            if self.is_process_alive()
            else self.snapshot()
        )

    def configure_soul(
        self, worker_limit: int, chapter_candidates: Sequence[int], timeout: float = 10.0
    ) -> dict[str, Any]:
        with self._settings_lock:
            settings = save_soul_settings(worker_limit, chapter_candidates, self.root)
            if self.is_process_alive():
                return self.send_command("soul.configure", settings, timeout)
            return self.snapshot()

    def start_soul(self, resume: bool = True, timeout: float = 15.0) -> dict[str, Any]:
        return self._start_feature("soul.start", timeout, {"resume": bool(resume)})

    def pause_soul(self, timeout: float = 10.0) -> dict[str, Any]:
        return self._stop_feature("soul.pause", timeout)

    def _start_feature(
        self, cmd: str, timeout: float, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        feature = cmd.split(".")[0]
        with task_start_lock:
            _check_ok_script_idle(FEATURE_TITLES[feature])
            active = self.active_feature() or active_feature()
            if active is not None:
                if active == feature == "soul":
                    raise RuntimeError("魂之盘已在运行中")
                raise RuntimeError(f"「{FEATURE_TITLES[active]}」正在运行，请先停止当前功能")
            with self._lock:
                self._starting = feature
            try:
                with self._settings_lock:
                    try:
                        self._ensure_feature_started(cmd, timeout, payload)
                        return self.send_command(cmd, payload, timeout)
                    except TimeoutError:
                        self.shutdown()
                        raise
            finally:
                with self._lock:
                    self._starting = None

    def _stop_feature(self, cmd: str, timeout: float) -> dict[str, Any]:
        if self.is_process_alive():
            return self.send_command(cmd, timeout=timeout)
        return {"type": "ack", "cmd": cmd, "ok": True}

    def _get_feature_state(self, feature: str, timeout: float) -> dict[str, Any]:
        if self.is_process_alive():
            return self.send_command(f"{feature}.get_state", timeout=timeout)
        return self.feature_snapshot(feature)

    def _configure_feature(
        self,
        feature: str,
        settings: Mapping[str, Any],
        timeout: float,
        normalize: Callable,
        save: Callable,
    ) -> dict[str, Any]:
        with self._settings_lock:
            if self.is_process_alive():
                return self.send_command(
                    f"{feature}.configure", {"settings": normalize(settings)}, timeout
                )
            save(settings, self.root)
            return self.feature_snapshot(feature)

    def get_lastnight_state(self, timeout: float = 10.0) -> dict[str, Any]:
        return self._get_feature_state("lastnight", timeout)

    def configure_lastnight(
        self, settings: Mapping[str, Any], timeout: float = 10.0
    ) -> dict[str, Any]:
        return self._configure_feature(
            "lastnight", settings, timeout, normalize_lastnight_settings, save_lastnight_settings
        )

    def read_lastnight(self, timeout: float = 15.0) -> dict[str, Any]:
        return self._start_feature("lastnight.read", timeout)

    def optimize_lastnight(self, timeout: float = 15.0) -> dict[str, Any]:
        return self._start_feature("lastnight.optimize", timeout)

    def stop_lastnight(self, timeout: float = 10.0) -> dict[str, Any]:
        return self._stop_feature("lastnight.stop", timeout)

    def save_lastnight(self, timeout: float = 15.0) -> dict[str, Any]:
        return self._start_feature("lastnight.save", timeout)

    def get_fishing_state(self, timeout: float = 10.0) -> dict[str, Any]:
        return self._get_feature_state("fishing", timeout)

    def configure_fishing(
        self, settings: Mapping[str, Any], timeout: float = 10.0
    ) -> dict[str, Any]:
        return self._configure_feature(
            "fishing", settings, timeout, normalize_fishing_settings, save_fishing_settings
        )

    def connect_fishing(self, timeout: float = 15.0) -> dict[str, Any]:
        return self._start_feature("fishing.connect", timeout)

    def start_fishing(self, timeout: float = 15.0) -> dict[str, Any]:
        return self._start_feature("fishing.start", timeout)

    def stop_fishing(self, timeout: float = 10.0) -> dict[str, Any]:
        return self._stop_feature("fishing.stop", timeout)

    def get_territory_state(self, timeout: float = 10.0) -> dict[str, Any]:
        return self._get_feature_state("territory", timeout)

    def configure_territory(
        self, settings: Mapping[str, Any], timeout: float = 10.0
    ) -> dict[str, Any]:
        return self._configure_feature(
            "territory", settings, timeout, normalize_territory_settings, save_territory_settings
        )

    def connect_territory(self, timeout: float = 15.0) -> dict[str, Any]:
        return self._start_feature("territory.connect", timeout)

    def start_territory(self, timeout: float = 15.0) -> dict[str, Any]:
        return self._start_feature("territory.start", timeout)

    def stop_territory(self, timeout: float = 10.0) -> dict[str, Any]:
        return self._stop_feature("territory.stop", timeout)

    def _layout_request(self, action: str, timeout: float, **payload: Any) -> dict[str, Any]:
        cmd = f"territory.layout.{action}"
        self._ensure_feature_started(cmd, timeout)
        return self.send_command(cmd, payload, timeout)

    def territory_layout_state(self, timeout: float = 10.0) -> dict[str, Any]:
        return self._layout_request("state", timeout)

    def territory_layout_generate_preset(
        self, clear_mode: int = 0, timeout: float = 10.0
    ) -> dict[str, Any]:
        return self._layout_request("generate_preset", timeout, clearMode=clear_mode)

    def territory_layout_import_code(
        self, code: str, clear_mode: int = 0, timeout: float = 10.0
    ) -> dict[str, Any]:
        return self._layout_request("import_code", timeout, code=code, clearMode=clear_mode)

    def territory_layout_export_code(
        self, from_current_world: bool = False, timeout: float = 10.0
    ) -> dict[str, Any]:
        return self._layout_request("export_code", timeout, fromCurrentWorld=from_current_world)

    def territory_layout_load_file(
        self, path: str | Path, clear_mode: int = 0, timeout: float = 10.0
    ) -> dict[str, Any]:
        return self._layout_request("load_file", timeout, path=str(path), clearMode=clear_mode)

    def territory_layout_save_file(
        self, path: str | Path, from_current_world: bool = False, timeout: float = 10.0
    ) -> dict[str, Any]:
        return self._layout_request(
            "save_file", timeout, path=str(path), fromCurrentWorld=from_current_world
        )

    def territory_layout_set_clear_mode(
        self, clear_mode: int, timeout: float = 10.0
    ) -> dict[str, Any]:
        return self._layout_request("set_clear_mode", timeout, clearMode=clear_mode)

    def territory_layout_preview(
        self, clear_mode: int = 0, timeout: float = 15.0
    ) -> dict[str, Any]:
        return self._start_feature("territory.layout.preview", timeout, {"clearMode": clear_mode})

    def territory_layout_craft(self, clear_mode: int = 0, timeout: float = 15.0) -> dict[str, Any]:
        return self._start_feature("territory.layout.craft", timeout, {"clearMode": clear_mode})

    def territory_layout_apply(self, clear_mode: int = 0, timeout: float = 15.0) -> dict[str, Any]:
        return self._start_feature("territory.layout.apply", timeout, {"clearMode": clear_mode})

    def territory_layout_stop(self, timeout: float = 10.0) -> dict[str, Any]:
        cmd = "territory.layout.stop"
        if self.is_process_alive():
            return self.send_command(cmd, timeout=timeout)
        return {"type": cmd, "state": "stopped"}

    def get_territorydefense_state(self, timeout: float = 10.0) -> dict[str, Any]:
        return self._get_feature_state("territorydefense", timeout)

    def configure_territorydefense(
        self, settings: Mapping[str, Any], timeout: float = 10.0
    ) -> dict[str, Any]:
        return self._configure_feature(
            "territorydefense",
            settings,
            timeout,
            normalize_territorydefense_settings,
            save_territorydefense_settings,
        )

    def connect_territorydefense(self, timeout: float = 15.0) -> dict[str, Any]:
        return self._start_feature("territorydefense.connect", timeout)

    def start_territorydefense(self, timeout: float = 15.0) -> dict[str, Any]:
        return self._start_feature("territorydefense.start", timeout)

    def stop_territorydefense(self, timeout: float = 10.0) -> dict[str, Any]:
        return self._stop_feature("territorydefense.stop", timeout)

    def practice_snapshot(self) -> dict[str, Any]:
        return self.feature_snapshot("practice")

    def refresh_practice(self, timeout: float = 15.0) -> dict[str, Any]:
        return self._start_feature("practice.refresh", timeout)

    def set_practice_queue(
        self, jobs: Sequence[Mapping[str, Any]], timeout: float = 10.0
    ) -> dict[str, Any]:
        with self._settings_lock:
            self._ensure_feature_started("practice.queue.set", timeout)
            return self.send_command(
                "practice.queue.set", {"jobs": [dict(job) for job in jobs]}, timeout,
            )

    def start_practice(self, timeout: float = 15.0) -> dict[str, Any]:
        return self._start_feature("practice.start", timeout)

    def stop_practice(self, timeout: float = 75.0) -> dict[str, Any]:
        return self._stop_feature("practice.stop", timeout)

    def shutdown(self, timeout: float = 5.0) -> None:
        with self._lock:
            process = self._process
        if process is not None:
            self._stop_process(process, timeout)

    def _stop_process(self, process: _Process, timeout: float) -> None:
        with self._shutdown_lock:
            with self._lock:
                process.stopping = True
                alive = process.alive()
            child = process.child
            if alive and timeout > 0:
                try:
                    self._request(process, "shutdown", None, timeout)
                except (RuntimeError, TimeoutError):
                    pass
            with self._lock:
                with suppress(OSError):
                    child.stdin.close()
            try:
                code = child.wait(timeout=timeout if timeout > 0 else 0)
            except subprocess.TimeoutExpired:
                child.terminate()
                try:
                    code = child.wait(timeout=max(1.0, timeout))
                except subprocess.TimeoutExpired:
                    child.kill()
                    code = child.wait(timeout=max(1.0, timeout))
        self._finish(process, code)


_clients: dict[Path, SidecarClient] = {}
_clients_lock = threading.Lock()


def get_sidecar_client(root: Path | None = None) -> SidecarClient:
    key = (Path(root) if root is not None else portable_updater.app_root()).resolve()
    with _clients_lock:
        if key not in _clients:
            _clients[key] = SidecarClient(key)
        return _clients[key]


def loaded_sidecar_client() -> SidecarClient | None:
    """Return the default client if the shell already created it."""
    key = portable_updater.app_root().resolve()
    with _clients_lock:
        return _clients.get(key)


def is_busy() -> bool:
    with _clients_lock:
        return any(client.is_running_task() for client in _clients.values())


def is_feature_busy(feature: str) -> bool:
    with _clients_lock:
        return any(client.is_feature_busy(feature) for client in _clients.values())


def active_feature() -> str | None:
    with _clients_lock:
        for client in _clients.values():
            feature = client.active_feature()
            if feature is not None:
                return feature
        return None


def stop_all_if_loaded(timeout: float = 5.0) -> None:
    with _clients_lock:
        clients = tuple(_clients.values())
    for client in clients:
        client.shutdown(timeout)
