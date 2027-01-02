"""游戏画面中上方的三段旋转加载圈。普通转场和右下角百分比由原流程处理。"""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from time import monotonic

import cv2
import numpy as np
from ok.task.exceptions import TaskDisabledException

from src.utils import clone_guard, player_call
from src.utils.stop_exc import reraise_if_stopping
from src.utils.task_clock import PauseAware, TaskClock

TIMEOUT_SECONDS = 60
TIMEOUT_MESSAGE = "网络加载延迟：60 秒内未确认加载结束，已中止任务。请检查网络后重试。"
PAUSE_MESSAGE = "网络加载已等待 60 秒，任务已暂停。请检查网络后点击「继续」。"
NO_FRAME_MESSAGE = "网络加载期间未能获取游戏画面，任务已暂停。请检查网络和游戏窗口后点击「继续」。"


@dataclass
class _Stats:
    count: int = 0
    total: float = 0
    longest: float = 0
    timeouts: int = 0
    timeout_pauses: int = 0
    paused: float = 0


_stats: ContextVar[_Stats | None] = ContextVar("network_delay_stats", default=None)


@contextmanager
def track_run(logger):
    """子任务共用外层统计，单跑和一键日常均只汇总一次。"""
    if _stats.get() is not None:
        yield
        return
    stats = _Stats()
    token = _stats.set(stats)
    try:
        yield
    finally:
        _stats.reset(token)
        if stats.count:
            excluded = f"已扣除暂停 {stats.paused:.1f} 秒。" if stats.paused >= 0.05 else ""
            logger.info(
                f"网络加载统计：触发 {stats.count} 次，累计 {stats.total:.1f} 秒，"
                f"平均 {stats.total / stats.count:.1f} 秒，最长 {stats.longest:.1f} 秒，"
                f"超时暂停 {stats.timeout_pauses} 次，超时中止 {stats.timeouts} 次。{excluded}"
            )


class NetworkDelay(TaskDisabledException):
    """停止整个执行链，不能按普通失败恢复主页或重试交易。"""


# 1080p 圆心 (960, 420)。每段取 24 个方向，对比半径 22 的弧与内外背景。
_ANGLES = np.arange(72) * (np.pi / 36)
_RADII = np.array([10, 16, 22, 28])[:, None]
_Y = np.rint(29.5 + _RADII * np.sin(_ANGLES)).astype(int)
_X = np.rint(29.5 + _RADII * np.cos(_ANGLES)).astype(int)


def visible(frame) -> bool:
    if not isinstance(frame, np.ndarray) or frame.ndim not in (2, 3):
        return False
    h, w = frame.shape[:2]
    scale = min(w / 1920, h / 1080)
    if scale < 0.4:
        return False
    # 原生窗口的加载圈保持固定像素尺寸，缩放截图还要检查按比例变化的位置。
    return _ring_at(frame, w, h, 1.0) or (scale != 1.0 and _ring_at(frame, w, h, scale))


def _ring_at(frame, w, h, scale):
    x, y = round(w / 2), round(h / 2 - 120 * scale)
    r = round(30 * scale)
    patch = frame[y - r : y + r, x - r : x + r]
    if r != 30:
        patch = cv2.resize(patch, (60, 60), interpolation=cv2.INTER_AREA)
    if patch.ndim == 3:
        if patch.shape[2] not in (3, 4):
            return False
        patch = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    if patch[30, 30] < 145:
        return False
    inner, inside, arc, outside = patch[_Y, _X].astype(np.float32)
    centre = patch[28:32, 28:32].mean()
    # 三个相隔 120° 的亮端必须同时突出。均匀圆环没有这种明暗起伏。
    contrast = (arc - (inside + outside) / 2).reshape(3, 24)
    peaks = (contrast > 18) & (arc.reshape(3, 24) > 160)
    spread = np.ptp(contrast.mean(axis=0))
    if centre - inner.mean() >= 20 and peaks.all(axis=0).sum() >= 3 and spread > 30:
        return True
    # 浅色奖励卡会淹没一段弧，中心星与远处背景的亮度差也会变小。
    if centre < 210 or (arc > 200).mean() < 0.78 or spread < 60:
        return False
    # 谈心记录的文字和分隔线也会产生相隔 120° 的强峰，但圆心是平坦的底色。
    # 比较星心和紧邻它的区域，避开半径 10 像素以外的文字。
    if patch[29:31, 29:31].mean() - patch[26:34, 26:34].mean() < 4:
        return False
    strong = (contrast > 30) & (arc.reshape(3, 24) > 180)
    return bool((strong.sum(axis=0) >= 2).sum() >= 2)


