"""任务栏图标显示 May BD2 Auto 的正式图标，避免显示空白图标。

程序通过便携版内置 pythonw.exe 以管理员身份运行。没有独立的 AppUserModelID 时，
Windows 会将任务栏按钮归属到 pythonw.exe，无法读取高权限窗口图标。这里分三层设置，
任何一层失败都仅记录日志：

1. 进程启动之初设置固定的 AppUserModelID（必须在任何窗口创建之前）。
2. 主窗口属性写入同一 ID、图标文件 icons\\icon.ico、名称 May BD2 Auto、
   以及重新启动命令（便携版为 MayBD2Auto.exe）。
3. 使用 .ico 中系统所需的大/小尺寸图标显式发送 WM_SETICON。

仅在 Windows 上执行；桌面分身窗口内同样生效。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

# 避免沿用旧 ID 触发 Windows 任务栏图标缓存残留。
APP_ID = "mxh110708.MayBD2Auto.App"
RETIRED_APP_IDS = ("nobell001.YES-BD2", "nobell001.YES-BD2.App")
DISPLAY_NAME = "May BD2 Auto"
PORTABLE_EXE = "MayBD2Auto.exe"
ICON_FILE = Path("icons") / "icon.ico"

# win32con values, kept here so the module imports on any system.
WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
SM_CXICON = 11
SM_CYICON = 12
SM_CXSMICON = 49
SM_CYSMICON = 50


def _log():
    from ok import Logger

    return Logger.get_logger(__name__)


def set_process_app_id(app_id: str = APP_ID) -> bool:
    """Give this process its own taskbar identity; call before any window exists."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id) == 0
    except (AttributeError, OSError):
        return False


def icon_path(script_dir: str | os.PathLike) -> Path | None:
    path = Path(script_dir) / ICON_FILE
    return path.resolve() if path.is_file() else None


def relaunch_command(script_dir: str | os.PathLike, python: str | None = None) -> str:
    """What a pinned button opens: portable exe if present, else python + main.py."""
    portable = Path(script_dir) / PORTABLE_EXE
    if portable.is_file():
        return subprocess.list2cmdline([str(portable)])
    main = Path(script_dir) / "main.py"
    return subprocess.list2cmdline([python or sys.executable, str(main)])


def window_properties(script_dir: str | os.PathLike, app_id: str = APP_ID) -> list[tuple[str, str]]:
    """(property name, value) in the order to write; the ID goes last (Windows reads it then)."""
    properties = [
        ("System.AppUserModel.RelaunchCommand", relaunch_command(script_dir)),
        ("System.AppUserModel.RelaunchDisplayNameResource", DISPLAY_NAME),
    ]
    icon = icon_path(script_dir)
    if icon is not None:
        properties.append(("System.AppUserModel.RelaunchIconResource", f"{icon},0"))
    properties.append(("System.AppUserModel.ID", app_id))
    return properties


def set_window_properties(hwnd: int, properties: list[tuple[str, str]]) -> bool:
    import pythoncom
    from win32com.propsys import propsys

    store = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
    for name, value in properties:
        key = propsys.PSGetPropertyKeyFromName(name)
        store.SetValue(key, propsys.PROPVARIANTType(value, pythoncom.VT_LPWSTR))
    store.Commit()
    return True


def set_window_icons(hwnd: int, icon: Path) -> bool:
    """WM_SETICON with the .ico's own big and small pictures (not a scaled PNG)."""
    import ctypes

    user32 = ctypes.windll.user32
    user32.LoadImageW.restype = ctypes.c_void_p
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]
    done = False
    for which, cx, cy in ((ICON_BIG, SM_CXICON, SM_CYICON), (ICON_SMALL, SM_CXSMICON, SM_CYSMICON)):
        handle = user32.LoadImageW(
            None, str(icon), IMAGE_ICON,
            user32.GetSystemMetrics(cx), user32.GetSystemMetrics(cy), LR_LOADFROMFILE,
        )
        if handle:
            user32.SendMessageW(hwnd, WM_SETICON, which, handle)
            done = True
    return done


def apply_to_main_window(main_window, script_dir: str | os.PathLike | None = None) -> bool:
    """Set the taskbar identity and icon on ok-script's main window; never raises."""
    if sys.platform != "win32":
        return False
    logger = _log()
    if script_dir is None:
        script_dir = os.path.dirname(os.path.abspath(sys.argv[0]))
    ok = False
    try:
        icon = icon_path(script_dir)
        if icon is not None:
            from PySide6.QtGui import QIcon
            from PySide6.QtWidgets import QApplication

            qt_icon = QIcon(str(icon))
            QApplication.setWindowIcon(qt_icon)
            main_window.setWindowIcon(qt_icon)
        hwnd = int(main_window.winId())
        try:
            ok = set_window_properties(hwnd, window_properties(script_dir))
        except Exception as exc:
            logger.warning(f"taskbar icon: window properties not set ({exc})")
        if icon is not None:
            try:
                ok = set_window_icons(hwnd, icon) or ok
            except Exception as exc:
                logger.warning(f"taskbar icon: window icon not set ({exc})")
        logger.info(f"taskbar icon: {APP_ID} icon={icon} applied={ok}")
    except Exception as exc:
        logger.warning(f"taskbar icon: skipped ({exc})")
    return ok
