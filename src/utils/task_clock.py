"""只扣除执行器当前任务的显式暂停时间。交易画面时效和定时调度仍使用原时钟。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic


@dataclass(frozen=True)
class Pauses:
    total: float = 0.0
    since: float | None = None

    def active_time(self, now: float) -> float:
        return (now if self.since is None else self.since) - self.total


_NONE = Pauses()


class PauseAware:
    """在框架阻塞和唤醒之前记录边界。不可变快照同时用于判断取帧是否跨过暂停。"""

    _pauses = _NONE

    def pause(self):
        before = self._pauses
        if before.since is None:
            self._pauses = Pauses(before.total, monotonic())
        try:
            return super().pause()
        finally:
            # 执行器拒绝暂停（如任务已经结束）时不能留下冻结的时钟。
            if not getattr(self, "paused", False) and self._pauses.since is not None:
                self._pauses = before

    def unpause(self):
        before = self._pauses
        if before.since is not None:
            self._pauses = Pauses(before.total + max(0.0, monotonic() - before.since))
        return super().unpause()


class TaskClock:
    """一键日常暂停的是外层任务。开始等待时绑定它，停止清理时不切换计时来源。"""

    def __init__(self, task, now: Callable[[], float]):
        self._runner = getattr(getattr(task, "executor", None), "current_task", None) or task
        self._now = now

    @property
    def pauses(self) -> Pauses:
        return self._runner._pauses if isinstance(self._runner, PauseAware) else _NONE

    def __call__(self) -> float:
        return self.pauses.active_time(self._now())