def wait_until_clear(task):
    """暂停输入，连续两次取得无加载圈的新帧才交回任务。"""
    clock = TaskClock(task, monotonic)
    runner = getattr(task.executor, "current_task", None)
    began = monotonic()
    started = clock.pauses.active_time(began)
    stats = _stats.get()
    try:
        window_start = started
        while True:
            frame, available = _poll(task, window_start, clock)
            if frame is not None:
                return frame
            # 定时任务无人值守，沿用原有超时退出流程。仅暂停仍在执行的原任务。
            if (
                not isinstance(runner, PauseAware)
                or getattr(runner, "_scheduled_run", False)
                or task.executor.current_task is not runner
            ):
                _abort(task, available)
            _pause_for_network(task, runner, available, clock, stats)
            # 仅重置这次网络等待，不重放任务或延长交易凭据的有效期。
            window_start = clock()
    except NetworkDelay:
        if stats is not None:
            stats.timeouts += 1
        raise
    finally:
        if stats is not None:
            ended = monotonic()
            elapsed = clock.pauses.active_time(ended) - started
            stats.paused += max(0.0, ended - began - elapsed)
            stats.count += 1
            stats.total += elapsed
            stats.longest = max(stats.longest, elapsed)


def _pause_for_network(task, runner, available, clock, stats):
    message = PAUSE_MESSAGE if available else NO_FRAME_MESSAGE
    task.info_set("网络加载", message)
    player_call.call(task, message)
    before = clock.pauses
    try:
        # 在执行器线程内 pause 会阻塞到继续或停止。一键日常必须暂停外层任务。
        runner.pause()
    except Exception:
        reraise_if_stopping()
        _abort(task, available)
    finally:
        if stats is not None and clock.pauses is not before:
            stats.timeout_pauses += 1
    if clock.pauses is before:
        _abort(task, available)
    while runner.paused and task.executor.current_task is runner:
        task.sleep(0.2)
    if task.executor.current_task is not runner:
        raise TaskDisabledException()
    clone_guard.require_input()
    task.info_set("网络加载", "正在重新检查网络加载状态")


def _poll(task, started, clock: TaskClock):
    deadline = started + TIMEOUT_SECONDS
    hold_guard = getattr(task, "_hold_guard", None)
    confirming = False
    notice = 0
    available = True
    pauses = clock.pauses
    while (now := clock()) < deadline:
        elapsed = now - started
        interval = 0.5 if elapsed < 3 else 1.0 if elapsed < 10 else 2.0
        # 最后一轮留出取帧和二次确认的时间，避免直接从 58 秒睡到超时。
        remaining = deadline - now
        if not confirming and 0.5 < remaining <= interval:
            interval = remaining - 0.5
        delay = min(0.3 if confirming else interval, remaining)
        if callable(hold_guard):
            hold_guard(delay)
        task.sleep(delay)
        current = clock.pauses
        if current is not pauses:
            # 继续后只承认新画面，不把暂停前后的两帧拼成连续确认。
            confirming = False
            pauses = current
            if callable(hold_guard):
                hold_guard(delay)
        if pauses.since is not None:
            continue
        remaining = deadline - clock()
        if remaining <= 0:
            break
        # 执行器默认可等待 6 秒，取帧也必须计入本次网络等待。
        frame = task.executor.next_frame(time_out=min(1.0, remaining))
        if clock.pauses is not pauses:
            # 取帧本身也可能等待用户继续，此次结果的采集时间不确定。
            confirming = False
            continue
        available = (
            isinstance(frame, np.ndarray)
            and frame.size > 0
            and (frame.ndim == 2 or (frame.ndim == 3 and frame.shape[2] in (3, 4)))
        )
        elapsed = clock() - started
        if elapsed >= TIMEOUT_SECONDS:
            break
        clear = available and not visible(frame)
        if clock.pauses is not pauses:
            confirming = False
            continue
        if clear:
            if confirming:
                task.info_set("网络加载", "加载圈已消失")
                if notice:
                    task.log_info(f"网络加载结束，等待 {elapsed:.1f} 秒，按最新画面继续。")
                return frame, True
            confirming = True
            continue
        confirming = False
        level = 30 if elapsed >= 30 else 3 if elapsed >= 3 else 0
        if level > notice:
            notice = level
            message = (
                "网络延迟较高，已等待 30 秒，继续检测。"
                if level == 30
                else "网络加载中，暂停操作。"
            )
            task.info_set("网络加载", message)
            task.log_info(message)

    return None, available


def _abort(task, available):
    reason = (
        TIMEOUT_MESSAGE
        if available
        else "网络加载延迟：60 秒后仍无法获取游戏画面，已中止任务。请检查网络和游戏窗口。"
    )
    task._why = reason
    task.info_set("状态", reason)
    task.log_warning(reason, notify=True)
    raise NetworkDelay(reason)
