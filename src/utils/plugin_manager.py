"""Install and activate optional plugins independently of the portable updater."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import stat
import threading
import zipfile
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any
from uuid import uuid4

from src.compat.safe_json import write_text_atomic
from src.utils import portable_updater

_CHUNK_SIZE = 64 * 1024
_lifecycle_lock = threading.RLock()
_auto_update_lock = threading.Lock()
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PluginFeature:
    key: str
    title: str
    icon: str
    description: str


@dataclass(frozen=True)
class PluginSpec:
    id: str
    name: str
    summary: str
    asset_name: str
    sha256_asset_name: str
    entry_rel: str
    manifest_rel: str
    features: tuple[PluginFeature, ...]
    risk_notice: str


@dataclass(frozen=True)
class PluginStatus:
    spec: PluginSpec
    installed: bool
    enabled: bool
    healthy: bool
    version: str
    entry_path: Path | None
    install_dir: Path
    error: str
    auto_update: bool = False


@dataclass(frozen=True)
class RemotePluginRelease:
    tag: str
    download_url: str
    sha256_url: str
    size: int


@dataclass(frozen=True)
class PluginUpdateInfo:
    plugin_id: str
    name: str
    local_version: str
    remote_tag: str
    has_update: bool
    release: RemotePluginRelease | None = None


DOTNET_SIDECAR_ID = "dotnet-sidecar"
PLUGIN_CATALOG: dict[str, PluginSpec] = {
    DOTNET_SIDECAR_ID: PluginSpec(
        id=DOTNET_SIDECAR_ID,
        name="增强扩展引擎 (.NET 8 Sidecar)",
        summary="独立自包含 .NET 8 扩展引擎，按需启用魂之盘、末日配装、自动钓鱼、领地助手与领地保卫战。",
        asset_name="may-bd2-auto-sidecar-win64.zip",
        sha256_asset_name="may-bd2-auto-sidecar-win64.zip.sha256",
        entry_rel="MayBD2Sidecar.exe",
        manifest_rel="plugin_manifest.json",
        features=(
            PluginFeature("soul", "魂之盘", "sparkles", "魂之盘 5 关自动决策与战斗辅助"),
            PluginFeature(
                "lastnight",
                "末日配装",
                "book-open",
                "读取末日之书角色与装备，离线寻优配装并一键回写",
            ),
            PluginFeature(
                "fishing", "自动钓鱼", "droplet", "自动抛竿、收线判弱、用饵、售鱼与到期换图"
            ),
            PluginFeature(
                "territory",
                "领地助手",
                "castle",
                "自动采矿、砍树、按配方或固定作物种植、料理与余量售卖",
            ),
            PluginFeature(
                "territorydefense",
                "领地保卫战",
                "shield",
                "自动推图、速刷首领、全图清野、刷野扫荡与满包自动分解/合成续刷",
            ),
        ),
        risk_notice=(
            "仅当你手动启动插件功能时，此可选插件才会向游戏进程注入本地 .NET 8 助手。"
            "插件闲置期间，日常任务保持 100% 纯视觉、零注入。"
            "卸载此插件会彻底移除插件的全部 .NET 二进制文件。"
        ),
    ),
}


def list_plugins() -> tuple[PluginSpec, ...]:
    return tuple(PLUGIN_CATALOG.values())


def get_plugin_spec(plugin_id: str) -> PluginSpec:
    return PLUGIN_CATALOG[plugin_id]


def plugins_root(root: Path | None = None) -> Path:
    base = Path(root) if root is not None else portable_updater.app_root()
    return base / "plugins"


def plugin_dir(plugin_id: str, root: Path | None = None) -> Path:
    return plugins_root(root) / get_plugin_spec(plugin_id).id


def state_path(root: Path | None = None) -> Path:
    base = Path(root) if root is not None else portable_updater.app_root()
    return base / "configs" / "plugins.json"


def _read_json_object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def load_plugin_state(root: Path | None = None) -> dict[str, dict[str, Any]]:
    return {
        key: value
        for key, value in _read_json_object(state_path(root)).items()
        if isinstance(value, dict)
    }


def save_plugin_state(state: dict[str, dict[str, Any]], root: Path | None = None) -> None:
    path = state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")


def inspect_plugin(plugin_id: str, root: Path | None = None) -> PluginStatus:
    spec = get_plugin_spec(plugin_id)
    install_dir = plugin_dir(plugin_id, root)
    entry_path = install_dir / spec.entry_rel
    with _lifecycle_lock:
        has_directory = install_dir.is_dir()
        healthy = has_directory and entry_path.is_file()
        installed = healthy or (has_directory and next(install_dir.iterdir(), None) is not None)
        if not installed:
            return PluginStatus(spec, False, False, False, "", None, install_dir, "")

        entry = load_plugin_state(root).get(plugin_id, {})
        enabled = entry.get("enabled") is True
        auto_update = entry.get("auto_update") is True
        version = _read_json_object(install_dir / spec.manifest_rel).get("version")
        version = version.strip() if isinstance(version, str) else ""
        return PluginStatus(
            spec=spec,
            installed=True,
            enabled=enabled,
            healthy=healthy,
            version=version or "unknown",
            entry_path=entry_path if healthy else None,
            install_dir=install_dir,
            error="" if healthy else f"插件缺少入口程序 {spec.entry_rel}，请重新安装。",
            auto_update=auto_update,
        )


def _normalize_feature_keys(spec: PluginSpec, keys: Sequence[str] | None) -> list[str]:
    valid = [feature.key for feature in spec.features]
    if keys is None:
        return valid
    wanted = {str(key) for key in keys}
    return [key for key in valid if key in wanted]


def enabled_feature_keys(plugin_id: str, root: Path | None = None) -> list[str]:
    spec = get_plugin_spec(plugin_id)
    entry = load_plugin_state(root).get(plugin_id, {})
    raw = entry.get("enabled_features")
    if isinstance(raw, list):
        return _normalize_feature_keys(spec, raw)
    return [feature.key for feature in spec.features]


def set_enabled_features(
    plugin_id: str, feature_keys: Sequence[str], root: Path | None = None
) -> PluginStatus:
    spec = get_plugin_spec(plugin_id)
    normalized = _normalize_feature_keys(spec, feature_keys)
    with _lifecycle_lock:
        state = load_plugin_state(root)
        entry = state.setdefault(plugin_id, {})
        entry["enabled_features"] = normalized
        save_plugin_state(state, root)
        return inspect_plugin(plugin_id, root)


def set_feature_enabled(
    plugin_id: str, feature_key: str, enabled: bool, root: Path | None = None
) -> PluginStatus:
    spec = get_plugin_spec(plugin_id)
    valid = {feature.key for feature in spec.features}
    if feature_key not in valid:
        raise ValueError(f"未知插件功能：{feature_key!r}。")
    with _lifecycle_lock:
        current = enabled_feature_keys(plugin_id, root)
        if enabled and feature_key not in current:
            current.append(feature_key)
        elif not enabled and feature_key in current:
            current.remove(feature_key)
        return set_enabled_features(plugin_id, current, root)


def active_features(root: Path | None = None) -> list[PluginFeature]:
    features = []
    for spec in list_plugins():
        status = inspect_plugin(spec.id, root)
        if status.installed and status.healthy and status.enabled:
            allowed = set(enabled_feature_keys(spec.id, root))
            features.extend(feature for feature in spec.features if feature.key in allowed)
    return features


def _write_enabled(
    plugin_id: str,
    enabled: bool,
    root: Path | None = None,
    selected_features: Sequence[str] | None = None,
) -> None:
    spec = get_plugin_spec(plugin_id)
    state = load_plugin_state(root)
    entry = state.setdefault(plugin_id, {})
    entry["enabled"] = enabled
    if selected_features is not None:
        entry["enabled_features"] = _normalize_feature_keys(spec, selected_features)
    save_plugin_state(state, root)


def set_plugin_enabled(plugin_id: str, enabled: bool, root: Path | None = None) -> PluginStatus:
    get_plugin_spec(plugin_id)
    with _lifecycle_lock:
        _write_enabled(plugin_id, enabled, root)
        return inspect_plugin(plugin_id, root)


def is_auto_update_enabled(plugin_id: str, root: Path | None = None) -> bool:
    get_plugin_spec(plugin_id)
    return load_plugin_state(root).get(plugin_id, {}).get("auto_update") is True


def set_plugin_auto_update(
    plugin_id: str, enabled: bool, root: Path | None = None
) -> PluginStatus:
    get_plugin_spec(plugin_id)
    with _lifecycle_lock:
        state = load_plugin_state(root)
        state.setdefault(plugin_id, {})["auto_update"] = bool(enabled)
        save_plugin_state(state, root)
        return inspect_plugin(plugin_id, root)


def parse_sha256_text(text: str) -> str:
    match = re.match(r"([a-fA-F0-9]{64})(?:\s|$)", text.lstrip("\ufeff").strip())
    if match is None:
        raise ValueError("SHA-256 校验文件格式无效。")
    return match[1].lower()


def verify_zip_sha256(zip_path: Path, expected_sha256: str) -> None:
    expected = parse_sha256_text(expected_sha256)
    digest = hashlib.sha256()
    with zip_path.open("rb") as archive:
        for chunk in iter(lambda: archive.read(_CHUNK_SIZE), b""):
            digest.update(chunk)
    if digest.hexdigest() != expected:
        raise ValueError("插件安装包的 SHA-256 校验失败。")


def _zip_member_path(member: zipfile.ZipInfo) -> Path:
    name = member.orig_filename.replace("\\", "/")
    parts = name.removesuffix("/").split("/")
    if stat.S_ISLNK(member.external_attr >> 16) or any(
        not part
        or part.endswith((".", " "))
        or PureWindowsPath(part).is_reserved()
        or any(ord(char) < 32 or char in '<>:"|?*' for char in part)
        for part in parts
    ):
        raise ValueError(f"插件安装包包含不安全的路径：{member.orig_filename!r}。")
    return Path(*parts)


def _extract_zip(zip_path: Path, staging: Path) -> None:
    try:
        with zipfile.ZipFile(zip_path) as archive:
            members = [(member, _zip_member_path(member)) for member in archive.infolist()]
            for member, relative in members:
                target = staging / relative
                if member.orig_filename.endswith(("/", "\\")):
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(member) as source, target.open("wb") as dest:
                        shutil.copyfileobj(source, dest, _CHUNK_SIZE)
    except zipfile.BadZipFile as exc:
        raise ValueError("插件安装包不是有效的 ZIP 文件。") from exc


def install_from_zip(
    plugin_id: str,
    zip_path: Path,
    expected_sha256: str | None = None,
    root: Path | None = None,
    stop_cb: Callable[[], None] | None = None,
    selected_features: Sequence[str] | None = None,
) -> PluginStatus:
    spec = get_plugin_spec(plugin_id)
    if expected_sha256 is not None:
        verify_zip_sha256(zip_path, expected_sha256)

    target = plugin_dir(plugin_id, root)
    suffix = uuid4().hex[:8]
    staging = target.with_name(f".staging-{plugin_id}-{suffix}")
    backup = target.with_name(f".backup-{plugin_id}-{suffix}")
    staging.mkdir(parents=True)
    try:
        _extract_zip(zip_path, staging)
        source = staging
        if not (source / spec.entry_rel).is_file():
            children = list(staging.iterdir())
            if len(children) == 1 and children[0].is_dir():
                source = children[0]
        if not (source / spec.entry_rel).is_file():
            raise ValueError(f"插件安装包缺少入口程序 {spec.entry_rel}。")

        with _lifecycle_lock:
            if stop_cb is not None:
                stop_cb()
            if target.is_dir():
                target.rename(backup)
            try:
                source.rename(target)
                try:
                    _write_enabled(plugin_id, True, root, selected_features=selected_features)
                except Exception:
                    target.rename(source)
                    raise
            except Exception:
                if backup.exists():
                    backup.rename(target)
                raise
            if backup.exists():
                shutil.rmtree(backup)
            return inspect_plugin(plugin_id, root)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


@contextmanager
def _release_session(repo: str | None, proxy_url: str | None, session, root: Path | None = None):
    if repo is None or session is None:
        config = portable_updater.load_updater_config(root)
        repo = repo or config["repo"]
        if session is None and proxy_url is None:
            proxy_url, _ = portable_updater.resolve_proxy(config)
    if session is not None:
        yield repo, session
        return

    client = portable_updater._build_session(proxy_url)
    try:
        yield repo, client
    finally:
        client.close()


def fetch_latest_release_asset(
    plugin_id: str,
    repo: str | None = None,
    proxy_url: str | None = None,
    session=None,
    timeout: int = 15,
    root: Path | None = None,
) -> RemotePluginRelease:
    import requests

    spec = get_plugin_spec(plugin_id)
    with _release_session(repo, proxy_url, session, root) as (repo, client):
        url = f"https://api.github.com/repos/{repo}/releases/latest"
        try:
            response = client.get(url, timeout=timeout)
        except requests.exceptions.RequestException as exc:
            raise RuntimeError("获取插件发布信息失败，请检查网络或代理设置。") from exc
        if response.status_code != 200:
            raise RuntimeError(f"获取插件发布信息失败（HTTP {response.status_code}）。")
        try:
            release = response.json()
        except ValueError as exc:
            raise RuntimeError("GitHub 返回的插件发布信息格式无效。") from exc

    if not isinstance(release, dict) or not isinstance(release.get("assets"), list):
        raise RuntimeError("GitHub 返回的插件发布信息缺少资源列表。")
    assets = {
        asset["name"]: asset
        for asset in release["assets"]
        if isinstance(asset, dict) and isinstance(asset.get("name"), str)
    }
    package = assets.get(spec.asset_name, {})
    download_url = package.get("browser_download_url")
    if not isinstance(download_url, str) or not download_url:
        raise RuntimeError(f"最新发布中未找到插件安装包 {spec.asset_name}。")
    checksum = assets.get(spec.sha256_asset_name, {})
    sha256_url = checksum.get("browser_download_url")
    size = package.get("size")
    return RemotePluginRelease(
        tag=str(release.get("tag_name") or ""),
        download_url=download_url,
        sha256_url=sha256_url if isinstance(sha256_url, str) else "",
        size=size if isinstance(size, int) else 0,
    )


def _normalize_version_tuple(raw: str | None) -> tuple[int, ...] | None:
    text = str(raw or "").strip().lstrip("vV")
    if not text:
        return None
    core = text.split("+", 1)[0].split("-", 1)[0]
    parts = core.split(".")
    if not parts or not all(part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def is_remote_newer(local_version: str, remote_tag: str, installed_tag: str = "") -> bool:
    remote = str(remote_tag or "").strip()
    if not remote:
        return False
    saved_tag = str(installed_tag or "").strip()
    if saved_tag and saved_tag.lstrip("vV").lower() == remote.lstrip("vV").lower():
        return False
    local_tuple = _normalize_version_tuple(local_version)
    remote_tuple = _normalize_version_tuple(remote)
    if local_tuple is not None and remote_tuple is not None:
        max_len = max(len(local_tuple), len(remote_tuple))
        padded_local = local_tuple + (0,) * (max_len - len(local_tuple))
        padded_remote = remote_tuple + (0,) * (max_len - len(remote_tuple))
        return padded_remote > padded_local
    local_norm = str(local_version or "").strip().lstrip("vV").lower()
    remote_norm = remote.lstrip("vV").lower()
    if not local_norm or local_norm == "unknown":
        return True
    return local_norm != remote_norm


def check_enabled_plugin_updates(
    root: Path | None = None,
    cfg: dict[str, Any] | None = None,
    session=None,
    timeout: int = 15,
) -> list[PluginUpdateInfo]:
    enabled_plugins: list[PluginStatus] = []
    for spec in list_plugins():
        status = inspect_plugin(spec.id, root)
        if status.installed and status.healthy and status.enabled:
            enabled_plugins.append(status)
    if not enabled_plugins:
        return []

    settings = cfg if cfg is not None else portable_updater.load_updater_config(root)
    repo = (
        str(settings.get("repo") or portable_updater.DEFAULT_REPO).strip()
        or portable_updater.DEFAULT_REPO
    )
    proxy_url, _ = portable_updater.resolve_proxy(settings)
    state = load_plugin_state(root)
    results: list[PluginUpdateInfo] = []
    for status in enabled_plugins:
        installed_tag = str(state.get(status.spec.id, {}).get("installed_tag") or "")
        try:
            release = fetch_latest_release_asset(
                status.spec.id,
                repo=repo,
                proxy_url=proxy_url,
                session=session,
                timeout=timeout,
                root=root,
            )
        except Exception as exc:
            logger.warning("检查插件 %s 更新失败：%s", status.spec.id, exc)
            continue
        has_update = is_remote_newer(status.version, release.tag, installed_tag=installed_tag)
        results.append(
            PluginUpdateInfo(
                plugin_id=status.spec.id,
                name=status.spec.name,
                local_version=status.version,
                remote_tag=release.tag,
                has_update=has_update,
                release=release,
            )
        )
    return results


def has_auto_update_enabled_plugins(root: Path | None = None) -> bool:
    for spec in list_plugins():
        if is_auto_update_enabled(spec.id, root):
            status = inspect_plugin(spec.id, root)
            if status.installed and status.healthy and status.enabled:
                return True
    return False


def _plugins_busy() -> bool:
    from src.utils import clone_desktop, sidecar_client

    return sidecar_client.is_busy() or bool(
        (clone_desktop.read_sidecar_status(5.0) or {}).get("busy")
    )


def sync_auto_update_plugins(
    root=None, cfg=None, *, is_busy_fn=None, status_cb=None, progress_cb=None,
    cancel_event=None, session=None, timeout=15,
) -> tuple[list[PluginUpdateInfo], list[PluginUpdateInfo]]:
    """检查已启用的插件，并自动更新当前空闲且开启自动更新的插件。"""
    pending = []
    updated = []
    busy = is_busy_fn or _plugins_busy
    with _auto_update_lock:
        _check_cancelled(cancel_event)
        settings = cfg if cfg is not None else portable_updater.load_updater_config(root)
        updates = check_enabled_plugin_updates(
            root=root, cfg=settings, session=session, timeout=timeout,
        )
        _check_cancelled(cancel_event)
        proxy_url, _ = portable_updater.resolve_proxy(settings)
        for update in updates:
            _check_cancelled(cancel_event)
            if not update.has_update:
                continue
            try:
                if not is_auto_update_enabled(update.plugin_id, root) or busy():
                    pending.append(update)
                    continue
                download_and_install_plugin(
                    update.plugin_id, root=root, repo=settings.get("repo"), proxy_url=proxy_url,
                    status_cb=status_cb, progress_cb=progress_cb, cancel_event=cancel_event,
                    session=session, timeout=timeout, stop_cb=stop_sidecar_if_loaded,
                    is_busy_fn=busy,
                )
            except portable_updater.UpdateCancelledError:
                raise
            except Exception as exc:
                logger.warning("自动更新扩展插件 %s 失败：%s", update.name, exc)
                pending.append(update)
            else:
                updated.append(update)
    return pending, updated


def _check_cancelled(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise portable_updater.UpdateCancelledError("已取消下载插件。")


def download_and_install_plugin(
    plugin_id: str,
    repo: str | None = None,
    proxy_url: str | None = None,
    progress_cb: Callable[[int, int], None] | None = None,
    status_cb: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
    session=None,
    timeout: int = 30,
    root: Path | None = None,
    stop_cb: Callable[[], None] | None = None,
    selected_features: Sequence[str] | None = None,
    is_busy_fn: Callable[[], bool] | None = None,
) -> PluginStatus:
    import requests

    spec = get_plugin_spec(plugin_id)
    _check_cancelled(cancel_event)
    if status_cb is not None:
        status_cb("正在检查插件版本…")
    with _release_session(repo, proxy_url, session, root) as (repo, client):
        release = fetch_latest_release_asset(
            plugin_id, repo, session=client, timeout=timeout, root=root
        )
        _check_cancelled(cancel_event)
        download_dir = plugins_root(root) / f".download-{plugin_id}-{uuid4().hex}"
        download_dir.mkdir(parents=True)
        try:
            zip_path = download_dir / spec.asset_name
            if status_cb is not None:
                status_cb("正在下载插件…")
            expected_sha256 = None
            try:
                with client.get(release.download_url, stream=True, timeout=timeout) as response:
                    if response.status_code != 200:
                        raise RuntimeError(f"下载插件安装包失败（HTTP {response.status_code}）。")
                    total = int(response.headers.get("Content-Length") or release.size)
                    downloaded = 0
                    with zip_path.open("wb") as archive:
                        for chunk in response.iter_content(chunk_size=_CHUNK_SIZE):
                            _check_cancelled(cancel_event)
                            if not chunk:
                                continue
                            archive.write(chunk)
                            downloaded += len(chunk)
                            if progress_cb is not None:
                                progress_cb(downloaded, total)
                _check_cancelled(cancel_event)
                if release.sha256_url:
                    response = client.get(release.sha256_url, timeout=timeout)
                    if response.status_code != 200:
                        raise RuntimeError(f"下载插件校验文件失败（HTTP {response.status_code}）。")
                    expected_sha256 = parse_sha256_text(response.text)
            except requests.exceptions.RequestException as exc:
                raise RuntimeError("下载插件失败，请检查网络或代理设置。") from exc

            if status_cb is not None:
                status_cb("正在校验并安装插件…")
            _check_cancelled(cancel_event)
            if is_busy_fn is not None and is_busy_fn():
                raise RuntimeError("扩展插件正在运行，已暂缓安装更新。")
            status = install_from_zip(
                plugin_id,
                zip_path,
                expected_sha256,
                root,
                stop_cb,
                selected_features=selected_features,
            )
            if release.tag:
                with _lifecycle_lock:
                    state = load_plugin_state(root)
                    state.setdefault(plugin_id, {})["installed_tag"] = release.tag
                    save_plugin_state(state, root)
            return status
        finally:
            shutil.rmtree(download_dir)


def stop_sidecar_if_loaded() -> None:
    try:
        from src.utils import sidecar_client

        sidecar_client.stop_all_if_loaded()
    except ImportError:
        pass
    except Exception:
        logger.exception("停止插件扩展引擎失败。")


def uninstall_plugin(
    plugin_id: str, root: Path | None = None, stop_cb: Callable[[], None] | None = None
) -> PluginStatus:
    target = plugin_dir(plugin_id, root)
    with _lifecycle_lock:
        if stop_cb is not None:
            stop_cb()
        stop_sidecar_if_loaded()
        if target.exists():
            shutil.rmtree(target)
        state = load_plugin_state(root)
        entry = state.setdefault(plugin_id, {})
        entry["enabled"] = False
        entry.pop("auto_update", None)
        entry.pop("installed_tag", None)
        entry.pop("enabled_features", None)
        save_plugin_state(state, root)
        return inspect_plugin(plugin_id, root)
