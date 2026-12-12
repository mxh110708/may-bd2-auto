"""快速狩猎 MAX after the 2026-12-03 game update.

Past 20 hunts the dialog shows one more line (每次进行20次狩猎，如果在进行
途中结束游戏，将归还未使用的白饭) and grows both ways: the 狩猎 ●cost button
text moved from y 768-796 to 796-824.  The cost band 764-805 cut it, the
cost read empty and 快速狩猎 cancelled every MAX run (Leo's 4K PC, 繁中,
12-03: 「消耗 None 超过或无法核对免费数量 180，取消」; nothing spent).

Fixtures: that dialog before and after MAX, scaled to 1080p and cut to
x 620-1310, y 580-860.
"""

import unittest
from pathlib import Path

import cv2
import numpy as np

from src.tasks.quick_hunt import QUICK_HUNT_START_ROI, quick_hunt_cost

try:
    from onnxocr.onnx_paddleocr import ONNXPaddleOcr
except ImportError:  # pragma: no cover - the tool always ships onnxocr
    ONNXPaddleOcr = None

FIXTURES = Path(__file__).parent / "fixtures" / "quick_hunt"
OLD_START_ROI = (963 / 1920, 764 / 1080, 1136 / 1920, 805 / 1080)
_ENGINE = None


def dialog(name):
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    frame[580:860, 620:1310] = cv2.imread(str(FIXTURES / name))
    return frame


def cost_in(frame, roi):
    """The cost read the way the task reads it (small text at 4K scale)."""
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = ONNXPaddleOcr(use_angle_cls=False, use_openvino=True, use_npu=False)
    height, width = frame.shape[:2]
    left, top, right, bottom = roi
    crop = frame[
        round(top * height) : round(bottom * height), round(left * width) : round(right * width)
    ]
    crop = cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    found = _ENGINE.ocr(crop)[0] or []
    text = " ".join(str(item[1][0]) for item in found)
    from tests.fixture_cn import fixture_text

    return quick_hunt_cost(fixture_text(text))


@unittest.skipIf(ONNXPaddleOcr is None, "onnxocr not installed")
class MaxNoteTest(unittest.TestCase):
    def test_cost_before_max(self):
        self.assertEqual(6, cost_in(dialog("dialog_min_tw_1203.png"), QUICK_HUNT_START_ROI))

    def test_cost_after_max_with_the_note_line(self):
        self.assertEqual(180, cost_in(dialog("dialog_max_tw_1203.png"), QUICK_HUNT_START_ROI))

    def test_the_old_band_lost_it(self):
        self.assertIsNone(cost_in(dialog("dialog_max_tw_1203.png"), OLD_START_ROI))

    def test_the_band_holds_no_reward_amount(self):
        # 1.3M under the reward icon ends at y 757 (after MAX): above the band.
        self.assertGreater(QUICK_HUNT_START_ROI[1] * 1080, 757)


if __name__ == "__main__":
    unittest.main()
