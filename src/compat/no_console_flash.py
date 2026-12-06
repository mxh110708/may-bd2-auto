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
import shlex
import subprocess
import sys

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
CREATE_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)

_CONSOLE_EXECUTABLES = frozenset(
    {
        "cmd",
        "cmd.exe",
        "powershell",
        "powershell.exe",
        "pwsh",
        "pwsh.exe",
        "schtasks",
        "schtasks.exe",
        "nvidia-smi",
        "nvidia-smi.exe",
        "adb",
        "adb.exe",
        "git",
        "git.exe",
        "pip",
        "pip.exe",
        "python",
        "python.exe",
        "wmic",
        "wmic.exe",
        "tasklist",
        "tasklist.exe",
        "sc",
        "sc.exe",
        "powercfg",
        "powercfg.exe",
        "clip",
        "clip.exe",
        "reg",
        "reg.exe",
        "ver",
    }
)

_INSTALLED = False


def has_attached_console() -> bool:
    """Return False when running under windowless pythonw.exe / GUI launcher."""
    if sys.platform != "win32":
        return True
    exe_name = Path(sys.executable or "").name.lower()
    if exe_name == "pythonw.exe" or sys.stdout is None:
        return False
    return True


def _is_console_command(args) -> bool:
    """Return True when ``args`` targets a known Windows console executable."""
    if not args:
        return False
    first = ""
    if isinstance(args, (str, Path)):
        text = str(args).strip()
        if not text:
            return False
        try:
            parts = shlex.split(text, posix=False)
            first = parts[0] if parts else text
        except ValueError:
            first = text.split()[0]
    elif isinstance(args, (list, tuple)) and args:
        first = str(args[0] or "").strip()
    else:
        return False
    first = first.strip('"').strip("'")
    if not first:
        return False
    name = Path(first).name.lower()
    return name in _CONSOLE_EXECUTABLES


def should_hide_console(
    *,
    args=None,
    stdin=None,
    stdout=None,
    stderr=None,
    shell: bool = False,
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
    return (
        stdin is not None
        or stdout is not None
        or stderr is not None
        or bool(shell)
        or _is_console_command(args)
    )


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
        # Extract args/stdin/stdout/stderr/shell/creationflags whether positional or keyword.
        # Popen.__init__(self, args, bufsize=-1, executable=None,
        #                stdin=None, stdout=None, stderr=None, preexec_fn=None,
        #                close_fds=True, shell=False, cwd=None, env=None,
        #                universal_newlines=None, startupinfo=None, creationflags=0, ...)
        cmd_args = args[0] if args else kwargs.get("args")
        stdin = kwargs.get("stdin", args[3] if len(args) > 3 else None)
        stdout = kwargs.get("stdout", args[4] if len(args) > 4 else None)
        stderr = kwargs.get("stderr", args[5] if len(args) > 5 else None)
        shell = kwargs.get("shell", args[8] if len(args) > 8 else False)
        if "creationflags" in kwargs:
            flags = int(kwargs.get("creationflags") or 0)
        elif len(args) > 13:
            flags = int(args[13] or 0)
        else:
            flags = 0

        if should_hide_console(
            args=cmd_args,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            shell=bool(shell),
            creationflags=flags,
        ):
            if len(args) > 13:
                args = (*args[:13], flags | CREATE_NO_WINDOW, *args[14:])
            else:
                kwargs["creationflags"] = flags | CREATE_NO_WINDOW
        return original_init(self, *args, **kwargs)

    if getattr(original_init, "__real_pc_guard__", False):
        patched_init.__real_pc_guard__ = True
    patched_init._may_bd2_no_console = True
    subprocess.Popen.__init__ = patched_init
    _INSTALLED = True
    return True
