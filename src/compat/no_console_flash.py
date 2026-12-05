"""Prevent background CLI subprocesses from flashing console windows on Windows.

Under the portable GUI launcher (`MayBD2Auto.exe` / `pythonw.exe`), there is no
attached console.  Any third-party library call (such as ok-script's
`nvidia-smi`, `schtasks`, `pip`, `adb`, or `powershell`) that spawns a captured
or piped child process without `CREATE_NO_WINDOW` causes Windows to briefly
flash a black CMD window.

This hook adds `subprocess.CREATE_NO_WINDOW` only for piped/captured background
commands that did not explicitly request a visible console (`CREATE_NEW_CONSOLE`)
or detached launch (`DETACHED_PROCESS`).
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
CREATE_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)

_INSTALLED = False


def has_attached_console() -> bool:
    """Return False when running under windowless pythonw.exe / GUI launcher."""
    if sys.platform != "win32":
        return True
    exe_name = Path(sys.executable or "").name.lower()
    if exe_name == "pythonw.exe" or sys.stdout is None:
        return False
    return True


def should_hide_console(
    *,
    stdout=None,
    stderr=None,
    creationflags: int = 0,
    platform: str | None = None,
    has_console: bool | None = None,
) -> bool:
    """Return True when a subprocess launch should get CREATE_NO_WINDOW."""
    plat = sys.platform if platform is None else platform
    if plat != "win32":
        return False
    if has_console is None:
        has_console = has_attached_console()
    if has_console:
        return False
    if creationflags & (CREATE_NEW_CONSOLE | DETACHED_PROCESS | CREATE_NO_WINDOW):
        return False
    return stdout is not None or stderr is not None


def install_no_console_flash() -> bool:
    """Idempotently patch `subprocess.Popen.__init__` on Windows."""
    global _INSTALLED
    if _INSTALLED or sys.platform != "win32":
        return False

    original_init = subprocess.Popen.__init__
    if getattr(original_init, "_may_bd2_no_console", False):
        _INSTALLED = True
        return False

    def patched_init(self, *args, **kwargs):
        # Extract stdout/stderr/creationflags whether passed positionally or by keyword.
        # Popen.__init__(self, args, bufsize=-1, executable=None,
        #                stdin=None, stdout=None, stderr=None, ..., creationflags=0, ...)
        stdout = kwargs.get("stdout", args[4] if len(args) > 4 else None)
        stderr = kwargs.get("stderr", args[5] if len(args) > 5 else None)
        if "creationflags" in kwargs:
            flags = int(kwargs.get("creationflags") or 0)
        elif len(args) > 15:
            flags = int(args[15] or 0)
        else:
            flags = 0

        if should_hide_console(stdout=stdout, stderr=stderr, creationflags=flags):
            if len(args) > 15:
                args = (*args[:15], flags | CREATE_NO_WINDOW, *args[16:])
            else:
                kwargs["creationflags"] = flags | CREATE_NO_WINDOW
        return original_init(self, *args, **kwargs)

    patched_init._may_bd2_no_console = True
    subprocess.Popen.__init__ = patched_init
    _INSTALLED = True
    return True
