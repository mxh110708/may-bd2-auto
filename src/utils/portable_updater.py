"""Built-in Alas-style portable auto-updater with system/manual proxy support."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from src.compat.safe_json import write_text_atomic

DEFAULT_REPO = "mxh110708/may-bd2-auto"
# Prelaunch runs before src.config and its UI hooks are loaded.
with (Path(__file__).resolve().parents[2] / "pyproject.toml").open("rb") as _project:
    DEFAULT_BRANCH = "beta" if "-beta." in tomllib.load(_project)["project"]["version"] else "main"

VERSION_META_FILE = ".portable_version.json"
UPDATE_MANIFEST_FILE = ".update_manifest.json"
CONFIG_REL_PATH = Path("configs") / "updater.json"
SKIP_STARTUP_UPDATE_FLAG = "--skip-startup-update"
PROXY_MODES = ("system", "manual", "direct")
COMPARE_API_FILE_LIMIT = 300
MAX_INCREMENTAL_FILES = 80


class UpdateCancelledError(RuntimeError):
    """Raised when an in-flight update download is cancelled by the user."""


def format_transfer_size(num_bytes: int) -> str:
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.1f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.0f} KB"
    if num_bytes > 0:
        return f"{num_bytes} B"
    return "0 KB"

UPDATE_PATHS = (
    "main.py",
    "main_debug.py",
    "pyproject.toml",
    "requirements.txt",
    "README.md",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "src",
    "icons",
    "assets",
    "i18n",
    "ok_templates",
    "recognition-assets/template-assets",
    "tools/clone_desktop",
)

PROTECTED_TOP_LEVEL = frozenset(
    {
        "runtime",
        ".venv",
        "configs",
        "plugins",
        "logs",
        "config",
        ".git",
        "MayBD2Auto.exe",
        "_update_staging",
    }
)


@dataclass(frozen=True)
class CommitInfo:
    sha: str
    short_sha: str
    author: str
    date: str
    message: str


def app_root() -> Path:
    return Path(__file__).resolve().parents[2]


def is_git_checkout(root: Path | None = None) -> bool:
    base = Path(root) if root is not None else app_root()
    return (base / ".git").exists()


def can_apply_in_place(root: Path | None = None) -> bool:
    """Portable-only project: any non-Git directory supports in-place updates by default."""
    base = Path(root) if root is not None else app_root()
    return not is_git_checkout(base)


def _is_valid_sha(sha: str | None) -> bool:
    text = str(sha or "").strip()
    return 7 <= len(text) <= 40 and all(ch in "0123456789abcdefABCDEF" for ch in text)


def _normalize_rel_path(raw: str | None) -> str | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or text.startswith("/") or text.endswith("/") or "\\" in text or ":" in text:
        return None
    parts = text.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    return text


def is_update_path(rel_path: str) -> bool:
    norm = _normalize_rel_path(rel_path)
    if norm is None:
        return False
    top = norm.split("/", 1)[0]
    if top in PROTECTED_TOP_LEVEL:
        return False
    for entry in UPDATE_PATHS:
        if norm == entry or norm.startswith(entry + "/"):
            return True
    return False


def _read_local_meta(root: Path | None = None) -> dict[str, Any]:
    base = Path(root) if root is not None else app_root()
    meta_file = base / VERSION_META_FILE
    if not meta_file.is_file():
        return {}
    try:
        data = json.loads(meta_file.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def normalize_proxy_url(raw: str | None) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = f"http://{text}"
    return text.rstrip("/")


def parse_windows_proxy_server(raw: str | None) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    if "=" not in text:
        return normalize_proxy_url(text)
    pairs: dict[str, str] = {}
    first = ""
    for part in text.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = key.strip().lower()
        value = value.strip()
        if value:
            pairs[key] = value
            if not first:
                first = value
    chosen = pairs.get("https") or pairs.get("http") or first
    return normalize_proxy_url(chosen)


def detect_system_proxy() -> str:
    for env_key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        value = os.environ.get(env_key, "").strip()
        if value:
            return normalize_proxy_url(value)

    if sys.platform == "win32":
        try:
            import winreg

            key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
                if int(enabled or 0) == 1:
                    server, _ = winreg.QueryValueEx(key, "ProxyServer")
                    parsed = parse_windows_proxy_server(str(server or ""))
                    if parsed:
                        return parsed
        except OSError:
            pass

    proxies = urllib.request.getproxies()
    for scheme in ("https", "http"):
        if proxies.get(scheme):
            return normalize_proxy_url(proxies[scheme])
    return ""


def _update_branch(cfg: dict[str, Any]) -> str:
    # Keep copied settings from switching official builds between channels.
    name = str(cfg.get("branch") or "").strip()
    if cfg["repo"] == DEFAULT_REPO and name in ("", "main", "beta"):
        channel = cfg.get("channel")
        return channel if channel in ("main", "beta") else DEFAULT_BRANCH
    return name or "main"


def _default_config() -> dict[str, Any]:
    return {
        "proxy_mode": "system",
        "proxy_url": "",
        "repo": DEFAULT_REPO,
        "branch": DEFAULT_BRANCH,
        "auto_check_on_start": True,
        "auto_update_on_start": False,
    }


def load_updater_config(app_dir: Path | None = None) -> dict[str, Any]:
    base = Path(app_dir) if app_dir is not None else app_root()
    cfg = _default_config()
    path = base / CONFIG_REL_PATH
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception:
            pass
    if cfg.get("proxy_mode") not in PROXY_MODES:
        cfg["proxy_mode"] = "system"
    cfg["proxy_url"] = str(cfg.get("proxy_url") or "").strip()
    cfg["repo"] = str(cfg.get("repo") or DEFAULT_REPO).strip() or DEFAULT_REPO
    cfg["branch"] = _update_branch(cfg)
    cfg["auto_check_on_start"] = bool(cfg.get("auto_check_on_start", True))
    cfg["auto_update_on_start"] = bool(cfg.get("auto_update_on_start", False))
    return cfg


def save_updater_config(cfg: dict[str, Any], app_dir: Path | None = None) -> dict[str, Any]:
    base = Path(app_dir) if app_dir is not None else app_root()
    merged = _default_config()
    merged.update(cfg or {})
    if merged.get("proxy_mode") not in PROXY_MODES:
        merged["proxy_mode"] = "system"
    merged["proxy_url"] = str(merged.get("proxy_url") or "").strip()
    merged["repo"] = str(merged.get("repo") or DEFAULT_REPO).strip() or DEFAULT_REPO
    merged["branch"] = _update_branch(merged)
    merged["auto_check_on_start"] = bool(merged.get("auto_check_on_start", True))
    merged["auto_update_on_start"] = bool(merged.get("auto_update_on_start", False))
    path = base / CONFIG_REL_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(merged, ensure_ascii=False, indent=2) + "\n")
    return merged


def resolve_proxy(cfg: dict[str, Any] | None = None) -> tuple[str | None, str]:
    settings = cfg if cfg is not None else load_updater_config()
    mode = settings.get("proxy_mode") or "system"
    if mode == "direct":
        return None, "直连（不使用代理）"
    if mode == "manual":
        url = normalize_proxy_url(settings.get("proxy_url"))
        if not url:
            return None, "手动代理（未填写地址，按直连处理）"
        return url, f"手动代理 ({url})"
    detected = detect_system_proxy()
    if detected:
        return detected, f"系统代理 ({detected})"
    return None, "系统代理（未检测到开启，按直连处理）"


def _build_session(proxy_url: str | None):
    import requests

    session = requests.Session()
    session.trust_env = False
    session.headers.update(
        {
            "User-Agent": "May-BD2-Auto-Updater",
            "Accept": "application/vnd.github+json",
        }
    )
    if proxy_url:
        if proxy_url.lower().startswith("socks"):
            try:
                import socks  # noqa: F401
            except ImportError as exc:
                raise RuntimeError(
                    "当前内置环境仅原生支持 HTTP/HTTPS 代理，"
                    "请改填代理工具的 HTTP 混合端口（例如 http://127.0.0.1:7890）"
                ) from exc
        session.proxies = {"http": proxy_url, "https": proxy_url}
    return session


def format_commit_date(iso_text: str | None) -> str:
    raw = str(iso_text or "").strip()
    if not raw or raw == "-":
        return "-"
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone()
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return raw


def read_local_commit(root: Path | None = None) -> CommitInfo:
    base = Path(root) if root is not None else app_root()
    meta_file = base / VERSION_META_FILE
    if meta_file.is_file():
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8-sig"))
            sha = str(data.get("sha") or "").strip()
            short_sha = str(data.get("short_sha") or (sha[:7] if sha else "-")).strip()
            return CommitInfo(
                sha=sha,
                short_sha=short_sha,
                author=str(data.get("author") or "-").strip(),
                date=format_commit_date(data.get("date")),
                message=str(data.get("message") or "-").splitlines()[0].strip(),
            )
        except Exception:
            pass

    if is_git_checkout(base):
        kwargs: dict[str, Any] = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            out = subprocess.check_output(
                ["git", "-C", str(base), "log", "-1", "--format=%H%n%h%n%an%n%cI%n%s"],
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                **kwargs,
            )
            lines = out.splitlines()
            if len(lines) >= 5:
                return CommitInfo(
                    sha=lines[0].strip(),
                    short_sha=lines[1].strip(),
                    author=lines[2].strip(),
                    date=format_commit_date(lines[3].strip()),
                    message=lines[4].strip(),
                )
        except Exception:
            pass

    version = "-"
    try:
        from src.config import runtime_version

        version = f"v{runtime_version(base / 'pyproject.toml')}"
    except Exception:
        pass
    return CommitInfo(sha="", short_sha=version, author="-", date="-", message="本地版本")


def fetch_remote_commits(
    repo: str = DEFAULT_REPO,
    branch: str = DEFAULT_BRANCH,
    proxy_url: str | None = None,
    limit: int = 15,
    timeout: int = 15,
    session=None,
) -> list[CommitInfo]:
    import requests

    own_session = session is None
    client = session or _build_session(proxy_url)
    url = f"https://api.github.com/repos/{repo}/commits?sha={branch}&per_page={limit}"
    try:
        resp = client.get(url, timeout=timeout)
    except requests.exceptions.ProxyError as exc:
        raise RuntimeError(
            f"代理连接失败，请检查代理地址是否正确或代理软件是否已启动：{exc}"
        ) from exc
    except requests.exceptions.Timeout as exc:
        raise RuntimeError(
            "连接 GitHub 超时，请开启系统代理或在下方配置手动代理地址后重试。"
        ) from exc
    except requests.exceptions.RequestException as exc:
        raise RuntimeError(f"无法连接 GitHub，请检查网络或配置代理地址：{exc}") from exc
    finally:
        if own_session:
            client.close()

    if resp.status_code == 403:
        raise RuntimeError("GitHub API 访问频率受限（HTTP 403），请稍后再试或切换代理节点。")
    if resp.status_code == 404:
        raise RuntimeError(f"未找到仓库或分支：{repo} ({branch})。")
    if resp.status_code != 200:
        raise RuntimeError(f"获取 GitHub 提交列表失败（HTTP {resp.status_code}）。")

    payload = resp.json()
    if not isinstance(payload, list) or not payload:
        raise RuntimeError("GitHub 返回的提交列表为空。")

    commits: list[CommitInfo] = []
    for item in payload:
        sha = str(item.get("sha") or "").strip()
        commit_obj = item.get("commit") or {}
        author_obj = commit_obj.get("author") or {}
        committer_obj = commit_obj.get("committer") or {}
        author = str(
            author_obj.get("name")
            or (item.get("author") or {}).get("login")
            or "-"
        ).strip()
        raw_date = committer_obj.get("date") or author_obj.get("date") or ""
        raw_msg = str(commit_obj.get("message") or "").strip()
        first_line = raw_msg.splitlines()[0].strip() if raw_msg else "-"
        commits.append(
            CommitInfo(
                sha=sha,
                short_sha=sha[:7] if sha else "-",
                author=author,
                date=format_commit_date(raw_date),
                message=first_line,
            )
        )
    return commits


def check_updates(
    root: Path | None = None,
    cfg: dict[str, Any] | None = None,
    limit: int = 15,
    timeout: int = 15,
    session=None,
) -> dict[str, Any]:
    base = Path(root) if root is not None else app_root()
    settings = cfg if cfg is not None else load_updater_config(base)
    proxy_url, proxy_label = resolve_proxy(settings)
    local = read_local_commit(base)
    commits = fetch_remote_commits(
        repo=settings["repo"],
        branch=_update_branch(settings),
        proxy_url=proxy_url,
        limit=limit,
        timeout=timeout,
        session=session,
    )
    remote = commits[0]
    behind_count = 0
    if local.sha and local.sha == remote.sha:
        has_update = False
    else:
        has_update = True
        if local.sha:
            shas = [c.sha for c in commits]
            behind_count = shas.index(local.sha) if local.sha in shas else len(commits)
        else:
            behind_count = 1
    return {
        "local": local,
        "remote": remote,
        "commits": commits,
        "has_update": has_update,
        "behind_count": behind_count,
        "proxy_url": proxy_url,
        "proxy_label": proxy_label,
        "can_apply": can_apply_in_place(base),
    }


def fetch_compare_plan(
    base_sha: str,
    target_sha: str,
    repo: str = DEFAULT_REPO,
    proxy_url: str | None = None,
    timeout: int = 15,
    session=None,
) -> tuple[list[str], list[str]] | None:
    import requests

    if not _is_valid_sha(base_sha) or not _is_valid_sha(target_sha):
        return None

    own_session = session is None
    client = session or _build_session(proxy_url)
    url = f"https://api.github.com/repos/{repo}/compare/{base_sha}...{target_sha}"
    try:
        resp = client.get(url, timeout=timeout)
        if resp.status_code != 200:
            return None
        payload = resp.json()
    except (requests.exceptions.RequestException, ValueError):
        return None
    finally:
        if own_session:
            client.close()

    if not isinstance(payload, dict):
        return None
    if payload.get("status") not in ("ahead", "identical"):
        return None
    files = payload.get("files")
    if not isinstance(files, list) or len(files) >= COMPARE_API_FILE_LIMIT:
        return None

    upsert: list[str] = []
    delete: list[str] = []
    upsert_seen: set[str] = set()
    delete_seen: set[str] = set()

    def _add_upsert(path: str) -> None:
        if path not in upsert_seen:
            upsert_seen.add(path)
            upsert.append(path)

    def _add_delete(path: str) -> None:
        if path not in delete_seen:
            delete_seen.add(path)
            delete.append(path)

    for item in files:
        if not isinstance(item, dict):
            return None
        status = str(item.get("status") or "").strip().lower()
        filename = _normalize_rel_path(item.get("filename"))
        if filename is None:
            return None
        if status in ("added", "modified", "changed", "copied"):
            if is_update_path(filename):
                _add_upsert(filename)
        elif status == "removed":
            if is_update_path(filename):
                _add_delete(filename)
        elif status == "renamed":
            prev = _normalize_rel_path(item.get("previous_filename"))
            if prev is None:
                return None
            if is_update_path(prev) and prev != filename:
                _add_delete(prev)
            if is_update_path(filename):
                _add_upsert(filename)
        else:
            return None

    delete = [path for path in delete if path not in upsert_seen]
    if len(upsert) > MAX_INCREMENTAL_FILES:
        return None
    return upsert, delete


def _check_cancelled(
    cancel_event: threading.Event | None,
    cleanup_dir: Path | None = None,
) -> None:
    if cancel_event is not None and cancel_event.is_set():
        if cleanup_dir is not None and cleanup_dir.exists():
            shutil.rmtree(cleanup_dir, ignore_errors=True)
        raise UpdateCancelledError("已跳过本次更新")


def _download_incremental_stage(
    client,
    target: CommitInfo,
    base_sha: str,
    repo: str,
    branch: str,
    staging_parent: Path,
    progress_cb: Callable[[int, int], None] | None,
    status_cb: Callable[[str], None] | None,
    timeout: int,
    cancel_event: threading.Event | None = None,
) -> Path | None:
    import requests

    _check_cancelled(cancel_event, staging_parent)
    plan = fetch_compare_plan(
        base_sha=base_sha,
        target_sha=target.sha,
        repo=repo,
        timeout=timeout,
        session=client,
    )
    if plan is None:
        return None
    _check_cancelled(cancel_event, staging_parent)

    upsert, delete = plan
    staging_root = staging_parent / "patch"
    staging_root.mkdir(parents=True, exist_ok=True)
    downloaded = 0
    total_files = len(upsert)

    try:
        for idx, rel in enumerate(upsert, start=1):
            _check_cancelled(cancel_event, staging_parent)
            if status_cb is not None:
                status_cb(f"正在增量更新（{idx}/{total_files}）…")
            encoded = urllib.parse.quote(rel, safe="/")
            url = f"https://raw.githubusercontent.com/{repo}/{target.sha}/{encoded}"
            with client.get(url, stream=True, timeout=timeout, headers={"Accept": "*/*"}) as resp:
                if resp.status_code != 200:
                    shutil.rmtree(staging_root, ignore_errors=True)
                    return None
                dst_path = staging_root / rel
                dst_path.parent.mkdir(parents=True, exist_ok=True)
                with dst_path.open("wb") as fh:
                    for chunk in resp.iter_content(chunk_size=65536):
                        _check_cancelled(cancel_event, staging_parent)
                        if not chunk:
                            continue
                        fh.write(chunk)
                        downloaded += len(chunk)
                        if progress_cb is not None:
                            progress_cb(downloaded, 0)
    except UpdateCancelledError:
        shutil.rmtree(staging_parent, ignore_errors=True)
        raise
    except requests.exceptions.RequestException:
        shutil.rmtree(staging_root, ignore_errors=True)
        return None

    if not upsert and status_cb is not None:
        status_cb("增量更新：无新增运行文件，正在整理更新…")

    manifest = {
        "mode": "incremental",
        "base_sha": base_sha,
        "target_sha": target.sha,
        "upsert": upsert,
        "delete": delete,
    }
    write_text_atomic(
        staging_root / UPDATE_MANIFEST_FILE,
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
    )
    meta = {
        "repo": repo,
        "branch": branch,
        **asdict(target),
    }
    write_text_atomic(
        staging_root / VERSION_META_FILE, json.dumps(meta, ensure_ascii=False, indent=2) + "\n"
    )
    return staging_root


def _download_full_zip_stage(
    client,
    target: CommitInfo,
    repo: str,
    branch: str,
    staging_parent: Path,
    progress_cb: Callable[[int, int], None] | None,
    timeout: int,
    cancel_event: threading.Event | None = None,
) -> Path:
    import requests

    _check_cancelled(cancel_event, staging_parent)
    zip_path = staging_parent / "update.zip"
    extract_dir = staging_parent / "extract"
    ref = target.sha or branch
    url = f"https://codeload.github.com/{repo}/zip/{ref}"
    try:
        with client.get(url, stream=True, timeout=timeout) as resp:
            if resp.status_code != 200:
                raise RuntimeError(f"下载更新包失败（HTTP {resp.status_code}）。")
            total = int(resp.headers.get("Content-Length") or 0)
            downloaded = 0
            with zip_path.open("wb") as fh:
                for chunk in resp.iter_content(chunk_size=65536):
                    _check_cancelled(cancel_event, staging_parent)
                    if not chunk:
                        continue
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb is not None:
                        progress_cb(downloaded, total)
    except UpdateCancelledError:
        shutil.rmtree(staging_parent, ignore_errors=True)
        raise
    except requests.exceptions.RequestException as exc:
        raise RuntimeError(f"下载更新包失败，请检查网络或代理设置：{exc}") from exc

    _check_cancelled(cancel_event, staging_parent)
    with zipfile.ZipFile(zip_path, "r") as archive:
        archive.extractall(extract_dir)

    candidates = [p for p in extract_dir.iterdir() if p.is_dir()]
    staging_root = candidates[0] if len(candidates) == 1 else extract_dir
    if not (staging_root / "main.py").is_file() or not (staging_root / "src").is_dir():
        raise RuntimeError("下载的更新包结构不完整（缺少 main.py 或 src 目录）。")

    manifest = {
        "mode": "full",
        "target_sha": target.sha,
    }
    write_text_atomic(
        staging_root / UPDATE_MANIFEST_FILE,
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
    )
    meta = {
        "repo": repo,
        "branch": branch,
        **asdict(target),
    }
    write_text_atomic(
        staging_root / VERSION_META_FILE, json.dumps(meta, ensure_ascii=False, indent=2) + "\n"
    )
    return staging_root


def download_and_stage_update(
    target: CommitInfo,
    repo: str = DEFAULT_REPO,
    branch: str = DEFAULT_BRANCH,
    root: Path | None = None,
    proxy_url: str | None = None,
    progress_cb: Callable[[int, int], None] | None = None,
    session=None,
    timeout: int = 30,
    base_sha: str | None = None,
    status_cb: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    base = Path(root) if root is not None else app_root()
    if base_sha is not None:
        effective_base_sha = base_sha.strip()
    else:
        local_meta = _read_local_meta(base)
        meta_repo = str(local_meta.get("repo") or "").strip()
        if meta_repo and meta_repo != repo:
            effective_base_sha = ""
        else:
            effective_base_sha = read_local_commit(base).sha

    staging_parent = base / "_update_staging"
    if staging_parent.exists():
        shutil.rmtree(staging_parent, ignore_errors=True)
    _check_cancelled(cancel_event, staging_parent)
    staging_parent.mkdir(parents=True, exist_ok=True)

    own_session = session is None
    client = session or _build_session(proxy_url)
    try:
        if (
            _is_valid_sha(effective_base_sha)
            and _is_valid_sha(target.sha)
            and effective_base_sha != target.sha
        ):
            _check_cancelled(cancel_event, staging_parent)
            if status_cb is not None:
                status_cb("正在检查增量变更…")
            staged = _download_incremental_stage(
                client=client,
                target=target,
                base_sha=effective_base_sha,
                repo=repo,
                branch=branch,
                staging_parent=staging_parent,
                progress_cb=progress_cb,
                status_cb=status_cb,
                timeout=timeout,
                cancel_event=cancel_event,
            )
            if staged is not None:
                return staged
            _check_cancelled(cancel_event, staging_parent)
            if staging_parent.exists():
                shutil.rmtree(staging_parent, ignore_errors=True)
            staging_parent.mkdir(parents=True, exist_ok=True)
            if status_cb is not None:
                status_cb("已切换为完整更新包下载…")

        return _download_full_zip_stage(
            client=client,
            target=target,
            repo=repo,
            branch=branch,
            staging_parent=staging_parent,
            progress_cb=progress_cb,
            timeout=timeout,
            cancel_event=cancel_event,
        )
    finally:
        if own_session:
            client.close()


def _prune_empty_parents(file_path: Path, app_dir: Path) -> None:
    protected_roots = {app_dir} | {app_dir / entry.split("/", 1)[0] for entry in UPDATE_PATHS}
    parent = file_path.parent
    while parent not in protected_roots and app_dir in parent.parents:
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


def _remove_stale_pyc(dst_path: Path) -> None:
    if dst_path.suffix != ".py":
        return
    pycache = dst_path.parent / "__pycache__"
    if not pycache.is_dir():
        return
    for pyc in pycache.glob(f"{dst_path.stem}.*.pyc"):
        try:
            pyc.unlink()
        except OSError:
            pass
    try:
        pycache.rmdir()
    except OSError:
        pass


def apply_staged_files(app_dir: Path, staging_dir: Path) -> None:
    app_dir = Path(app_dir).resolve()
    staging_dir = Path(staging_dir).resolve()

    manifest: dict[str, Any] = {}
    manifest_path = staging_dir / UPDATE_MANIFEST_FILE
    if manifest_path.is_file():
        loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            manifest = loaded

    if manifest.get("mode") == "incremental":
        upsert = manifest.get("upsert") or []
        delete = manifest.get("delete") or []
        if not isinstance(upsert, list) or not isinstance(delete, list):
            raise RuntimeError("增量更新清单格式无效。")
        for rel in (*upsert, *delete):
            if not isinstance(rel, str) or not is_update_path(rel):
                raise RuntimeError(f"增量更新清单包含非法路径：{rel!r}")
        for rel in upsert:
            if not (staging_dir / rel).is_file():
                raise RuntimeError(f"增量更新缺少暂存文件：{rel}")
        for rel in delete:
            dst_path = app_dir / rel
            if dst_path.is_file() or dst_path.is_symlink():
                dst_path.unlink()
            _remove_stale_pyc(dst_path)
            _prune_empty_parents(dst_path, app_dir)
        for rel in upsert:
            dst_path = app_dir / rel
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(staging_dir / rel, dst_path)
    else:
        for rel in UPDATE_PATHS:
            top = Path(rel).parts[0]
            if top in PROTECTED_TOP_LEVEL:
                continue
            src_path = staging_dir / rel
            if not src_path.exists():
                continue
            dst_path = app_dir / rel
            if src_path.is_dir():
                if dst_path.exists():
                    shutil.rmtree(dst_path)
                dst_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(src_path, dst_path)
            else:
                dst_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_path, dst_path)

    meta_src = staging_dir / VERSION_META_FILE
    if meta_src.is_file():
        shutil.copy2(meta_src, app_dir / VERSION_META_FILE)

    staging_root = app_dir / "_update_staging"
    if staging_root.exists():
        shutil.rmtree(staging_root, ignore_errors=True)


_DETACHED_HELPER_SCRIPT = '''"""Detached portable update applier for May BD2 Auto."""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

UPDATE_PATHS = {update_paths!r}
PROTECTED_TOP_LEVEL = frozenset({protected_top_level!r})
VERSION_META_FILE = {meta_file!r}
UPDATE_MANIFEST_FILE = {manifest_file!r}


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return bool(ok and code.value == 259)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _is_update_path(rel_path: str) -> bool:
    if not isinstance(rel_path, str):
        return False
    text = rel_path.strip()
    if not text or text.startswith("/") or text.endswith("/") or "\\\\" in text or ":" in text:
        return False
    parts = text.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return False
    if parts[0] in PROTECTED_TOP_LEVEL:
        return False
    for entry in UPDATE_PATHS:
        if text == entry or text.startswith(entry + "/"):
            return True
    return False


def _prune_empty_parents(file_path: Path, app_dir: Path) -> None:
    protected_roots = {{app_dir}} | {{app_dir / entry.split("/", 1)[0] for entry in UPDATE_PATHS}}
    parent = file_path.parent
    while parent not in protected_roots and app_dir in parent.parents:
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


def _remove_stale_pyc(dst_path: Path) -> None:
    if dst_path.suffix != ".py":
        return
    pycache = dst_path.parent / "__pycache__"
    if not pycache.is_dir():
        return
    for pyc in pycache.glob(f"{{dst_path.stem}}.*.pyc"):
        try:
            pyc.unlink()
        except OSError:
            pass
    try:
        pycache.rmdir()
    except OSError:
        pass


def apply_update(app_dir: Path, staging_dir: Path) -> None:
    app_dir = Path(app_dir).resolve()
    staging_dir = Path(staging_dir).resolve()

    manifest = {{}}
    manifest_path = staging_dir / UPDATE_MANIFEST_FILE
    if manifest_path.is_file():
        loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            manifest = loaded

    if manifest.get("mode") == "incremental":
        upsert = manifest.get("upsert") or []
        delete = manifest.get("delete") or []
        if not isinstance(upsert, list) or not isinstance(delete, list):
            raise RuntimeError("Invalid incremental update manifest.")
        for rel in (*upsert, *delete):
            if not _is_update_path(rel):
                raise RuntimeError(f"Unsafe update path: {{rel!r}}")
        for rel in upsert:
            if not (staging_dir / rel).is_file():
                raise RuntimeError(f"Missing staged file: {{rel}}")
        for rel in delete:
            dst_path = app_dir / rel
            if dst_path.is_file() or dst_path.is_symlink():
                dst_path.unlink()
            _remove_stale_pyc(dst_path)
            _prune_empty_parents(dst_path, app_dir)
        for rel in upsert:
            dst_path = app_dir / rel
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(staging_dir / rel, dst_path)
    else:
        for rel in UPDATE_PATHS:
            top = Path(rel).parts[0]
            if top in PROTECTED_TOP_LEVEL:
                continue
            src_path = staging_dir / rel
            if not src_path.exists():
                continue
            dst_path = app_dir / rel
            if src_path.is_dir():
                if dst_path.exists():
                    shutil.rmtree(dst_path)
                dst_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(src_path, dst_path)
            else:
                dst_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_path, dst_path)

    meta_src = staging_dir / VERSION_META_FILE
    if meta_src.is_file():
        shutil.copy2(meta_src, app_dir / VERSION_META_FILE)

    staging_parent = app_dir / "_update_staging"
    if staging_parent.exists():
        shutil.rmtree(staging_parent, ignore_errors=True)


def main() -> int:
    pid = int(sys.argv[1])
    app_dir = Path(sys.argv[2]).resolve()
    staging_dir = Path(sys.argv[3]).resolve()
    relaunch_args = sys.argv[4:]
    log_path = app_dir / "logs" / "portable-update.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    def log(msg: str) -> None:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"{{stamp}} {{msg}}\\n")

    log(f"waiting for pid={{pid}} to exit")
    deadline = time.monotonic() + 20.0
    while _pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)

    try:
        apply_update(app_dir, staging_dir)
        log("update applied successfully")
    except Exception as exc:
        log(f"update failed: {{exc}}")
        return 1

    portable_exe = app_dir / "MayBD2Auto.exe"
    kwargs = {{"cwd": str(app_dir), "close_fds": True}}
    if sys.platform == "win32":
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    if portable_exe.is_file():
        subprocess.Popen([str(portable_exe), *relaunch_args], **kwargs)
    else:
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        exe = str(pythonw if pythonw.is_file() else Path(sys.executable))
        subprocess.Popen([exe, str(app_dir / "main.py"), *relaunch_args], **kwargs)
    log("relaunched application")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def launch_detached_apply(
    app_dir: Path,
    staging_dir: Path,
    pid: int | None = None,
    popen=subprocess.Popen,
    extra_args: Sequence[str] = (),
) -> Path:
    helper = Path(tempfile.gettempdir()) / "may_bd2_apply_update.py"
    helper.write_text(
        _DETACHED_HELPER_SCRIPT.format(
            update_paths=UPDATE_PATHS,
            protected_top_level=sorted(PROTECTED_TOP_LEVEL),
            meta_file=VERSION_META_FILE,
            manifest_file=UPDATE_MANIFEST_FILE,
        ),
        encoding="utf-8",
    )
    target_pid = os.getpid() if pid is None else int(pid)
    kwargs: dict[str, Any] = {"close_fds": True}
    if sys.platform == "win32":
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    cmd = [
        sys.executable,
        str(helper),
        str(target_pid),
        str(app_dir),
        str(staging_dir),
        *[str(arg) for arg in extra_args],
    ]
    popen(cmd, **kwargs)
    return helper
