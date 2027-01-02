"""Read-only side of MayAuto.DesktopClone.v1. Only the viewer owns a login.

The endpoint file only routes messages. Both process-lifetime markers and WTS
must agree. A child process never changes its binding after the first login.
"""

from __future__ import annotations

import ctypes
import os
import re
import time
import uuid
from ctypes import wintypes as w
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

SHARED = r"Global\MayAuto.DesktopClone.v1"
AP = SHARED + ".AP"
BD2 = SHARED + ".BD2"
LEGACY = r"Local\bd2-auto-clone-desktop"
PEER = "May AP Auto 正在使用桌面分身，请先在该程序中结束分身。"
BUSY = "已有桌面分身或分身正在注销。请先结束原分身，等待 Windows 完成注销。"
UNKNOWN = "无法确认桌面分身归属，已停止操作。请检查原分身及 Windows 登录状态。"
HARDWARE = "请先关闭 RDP 硬件编码。无法读取编码策略时不能启动分身。"
LOST = "桌面分身连接已断开或登录已变化，任务已暂停。请检查原分身。"


@lru_cache(maxsize=1)
def _api():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenMutexW.argtypes = (w.DWORD, w.BOOL, w.LPCWSTR)
    kernel.OpenMutexW.restype = w.HANDLE
    kernel.CloseHandle.argtypes = (w.HANDLE,)
    wts = ctypes.WinDLL("wtsapi32", use_last_error=True)
    wts.WTSGetChildSessionId.argtypes = (ctypes.POINTER(w.DWORD),)
    wts.WTSQuerySessionInformationW.argtypes = (
        w.HANDLE,
        w.DWORD,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(w.DWORD),
    )
    wts.WTSFreeMemory.argtypes = (ctypes.c_void_p,)
    wts.WTSFreeMemory.restype = None
    return kernel, wts


def _present(name: str) -> bool:
    kernel, _ = _api()
    handle = kernel.OpenMutexW(0x100000, False, name)
    if not handle:
        error = ctypes.get_last_error()
        if error == 2:
            return False
        raise OSError(error, UNKNOWN)
    kernel.CloseHandle(handle)
    return True


def _session() -> int:
    from src.utils import clone_desktop

    value = clone_desktop._session_of(os.getpid())
    if not value or value == 0xFFFFFFFF:
        raise OSError(UNKNOWN)
    return value


def child_id() -> int | None:
    _, wts = _api()
    value = w.DWORD(0xFFFFFFFF)
    ctypes.set_last_error(0)
    if not wts.WTSGetChildSessionId(ctypes.byref(value)):
        code = ctypes.get_last_error()
        if code == 1168:
            return None
        raise OSError(code, UNKNOWN)
    if value.value == 0xFFFFFFFF:
        return None
    if value.value in (0, _session()):
        raise OSError(UNKNOWN)
    return value.value


class _Info(ctypes.Structure):
    _fields_ = [
        ("state", w.DWORD),
        ("session", w.DWORD),
        ("counters", w.DWORD * 6),
        ("station", w.WCHAR * 32),
        ("domain", w.WCHAR * 17),
        ("user", w.WCHAR * 21),
        ("connect", ctypes.c_longlong),
        ("disconnect", ctypes.c_longlong),
        ("input", ctypes.c_longlong),
        ("logon", ctypes.c_longlong),
        ("now", ctypes.c_longlong),
    ]


def _logon(session: int) -> int:
    _, wts = _api()
    buf, size = ctypes.c_void_p(), w.DWORD()
    if not wts.WTSQuerySessionInformationW(
        None, session, 24, ctypes.byref(buf), ctypes.byref(size)
    ):
        raise OSError(UNKNOWN)
    try:
        if not buf.value or size.value < ctypes.sizeof(_Info):
            raise OSError(UNKNOWN)
        info = _Info.from_address(buf.value)
        if info.session != session or info.logon <= 0:
            raise OSError(UNKNOWN)
        return info.logon
    finally:
        if buf.value:
            wts.WTSFreeMemory(buf)


@dataclass(frozen=True)
class Endpoint:
    token: str
    parent: int
    session: int
    logon: int


def _directory() -> Path:
    from src.utils import clone_desktop

    return clone_desktop.DATA_DIR


