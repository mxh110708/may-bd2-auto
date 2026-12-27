"""仅恢复工具实际静音的游戏音频输出，不改系统音量或已手动静音的设备。

Windows 会分别记住各输出设备的静音状态。任务期间定期查找新增设备，任务结束
或关闭游戏前恢复。游戏崩溃或设备离线时按输出设备保留恢复记录，待重新连接后重试。
没有来源记录的历史静音仅由用户在设置页主动解除。
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
from pathlib import Path

from ok import Logger

from src.compat.safe_json import read_text_retrying, write_text_atomic
from src.utils.stop_exc import reraise_if_stopping

logger = Logger.get_logger(__name__)

ROOT = Path(__file__).resolve().parents[2]
SETTINGS_FILE = ROOT / "configs" / "game_sound.json"
MUTE_KEY = "mute_while_running"
# The game process this tool muted, the outputs it muted it on (and whether it
# was muted on all of them already), per Windows session: the tool in 桌面分身
# shares this file with the one outside.
MUTED_KEY = "muted"
# Owed unmutes: {output id: {"pid": game that closed muted, "since":
# time.time() it was found closed (0 = not known)}}.  ANY_OUTPUT: written by a
# version before 2026-12-22, which did not save the output.
OWED_KEY = "owed"
ANY_OUTPUT = ""
# A game that just opened may have no sound yet; look again after this long.
RETRY_SECONDS = 3.0
# Its sound was looked at: next look (another output in use) after this long.
LOOK_AGAIN_SECONDS = 30.0
# Outputs kept in each list of the file (the newest).
MAX_OUTPUTS = 30
# A game opened up to this long before the muted one was found closed still
# counts as "opened after it" (the tool looks once a second, clocks differ).
START_SLACK_SECONDS = 5.0


def _read() -> dict:
    try:
        # A file busy for a moment (the tool in 桌面分身, an antivirus scan) read
        # as empty would be written back empty: setting and owed unmute lost.
        saved = json.loads(read_text_retrying(SETTINGS_FILE))
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


def _write(saved: dict) -> bool:
    try:
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(SETTINGS_FILE, json.dumps(saved))
        return True
    except OSError as exc:
        logger.warning(f"游戏静音：无法保存设置（{exc}）。")
        return False


def enabled() -> bool:
    """Read from the file each time: the tool in 桌面分身 shares the configs folder."""
    return _read().get(MUTE_KEY) is True


def set_enabled(on: bool) -> None:
    with _lock:
        saved = _read()
        saved[MUTE_KEY] = on is True
        # 旧版本的检查清单和“逐台强制解除静音”请求不再授权任何操作。
        saved.pop("give_back_done", None)
        _owed_check["at"] = 0.0
        _write(saved)


# ------------------------------------------------------------------ mixer


class _Mixer:
    """The game's entries in the Windows volume mixer (pycaw); tests use a fake."""

    @staticmethod
    def volumes(pid: int) -> list:
        """``(output id, volume)`` on every output in use, not only the default
        one: Windows remembers a mute per output."""
        import comtypes
        from pycaw.api.audioclient import ISimpleAudioVolume
        from pycaw.api.audiopolicy import IAudioSessionControl2, IAudioSessionManager2
        from pycaw.constants import DEVICE_STATE, EDataFlow
        from pycaw.utils import AudioUtilities

        outputs = AudioUtilities.GetDeviceEnumerator().EnumAudioEndpoints(
            EDataFlow.eRender.value, DEVICE_STATE.ACTIVE.value
        )
        sounds = []
        for index in range(outputs.GetCount()):
            try:
                device = outputs.Item(index)
                output = _output_key(device.GetId())
                manager = device.Activate(
                    IAudioSessionManager2._iid_, comtypes.CLSCTX_ALL, None
                ).QueryInterface(IAudioSessionManager2)
                sessions = manager.GetSessionEnumerator()
                for number in range(sessions.GetCount()):
                    control = sessions.GetSession(number).QueryInterface(IAudioSessionControl2)
                    if control.GetProcessId() == pid:
                        sounds.append((output, control.QueryInterface(ISimpleAudioVolume)))
            except Exception as exc:  # unplugged just now: the others still count
                reraise_if_stopping()
                logger.warning(f"游戏静音：无法读取输出设备 ({exc})")
        return sounds


