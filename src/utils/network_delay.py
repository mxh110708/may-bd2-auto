"""游戏画面中上方的三段旋转加载圈。普通转场和右下角百分比由原流程处理。"""

import cv2
import numpy as np
from ok.task.exceptions import TaskDisabledException

WAIT_SECONDS = 30
TIMEOUT_MESSAGE = "网络加载延迟：等待两轮共 60 秒后加载圈仍未消失，已中止任务。请检查网络后重试。"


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
    if patch[28:32, 28:32].mean() - inner.mean() < 20:
        return False
    # 三个相隔 120° 的亮端必须同时突出。均匀圆环没有这种明暗起伏。
    contrast = (arc - (inside + outside) / 2).reshape(3, 24)
    peaks = (contrast > 18) & (arc.reshape(3, 24) > 160)
    return bool(peaks.all(axis=0).sum() >= 3 and np.ptp(contrast.mean(axis=0)) > 30)


def wait_until_clear(task):
    """只从执行器读取新帧，不递归调用任务的识别、点击或恢复流程。"""
    # 正常切页也会闪过加载圈，先停手短暂复核，不让瞬时加载拖慢整轮日常。
    def recheck(seconds):
        hold_guard = getattr(task, "_hold_guard", None)
        if callable(hold_guard):
            hold_guard(seconds)  # 活动战斗的页面超时保护不能把网络等待算成卡页。
        task.sleep(seconds)
        return task.next_frame()

    frame = recheck(1.0)
    if frame is not None and not visible(frame):
        return frame
    for attempt in (1, 2):
        message = f"检测到网络加载圈，暂停操作 {WAIT_SECONDS} 秒后复查（第 {attempt}/2 轮）"
        task.info_set("网络加载", message)
        task.log_info(message)
        frame = recheck(WAIT_SECONDS)
        if frame is not None and not visible(frame):
            task.info_set("网络加载", "加载圈已消失")
            task.log_info("网络加载圈已消失，按最新画面继续。")
            return frame

    reason = (
        TIMEOUT_MESSAGE
        if frame is not None
        else ("网络加载延迟：等待两轮后仍无法获取游戏画面，已中止任务。请检查网络和游戏窗口。")
    )
    task._why = reason
    task.info_set("状态", reason)
    task.log_warning(reason, notify=True)
    raise NetworkDelay(reason)
