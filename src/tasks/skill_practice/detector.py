"""Pure-vision slot scanner and feedback OCR for talent skill practice."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from src.tasks.map_trade import other_skills
from src.tasks.map_trade.action_icons import (
    ACTION_ICON_AVAILABLE_MIN_BRIGHTNESS,
    ACTION_ICON_BRIGHT_CORE_GRAY,
    ACTION_ICON_USED_MAX_BRIGHTNESS,
    ACTION_SLOT_CENTERS_REFERENCE,
    SEARCH_ICON,
    SKILL_REFERENCE_HEIGHT,
    SKILL_REFERENCE_WIDTH,
)
from src.tasks.map_trade.collector_constants import (
    ACTION_FEEDBACK_RELATIVE_ROI,
    SEARCH_COUNTDOWN_PATTERN,
    SEARCH_COUNTDOWN_REFERENCE_ROI,
)
from src.tasks.skill_practice.models import LEGACY_SKILL_KEYS
from src.tasks.steal.panel import PANEL_RECT, POPUP_RECT, TOAST_RECT
from src.utils import image_io
from src.utils.image_utils import green_mask_from_template, template_match_response, to_gray
from src.utils.stop_exc import reraise_if_stopping

# Map other_skills.OTHER_SKILLS labels -> our Mainland Simplified Chinese skill keys.
_OTHER_LABEL_TO_KEY = {
    "飞奔": "sprint",
    "迅速": "swift",
    "侦测危险": "danger",
    "藏身": "stealth",
}
_FIELD_MATCH_MIN_SCORE = 0.85
_FIELD_MATCH_MIN_MARGIN = 0.08
_SEARCH_MATCH_MIN_SCORE = 0.80
# SearchIcoGE.png is a 720p template (about 33×34 px). Match around 1.5×
# in the 1080p-normalized slot patch, where the live icon is about 51×50 px.
_SEARCH_TEMPLATE_SCALES = (1.30, 1.35, 1.40, 1.45, 1.50, 1.55, 1.60, 1.65)
_SLOT_PATCH_HALF = 44

# Feedback OCR classifications (Simplified + Traditional spellings).
OUT_OF_PILLS_WORDS = (
    "天赋特效药不足",
    "天賦特效藥不足",
    "特效药不足",
    "特效藥不足",
    "道具不足",
    "材料不足",
    "数量不足",
    "數量不足",
    "不足",
)
PAID_BLOCKED_WORDS = ("钻石", "鑽石", "付费", "付費", "购买", "購買")
UNUSABLE_WORDS = (
    "无法使用",
    "無法使用",
    "不能使用",
    "冷却",
    "冷卻",
    "使用中",
    "已激活",
    "已经",
    "已經",
)
UPGRADE_WORDS = ("升星", "强化", "強化", "经验已满", "經驗已滿", "经验值已满", "經驗值已滿")
MAX_RANK_LEVEL = re.compile(r"(?<![A-Za-z0-9])LV\s*\.?\s*5(?!\d)", re.I)
TALENT_BOOK_WORDS = ("天赋技能书", "天賦技能書", "技能书", "技能書", "天赋书", "天賦書")
BOOK_CONSUMPTION_WORDS = ("消耗", "使用")
UPGRADE_CONFIRM_WORDS = ("升星", "确定", "確定", "确认", "確認", "强化", "強化")
BOOK_BLOCK_WORDS = (
    "不足",
    "购买",
    "購買",
    "获取",
    "獲取",
    "商店",
    "钻石",
    "鑽石",
    "付费",
    "付費",
)
PANEL_RELATIVE_ROI = (
    PANEL_RECT[0] / SKILL_REFERENCE_WIDTH,
    PANEL_RECT[1] / SKILL_REFERENCE_HEIGHT,
    (PANEL_RECT[0] + PANEL_RECT[2]) / SKILL_REFERENCE_WIDTH,
    (PANEL_RECT[1] + PANEL_RECT[3]) / SKILL_REFERENCE_HEIGHT,
)
POPUP_RELATIVE_ROI = (
    POPUP_RECT[0] / SKILL_REFERENCE_WIDTH,
    POPUP_RECT[1] / SKILL_REFERENCE_HEIGHT,
    (POPUP_RECT[0] + POPUP_RECT[2]) / SKILL_REFERENCE_WIDTH,
    (POPUP_RECT[1] + POPUP_RECT[3]) / SKILL_REFERENCE_HEIGHT,
)
# Bottom-left talent star icon in field view (reference 1920x1080).
TALENT_PANEL_BUTTON_RELATIVE = (0.045, 0.925)
ACTIVE_SUCCESS_WORDS = (
    "隐藏物品",
    "隱藏物品",
    "移动速度",
    "移動速度",
    "危险",
    "危險",
    "隐身",
    "隱身",
    "藏身",
    "飞奔",
    "飛奔",
    "疾速",
    "迅速",
    "发动",
    "發動",
    "生效",
)


@dataclass(frozen=True)
class FieldSlotHit:
    skill_key: str
    slot: str
    center_relative: tuple[float, float]
    score: float
    brightness: float

    @property
    def available(self) -> bool:
        return self.brightness >= ACTION_ICON_AVAILABLE_MIN_BRIGHTNESS

    @property
    def dimmed(self) -> bool:
        return self.brightness <= ACTION_ICON_USED_MAX_BRIGHTNESS


@dataclass(frozen=True)
class PracticeFeedback:
    kind: str  # "", "out_of_pills", "paid_blocked", "unusable", "upgrade_prompt", "activated", "max_rank"
    text: str


def slot_center_relative(slot: str) -> tuple[float, float]:
    cx, cy = ACTION_SLOT_CENTERS_REFERENCE[slot]
    return cx / SKILL_REFERENCE_WIDTH, cy / SKILL_REFERENCE_HEIGHT


def read_slot_countdown(task, frame: np.ndarray | None, slot: str) -> int | None:
    """Read the countdown overlay at the center of a skill slot."""
    if frame is None or slot not in ACTION_SLOT_CENTERS_REFERENCE:
        return None
    cx, cy = ACTION_SLOT_CENTERS_REFERENCE[slot]
    _, _, width, height = SEARCH_COUNTDOWN_REFERENCE_ROI
    half_width, half_height = width // 2, height // 2
    try:
        boxes = task.ocr(
            box=task.box_of_screen(
                (cx - half_width) / SKILL_REFERENCE_WIDTH,
                (cy - half_height) / SKILL_REFERENCE_HEIGHT,
                (cx + half_width) / SKILL_REFERENCE_WIDTH,
                (cy + half_height) / SKILL_REFERENCE_HEIGHT,
            ),
            frame=frame,
        )
    except Exception:
        reraise_if_stopping()
        return None
    for box in boxes or ():
        text = str(getattr(box, "name", "") or "").strip()
        if SEARCH_COUNTDOWN_PATTERN.fullmatch(text):
            return int(text)
    return None


def measure_slot_brightness(frame: np.ndarray | None, slot: str) -> float:
    """Estimate icon brightness in [0, 1] relative to the bright-core white floor."""
    if frame is None or slot not in ACTION_SLOT_CENTERS_REFERENCE:
        return 0.0
    height, width = frame.shape[:2]
    cx, cy = ACTION_SLOT_CENTERS_REFERENCE[slot]
    sx, sy = width / SKILL_REFERENCE_WIDTH, height / SKILL_REFERENCE_HEIGHT
    left = max(0, round((cx - _SLOT_PATCH_HALF) * sx))
    top = max(0, round((cy - _SLOT_PATCH_HALF) * sy))
    right = min(width, round((cx + _SLOT_PATCH_HALF) * sx))
    bottom = min(height, round((cy + _SLOT_PATCH_HALF) * sy))
    patch = frame[top:bottom, left:right]
    if patch.size == 0:
        return 0.0
    gray = cv2.cvtColor(patch[..., :3], cv2.COLOR_BGR2GRAY)
    p90 = float(np.percentile(gray, 90))
    return min(1.0, max(0.0, p90 / float(ACTION_ICON_BRIGHT_CORE_GRAY)))


@lru_cache(maxsize=1)
def _search_template() -> tuple[np.ndarray, np.ndarray] | None:
    path = (
        Path(__file__).resolve().parents[3]
        / "recognition-assets" / "template-assets" / SEARCH_ICON.template.file_name
    )
    image = image_io.read(path, cv2.IMREAD_UNCHANGED)
    if image is None:
        return None
    return to_gray(image), green_mask_from_template(image)


def _search_score_at(frame: np.ndarray, slot: str, vision=None) -> float:
    """Match the 探查 icon template inside ``slot``."""
    patch = other_skills._slot_patch(frame, slot)
    if patch is None:
        return -1.0
    load = getattr(vision, "_load", None)
    loaded = load(SEARCH_ICON.template) if callable(load) else _search_template()
    if loaded is None:
        return -1.0
    gray, mask = loaded
    if mask is None:
        mask = np.full(gray.shape, 255, dtype=np.uint8)
    best = -1.0
    for scale in _SEARCH_TEMPLATE_SCALES:
        size = (max(4, round(gray.shape[1] * scale)), max(4, round(gray.shape[0] * scale)))
        if size[0] >= patch.shape[1] or size[1] >= patch.shape[0]:
            continue
        interpolation = cv2.INTER_LINEAR if scale > 1.0 else cv2.INTER_AREA
        tpl = cv2.resize(gray, size, interpolation=interpolation)
        msk = cv2.resize(mask, size, interpolation=cv2.INTER_NEAREST)
        result = template_match_response(patch, tpl, msk, zero_mean=True)
        best = max(best, float(result.max()))
    return best


def detect_field_skill_slots(
    frame: np.ndarray | None,
    wanted_skills: set[str] | tuple[str, ...] | list[str],
    *,
    vision=None,
) -> dict[str, FieldSlotHit]:
    """Scan all 5 action slots on ``frame`` and locate requested field skills."""
    if frame is None:
        return {}
    wanted = set(wanted_skills)
    if not wanted:
        return {}

    found: dict[str, FieldSlotHit] = {}
    for slot in ACTION_SLOT_CENTERS_REFERENCE:
        brightness = measure_slot_brightness(frame, slot)
        center = slot_center_relative(slot)

        # Evaluate the field skill templates and rival icons.
        other_scores = other_skills.scores(frame, slot)
        ranked = sorted(other_scores.items(), key=lambda item: item[1], reverse=True)
        if ranked:
            top_label, top_score = ranked[0]
            second_score = ranked[1][1] if len(ranked) > 1 else -1.0
            mapped = _OTHER_LABEL_TO_KEY.get(top_label)
            if mapped not in wanted:
                mapped = LEGACY_SKILL_KEYS.get(mapped)
            if (
                mapped in wanted
                and top_score >= _FIELD_MATCH_MIN_SCORE
                and (top_score - second_score) >= _FIELD_MATCH_MIN_MARGIN
            ):
                previous = found.get(mapped)
                if previous is None or top_score > previous.score:
                    found[mapped] = FieldSlotHit(mapped, slot, center, top_score, brightness)
                continue

        if "search" in wanted:
            search_score = _search_score_at(frame, slot, vision=vision)
            top_other = ranked[0][1] if ranked else -1.0
            if (
                search_score >= _SEARCH_MATCH_MIN_SCORE
                and (search_score - top_other) >= _FIELD_MATCH_MIN_MARGIN
            ):
                previous = found.get("search")
                if previous is None or search_score > previous.score:
                    found["search"] = FieldSlotHit("search", slot, center, search_score, brightness)

    return found


def classify_feedback_text(text: str) -> PracticeFeedback:
    """Classify OCR text from toast/feedback regions."""
    cleaned = (text or "").strip()
    if not cleaned:
        return PracticeFeedback("", "")
    if any(word in cleaned for word in PAID_BLOCKED_WORDS):
        return PracticeFeedback("paid_blocked", cleaned)
    if any(word in cleaned for word in OUT_OF_PILLS_WORDS):
        return PracticeFeedback("out_of_pills", cleaned)
    if "传说" in cleaned or "傳說" in cleaned or MAX_RANK_LEVEL.search(cleaned):
        return PracticeFeedback("max_rank", cleaned)
    if any(word in cleaned for word in UPGRADE_WORDS):
        return PracticeFeedback("upgrade_prompt", cleaned)
    if any(word in cleaned for word in UNUSABLE_WORDS):
        return PracticeFeedback("unusable", cleaned)
    if any(word in cleaned for word in ACTIVE_SUCCESS_WORDS):
        return PracticeFeedback("activated", cleaned)
    return PracticeFeedback("", cleaned)


def read_practice_feedback(
    task, frame: np.ndarray | None = None, *, include_dialog: bool = False,
) -> PracticeFeedback:
    """Read toast & action feedback ROIs via OCR and classify safety/status messages."""
    if frame is None:
        frame = getattr(task, "frame", None)
    if frame is None:
        return PracticeFeedback("", "")

    toast_rel = (
        TOAST_RECT[0] / SKILL_REFERENCE_WIDTH,
        TOAST_RECT[1] / SKILL_REFERENCE_HEIGHT,
        (TOAST_RECT[0] + TOAST_RECT[2]) / SKILL_REFERENCE_WIDTH,
        (TOAST_RECT[1] + TOAST_RECT[3]) / SKILL_REFERENCE_HEIGHT,
    )
    texts: list[str] = []
    regions = (ACTION_FEEDBACK_RELATIVE_ROI, toast_rel)
    if include_dialog:
        regions += (POPUP_RELATIVE_ROI,)
    for roi in regions:
        try:
            boxes = task.ocr(
                box=task.box_of_screen(roi[0], roi[1], roi[2], roi[3]),
                frame=frame,
            )
        except Exception:
            reraise_if_stopping()
            boxes = []
        for box in boxes or ():
            value = getattr(box, "name", "") or ""
            if value:
                texts.append(value)

    combined = " ".join(texts).strip()
    return classify_feedback_text(combined)


def _box_center_relative(box, frame_shape: tuple[int, ...]) -> tuple[float, float] | None:
    height, width = frame_shape[:2]
    if width <= 0 or height <= 0:
        return None
    try:
        cx = (float(box.x) + float(box.width) / 2.0) / float(width)
        cy = (float(box.y) + float(box.height) / 2.0) / float(height)
    except (AttributeError, TypeError, ValueError):
        return None
    return max(0.0, min(1.0, cx)), max(0.0, min(1.0, cy))


def find_upgrade_button(
    task,
    frame: np.ndarray | None = None,
    roi: tuple[float, float, float, float] = PANEL_RELATIVE_ROI,
) -> tuple[float, float] | None:
    """Locate a visible ``升星`` button inside ``roi`` via OCR."""
    if frame is None:
        frame = getattr(task, "frame", None)
    if frame is None:
        return None
    try:
        boxes = task.ocr(
            box=task.box_of_screen(roi[0], roi[1], roi[2], roi[3]),
            frame=frame,
        )
    except Exception:
        reraise_if_stopping()
        return None
    for box in boxes or ():
        text = str(getattr(box, "name", "") or "").strip()
        if text in ("升星", "强化", "強化"):
            point = _box_center_relative(box, frame.shape)
            if point is not None:
                return point
    return None


def inspect_upgrade_dialog(
    task,
    frame: np.ndarray | None = None,
    roi: tuple[float, float, float, float] = POPUP_RELATIVE_ROI,
) -> tuple[str, tuple[float, float] | None, str]:
    """Inspect a talent-book rank-up popup and enforce strict no-buy safety.

    Returns ``("blocked", None, text)`` if ANY shortage/purchase/paid word is
    detected, ``("safe_confirm", (rx, ry), text)`` if an owned-book rank-up
    confirmation button is safely identified, else ``("none", None, text)``.
    """
    if frame is None:
        frame = getattr(task, "frame", None)
    if frame is None:
        return "none", None, ""
    try:
        boxes = task.ocr(
            box=task.box_of_screen(roi[0], roi[1], roi[2], roi[3]),
            frame=frame,
        )
    except Exception:
        reraise_if_stopping()
        return "none", None, ""
    items: list[tuple[str, tuple[float, float] | None]] = []
    for box in boxes or ():
        text = str(getattr(box, "name", "") or "").strip()
        if text:
            items.append((text, _box_center_relative(box, frame.shape)))
    combined = " ".join(text for text, _ in items).strip()
    if not combined:
        return "none", None, ""
    if any(word in combined for word in BOOK_BLOCK_WORDS):
        return "blocked", None, combined
    if not any(word in combined for word in TALENT_BOOK_WORDS):
        return "none", None, combined
    if not any(word in combined for word in BOOK_CONSUMPTION_WORDS):
        return "none", None, combined
    # Pick the lowest/rightmost confirm button (avoids clicking the dialog title).
    candidates: list[tuple[float, float]] = []
    for text, point in items:
        if point is None or "取消" in text:
            continue
        if any(word in text for word in UPGRADE_CONFIRM_WORDS) and len(text) <= 6:
            candidates.append(point)
    if not candidates:
        return "none", None, combined
    candidates.sort(key=lambda pt: (pt[1], pt[0]), reverse=True)
    return "safe_confirm", candidates[0], combined