def _output_key(device_id) -> str:
    """The GUID at the end of an output's id.  The number before it is the
    Windows session for 桌面分身's remote audio ({3.0.0.00000004}.{…}, then
    …05 the next time the clone opens; 2K 2026-12-22): the same output."""
    return str(device_id).rpartition("}.")[2]


mixer = _Mixer()


def pid_of(hwnd: int) -> int:
    """The process of a window (0 when there is none or not on Windows)."""
    if not hwnd or sys.platform != "win32":
        return 0
    pid = ctypes.c_ulong(0)
    try:
        ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
    except Exception:
        reraise_if_stopping()
        return 0
    return int(pid.value)


def _process_exists(pid: int) -> bool | None:
    """None when it cannot tell (no psutil, not Windows)."""
    if not pid:
        return False
    try:
        import psutil
    except ImportError:
        return None
    try:
        return bool(psutil.pid_exists(pid))
    except Exception:
        reraise_if_stopping()
        return None


def _process_started(pid: int) -> float | None:
    """When the process started (``time.time()``); None when not known."""
    try:
        import psutil

        return float(psutil.Process(pid).create_time())
    except Exception:
        reraise_if_stopping()
        return None


def _session_key() -> str:
    if sys.platform != "win32":
        return "0"
    session = ctypes.c_ulong(0)
    try:
        ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session))
    except Exception:
        reraise_if_stopping()
        return "0"
    return str(session.value)


def _volumes(pid: int) -> dict[str, list]:
    """The game's sounds by output id."""
    found: dict[str, list] = {}
    if not pid:
        return found  # process 0 is Windows' own system sounds
    try:
        for output, volume in mixer.volumes(pid):
            found.setdefault(output, []).append(volume)
    except Exception as exc:
        reraise_if_stopping()
        logger.warning(f"游戏静音：无法读取音量混合器 ({exc})")
    return found


def _mute_state(volume) -> bool | None:
    try:
        return bool(volume.GetMute())
    except Exception:
        reraise_if_stopping()
        return None


def _set_mute(volumes: list, mute: bool) -> bool:
    """False when any of them did not take it."""
    done = True
    for volume in volumes:
        try:
            volume.SetMute(1 if mute else 0, None)
            done = bool(volume.GetMute()) == mute and done
        except Exception as exc:
            reraise_if_stopping()
            logger.warning(f"游戏静音：无法更改静音状态 ({exc})")
            done = False
    return done


def _unmute(pid: int, outputs: list) -> list:
    """Give the sound back on these outputs; those where it could not be done
    (game closed, output unplugged, mixer error) are returned: still owed."""
    found = _volumes(pid)
    given = {
        output
        for output, volumes in found.items()
        if (output in outputs or (ANY_OUTPUT in outputs and len(found) == 1))
        and _set_mute(volumes, False)
    }
    return [
        output for output in outputs if output not in given and not (output == ANY_OUTPUT and given)
    ]


def _names(outputs) -> str:
    """The end of each output's id, to tell them apart in a player's log."""
    return ", ".join(output.rstrip("}")[-8:] or "任意" for output in outputs) or "无"


# ------------------------------------------------------------------ runs

_lock = threading.RLock()
# What this tool muted: the game process and the outputs (none: it was muted
# on all of them already).
_held: dict = {"pid": 0, "outputs": []}
_retry = {"pid": 0, "at": 0.0}
# Games the tool is closing: their sound was given back first; never muted again.
_closing: set[int] = set()
# Next time the game ``pid`` with no run going is looked at for an owed unmute.
_owed_check = {"pid": 0, "at": 0.0}


def holding() -> bool:
    return bool(_held["pid"])


def follow(running: bool, pid: int, now: float | None = None) -> None:
    """Called about once a second: mute the game while a run goes, give the
    sound back when it ends (also when the player turns the setting off)."""
    now = time.monotonic() if now is None else now
    with _lock:
        if pid and _closing and pid not in _closing:
            _closing.clear()  # a new game opened
        want = bool(running and pid and pid not in _closing and enabled())
        if _held["pid"] and (not want or _held["pid"] != pid):
            restore()
        if want:
            _mute(pid, now)
        elif not want and pid and not _held["pid"]:
            _pay_owed(pid, now)


def _owed(saved: dict) -> dict[str, dict]:
    """Owed unmutes by output (a file of an older version has just one)."""
    owed = saved.get(OWED_KEY)
    if not isinstance(owed, dict):
        return {}
    if "pid" in owed or "since" in owed:
        return {ANY_OUTPUT: owed}
    return {output: entry for output, entry in owed.items() if isinstance(entry, dict)}


