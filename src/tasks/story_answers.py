"""只识别选项的边框。调用方负责确认当前任务和谈心上下文，本模块不发送输入。"""

from __future__ import annotations

import cv2
import numpy as np

from src.tasks.main_story import screen as story_screen

# 1080p 下每个答案按钮高约 70 像素，横边从左右留白处向内取样。
LINE_X = (345, 1575)
LINE_Y = (150, 900)
LINE_BESIDE = 3  # rows above and below that must be darker
LINE_LIGHTER = 5
LINE_SHARE_MIN = 0.7
BUTTON_HEIGHT = (60, 80)


def buttons(frame) -> list[tuple[int, int]]:
    """(top, bottom) of each answer button at 1080p, top first; [] when the
    frame does not show exactly two."""
    if frame is None or frame.ndim != 3 or frame.shape[2] < 3 or not frame.size:
        return []
    part = story_screen.to_1080(frame)[LINE_Y[0] : LINE_Y[1], LINE_X[0] : LINE_X[1], :3]
    grey = cv2.cvtColor(part, cv2.COLOR_BGR2GRAY).astype(np.int16)
    middle = grey[LINE_BESIDE:-LINE_BESIDE]
    lighter = (
        np.minimum(middle - grey[: -2 * LINE_BESIDE], middle - grey[2 * LINE_BESIDE :])
        > LINE_LIGHTER
    )
    # A line that falls between two rows (a scaled picture) is on either.
    share = (lighter[:-1] | lighter[1:]).mean(axis=1)
    lines: list[list[int]] = []
    for row in np.flatnonzero(share >= LINE_SHARE_MIN):
        if lines and row - lines[-1][-1] <= LINE_BESIDE:
            lines[-1].append(int(row))
        else:
            lines.append([int(row)])
    rows = [max(line, key=lambda y: share[y]) + LINE_Y[0] + LINE_BESIDE for line in lines]
    found, index = [], 0
    while index < len(rows) - 1:
        if BUTTON_HEIGHT[0] <= rows[index + 1] - rows[index] <= BUTTON_HEIGHT[1]:
            found.append((rows[index], rows[index + 1]))
            index += 2
        else:
            index += 1
    return found if len(found) == 2 else []
