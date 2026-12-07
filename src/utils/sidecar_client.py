"""Offline settings and the optional sidecar's JSONL client."""

from __future__ import annotations

import json
import logging
import math
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future
from contextlib import suppress
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from src.utils import plugin_manager, portable_updater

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
}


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
    temporary = path.with_name(f".{path.name}-{uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(stored, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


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
        self._starting: str | None = None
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

    def is_process_alive(self) -> bool:
        with self._lock:
            return self._process is not None and self._process.alive()

    def is_running_task(self) -> bool:
        return self.active_feature() is not None

    def is_feature_busy(self, feature: str) -> bool:
        with self._lock:
            state = self._features.get(feature)
            return feature == self._starting or (
                state is not None
                and self._process is not None
                and self._process.alive()
                and state.busy()
            )

    def active_feature(self) -> str | None:
        with self._lock:
            if self._starting is not None:
                return self._starting
            if self._process is not None and self._process.alive():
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
        if not status and feature in ("soul", "lastnight"):
            status = {"state": "ready"}
        return {
            "type": f"{feature}.state",
            "status": status,
            "settings": settings if settings is not None else _LOAD_SETTINGS[feature](self.root),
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
                        self._emit("error", "扩展引擎返回了无效的消息")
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
                    if line.strip():
                        self._emit("log", "warn", line.rstrip())
        except OSError:
            logger.exception("Could not read sidecar stderr")

    def _receive(self, process: _Process, event: dict[str, Any]) -> None:
        kind = event["type"]
        feature, _, part = kind.partition(".")
        state_event = feature in self._features and part in ("status", "state")
        with self._lock:
            if self._process is not process:
                return
            if state_event:
                self._features[feature].update(event)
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
                state = self._features[cmd.split(".")[0]]
                # A fast connect or read may already have published its final status.
                if pending is None or state.revision == pending.start_revision:
                    state.running = True
            if pending is not None:
                if kind == "error":
                    pending.response.set_exception(
                        RuntimeError(event.get("message") or "扩展引擎命令失败")
                    )
                else:
                    pending.response.set_result(event)
        if state_event or kind == "ready":
            self._emit("status", event)
        elif kind == "log":
            self._emit("log", str(event.get("level", "info")), str(event.get("message", "")))
        elif kind == "error":
            self._emit("error", str(event.get("message") or "扩展引擎命令失败"))

    def _finish(self, process: _Process, code: int) -> None:
        with self._lock:
            was_current = self._process is process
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
        if was_current:
            if code != 0 and not process.stopping:
                self._emit("error", f"扩展引擎异常退出（退出代码 {code}）")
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
            revision = (
                self._features[cmd.split(".")[0]].revision if cmd in _START_COMMANDS else None
            )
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

    def send_command(
        self, cmd: str, payload: dict[str, Any] | None = None, timeout: float = 10.0
    ) -> dict[str, Any]:
        with self._lock:
            process = self._process
        if process is None:
            raise RuntimeError("扩展引擎未运行")
        return self._request(process, cmd, payload, timeout)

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
                    self.ensure_started(timeout)
                    try:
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