def _save_owed(saved: dict, owed: dict[str, dict]) -> None:
    if owed:
        # An output that never comes back is not kept for good.
        saved[OWED_KEY] = dict(list(owed.items())[-MAX_OUTPUTS:])
    else:
        saved.pop(OWED_KEY, None)


def _due(pid: int, owed: dict[str, dict]) -> list:
    """The outputs with an owed unmute for this game: the one that closed
    muted, or one opened after it closed (Windows gave it the remembered mute)."""
    return [output for output, entry in owed.items() if _owed_for(pid, entry)]


def _owed_for(pid: int, entry: dict) -> bool:
    try:
        owed_pid = int(entry.get("pid") or 0)
        since = float(entry.get("since") or 0.0)
    except (TypeError, ValueError, OverflowError):
        return False
    if owed_pid <= 0:
        return False
    if pid == owed_pid or since <= 0:
        return True
    started = _process_started(pid)
    return started is None or started >= since - START_SLACK_SECONDS


def _mark_outputs(mark: dict) -> list:
    """The outputs a saved mark muted ([] when all were muted before)."""
    if mark.get("was_muted") is not False or not mark.get("pid"):
        return []
    if "outputs" not in mark:
        return [ANY_OUTPUT]  # 旧版本明确记录了工具执行过静音，但没有设备名。
    outputs = mark["outputs"]
    if not isinstance(outputs, list):
        return []
    return [name for name in outputs if isinstance(name, str) and name]


def _mute(pid: int, now: float) -> None:
    if _retry["pid"] == pid and now < _retry["at"]:
        return
    found = _volumes(pid)
    _retry.update(pid=pid, at=now + RETRY_SECONDS)
    if not found:
        return
    saved = _read()
    if saved.get(MUTE_KEY) is not True:
        return
    changed = _adopt_stale_marks(saved)
    owed = _owed(saved)
    due = _due(pid, owed)
    continuing = _held["pid"] == pid
    outputs = list(_held["outputs"]) if continuing else []
    newly_muted = []
    for output, volumes in found.items():
        if not output or not volumes:
            continue
        pending = output in due or (ANY_OUTPUT in due and len(found) == 1)
        states = [_mute_state(volume) for volume in volumes]
        if None in states:
            continue
        if not pending and output not in outputs and any(states):
            # 同一设备的多个会话共用恢复记录。已有手动静音时不能把整组登记为本次操作。
            continue
        if not all(states):
            # 只登记已成功改变的设备。被系统拒绝的操作不能授权日后解除静音。
            muted = [
                volume
                for volume, state in zip(volumes, states)
                if not state and _set_mute([volume], True)
            ]
            if not muted:
                continue
            newly_muted.extend(muted)
        if output not in outputs:
            outputs.append(output)
        if pending:
            owed.pop(output, None)
            if len(found) == 1:
                owed.pop(ANY_OUTPUT, None)
            changed = True
    if continuing and not changed and outputs == _held["outputs"]:
        return
    _save_owed(saved, owed)
    marks = saved.get(MUTED_KEY) if isinstance(saved.get(MUTED_KEY), dict) else {}
    marks[_session_key()] = {"pid": pid, "was_muted": not outputs, "outputs": outputs}
    saved[MUTED_KEY] = marks
    if _write(saved) is False:
        # 无法留下恢复记录时，撤销本次刚执行的静音。既有设备仍由原记录负责。
        _set_mute(newly_muted, False)
        return
    _held.update(pid=pid, outputs=outputs)
    logger.info(f"游戏静音：任务期间由工具静音的设备 {_names(outputs)}（进程 {pid}）。")


def restore_current(pid: int) -> bool | None:
    """用户主动修复当前游戏的静音。只处理本次找到的设备，不创建后续操作。"""
    with _lock:
        if not pid or holding():
            return None
        found = _volumes(pid)
        if not found:
            return None
        restored = [output for output, volumes in found.items() if _set_mute(volumes, False)]
        saved = _read()
        owed = _owed(saved)
        if owed:
            for output in restored:
                owed.pop(output, None)
            if len(restored) == len(found):
                owed.pop(ANY_OUTPUT, None)
            _save_owed(saved, owed)
            _write(saved)
        return len(restored) == len(found)


