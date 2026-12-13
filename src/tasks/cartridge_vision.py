"""Shared recognition for the PVP and square cartridges."""

from __future__ import annotations

import cv2
import numpy as np
from ok.task.exceptions import FinishedException, TaskDisabledException

from src.tasks.BaseBD2Task import TEMPLATE_DIR
from src.tasks.template_matching import TemplateMatchMixin
from src.utils import ocr_size, task_vision
from src.utils.stop_exc import reraise_if_stopping
from src.utils.vision_models import TemplateSpec


class CartridgeVisionMixin(TemplateMatchMixin):
    _min_template_size = 5
    OCR_THRESHOLD_KEY: str

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._init_vision_state()

    def _template_loader(self, _template_dir, spec):
        return self._load_template(spec)

    def _load_template(self, spec: TemplateSpec) -> tuple[np.ndarray, np.ndarray | None]:
        return task_vision.load_template(TEMPLATE_DIR, spec, cache=self._templates)

    def _ocr_text(
        self,
        frame,
        name: str,
        roi: tuple[int, int, int, int] | None = None,
        ocr_scale: float = 1.0,
    ) -> str:
        entries = self._ocr_entries(frame, name, roi, ocr_scale=ocr_scale)
        return " ".join(label for label, _ in entries)

    def _ocr_entries(
        self,
        frame,
        name: str,
        roi: tuple[int, int, int, int] | None = None,
        ocr_scale: float = 1.0,
    ) -> list[tuple[str, float]]:
        boxes = self._ocr_boxes(frame, name=name, roi=roi, ocr_scale=ocr_scale)
        entries = []
        for box in boxes:
            label = getattr(box, "name", "")
            if not label:
                continue
            confidence = float(getattr(box, "confidence", 1.0))
            if confidence > 1.0:
                confidence /= 100.0
            entries.append((label, confidence))
        return entries

    def _ocr_boxes(
        self,
        frame,
        name: str,
        roi: tuple[int, int, int, int] | None = None,
        ocr_scale: float = 1.0,
    ):
        ocr_frame = self._crop_reference(frame, roi) if roi is not None else frame
        try:
            if ocr_scale <= 0:
                raise ValueError("ocr_scale must be positive")
            if ocr_scale != 1.0:
                ocr_frame = cv2.resize(
                    ocr_frame,
                    None,
                    fx=ocr_scale,
                    fy=ocr_scale,
                    interpolation=cv2.INTER_CUBIC,
                )
            return self.ocr(
                frame=ocr_frame,
                threshold=float(self.config.get(self.OCR_THRESHOLD_KEY, 0.2)),
                target_height=ocr_size.READ_HEIGHT,
                log=False,
                name=name,
                reread=ocr_scale == 1.0,
            )
        except (TaskDisabledException, FinishedException):
            raise
        except Exception as exc:
            reraise_if_stopping()
            self.info_set(f"{name} OCR 错误", str(exc))
            return []
