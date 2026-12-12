"""Desktop Clone quality & resource-usage tiers (eco / balanced / high)."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from src.compat.safe_json import write_text_atomic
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
    fps_options: tuple[int, ...]
    default_fps: int


FPS_INTERVAL_MS: dict[int, int] = {
    15: 66,
    30: 33,
    60: 15,
    90: 11,
    120: 8,
}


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
        fps_options=(15, 30),
        default_fps=15,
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
        fps_options=(30, 60),
        default_fps=30,
    ),
    "high": TierSpec(
        key="high",
        label="高清流畅",
        summary=(
            "2560×1440 点对点 · 32 位色 · ~60 FPS · "
            "GPU 硬件编码 + AVC444（最高清晰度与流畅度）"
        ),
        desktop_width=2560,
        desktop_height=1440,
        window_width=2560,
        window_height=1440,
        color_depth=32,
        fps_interval_ms=15,
        gpu_accel=True,
        avc444=True,
        fps_options=(60, 90, 120),
        default_fps=60,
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


def fps_options(tier: str | None = None, app_dir: Path | None = None) -> tuple[int, ...]:
    return tier_spec(tier, app_dir).fps_options


def normalize_fps(tier: str, value: int | str | None) -> int:
    spec = TIER_SPECS[normalize_tier(tier)]
    try:
        parsed = int(value) if value is not None else spec.default_fps
    except (TypeError, ValueError):
        return spec.default_fps
    return parsed if parsed in spec.fps_options else spec.default_fps


def _read_profile(app_dir: Path | None = None) -> dict:
    base = Path(app_dir) if app_dir is not None else app_root()
    path = base / CONFIG_REL_PATH
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def current_tier(app_dir: Path | None = None) -> str:
    data = _read_profile(app_dir)
    if data:
        return normalize_tier(data.get("quality"))
    return DEFAULT_TIER


def current_fps(tier: str | None = None, app_dir: Path | None = None) -> int:
    data = _read_profile(app_dir)
    saved_tier = normalize_tier(data.get("quality")) if data else DEFAULT_TIER
    target_tier = saved_tier if tier is None else normalize_tier(tier)
    fps_by_tier = data.get("fps_by_tier")
    if isinstance(fps_by_tier, dict) and target_tier in fps_by_tier:
        return normalize_fps(target_tier, fps_by_tier[target_tier])
    if target_tier == saved_tier and "fps" in data:
        return normalize_fps(target_tier, data.get("fps"))
    return TIER_SPECS[target_tier].default_fps


def fps_interval_ms(
    tier: str | None = None, fps: int | None = None, app_dir: Path | None = None
) -> int:
    key = current_tier(app_dir) if tier is None else normalize_tier(tier)
    eff_fps = current_fps(key, app_dir) if fps is None else normalize_fps(key, fps)
    return FPS_INTERVAL_MS[eff_fps]


def tier_summary(
    tier: str | None = None, fps: int | None = None, app_dir: Path | None = None
) -> str:
    key = current_tier(app_dir) if tier is None else normalize_tier(tier)
    eff_fps = current_fps(key, app_dir) if fps is None else normalize_fps(key, fps)
    if key == "eco":
        return f"1280×720 窗口 · 16 位色 · ~{eff_fps} FPS · 开启压缩（最低资源占用，适合纯挂机）"
    if key == "high":
        return (
            f"2560×1440 点对点 · 32 位色 · ~{eff_fps} FPS "
            "· GPU 硬件编码 + AVC444（最高清晰度与流畅度）"
        )
    return f"1920×1080 点对点 · 32 位色 · ~{eff_fps} FPS · 无压缩回环 + 硬件视频加速（推荐）"


def fps_hint(tier: str | None = None, fps: int | None = None, app_dir: Path | None = None) -> str:
    key = current_tier(app_dir) if tier is None else normalize_tier(tier)
    eff_fps = current_fps(key, app_dir) if fps is None else normalize_fps(key, fps)
    interval = FPS_INTERVAL_MS[eff_fps]
    if eff_fps > 60:
        return (
            f"当前上限 {eff_fps} FPS（DWMFRAMEINTERVAL={interval} ms；"
            "超过 60 FPS 受 Windows 远程桌面实际刷新上限与显卡能力影响，"
            "需点击「应用到系统」并重开分身生效）"
        )
    return (
        f"当前上限 {eff_fps} FPS（DWMFRAMEINTERVAL={interval} "
        "ms；需点击「应用到系统」并重开桌面分身窗口后生效）"
    )


def set_tier(
    tier: str, app_dir: Path | None = None, sync: bool = True, fps: int | None = None
) -> str:
    key = normalize_tier(tier)
    base = Path(app_dir) if app_dir is not None else app_root()
    data = _read_profile(base)
    raw_map = data.get("fps_by_tier")
    fps_by_tier: dict[str, int] = {}
    if isinstance(raw_map, dict):
        for tier_key, val in raw_map.items():
            if tier_key in TIER_SPECS:
                fps_by_tier[tier_key] = normalize_fps(tier_key, val)
    eff_fps = normalize_fps(key, fps) if fps is not None else current_fps(key, app_dir=base)
    fps_by_tier[key] = eff_fps
    path = base / CONFIG_REL_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "quality": key,
        "fps": eff_fps,
        "fps_by_tier": fps_by_tier,
    }
    write_text_atomic(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    if sync:
        sync_viewer(key)
    return key


def set_fps(
    fps: int | str, tier: str | None = None, app_dir: Path | None = None, sync: bool = True
) -> int:
    key = current_tier(app_dir) if tier is None else normalize_tier(tier)
    eff_fps = normalize_fps(key, fps)
    set_tier(key, app_dir=app_dir, sync=sync, fps=eff_fps)
    return eff_fps


def sync_viewer(tier: str | None = None, viewer_file: Path | None = None) -> str:
    key = current_tier() if tier is None else normalize_tier(tier)
    target = viewer_file if viewer_file is not None else VIEWER_QUALITY_FILE
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(key, encoding="ascii")
    except OSError:
        pass
    return key


def apply_system_optimization(tier: str | None = None, fps: int | None = None) -> bool:
    """Apply reversible Windows RDP GPU/FPS registry tuning for the chosen tier."""
    if sys.platform != "win32":
        return False
    key = current_tier() if tier is None else normalize_tier(tier)
    eff_fps = current_fps(key) if fps is None else normalize_fps(key, fps)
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
        "-Fps",
        str(eff_fps),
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
