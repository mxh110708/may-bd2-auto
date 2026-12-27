"""任务从等待登录、重新入队到实际执行始终绑定原工具账号。

执行器在 run 正常返回时会禁用任务。登录完成时，只有保留本轮标记的任务
才允许重新启用。UI 线程的停止请求与执行器的登录回调在交接时共用一把锁。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from src.utils import accounts
from src.utils.stop_exc import reraise_if_stopping

lock = threading.RLock()
ACCOUNT_CHANGED = "等待登录期间账号已变化或无法读取，已取消恢复。"
NOT_QUEUED = "自动登录完成，但任务未能加入队列。请重新开始。"


@dataclass(eq=False)
class Run:
    account: str
    cancelled: bool = False

    def matches(self) -> bool:
        return (
            not self.cancelled
            and not accounts.unreadable()
            and accounts.current_id() == self.account
        )


def queued(task) -> bool:
    run = getattr(task, "_login_queued", None)
    return isinstance(run, Run) and not run.cancelled


def _dequeue(task) -> None:
    task._enabled = False
    remove = getattr(getattr(task, "executor", None), "remove_onetime_task", None)
    if callable(remove):
        remove(task)


def cancel(task) -> None:
    with lock:
        run = getattr(task, "_login_run", None)
        if isinstance(run, Run):
            run.cancelled = True
        task._start_after_login = False
        if getattr(task, "_login_queued", None) is not None:
            task._login_queued = None
            _dequeue(task)


def reject(task, message: str) -> bool:
    """异常退出时执行器不会清除 enabled，必须在抛出停止信号前撤销队列。"""
    from src.tasks.run_history import NOT_STARTED_KEY

    with lock:
        was_queued = queued(task)
        task.cancel_resume()
        if not was_queued:
            _dequeue(task)
        task.info_set(NOT_STARTED_KEY, message)
        task.info_set("状态", message)
        return False


def begin(task) -> bool:
    """执行前消费登录回调排入的那一次请求，并再次核实账号。"""
    with lock:
        run = getattr(task, "_login_run", None)
        issued = getattr(task, "_login_queued", None)
        if issued is None:
            if isinstance(run, Run) and run.cancelled and getattr(task, "_enabled", True) is False:
                return reject(task, "本次任务已停止。")
            task._login_run = Run(accounts.current_id())
        else:
            if issued is not run or not run.matches() or getattr(task, "_enabled", True) is False:
                return reject(task, ACCOUNT_CHANGED)
            task._login_queued = None
            # 登录回调之后、实际开始之前，上一轮的 task_done 仍可能被 UI 线程读取。
            if getattr(task, "info", None) is not None:
                task.info_clear()
        task._start_after_login = False
        return True


def wait(task, login=None) -> bool:
    """确认本轮仍有效后才交回执行器，不能把已停止的任务重新挂起。"""
    from src.tasks.run_history import NOT_STARTED_KEY

    with lock:
        if getattr(task, "_enabled", True) is False:
            task.info_set(NOT_STARTED_KEY, "本次任务已停止")
            return False
        if login is not None and (
            not getattr(login, "_enabled", False) or getattr(login, "_finished", False)
        ):
            task.info_set(NOT_STARTED_KEY, "自动登录已结束")
            return False
        run = getattr(task, "_login_run", None)
        if run is None:
            run = task._login_run = Run(accounts.current_id())
        if not run.matches():
            return reject(task, ACCOUNT_CHANGED)
        if callable(getattr(task, "info_set", None)):
            task.info_set(NOT_STARTED_KEY, "等待自动登录")
        task._start_after_login = True
        return True


def release(task, executor) -> bool:
    """只放行同一轮请求。入队失败时不能留下可被 next_task 选中的任务。"""
    with lock:
        if task is None or not getattr(task, "_start_after_login", False):
            return False
        run = getattr(task, "_login_run", None)
        if not isinstance(run, Run) or not run.matches():
            return reject(task, ACCOUNT_CHANGED)
        task._login_queued = run
        task._start_after_login = False
        task._enabled = True
        accepted = False
        try:
            accepted = executor.enqueue_onetime_task(task)
        except Exception:
            reraise_if_stopping()
        finally:
            if not accepted:
                reject(task, NOT_QUEUED)
        if not accepted or run is not task._login_run:
            return False
        if not run.matches():
            return reject(task, ACCOUNT_CHANGED)
        return True
