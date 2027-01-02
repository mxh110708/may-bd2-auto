def _ascii_root(script_dir: str, prefix: str) -> str:
    """The folder to reach through an English-only link: what the tool and its
    portable Python share, else the tool's folder."""
    import os

    try:
        common = os.path.commonpath([script_dir, prefix])
    except ValueError:
        common = ""
    if common and not common.isascii() and os.path.dirname(common) != common:
        return common
    return script_dir


def _link_for(target: str) -> str | None:
    """An English-only folder that leads to ``target`` (a junction; no Administrator needed)."""
    import _winapi
    import hashlib
    import os

    base = os.path.join(os.environ.get("ProgramData") or r"C:\ProgramData", "MayBD2Auto", "links")
    if not base.isascii():
        return None
    link = os.path.join(base, hashlib.sha1(target.lower().encode("utf-8")).hexdigest()[:10])
    try:
        if os.path.isdir(link) and os.path.samefile(link, target):
            return link
        if os.path.lexists(link):
            os.rmdir(link)  # an old link to somewhere else; removes only the link
        os.makedirs(base, exist_ok=True)
        _winapi.CreateJunction(target, link)
    except OSError:
        return None
    return link if os.path.samefile(link, target) else None


def use_ascii_paths() -> None:
    """当程序所在目录包含中文时，通过纯 ASCII 路径的目录联接打开。

    ok-script 与 OpenCV 在非 ASCII 路径下会异常，因此在
    C:\\ProgramData\\MayBD2Auto\\links 下创建指向程序目录的目录联接，
    并在导入 src 模块之前将运行路径切换过去。若原路径本就为纯英文则不做处理。
    """
    import os
    import sys

    if sys.platform != "win32":
        return
    script = os.path.abspath(sys.argv[0])
    if script.isascii():
        return
    target = _ascii_root(os.path.dirname(script), os.path.abspath(sys.prefix))
    link = _link_for(target)
    if link is None:
        return  # ok-script then shows its own 「必须是英文路径」 message

    def mapped(path: str) -> str:
        if not path:
            return path
        full = os.path.abspath(path)
        if full.lower() == target.lower():
            return link
        if full.lower().startswith(target.lower() + os.sep):
            return link + full[len(target):]
        return path

    sys.argv[0] = mapped(script)
    # The Administrator copy and the tool in the 桌面分身 start from these.
    sys.executable = mapped(sys.executable)
    sys.path[:] = [mapped(entry) for entry in sys.path]
    try:
        os.chdir(mapped(os.getcwd()))
    except OSError:
        pass


def _uses_pyside(module) -> bool:
    """PySide6's question "does this module use PySide6?", answered from what
    the module already holds instead of reading its .py file."""
    import types

    try:
        values = list(vars(module).values())
    except TypeError:
        return False
    for value in values:
        if isinstance(value, types.ModuleType):
            name = value.__name__
        elif isinstance(value, type):
            name = value.__dict__.get("__module__", "")
        else:
            name = type(value).__module__
        if isinstance(name, str) and name.startswith(("PySide6", "shiboken6")):
            return True
    return False


def quiet_pyside_source_scan() -> bool:
    """打开工具时不让 PySide6 把每个模块的 .py 原始码整份读一遍（Leo 2026-12-04
    「脚本启动速度可以再优化吗」）。

    PySide6 6.9 装了一个 import 钩子：每 import 一个模块，就用
    inspect.getsource() 把那个模块的 .py 整份读出来，只为了找有没有 "PySide6"
    这个字（shibokensupport/feature.py 的 _mod_uses_pyside）。明明有 .pyc，打开
    工具还是多读约 190 个 .py；2K 实测这一步平常 0.2–0.75 秒，更新后第一次开
    每个 .py 还要被 Windows Defender 扫一次（约 1–1.5 秒）。

    答案只用在 ``from __feature__ import snake_case`` 这类写法，工具和 ok、
    qfluentwidgets 都没用，所以改成看模块里已经有的东西判断，不再读文件。
    失败就什么都不改。
    """
    try:
        import PySide6  # noqa: F401  (sets up shibokensupport)
        import shibokensupport.feature as feature
    except Exception:
        return False
    if getattr(feature._mod_uses_pyside, "_may_bd2_quiet", False):
        return True
    _uses_pyside._may_bd2_quiet = True
    feature._mod_uses_pyside = _uses_pyside
    return True


STARTUP_ERROR_LOG = "startup-error.log"


def _show_startup_error(path: str | None) -> None:
    """One Windows message box; nothing on other systems or on the 桌面分身."""
    import sys

    if sys.platform != "win32":
        return
    try:
        from src.utils.clone_desktop import in_clone

        if in_clone():
            return  # nobody would answer it there
    except Exception:
        pass
    if path:
        text = f"May BD2 Auto 启动失败。原因已记录在以下文件中，反馈问题时请附上：\n{path}"
    else:
        text = "May BD2 Auto 启动失败，且未能写入启动错误日志（磁盘已满或目录被占用？）。"
    try:
        import ctypes

        # MB_ICONERROR | MB_SETFOREGROUND
        ctypes.windll.user32.MessageBoxW(None, text, "May BD2 Auto", 0x10 | 0x10000)
    except Exception:
        pass


