"""Desktop Clone quality & resource-usage tiers (eco / balanced / high)."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from src.utils import clone_desktop


@dataclass(frozen=True)
class TierSpec:
    key: str
    label: str
    summary: str
    desktop_width: int
    desktop_height: int
    window_width: int
    window_height: int
    color_depth: int
    fps_interval_ms: int
    gpu_accel: bool
    avc444: bool


TIER_SPECS: dict[str, TierSpec] = {
    "eco": TierSpec(
        key="eco",
        label="节能低占用",
        summary="1280×720 窗口 · 16 位色 · ~15 FPS · 开启压缩（最低资源占用，适合纯挂机）",
        desktop_width=1920,
        desktop_height=1080,
        window_width=1280,
        window_height=720,
        color_depth=16,
        fps_interval_ms=66,
        gpu_accel=False,
        avc444=False,
    ),
    "balanced": TierSpec(
        key="balanced",
        label="均衡",
        summary="1920×1080 点对点 · 32 位色 · ~30 FPS · 无压缩回环 + 硬件视频加速（推荐）",
        desktop_width=1920,
        desktop_height=1080,
        window_width=1920,
        window_height=1080,
        color_depth=32,
        fps_interval_ms=33,
        gpu_accel=True,
        avc444=False,
    ),
    "high": TierSpec(
        key="high",
        label="高清流畅",
        summary="2560×1440 点对点 · 32 位色 · ~60 FPS · GPU 硬件编码 + AVC444（最高清晰度与流畅度）",
        desktop_width=2560,
        desktop_height=1440,
        window_width=2560,
        window_height=1440,
        color_depth=32,
        fps_interval_ms=15,
        gpu_accel=True,
        avc444=True,
    ),
}

TIERS = ("eco", "balanced", "high")
DEFAULT_TIER = "balanced"
CONFIG_REL_PATH = Path("configs") / "clone_profile.json"
VIEWER_QUALITY_FILE = clone_desktop.DATA_DIR / "quality.txt"


def app_root() -> Path:
    return Path(__file__).resolve().parents[2]


def normalize_tier(value: str | None) -> str:
    key = str(value or "").strip().lower()
    return key if key in TIER_SPECS else DEFAULT_TIER


def tier_spec(value: str | None = None, app_dir: Path | None = None) -> TierSpec:
    key = current_tier(app_dir) if value is None else normalize_tier(value)
    return TIER_SPECS[key]


def current_tier(app_dir: Path | None = None) -> str:
    base = Path(app_dir) if app_dir is not None else app_root()
    path = base / CONFIG_REL_PATH
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return normalize_tier(data.get("quality"))
        except Exception:
            pass
    return DEFAULT_TIER


def set_tier(tier: str, app_dir: Path | None = None, sync: bool = True) -> str:
    key = normalize_tier(tier)
    base = Path(app_dir) if app_dir is not None else app_root()
    path = base / CONFIG_REL_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"quality": key}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if sync:
        sync_viewer(key)
    return key


def sync_viewer(tier: str | None = None, viewer_file: Path | None = None) -> str:
    key = current_tier() if tier is None else normalize_tier(tier)
    target = viewer_file if viewer_file is not None else VIEWER_QUALITY_FILE
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(key, encoding="ascii")
    except OSError:
        pass
    return key


def apply_system_optimization(tier: str | None = None) -> bool:
    """Apply reversible Windows RDP GPU/FPS registry tuning for the chosen tier."""
    if sys.platform != "win32":
        return False
    key = current_tier() if tier is None else normalize_tier(tier)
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
        "-Quality",
        key,
        "-NoPause",
    ]
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(cmd, timeout=60, check=False, **kwargs)
        return result.returncode == 0
    except Exception:
        return False