def restore() -> None:
    """Give the sound back now (run ended, setting off, tool closing).

    Nothing held: nothing to do; an owed unmute saved earlier stays saved.
    """
    with _lock:
        pid, outputs = _held["pid"], _held["outputs"]
        _held.update(pid=0, outputs=[])
        _retry.update(pid=0, at=0.0)
        if pid:
            _give_back(pid, outputs, time.time(), "任务结束")


def _give_back(pid: int, outputs: list, since: float, why: str) -> None:
    """Unmute the game this tool muted; what cannot be done now is owed."""
    left = _unmute(pid, outputs) if outputs else []
    _forget_mark(pid, left, since)
    if left:
        logger.info(
            f"游戏静音：{why}，游戏已关闭或设备未连接"
            f"（进程 {pid}，设备 {_names(left)}），将在设备可用时恢复声音。"
        )
    elif outputs:
        logger.info(f"游戏静音：{why}，已恢复游戏声音（进程 {pid}，设备 {_names(outputs)}）。")


def before_close(pids) -> None:
    """The tool is about to close these game processes: give the sound back
    first, so Windows does not remember the game as muted, and do not mute
    them again while they close."""
    pids = {int(pid) for pid in pids or () if pid}
    if not pids:
        return
    with _lock:
        _closing.update(pids)
        if _held["pid"] in pids:
            restore()


def cancel_close(pids) -> None:
    with _lock:
        _closing.difference_update(pids)


def _forget_mark(pid: int, left: list, since: float) -> None:
    """This session's game is not muted any more, except on ``left``: owed."""
    saved = _read()
    marks = saved.get(MUTED_KEY)
    if isinstance(marks, dict):
        marks.pop(_session_key(), None)
    if left:
        owed = _owed(saved)
        owed.update({output: {"pid": int(pid), "since": float(since)} for output in left})
        _save_owed(saved, owed)
        _owed_check["at"] = 0.0
    _write(saved)


def _adopt_stale_marks(saved: dict) -> bool:
    """Marks of another Windows session (桌面分身) whose game is gone (the
    clone logged off mid-run): its tool will not give the sound back, the next
    game opens muted.  Turned into owed unmutes here; True when any was."""
    marks = saved.get(MUTED_KEY)
    if not isinstance(marks, dict):
        return False
    changed = False
    for key in list(marks):
        if key == _session_key():
            continue
        mark = marks[key]
        if not isinstance(mark, dict) or mark.get("was_muted"):
            continue
        try:
            pid = int(mark.get("pid") or 0)
        except (TypeError, ValueError):
            pid = 0
        if _process_exists(pid) is not False:
            continue  # still running there, or cannot tell
        marks.pop(key)
        owed = _owed(saved)
        owed.update({output: {"pid": pid, "since": 0.0} for output in _mark_outputs(mark)})
        _save_owed(saved, owed)
        changed = True
    return changed


def _pay_owed(pid: int, now: float) -> None:
    """The game is open with no run going: unmute it where that is owed."""
    if pid == _owed_check["pid"] and now < _owed_check["at"]:
        return
    _owed_check.update(pid=pid, at=now + RETRY_SECONDS)
    saved = _read()
    changed = _adopt_stale_marks(saved)
    owed = _owed(saved)
    due = _due(pid, owed)
    found = _volumes(pid) if due else {}
    if found:
        _owed_check["at"] = now + LOOK_AGAIN_SECONDS
    for output, volumes in found.items():
        if output not in due and not (ANY_OUTPUT in due and len(found) == 1):
            continue
        if not _set_mute(volumes, False):
            _owed_check["at"] = now + RETRY_SECONDS
            continue
        owed.pop(output, None)
        if len(found) == 1:
            owed.pop(ANY_OUTPUT, None)
        changed = True
        logger.info(f"游戏静音：设备重新可用，已恢复声音（进程 {pid}，设备 {_names([output])}）。")
    if changed:
        _save_owed(saved, owed)
        _write(saved)


def restore_left_over() -> None:
    """At start: a tool that closed mid-run left the game muted; unmute it."""
    with _lock:
        marks = _read().get(MUTED_KEY)
        mark = marks.get(_session_key()) if isinstance(marks, dict) else None
        if not isinstance(mark, dict):
            return
        try:
            pid = int(mark.get("pid") or 0)
        except (TypeError, ValueError):
            pid = 0
        # When a game that is gone closed is not known: since 0.
        _give_back(pid, _mark_outputs(mark), 0.0, "上次任务意外终止")