def report_startup_error() -> str | None:
    """打开到一半出错：把错误写进 logs/startup-error.log 再跳提示；返回文件路径。

    pythonw 没有控制台，ok-script 要到 ok.OK() 里才开始写日志文件，在那之前的
    错误哪里都看不到，玩家只看到工具没出来（2026-10-09 检查）。
    """
    import datetime
    import os
    import sys
    import tempfile
    import traceback

    try:
        where = f"{sys.executable} {sys.argv} cwd={os.getcwd()}"
    except OSError:
        where = f"{sys.executable} {sys.argv}"
    text = f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}\n{where}\n\n{traceback.format_exc()}"
    path = None
    for candidate in (
        os.path.join("logs", STARTUP_ERROR_LOG),
        os.path.join(tempfile.gettempdir(), f"MayBD2Auto-{STARTUP_ERROR_LOG}"),
    ):
        try:
            candidate = os.path.abspath(candidate)
            os.makedirs(os.path.dirname(candidate), exist_ok=True)
            with open(candidate, "w", encoding="utf-8") as file:
                file.write(text)
        except OSError:
            continue
        path = candidate
        break
    _show_startup_error(path)
    return path


def enable_per_monitor_dpi() -> None:
    import ctypes
    import sys

    if sys.platform == "win32":
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except (AttributeError, OSError):
            pass


if __name__ == "__main__":
    enable_per_monitor_dpi()
    # 打开失败（更新只装了一半、文件被锁住……）时留下记录和提示，不再什么都
    # 没出现（2026-10-09 检查）。窗口出来以后的错误由 ok-script 自己记。
    _opening = True
    try:
        use_ascii_paths()
        quiet_pyside_source_scan()

        # Prevent any startup or background CLI subprocess (ver, pip, git,
        # schtasks, nvidia-smi, etc.) from flashing a CMD window under pythonw.exe.
        from src.compat.no_console_flash import install_no_console_flash

        install_no_console_flash()

        # 以管理员身份启动：Windows 确认一次，取代 ok-script 的「需要管理员权限」
        # 对话框。桌面分身里不问。
        from src.compat.elevate import relaunch_as_admin, take_clone_flag

        # 桌面分身窗口打开程序时带有「在分身里」标记，先取下。
        take_clone_flag()
        from src.utils import clone_guard

        if not clone_guard.input_allowed():
            raise SystemExit(clone_guard.UNKNOWN)
        if relaunch_as_admin():
            raise SystemExit(0)

        # 为任务栏按钮设置独立 AppUserModelID 与图标，避免显示 pythonw 默认图标。
        # 必须在创建任何窗口之前调用。
        from src.compat.taskbar_icon import set_process_app_id

        set_process_app_id()

        import sys

        from src.compat import single_instance
        from src.utils import scheduled_start, startup_update

        # 定时启动 opens the tool with this flag (Leo 2026-10-22).  Taken off
        # here, after the Administrator copy got it, so a language change or
        # the 桌面分身 does not start a run again.
        scheduled_start.launched_by_schedule = scheduled_start.take_flag(sys.argv)
        if scheduled_start.launched_by_schedule:
            scheduled_start.opened_at = scheduled_start.local_now()

        # 更新完成后重启会携带跳过标记，避免重复弹窗检查。
        _skip_startup_update = startup_update.take_skip_flag(sys.argv)

        if not single_instance.acquire():
            # From 定时启动: the open tool starts the run itself, no message.
            if not scheduled_start.launched_by_schedule:
                single_instance.show_existing()
            raise SystemExit(0)

        # 开启「启动时自动更新」时，在主窗口打开前先检查更新；有新版本则先弹出
        # 更新窗口，下载并应用更新后再自动打开主程序。
        from src.utils.clone_desktop import in_clone as _in_clone

        if (
            startup_update.run_prelaunch_update(
                skip_flag=_skip_startup_update,
                in_clone=_in_clone(),
                scheduled=scheduled_start.launched_by_schedule,
            )
            == startup_update.ACTION_EXIT_FOR_APPLY
        ):
            raise SystemExit(0)

        # 原生崩溃（如 0xc0000005）不经过 Python 异常，必须在导入 ok 之前
        # 启用 faulthandler，把各线程栈写入 logs/crash-*.log 供事后定位。
        import datetime
        import faulthandler
        from pathlib import Path

        Path("logs").mkdir(exist_ok=True)
        _crash_path = Path("logs") / f"crash-{datetime.datetime.now():%Y%m%d-%H%M%S}.log"
        with open(_crash_path, "a", encoding="utf-8") as _crash_log:
            faulthandler.enable(file=_crash_log, all_threads=True)

            # 旧的空崩溃日志、过长的依赖日志、一周前的失败截图（Leo, 2026-10-05：
            # 别在玩家电脑里留太多文件）。
            from src.utils.disk_cleanup import clean_up

            clean_up(current_crash_log=_crash_path)

            # 角色名单：GitHub 上每天自动补的新角色、新服装，开工具时带过来，
            # 不动程序本身（Leo, 2026-10-07）。没网、没 git 就照旧。
            from src.tasks.fiend_hunt.character_files import refresh_in_background

            refresh_in_background()

            # 「登记在文件缺」的损坏安装 pip 永远按 already satisfied 跳过
            # （BUG-20260905-07），进框架 import 前先校验核心依赖，缺失时强制重装。
            from src.compat.dependency_guard import ensure_core_dependencies

            ensure_core_dependencies()

            import ok

            # 设置文件写到一半断电也不会让工具从此打不开（2026-10-09 检查）。
            from src.compat.safe_json import install_safe_json

            install_safe_json()

            from src.config import config

            ok_instance = ok.OK(config)
            _opening = False
            ok_instance.start()
    except Exception:
        if _opening:
            report_startup_error()
        raise
