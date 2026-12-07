"""Offline Soul settings and the optional sidecar's JSONL client."""

from __future__ import annotations

import json
import logging
import subprocess
import threading
from collections.abc import Callable, Sequence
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
    path = soul_settings_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}-{uuid4().hex}.tmp")
    stored = {
        "WorkerLimit": settings["workerLimit"],
        "ChapterCandidates": settings["chapterCandidates"],
    }
    try:
        temporary.write_text(json.dumps(stored, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return settings


@dataclass
class _Process:
    child: subprocess.Popen[str]
    ready: Future[dict[str, Any]] = field(default_factory=Future)
    pending: dict[str, Future[dict[str, Any]]] = field(default_factory=dict)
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
        self._status: dict[str, Any] = {"state": "ready"}
        self._settings = load_soul_settings(self.root)
        self._running = False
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
        with self._lock:
            return self._running and self._process is not None and self._process.alive()

    def snapshot(self) -> dict[str, Any]:
        """Read cached state without sending a command or starting the sidecar."""
        with self._lock:
            alive = self._process is not None and self._process.alive()
            return {
                "type": "soul.state",
                "status": deepcopy(self._status) if alive else {"state": "ready"},
                "settings": deepcopy(self._settings) if alive else load_soul_settings(self.root),
                "running": alive and self._running,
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
                self._running = False
                self._status = {"state": "ready"}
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
        state_event = kind in ("ready", "soul.status", "soul.state")
        with self._lock:
            if self._process is not process:
                return
            if state_event:
                self._status = event.get("status", self._status)
                self._settings = event.get("settings", self._settings)
                self._running = event.get("running", self._running)
            if kind == "ready" and not process.ready.done():
                process.ready.set_result(event)
            if kind == "ack" and event.get("cmd") == "soul.start":
                # The server sends its final running=false after the start ack.
                self._running = True
            request_id = event.get("id")
            pending = process.pending.pop(request_id, None) if isinstance(request_id, str) else None
            if pending is not None:
                if kind == "error":
                    pending.set_exception(RuntimeError(event.get("message") or "扩展引擎命令失败"))
                else:
                    pending.set_result(event)
        if state_event:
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
                self._running = False
                self._status = {"state": "ready"}
            with suppress(OSError):
                process.child.stdin.close()
            error = RuntimeError("扩展引擎已退出")
            if not process.ready.done():
                process.ready.set_exception(error)
            for request in process.pending.values():
                request.set_exception(error)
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
            process.pending[request_id] = pending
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
            with self._lock:
                self._settings = settings
            return self.snapshot()

    def start_soul(self, resume: bool = True, timeout: float = 15.0) -> dict[str, Any]:
        from src.ui.shell import clone_flow, data
        from src.utils import clone_desktop

        with task_start_lock:
            controller = getattr(getattr(data.og(), "app", None), "start_controller", None)
            if (
                data.busy()
                or getattr(controller, "starting", False) is True
                or (not clone_desktop.in_clone() and clone_flow.busy_in_clone())
            ):
                raise RuntimeError(SOUL_START_BLOCKED)
            self.ensure_started(timeout)
            try:
                return self.send_command("soul.start", {"resume": bool(resume)}, timeout)
            except TimeoutError:
                self.shutdown()
                raise

    def pause_soul(self, timeout: float = 10.0) -> dict[str, Any]:
        if self.is_process_alive():
            return self.send_command("soul.pause", timeout=timeout)
        return {"type": "ack", "cmd": "soul.pause", "ok": True}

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


def stop_all_if_loaded(timeout: float = 5.0) -> None:
    with _clients_lock:
        clients = tuple(_clients.values())
    for client in clients:
        client.shutdown(timeout)
