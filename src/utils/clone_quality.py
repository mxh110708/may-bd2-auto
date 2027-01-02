"""Independent clone display preferences and Windows policy readback."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from src.compat.safe_json import write_text_atomic
from src.utils import clone_desktop

FPS_INTERVAL_MS = {30: 33, 60: 15, 90: 11, 120: 8}
OPTIONS = {
    "resolution": {"1080": "1080p", "1440": "1440p"},
    "fps": {str(f): f"{f} FPS" for f in FPS_INTERVAL_MS},
    "scaling": {"native": "原始尺寸", "fit": "适应窗口"},
}
CONFIG_REL_PATH = Path("configs") / "clone_profile.json"


@dataclass(frozen=True)
class Profile:
    resolution: str = "1080"
    fps: int = 60
    scaling: str = "native"


def app_root() -> Path:
    return Path(__file__).resolve().parents[2]


def load() -> Profile:
    try:
        data = json.loads((app_root() / CONFIG_REL_PATH).read_text("utf-8"))
    except (OSError, ValueError):
        return Profile()
    if not isinstance(data, dict) or data.get("schema_version") != 2:
        return Profile()
    if any(str(data.get(k)) not in choices for k, choices in OPTIONS.items()):
        return Profile()
    return Profile(str(data["resolution"]), int(data["fps"]), data["scaling"])


def save(profile: Profile) -> None:
    if any(str(getattr(profile, k)) not in choices for k, choices in OPTIONS.items()):
        raise ValueError("分身画质设置无效")
    path = app_root() / CONFIG_REL_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"schema_version": 2, **asdict(profile)}
    write_text_atomic(path, json.dumps(data, indent=2) + "\n")


def sync_viewer() -> None:
    profile = load()
    target = clone_desktop.DATA_DIR / "display.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(target, f"{profile.resolution} {profile.scaling} {profile.fps}")


def read_policy() -> tuple[int | None, ...] | None:
    if sys.platform != "win32":
        return None
    import winreg

    def read(path, name):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
                return winreg.QueryValueEx(key, name)[0]
        except FileNotFoundError:
            return None

    try:
        path = r"SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services"
        interval = read(
            r"SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations", "DWMFRAMEINTERVAL"
        )
        return (
            interval,
            read(path, "bEnumerateHWBeforeSW"),
            read(path, "AVCHardwareEncodePreferred"),
            read(path, "fEnableWddmDriver"),
            read(path, "AVC444ModePreferred"),
        )
    except OSError:
        return None


def policy_hint(fps: int, applied: bool | None = None) -> str:
    actual = read_policy()
    if applied is False:
        return "未完成系统优化，请检查管理员授权和写入权限"
    if actual is None:
        return "无法核实系统策略，请检查读取权限"
    expected = (FPS_INTERVAL_MS[fps], 1, 0, 1, 1)
    if actual == expected:
        return "系统策略已更新，请重开分身" if applied else "系统策略与当前设置一致"
    names = ("帧间隔", "GPU", "硬件编码", "WDDM", "AVC444")
    diff = []
    for name, old, new in zip(names, actual, expected):
        if old != new:
            unit = " ms" if name == "帧间隔" else ""
            diff.append(f"{name} {old if old is not None else '未设置'} → {new}{unit}")
    status = "写入后仍不一致" if applied else "待应用"
    return f"{status} · " + "、".join(diff) + "（需管理员权限）"


def diagnostics() -> str:
    policy = read_policy()
    lines = [f"目标帧率  {load().fps} FPS", "实际帧率与协商编码格式  未获取"]
    if policy:
        names = ("系统帧间隔", "GPU 优先", "硬件编码优先", "WDDM", "AVC444 优先")
        for i, (key, value) in enumerate(zip(names, policy)):
            label = (
                "未设置"
                if value is None
                else (f"{value} ms" if i == 0 else ("已开启" if value else "已关闭"))
            )
            lines.append(f"{key}  {label}")
    else:
        lines.append("系统策略  未获取")
    try:
        import psutil

        path = clone_desktop.DATA_DIR / "display-status.txt"
        values = path.read_text("utf-8-sig").split()
        if len(values) != 13 or not all(v.isdecimal() for v in values):
            raise ValueError
        pid, state, w, h, cw, ch, vw, vh, dpi, depth, native, fps, target = map(int, values)
        proc = psutil.Process(pid)
        if proc.name().lower() != "clonedesktop.exe" or proc.create_time() > path.stat().st_mtime:
            raise ValueError
        lines.append("连接状态  " + {0: "已断开", 1: "已连接", 2: "连接中"}[state])
        if state == 1 and w and h:
            lines.extend(
                [
                    f"会话桌面  {w}×{h} · {depth} 位色",
                    f"窗口可用区域  {cw}×{ch} · DPI {dpi}",
                    f"实际画面  {vw}×{vh} · 缩放 {vw / w:.1%}",
                    "显示方式  " + ("原始尺寸" if native else "适应窗口"),
                ]
            )
            if load() != Profile(str(target), fps, "native" if native else "fit"):
                lines.append("已修改设置，请重开分身")
    except (OSError, ValueError, KeyError, psutil.Error):
        lines.append("当前分身会话  未获取")
    return "\n".join(lines)


def apply_system_optimization(fps: int) -> bool:
    """Apply reversible Windows RDP GPU and frame interval preferences."""
    if sys.platform != "win32":
        return False
    if fps not in FPS_INTERVAL_MS:
        return False
    if clone_desktop.clone_guard.conflict(maintenance=True):
        return False
    script = clone_desktop.SETUP_SCRIPT
    if not script.is_file():
        return False
    cmd = [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script),
        "-ApplyQualityOnly",
        "-Fps",
        str(fps),
        "-NoPause",
    ]
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(cmd, timeout=60, check=False, **kwargs)
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
