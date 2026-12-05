"""Built-in Alas-style portable auto-updater with system/manual proxy support."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

DEFAULT_REPO = "mxh110708/may-bd2-auto"
DEFAULT_BRANCH = "main"
VERSION_META_FILE = ".portable_version.json"
CONFIG_REL_PATH = Path("configs") / "updater.json"
PROXY_MODES = ("system", "manual", "direct")

UPDATE_PATHS = (
    "main.py",
    "main_debug.py",
    "pyproject.toml",
    "requirements.txt",
    "pyappify.yml",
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
    base = Path(root) if root is not None else app_root()
    if is_git_checkout(base):
        return False
    return (base / VERSION_META_FILE).is_file() or os.environ.get("MAY_BD2_PORTABLE") == "1"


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


def _default_config() -> dict[str, Any]:
    return {
        "proxy_mode": "system",
        "proxy_url": "",
        "repo": DEFAULT_REPO,
        "branch": DEFAULT_BRANCH,
        "auto_check_on_start": True,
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
    cfg["branch"] = str(cfg.get("branch") or DEFAULT_BRANCH).strip() or DEFAULT_BRANCH
    cfg["auto_check_on_start"] = bool(cfg.get("auto_check_on_start", True))
    return cfg


def save_updater_config(cfg: dict[str, Any], app_dir: Path | None = None) -> dict[str, Any]:
    base = Path(app_dir) if app_dir is not None else app_root()
    merged = _default_config()
    merged.update(cfg or {})
    if merged.get("proxy_mode") not in PROXY_MODES:
        merged["proxy_mode"] = "system"
    merged["proxy_url"] = str(merged.get("proxy_url") or "").strip()
    merged["repo"] = str(merged.get("repo") or DEFAULT_REPO).strip() or DEFAULT_REPO
    merged["branch"] = str(merged.get("branch") or DEFAULT_BRANCH).strip() or DEFAULT_BRANCH
    merged["auto_check_on_start"] = bool(merged.get("auto_check_on_start", True))
    path = base / CONFIG_REL_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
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
        raise RuntimeError("连接 GitHub 超时，请开启系统代理或在下方配置手动代理地址后重试。") from exc
    except requests.exceptions.RequestException as exc:
        raise RuntimeError(
            f"无法连接 GitHub，请检查网络或配置代理地址：{exc}"
        ) from exc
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
    session=None,
) -> dict[str, Any]:
    base = Path(root) if root is not None else app_root()
    settings = cfg if cfg is not None else load_updater_config(base)
    proxy_url, proxy_label = resolve_proxy(settings)
    local = read_local_commit(base)
    commits = fetch_remote_commits(
        repo=settings["repo"],
        branch=settings["branch"],
        proxy_url=proxy_url,
        limit=limit,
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


def download_and_stage_update(
    target: CommitInfo,
    repo: str = DEFAULT_REPO,
    branch: str = DEFAULT_BRANCH,
    root: Path | None = None,
    proxy_url: str | None = None,
    progress_cb: Callable[[int, int], None] | None = None,
    session=None,
    timeout: int = 30,
) -> Path:
    import requests

    base = Path(root) if root is not None else app_root()
    staging_parent = base / "_update_staging"
    if staging_parent.exists():
        shutil.rmtree(staging_parent, ignore_errors=True)
    staging_parent.mkdir(parents=True, exist_ok=True)
    zip_path = staging_parent / "update.zip"
    extract_dir = staging_parent / "extract"

    own_session = session is None
    client = session or _build_session(proxy_url)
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
                    if not chunk:
                        continue
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb is not None:
                        progress_cb(downloaded, total)
    except requests.exceptions.RequestException as exc:
        raise RuntimeError(f"下载更新包失败，请检查网络或代理设置：{exc}") from exc
    finally:
        if own_session:
            client.close()

    with zipfile.ZipFile(zip_path, "r") as archive:
        archive.extractall(extract_dir)

    candidates = [p for p in extract_dir.iterdir() if p.is_dir()]
    staging_root = candidates[0] if len(candidates) == 1 else extract_dir
    if not (staging_root / "main.py").is_file() or not (staging_root / "src").is_dir():
        raise RuntimeError("下载的更新包结构不完整（缺少 main.py 或 src 目录）。")

    meta = {
        "repo": repo,
        "branch": branch,
        **asdict(target),
    }
    (staging_root / VERSION_META_FILE).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return staging_root


def apply_staged_files(app_dir: Path, staging_dir: Path) -> None:
    app_dir = Path(app_dir).resolve()
    staging_dir = Path(staging_dir).resolve()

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
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

UPDATE_PATHS = {update_paths!r}
VERSION_META_FILE = {meta_file!r}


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


def main() -> int:
    pid = int(sys.argv[1])
    app_dir = Path(sys.argv[2]).resolve()
    staging_dir = Path(sys.argv[3]).resolve()
    log_path = app_dir / "logs" / "portable-update.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    def log(msg: str) -> None:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"{{stamp}} {{msg}}\\n")

    log(f"waiting for pid={{pid}} to exit")
    deadline = time.monotonic() + 20.0
    while _pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.25)

    try:
        for rel in UPDATE_PATHS:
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
        subprocess.Popen([str(portable_exe)], **kwargs)
    else:
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        exe = str(pythonw if pythonw.is_file() else Path(sys.executable))
        subprocess.Popen([exe, str(app_dir / "main.py")], **kwargs)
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
) -> Path:
    helper = Path(tempfile.gettempdir()) / "may_bd2_apply_update.py"
    helper.write_text(
        _DETACHED_HELPER_SCRIPT.format(
            update_paths=UPDATE_PATHS,
            meta_file=VERSION_META_FILE,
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
    popen(
        [sys.executable, str(helper), str(target_pid), str(app_dir), str(staging_dir)],
        **kwargs,
    )
    return helper
