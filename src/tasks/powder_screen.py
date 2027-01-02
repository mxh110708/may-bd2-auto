"""识别搓粉页面和行变化。像素只用于缩短等待，提交时独立核对文字和费用。"""

from __future__ import annotations

import cv2
import numpy as np

from src.tasks.enhance_dialog import crop_reference
from src.utils.image_utils import template_match_response

CREAM_BGR = (209, 217, 221)
CREAM_NEAR = 16
CREAM_FLAT = 10

# Parts of the pills without text, in any language (1920x1080), 2K clone 2026-12-22.
RECIPE_PILL = (1028, 1000, 30, 22)  # 强化设置
CANCEL_PILL = (830, 811, 90, 5)  # 强化设置 window: 取消
START_PILL = (1000, 811, 90, 5)  # 强化设置 window: 强化
CONFIRM_PILL = (860, 782, 200, 5)  # 强化结果 window: 确认

# Label and number of the two rows of the 强化设置 window (two-line English
# labels put the number lower), left of the − buttons.
LEVEL_ROW = (585, 320, 205, 101)
COUNT_ROW = (585, 560, 205, 101)
RECIPE_NAME = (220, 82, 340, 43)

SAME_MEAN = 1.5
SAME_MOST = 40
TEXT_WHITE = 130
TEXT_APART = 3  # pixels at 1080p; +5 for +9 is 16


def valid(frame) -> bool:
    return (
        frame is not None
        and getattr(frame, "ndim", 0) == 3
        and frame.shape[2] >= 3
        and frame.size > 0
    )


def gold_coin(frame, roi) -> bool:
    """制作数量下方仅允许金币图标。蓝钻、空白或严重偏色时不提交。"""
    if not valid(frame):
        return False
    part = crop_reference(frame, roi)
    if not part.size:
        return False
    b, g, r = cv2.split(part[:, :, :3].astype(np.int16))
    gold = (r > 145) & (r - b > 55) & (g - b > 20)
    blue = (b > 160) & (b - r > 40) & (g > 85)
    return float(gold.mean()) > 0.065 and float(blue.mean()) < 0.025


def lit(frame, pill) -> bool:
    if not valid(frame):
        return False
    crop = crop_reference(frame, pill)
    if crop.size == 0 or crop.ndim != 3:
        return False
    pixels = crop.reshape(-1, crop.shape[-1])[:, :3]
    if np.abs(pixels.mean(axis=0) - CREAM_BGR).max() > CREAM_NEAR:
        return False
    return float(pixels.std(axis=0).max()) <= CREAM_FLAT


def page_of(frame) -> str:
    """ "recipe", "settings", "result" or "" (between two of them, or
    something else)."""
    recipe, cancel, start, confirm = (
        lit(frame, pill) for pill in (RECIPE_PILL, CANCEL_PILL, START_PILL, CONFIRM_PILL)
    )
    if recipe:
        return "" if cancel or start or confirm else "recipe"
    if confirm:
        return "result"  # its wide 确认 lies under both of the other strips
    return "settings" if cancel and start else ""


def picture(frame, roi):
    """The pixels of ``roi``, to be compared later."""
    if not valid(frame):
        return np.empty((0, 0, 3), np.uint8)
    return crop_reference(frame, roi).copy()


def same_recipe_title(before, frame) -> bool:
    """强化设置下方仍能看到配方名。对比同一位置的字形，允许弹窗使背景整体变暗。"""
    current = picture(frame, RECIPE_NAME)
    if before is None or before.shape != current.shape or not current.size:
        return False
    a, b = (cv2.cvtColor(part[:, :, :3], cv2.COLOR_BGR2GRAY) for part in (before, current))
    if min(float(a.std()), float(b.std())) < 5:
        return False
    return template_match_response(a, b)[0, 0] >= 0.95


def same_text(kept, seen) -> bool:
    """Not one letter or digit differs: stricter than any "looks alike", as
    2,000 and 2,008 look very much alike.  Only the white text counts, not
    the window's glow nor the coin.  The game draws its letters anew now and
    then, their edges a pixel wider or thinner (41-101 pixels, none two wide,
    2K clone 2026-12-28); another digit differs in spots of its own width."""
    if kept is None or seen is None or kept.shape != seen.shape or kept.size == 0:
        return False
    a, b = (crop[..., :3].min(axis=2) > TEXT_WHITE for crop in (kept, seen))
    scale = kept.shape[0] / LEVEL_ROW[3]
    spot = max(2, round(2 * scale))
    apart = cv2.erode((a != b).astype(np.uint8), np.ones((spot, spot), np.uint8))
    return bool(a.any()) and int(apart.sum()) <= TEXT_APART * scale * scale


def same_pixels(kept, seen) -> bool:
    """The picture stands still."""
    if kept.shape != seen.shape or kept.size == 0:
        return False
    apart = np.abs(kept.astype(np.int16) - seen.astype(np.int16))
    return float(apart.mean()) <= SAME_MEAN and int(apart.max()) <= SAME_MOST