def endpoint(*, inside=False, live=True) -> Endpoint | None:
    try:
        if _present(AP) or not _present(SHARED) or not _present(BD2):
            return None
        fields = (_directory() / "session-owner.txt").read_text("utf-8-sig").split()
        if len(fields) != 4 or not re.fullmatch("[a-f0-9]{32}", fields[0]):
            return None
        dest = Endpoint(fields[0], *map(int, fields[1:]))
        if not (0 < dest.session < 0xFFFFFFFF and 0 < dest.parent < 0xFFFFFFFF):
            return None
        if dest.parent == dest.session or dest.logon <= 0:
            return None
        if inside:
            if dest.session != _session():
                return None
        elif dest.parent != _session() or child_id() != dest.session or not _present(LEGACY):
            return None
        if _logon(dest.session) != dest.logon or not _present(
            f"{BD2}.Owner.{dest.token}.{dest.session}.{dest.logon}"
        ):
            return None
        if live and not _present(BD2 + ".Live." + dest.token):
            return None
        return dest
    except (AttributeError, OSError, ValueError, OverflowError):
        return None


def _software() -> bool:
    import winreg

    try:
        path = r"SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            value, kind = winreg.QueryValueEx(key, "AVCHardwareEncodePreferred")
            return kind == winreg.REG_DWORD and value == 0
    except FileNotFoundError:
        return True


def conflict(*, maintenance=False) -> str | None:
    """Advisory only. The host must acquire the mutex and repeat the checks."""
    try:
        if _present(AP):
            return PEER
        if _present(SHARED) or _present(BD2) or _present(LEGACY):
            if maintenance or endpoint() is None:
                return BUSY
        elif child_id() is not None:
            return BUSY
        if not maintenance and not _software():
            return HARDWARE
    except (AttributeError, ImportError, OSError, ValueError):
        return UNKNOWN
    return None


_bound: Endpoint | None = None


def preparing(token: str) -> bool:
    try:
        return bool(
            re.fullmatch("[0-9a-f]{32}", token)
            and not _present(AP)
            and _present(SHARED)
            and _present(BD2)
            and _present(LEGACY)
            and _present(BD2 + ".Preparing." + token)
            and child_id() is None
        )
    except (OSError, AttributeError):
        return False


def bound() -> Endpoint | None:
    return _bound


def bind_inside() -> bool:
    global _bound
    found = endpoint(inside=True)
    if found is None or (_bound is not None and _bound != found):
        return False
    _bound = found
    return True


def input_allowed() -> bool:
    from src.utils import clone_desktop

    if _bound is None and not clone_desktop.launched_in_clone():
        return True
    return bind_inside()


def require_input() -> None:
    if not input_allowed():
        from ok.task.exceptions import TaskDisabledException

        raise TaskDisabledException(LOST)


def request_end(how: str, *, inside: bool, timeout: float, expected=None) -> bool:
    """Send a bounded, viewer-specific request. Deleting the request is not an ACK."""
    target = endpoint(inside=inside, live=False)
    if target is None or how not in ("move", "end") or timeout <= 0:
        return False
    if (inside and target != _bound) or (expected is not None and expected != target):
        return False
    folder = _directory()
    nonce = uuid.uuid4().hex
    request = folder / f"request-{target.token}.txt"
    temporary = folder / f"request-{nonce}.tmp"
    ack = folder / f"ack-{nonce}.txt"
    from src.utils.press_confirm import wait_for

    expires = int((time.time() + min(10, timeout)) * 10_000_000) + 116444736000000000
    try:
        temporary.write_text(f"{how} {nonce} {expires}", encoding="ascii")
        # Windows rename fails if another request is already pending.
        temporary.rename(request)
        accepted = False

        def finished():
            nonlocal accepted
            if not accepted and ack.is_file():
                result = ack.read_text("utf-8-sig").strip()
                if result == "refused":
                    return "refused"
                accepted = result == "ok"
            if accepted and (
                inside or (child_id() is None and not _present(SHARED) and not _present(LEGACY))
            ):
                return "ok"
            return None

        return wait_for(finished, timeout, sleep=time.sleep, clock=time.monotonic, poll=0.2) == "ok"
    except (OSError, ValueError):
        return False
    finally:
        for path in (temporary, ack):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
