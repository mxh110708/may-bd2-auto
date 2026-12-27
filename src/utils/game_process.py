"""Whether the game runs on this Windows session.

Used to tell a game that closed by itself (闪退) from a page the tool could
not read, to open the game before a run when it is closed, and to close it
after a clean 一键日常 when the player asked for that.
"""

from __future__ import annotations

import ctypes
import os

from src.compat import real_pc_guard
from src.game_path import get_game_exe_names
from src.utils.stop_exc import reraise_if_stopping

CLOSE_WAIT_SECONDS = 15.0


def find_game_window() -> int | None:
    import win32gui

    found: list[int] = []

    def visit(hwnd, _):
        if not (
            win32gui.IsWindowVisible(hwnd) and win32gui.GetClassName(hwnd) == "UnityWndClass"
        ):
            return
        # By title, or by the game's exe for clients whose title differs
        # (Leo 2026-10-06: it must work on other players' PCs too).
        if win32gui.GetWindowText(hwnd) == "BrownDust II" or _is_game_process(hwnd):
            found.append(hwnd)

    win32gui.EnumWindows(visit, None)
    return found[0] if found else None


def _is_game_process(hwnd) -> bool:
    try:
        import psutil
        import win32process

        _thread, pid = win32process.GetWindowThreadProcessId(hwnd)
        return psutil.Process(pid).name().lower() == "browndust ii.exe"
    except Exception:
        reraise_if_stopping()
        return False


def _game_processes() -> list | None:
    """The game's processes on this Windows session; None when it cannot tell."""
    try:
        import psutil
    except ImportError:
        return None
    try:
        session_of = ctypes.windll.kernel32.ProcessIdToSessionId
    except AttributeError:
        return None
    names = {name.lower() for name in get_game_exe_names()}
    own = ctypes.c_ulong(0)
    own_read = session_of(os.getpid(), ctypes.byref(own))
    found = []
    unread = []
    elsewhere = []
    for process in psutil.process_iter(["pid", "name"]):
        if (process.info.get("name") or "").lower() not in names:
            continue
        session = ctypes.c_ulong(0)
        if not own_read or not session_of(process.info["pid"], ctypes.byref(session)):
            unread.append(process)
        elif session.value == own.value:
            found.append(process)
        else:
            elsewhere.append(process)
    if not unread and not elsewhere:
        return found
    # 会话编号不可读或与窗口不一致时，用当前桌面可见窗口的进程号核对。
    shown = _pids_with_windows()
    if shown is not None:
        found.extend(process for process in unread + elsewhere if process.pid in shown)
    # An unread one without a window here (yet): maybe this session's game
    # still opening.  One read as another session's is not ours: closed.
    return found or (None if unread else [])


def _pids_with_windows() -> set[int] | None:
    """Processes owning a visible top-level window on this desktop; None when
    it cannot tell."""
    try:
        import win32gui
        import win32process
    except ImportError:
        return None
    pids: set[int] = set()

    def visit(hwnd, _):
        if win32gui.IsWindowVisible(hwnd):
            pids.add(win32process.GetWindowThreadProcessId(hwnd)[1])

    try:
        win32gui.EnumWindows(visit, None)
    except Exception:
        reraise_if_stopping()
        return None
    return pids


_REAL_GAME_PROCESSES = _game_processes


def game_running() -> bool | None:
    """BrownDust II runs on this Windows session (not only on a 桌面分身).

    None when it cannot tell (no psutil, not Windows).
    """
    found = _game_processes()
    return None if found is None else bool(found)


def game_opened() -> tuple[frozenset[int], float | None] | None:
    """Which game processes run on this Windows session, and since when.

    (pids, earliest start time as ``time.time()``); the time is None when
    Windows would not say.  None when it cannot tell at all (no psutil, not
    Windows).  The auto-login uses it to tell a game the player opened long
    ago from one still opening, and a new opening from the same game.
    """
    found = _game_processes()
    if found is None:
        return None
    pids = frozenset(process.pid for process in found)
    started = []
    for process in found:
        try:
            started.append(float(process.create_time()))
        except Exception:
            reraise_if_stopping()
            # Gone, or access refused: say "not known" rather than guess.
            return pids, None
    return pids, (min(started) if started else None)


def _press_alt_f4(pids: set[int]) -> int:
    """What Alt+F4 does (WM_SYSCOMMAND SC_CLOSE) to each visible game window;
    sent to the window, so it works without the focus and in a 桌面分身."""
    import win32con
    import win32gui
    import win32process

    pressed = []

    def visit(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        _thread, pid = win32process.GetWindowThreadProcessId(hwnd)
        if pid in pids:
            win32gui.PostMessage(hwnd, win32con.WM_SYSCOMMAND, win32con.SC_CLOSE, 0)
            pressed.append(hwnd)

    win32gui.EnumWindows(visit, None)
    return len(pressed)


def close_game(wait: float = CLOSE_WAIT_SECONDS) -> bool:
    """Close BrownDust II on this Windows session with Alt+F4; True once it is gone.

    Leo 2026-10-20 「关闭就alt+f4就好」: the game is never ended by force; one
    that is still open after ``wait`` (a dialog of its own, say) is left as it
    is and False tells the player to close it.  Only the game on this session:
    a game on the player's own desktop is left alone when this runs in a 桌面分身.
    """
    if _game_processes is _REAL_GAME_PROCESSES and real_pc_guard.refuse(
        "game_process.close_game：会对真的游戏按 Alt+F4（测试没有 mock 掉）"
    ):
        # Only in unit tests (2026-12-05: a test closed Leo's open game).
        return False
    found = _game_processes()
    if not found:
        return found is not None
    import psutil

    pids = {process.pid for process in found}
    from src.utils import game_sound

    closed = False
    try:
        game_sound.before_close(pids)
        if not _press_alt_f4(pids):
            return False
        _gone, alive = psutil.wait_procs(found, timeout=wait)
        closed = not alive
        return closed
    finally:
        if not closed:
            game_sound.cancel_close(pids)
