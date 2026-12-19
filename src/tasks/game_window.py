"""启动任务与天赋练习共用的游戏窗口操作。"""

from ok import Logger

from src.utils import game_process
from src.utils.stop_exc import reraise_if_stopping

logger = Logger.get_logger(__name__)


def bring_game_to_front() -> bool:
    """Show the game for an interactive start or skill practice.

    Done right at the click, while the tool still owns the foreground, so
    Windows lets it hand the foreground over.  A game that is not open yet
    comes up in front by itself when the start opens it.
    """
    try:
        import win32con
        import win32gui

        from src.tasks.BaseBD2Task import _set_foreground_attached

        hwnd = game_process.find_game_window()
        if hwnd is None:
            return False
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        _set_foreground_attached(hwnd)
        return True
    except Exception as exc:
        reraise_if_stopping()
        logger.error(f"bring game to front failed: {exc}")
        return False
