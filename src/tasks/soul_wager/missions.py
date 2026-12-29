"""魂之盘大厅任务的红点、领取按钮和奖励遮罩，坐标以 1920×1080 为准。"""

from __future__ import annotations

from dataclasses import dataclass

import cv2

from src.tasks.soul_wager.ocr import read_text

SIZE = (1920, 1080)  # every place here is measured on this
ICON_POINT = (1480, 58)  # in the lobby
BADGE_ROI = (1482, 30, 26, 26)
# The red 「!」 fills about an eighth of that square; the hall behind it none.
BADGE_RED_SHARE = 0.05
TITLE_ROI = (220, 25, 200, 55)
TITLE_WORD = "任务"
BACK_POINT = (172, 50)
ROW_X, FIRST_ROW_Y, ROW_PITCH, ROWS = 1732, 160, 120, 5
RING = 40  # half of the square looked at around a line's button
RING_PINK_SHARE = 0.08  # 0.18 while it can be taken
ALL_ROI = (1540, 970, 260, 70)
ALL_WORDS = ("全部获得", "全部领取")
ALL_POINT = (1662, 1003)
EMPTY_POINT = (960, 22)  # closes what comes up over the page
# About a second after 「全部获得」 a layer 「REWARD … 点击画面即可返回。」 covers the
# page and stays until a press; the title is still read through it (4K clone
# 2026-12-27: the first press on back only closed it, 11 s lost).
REWARD_ROI = (700, 300, 520, 720)
REWARD_WORDS = ("点击画面即可返回", "reward")


def _share(frame, roi, mask) -> float:
    if frame is None or not frame.size:
        return 0.0
    x, y, w, h = roi
    sy, sx = frame.shape[0] / SIZE[1], frame.shape[1] / SIZE[0]
    part = frame[round(y * sy) : round((y + h) * sy), round(x * sx) : round((x + w) * sx)]
    if part.size == 0:
        return 0.0
    return float(mask(cv2.cvtColor(part, cv2.COLOR_BGR2HSV)).mean())


def badge_lit(frame) -> bool:
    """检查棋盘列表右上角任务图标的红色感叹号。"""

    def red(hsv):
        hue, sat, val = hsv[..., 0], hsv[..., 1], hsv[..., 2]
        return ((hue < 8) | (hue > 172)) & (sat > 150) & (val > 150)

    return _share(frame, BADGE_ROI, red) >= BADGE_RED_SHARE


def on_page(title_boxes) -> bool:
    return any(TITLE_WORD == read_text(box.name) for box in title_boxes)


def reward_up(boxes) -> bool:
    texts = [read_text(box.name) for box in boxes]
    return any(word in text for text in texts for word in REWARD_WORDS)


def waiting(frame) -> int:
    """How many lines carry the pink button."""

    def pink(hsv):
        hue, sat, val = hsv[..., 0], hsv[..., 1], hsv[..., 2]
        return (hue > 155) & (hue < 175) & (sat > 90) & (val > 180)

    count = 0
    for row in range(ROWS):
        y = FIRST_ROW_Y + ROW_PITCH * row
        roi = (ROW_X - RING, y - RING, 2 * RING, 2 * RING)
        count += _share(frame, roi, pink) >= RING_PINK_SHARE
    return count


def all_point(boxes) -> tuple[int, int] | None:
    """必须在预期位置识别到唯一的领取按钮。"""
    points = [
        (round(box.x + box.width / 2), round(box.y + box.height / 2))
        for box in boxes
        if read_text(box.name) in ALL_WORDS
    ]
    if len(points) != 1:
        return None
    x, y = points[0]
    if abs(x - ALL_POINT[0]) > 45 or abs(y - ALL_POINT[1]) > 20:
        return None
    return x, y


@dataclass(frozen=True)
class Page:
    waiting: int
    point: tuple[int, int] | None
    tokens: int | None
