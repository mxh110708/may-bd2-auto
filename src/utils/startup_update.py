"""Pre-launch auto-update orchestration (runs before main window opens)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from src.compat.safe_json import write_text_atomic
from src.utils import plugin_manager, portable_updater

SKIP_FLAG = portable_updater.SKIP_STARTUP_UPDATE_FLAG
STARTUP_CHECK_TIMEOUT = 6
ACTION_CONTINUE = "continue"
ACTION_EXIT_FOR_APPLY = "exit_for_apply"

skipped_by_flag: bool = False
prelaunch_checked: bool = False
prelaunch_result: dict[str, Any] | None = None
prelaunch_error: str | None = None


def take_skip_flag(argv: list[str] | None = None) -> bool:
    """Remove all occurrences of ``--skip-startup-update`` from argv."""
    args = sys.argv if argv is None else argv
    found = False
    index = 0
    while index < len(args):
        if args[index] == SKIP_FLAG:
            args.pop(index)
            found = True
        else:
            index += 1
    return found


def _log_line(app_dir: Path, message: str) -> None:
    try:
        log_path = app_dir / "logs" / "portable-update.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {message}\n")
    except OSError:
        pass


def should_run_prelaunch(
    root: Path | None = None,
    *,
    skip_flag: bool = False,
    in_clone: bool = False,
    scheduled: bool = False,
) -> bool:
    if skip_flag or in_clone or scheduled:
        return False
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return False
    if not portable_updater.can_apply_in_place(root):
        return False
    cfg = portable_updater.load_updater_config(root)
    return bool(cfg.get("auto_update_on_start", False))


def run_update_dialog_subprocess(
    app_dir: Path,
    cfg: dict[str, Any],
    check_result: dict[str, Any],
    *,
    run=subprocess.run,
) -> tuple[str, Path | None]:
    """Launch the standalone pre-launch update dialog in a child process."""
    req_fd, req_name = tempfile.mkstemp(prefix="may_bd2_upd_req_", suffix=".json")
    os.close(req_fd)
    res_fd, res_name = tempfile.mkstemp(prefix="may_bd2_upd_res_", suffix=".json")
    os.close(res_fd)
    req_path = Path(req_name)
    res_path = Path(res_name)

    try:
        payload = {
            "app_dir": str(app_dir),
            "cfg": cfg,
            "local": asdict(check_result["local"]),
            "remote": asdict(check_result["remote"]),
            "behind_count": int(check_result.get("behind_count") or 0),
            "proxy_label": str(check_result.get("proxy_label") or ""),
        }
        write_text_atomic(req_path, json.dumps(payload, ensure_ascii=False))
        res_path.unlink(missing_ok=True)

        kwargs: dict[str, Any] = {"cwd": str(app_dir), "check": False}
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        run(
            [
                sys.executable,
                "-m",
                "src.ui.shell.startup_update_dialog",
                str(req_path),
                str(res_path),
            ],
            **kwargs,
        )

        if not res_path.is_file():
            return "skip", None
        result_data = json.loads(res_path.read_text(encoding="utf-8"))
        if not isinstance(result_data, dict):
            return "skip", None
        action = str(result_data.get("action") or "skip")
        staging_raw = str(result_data.get("staging_dir") or "").strip()
        if action == "apply" and staging_raw:
            staging_path = Path(staging_raw)
            if staging_path.is_dir():
                return "apply", staging_path
        return "skip", None
    finally:
        req_path.unlink(missing_ok=True)
        res_path.unlink(missing_ok=True)


def run_prelaunch_update(
    root: Path | None = None,
    *,
    skip_flag: bool = False,
    in_clone: bool = False,
    scheduled: bool = False,
    check_fn=None,
    dialog_runner=None,
    launch_apply=None,
) -> str:
    """Check for updates before opening the main window and show dialog if needed."""
    global skipped_by_flag, prelaunch_checked, prelaunch_result, prelaunch_error
    skipped_by_flag = bool(skip_flag)
    prelaunch_checked = False
    prelaunch_result = None
    prelaunch_error = None

    if not should_run_prelaunch(
        root,
        skip_flag=skip_flag,
        in_clone=in_clone,
        scheduled=scheduled,
    ):
        return ACTION_CONTINUE

    base = Path(root) if root is not None else portable_updater.app_root()
    cfg = portable_updater.load_updater_config(base)
    checker = check_fn or portable_updater.check_updates
    try:
        result = checker(root=base, cfg=cfg, timeout=STARTUP_CHECK_TIMEOUT)
    except Exception as exc:
        _log_line(base, f"启动时检查主程序更新失败： {exc}")
        prelaunch_checked = True
        prelaunch_error = str(exc)
        return ACTION_CONTINUE

    prelaunch_checked = True
    prelaunch_result = result
    if not result.get("has_update"):
        try:
            if plugin_manager.has_auto_update_enabled_plugins(base):
                pending, updated = plugin_manager.sync_auto_update_plugins(
                    root=base, cfg=cfg, timeout=STARTUP_CHECK_TIMEOUT,
                )
                result.update(plugin_updates=pending, plugin_auto_updated=updated)
        except Exception as exc:
            _log_line(base, f"启动时检查扩展插件更新失败：{exc}")
        return ACTION_CONTINUE

    runner = dialog_runner or run_update_dialog_subprocess
    try:
        action, staging_dir = runner(base, cfg, result)
    except Exception as exc:
        _log_line(base, f"启动更新窗口失败： {exc}")
        shutil.rmtree(base / "_update_staging", ignore_errors=True)
        return ACTION_CONTINUE

    if action == "apply" and staging_dir is not None and Path(staging_dir).is_dir():
        _log_line(base, f"主程序更新包已暂存至 {staging_dir}，正在应用更新")
        applier = launch_apply or portable_updater.launch_detached_apply
        applier(base, Path(staging_dir), extra_args=(SKIP_FLAG,))
        return ACTION_EXIT_FOR_APPLY

    shutil.rmtree(base / "_update_staging", ignore_errors=True)
    _log_line(base, "已跳过本次启动更新，继续打开当前版本")
    return ACTION_CONTINUE
