"""Per-task template matching. OCR and page decisions belong to the caller."""

from time import monotonic

import cv2
import numpy as np

from src.tasks.BaseBD2Task import TEMPLATE_DIR
from src.utils import task_vision
from src.utils.vision_models import EMPTY_MATCH, MatchResult, TemplateSpec


class TemplateMatchMixin:
    _min_template_size: int
    _template_loader = None  # Use the shared gray/mask loader unless the task supplies a pair.

    def _init_vision_state(self) -> None:
        self._templates: dict[str, tuple[np.ndarray, np.ndarray | None]] = {}
        self._missing_template_names: set[str] = set()
        self._match_error_names: set[str] = set()
        self._match_pause_until = 0.0

    def _match(self, frame, spec: TemplateSpec) -> MatchResult:
        if monotonic() < self._match_pause_until:
            return EMPTY_MATCH

        try:
            return task_vision.match_template(
                frame,
                spec,
                self.config,
                TEMPLATE_DIR,
                cache=self._templates,
                min_size=self._min_template_size,
                loader=self._template_loader,
            )
        except RuntimeError as exc:
            if spec.name not in self._missing_template_names:
                self._missing_template_names.add(spec.name)
                self.log_warning(str(exc), notify=True)
            return EMPTY_MATCH
        except (cv2.error, MemoryError) as exc:
            self._match_pause_until = monotonic() + 2.0  # 自己等：本任务匹配失败后的非阻塞冷却
            message = f"图像匹配内存不足，暂停识别2秒：{spec.name}"
            self.info_set("匹配错误", message)
            if spec.name not in self._match_error_names:
                self._match_error_names.add(spec.name)
                self.log_warning(f"{message}；{exc}", notify=True)
            return EMPTY_MATCH

    def _passes(self, result: MatchResult, spec: TemplateSpec) -> bool:
        return task_vision.passes_match(result, spec, self.config)


class DailyTemplateMixin(TemplateMatchMixin):
    """Daily tasks and login also read gray images and masks separately."""

    _min_template_size = 8

    def _match_best(
        self,
        frame,
        specs: tuple[TemplateSpec, ...],
    ) -> tuple[MatchResult, TemplateSpec]:
        best = EMPTY_MATCH
        best_spec = specs[0]
        for spec in specs:
            result = self._match(frame, spec)
            if result.score > best.score:
                best = result
                best_spec = spec
        return best, best_spec

    def _load_template(self, spec: TemplateSpec) -> np.ndarray:
        return task_vision.load_template(TEMPLATE_DIR, spec, cache=self._templates)[0]

    def _load_template_mask(self, spec: TemplateSpec) -> np.ndarray | None:
        return task_vision.load_template(TEMPLATE_DIR, spec, cache=self._templates)[1]
