"""总览运行状态与队列顺序。只读取任务状态，不操作控件。"""

from __future__ import annotations

from dataclasses import dataclass

from src.tasks import problem_report, run_report
from src.ui.shell import autorun, clone_flow, data
from src.utils import clone_desktop

_SPECIAL = {
    "story": ("推剧情", "MainStoryTask"),
    "talos": ("塔洛斯教材", "TalosTask"),
    "gacha": ("无限抽抽乐", "InfiniteGachaTask"),
    "fishing": ("自动钓鱼", "FishingTask"),
    "gather": ("自动采集", "GatherTask"),
    "soul_wager": ("魂之盘", "SoulWagerTask"),
    "powder": ("自动搓粉", "PowderTask"),
    "skill_practice": ("天赋技能练习", "SkillPracticeTask"),
}


@dataclass(frozen=True)
class RunRow:
    title: str
    page: str
    remote: bool = False
    detail: str = ""
    paused: bool = False
    run_id: str = ""

    def state(self, *, queued: bool = False) -> str:
        if queued:
            return "排队中（桌面分身）" if self.remote else "排队中"
        if self.paused:
            return "已暂停（桌面分身）" if self.remote else "已暂停"
        return "桌面分身运行中" if self.remote else "运行中"


def task_page(name: str, task=None) -> str:
    name = data.task_display_name(name)
    if name == data.GUILD_NAME:
        return f"task:{data.GUILD_CHILD_KEY}"
    task = task or data.task_by_name(name)
    for key, (title, class_name) in _SPECIAL.items():
        if name == title or type(task).__name__ == class_name:
            return key
    if name == "塔洛斯战术教材":
        return "talos"
    if name in ("每日跑商", "跑商", "循环砍价"):
        return "trade"
    if name == "每周跑图":
        return "map"
    if name in (data.DAILY_BATCH, data.WEEKLY_BATCH):
        return "daily"
    # Standalone runs report task names, while the settings page uses batch keys.
    if name not in data.CHILD_META:
        for label in (data.DAILY_BATCH, data.WEEKLY_BATCH):
            for child in data.batch_children(data.task_by_name(label)):
                if child.name == name:
                    return f"task:{child.key}"
    return f"task:{name}" if name else "daily"


def _visual_row(report: dict, task, stage: str, *, remote: bool) -> RunRow:
    label = data.task_display_name(report.get("label") or getattr(task, "name", "") or "日常任务")
    paused = bool(getattr(task, "paused", False))
    run_id = task.status.get("log_run_id", "") if remote else problem_report.active_log_id()
    key = report.get("current")
    if label in (data.DAILY_BATCH, data.WEEKLY_BATCH) and key:
        child = next((row for row in report.get("rows", ()) if row.get("key") == key), {})
        name = data.task_display_name(child.get("name") or key)
        detail = stage if stage and stage not in (key, name, "-") else label
        return RunRow(name, task_page(key), remote, detail, paused, run_id=run_id)
    return RunRow(
        label, task_page(label, task), remote, stage or "视觉自动化执行中", paused, run_id=run_id
    )


def local_pending_tasks(current) -> list:
    return [
        task
        for task in data.onetime_tasks()
        if task is not current
        and (getattr(task, "enabled", False) or getattr(task, "_start_after_login", False))
    ]


def _batch_queue(report: dict, remote: bool) -> list[RunRow]:
    label = report.get("label")
    if label not in (data.DAILY_BATCH, data.WEEKLY_BATCH):
        return []
    already_done = set()
    if not remote and report.get("mode") == "仅执行今日未完成":
        batch = data.task_by_name(label)
        already_done = {child.key for child in data.batch_children(batch) if data.child_done(child)}
    return [
        RunRow(
            data.task_display_name(row.get("name") or row["key"]),
            task_page(row["key"]),
            remote,
            label,
        )
        for row in report.get("rows", ())
        if row.get("state") == run_report.WAIT
        and row.get("key") != report.get("current")
        and row["key"] not in already_done
    ]


@dataclass(frozen=True)
class QueueSnapshot:
    running: tuple[RunRow, ...]
    queued: tuple[RunRow, ...]
    stop_enabled: bool
    awaiting_start: bool

    def log_focus(self, last_source: str, current_id: str) -> str:
        if self.running:
            row = self.running[0]
            if row.run_id:
                return row.run_id
            source = row.title + (" (分身)" if row.remote else "")
            if source != last_source:
                return "pending"
        elif self.awaiting_start:
            return "pending"
        elif not self.queued and current_id == "pending":
            return ""
        return current_id


def _local_rows(current, local_report, running, queued):
    if local_report or (
        current is not None and not any(current is item for item in data.trigger_tasks())
    ):
        from src.tasks.BaseBD2Task import task_info_snapshot

        shown = current
        if key := local_report.get("current"):
            batch = data.task_by_name(local_report.get("label") or "")
            shown = next(
                (child.task for child in data.batch_children(batch) if child.key == key), None
            )
        info = task_info_snapshot(shown) if shown is not None else {}
        stage = str(info.get("当前阶段") or info.get("状态") or "")
        running.append(_visual_row(local_report, current, stage, remote=False))
    queued.extend(_batch_queue(local_report, False))
    local_pending = local_pending_tasks(current)
    queued.extend(
        RunRow(
            data.task_display_name(task.name),
            task_page(task.name, task),
            detail="等待自动登录完成" if getattr(task, "_start_after_login", False) else "",
        )
        for task in local_pending
    )

    return local_pending


def _scheduled_rows(scheduled):
    from src.utils import accounts

    account_names = {
        account.id: account.name or f"账号 {account.id}" for account in accounts.accounts()
    }
    for account_id, details in scheduled:
        account_name = account_names.get(account_id)
        if account_name:
            details = f"{account_name} · {details}"
        yield RunRow(data.DAILY_BATCH, "daily", detail=details)


def _remote_rows(remote, running, queued):
    remote_status = remote.status
    remote_report = remote_status.get("report") or {}
    stage = remote_status.get("stage") or (
        "等待启动" if remote_status.get("visual_pending") else ""
    )
    row = _visual_row(remote_report, remote, str(stage), remote=True)
    (queued if remote_status.get("visual_pending") else running).append(row)
    queued.extend(_batch_queue(remote_report, True))
    waiting_names = set(remote_status.get("waiting_for_login", ()))
    queued.extend(
        RunRow(
            data.task_display_name(name),
            task_page(name),
            True,
            "等待自动登录完成" if name in waiting_names else "",
        )
        for name in remote_status.get("queued", ())
        if data.task_display_name(name) not in (row.title, remote.name, remote_report.get("label"))
    )


def snapshot() -> QueueSnapshot:
    current = data.current_task()
    local_report = run_report.active() or {}
    remote = clone_flow.remote_task()
    running: list[RunRow] = []
    queued: list[RunRow] = []
    local_pending = _local_rows(current, local_report, running, queued)
    scheduled = autorun.pending_runs()
    if scheduled:
        queued.extend(_scheduled_rows(scheduled))
    if remote is not None:
        _remote_rows(remote, running, queued)
    job = None if clone_desktop.in_clone() else clone_desktop.read_job()
    if job and (name := job.get("task")):
        queued.append(RunRow(data.task_display_name(name), task_page(name), True))
    return QueueSnapshot(
        tuple(running),
        tuple(queued),
        stop_enabled=bool(
            running
            or data.waiting_for_login()
            or local_pending
            or scheduled
            or remote is not None
            or job
            or clone_flow.busy_in_clone()
        ),
        awaiting_start=bool(not running and queued and (job or local_pending or remote)),
    )
