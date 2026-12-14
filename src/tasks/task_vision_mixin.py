"""Shared vision state and template/OCR helpers for daily-style tasks."""

from __future__ import annotations

from time import monotonic

from ok.task.exceptions import FinishedException, TaskDisabledException

from src.tasks.map_trade.vision import Vision
from src.tasks.template_matching import DailyTemplateMixin
from src.utils import ocr_size
from src.utils.calibration import FHD_1080
from src.utils.home_confirmation import (
    HOME_DIMMED_P95_THRESHOLD_DEFAULT,
    HOME_GACHA_OCR_RELATIVE_ROI,
    HOME_LEFT_COLUMN_OCR_RELATIVE_ROI,
    HOME_LEFT_COLUMN_REQUIRED_HITS,
    home_confirmation_passes,
    home_gacha_ocr_with_fallback,
    home_left_column_brightness,
    home_left_column_hits,
)
from src.utils.image_utils import to_gray
from src.utils.ocr_utils import keyword_match_count, normalize_ocr_text
from src.utils.press_next import Next, press_next
from src.utils.stop_exc import reraise_if_stopping
from src.utils.vision_models import TemplateSpec
from src.utils.wait_limits import (
    STUCK_SECONDS,
    is_loading_dark,
    load_wait,
    scene_at_press,
)

REFERENCE_WIDTH = FHD_1080.width

REFERENCE_HEIGHT = FHD_1080.height

# The top-left back arrow itself (recovery presses the same spot): the last
# remedy when the usual back point and Esc both left a page up.
BACK_ARROW_REFERENCE_POINT = (150, 50)

BACK_LOOK_SECONDS = 2.5

LOADING_TEMPLATE = TemplateSpec(
    name="ui_loading_black",
    file_name="image/UI_loading_black.png",
    threshold_key="加载页面阈值",
    default_threshold=0.72,
)


class TaskVisionMixin(DailyTemplateMixin):
    def _quick_vision(self) -> Vision:
        vision = getattr(self, "_quick_hunt_vision", None)
        if vision is None:
            vision = Vision(self)
            self._quick_hunt_vision = vision
        return vision

    _normalize_text = staticmethod(normalize_ocr_text)

    _to_gray = staticmethod(to_gray)

    def _status_set(self, key: str, value) -> None:
        try:
            self.info_set(key, value)
        except AttributeError:
            pass

    def _back_to_home(
        self,
        name: str,
        back_point: tuple[int, int],
        page_name: str,
        page_seen,
    ) -> bool:
        """Press the top-left back on a home sub-page until home shows."""
        return self._back_until(
            name,
            back_point,
            "主页",
            lambda frame: self._home_confirmation_ok(frame, name),
            page_name,
            page_seen,
            lambda: self._wait_for_home_confirmation(name),
        )

    def _back_until(
        self,
        name: str,
        back_point: tuple[int, int],
        goal_name: str,
        goal_seen,
        page_name: str,
        page_seen,
        wait_goal,
        popups=(),
    ) -> bool:
        """Press the top-left back until ``goal_seen``; the shared back step.

        A back press can be swallowed by the page's own animation (player
        2026-10-31: 装备抽抽乐 stayed up after its back press and the tool
        waited 46 s for home, then failed a draw that was done; the guild page
        had the same, BUG-20260901-02; player 2026-11-02: the 服装抽抽乐 result
        page stayed up after its back press).  press_next presses again only
        while ``page_seen`` still reads the page, then Esc, then the arrow
        itself; a screen that moved on (loading, a popup over the goal) is
        never pressed quickly and gets the full ``wait_goal``, then one more
        press (Leo 2026-10-31 「总之最少都要补按」).  Still on the page after
        all: False at once, no long wait (Leo 2026-10-31 「12秒离开 补点
        esc」).  ``popups``: Next entries with a ``then`` (closed, looked
        again), checked before the page.
        """

        def loading(frame) -> bool:
            return is_loading_dark(frame) or self._passes(
                self._match(frame, LOADING_TEMPLATE), LOADING_TEMPLATE
            )

        outcome = press_next(
            name,
            lambda: self._click_reference(*back_point, after_sleep=0.5),
            [
                Next(goal_name, goal_seen, goal=True),
                Next("加载画面", loading, loading=True),
                *popups,
                Next(page_name, page_seen, before=True),
            ],
            capture=self.capture_frame,
            sleep=self.sleep,
            log=self.log_info,
            key=("Esc", lambda: self.tap_escape(after_sleep=0.5)),
            fixed=lambda: self._click_reference(*BACK_ARROW_REFERENCE_POINT, after_sleep=0.5),
            # Four looks and the presses between them: about NO_RESPONSE_SECONDS
            # on a page that stays up (Leo 2026-10-31 「12秒离开 补点 esc」).
            timeout=BACK_LOOK_SECONDS,
            retry_after=0.5,
        )
        if outcome.reached:
            return True
        if outcome.screen == page_name:
            self.log_info(f"{name}：补按、Esc、返回箭头后还在{page_name}。")
            return False
        if wait_goal():
            return True
        # Neither the goal nor the page: at least one more press (Leo
        # 2026-10-31 「总之最少都要补按」).
        self.log_info(f"{name}：按了返回没看到{goal_name}（{outcome.screen}），补按一次返回。")
        self._click_reference(*back_point, after_sleep=0.5)  # 不用确认：下一行等目标画面
        return wait_goal()

    def _home_confirmation_ok(self, frame, name: str) -> bool:
        return self._home_confirmation_signals(frame, f"{name} 主页确认")[0]

    def _home_confirmation_signals(
        self,
        frame,
        ocr_name: str,
    ) -> tuple[bool, int, float, str]:
        vision = self._quick_vision()
        left_text = vision.ocr_text(
            frame,
            f"{ocr_name} 左列",
            relative_roi=HOME_LEFT_COLUMN_OCR_RELATIVE_ROI,
        )
        left_hits = home_left_column_hits(left_text)
        p95_brightness = home_left_column_brightness(frame)
        gacha_result = home_gacha_ocr_with_fallback(
            lambda scale: vision.ocr_text(
                frame,
                f"{ocr_name} x{scale:g}",
                relative_roi=HOME_GACHA_OCR_RELATIVE_ROI,
                ocr_scale=scale,
            )
        )
        gacha_text = gacha_result.text
        self._status_set(f"{ocr_name} OCR 尝试", gacha_result.trace)
        confirmed = home_confirmation_passes(
            left_hits=left_hits,
            required_left_hits=HOME_LEFT_COLUMN_REQUIRED_HITS,
            brightness=p95_brightness,
            brightness_threshold=self._home_p95_threshold(),
            gacha_ocr_text=gacha_text,
        )
        return confirmed, left_hits, p95_brightness, gacha_text

    def _click_reference(self, x: int, y: int, after_sleep: float = 0.0):
        self.operate_click(
            max(0.0, min(1.0, x / REFERENCE_WIDTH)),
            max(0.0, min(1.0, y / REFERENCE_HEIGHT)),
            after_sleep=after_sleep,
        )

    def _frame_confirms_home(self, frame, name: str) -> bool:
        confirmed, _left_hits, _p95, _gacha = self._home_confirmation_signals(
            frame,
            f"{name} 主页误检",
        )
        return confirmed

    def _wait_for_home_confirmation(
        self,
        name: str,
        interval: float = 0.35,
        timeout: float | None = None,
    ) -> bool:
        if timeout is None:
            timeout = float(self.config.get("主页确认等待秒数", 10.0))
        # Going home passes a loading screen (leaving a page or a field): a
        # full home wait is a load wait (Leo 2026-10-15 「你单纯等载入怎么可以
        # 改成只等10秒」).  A shorter one is a quick look and stays as given.
        wait = (
            load_wait(monotonic(), timeout, before=scene_at_press(self))
            if timeout >= STUCK_SECONDS
            else None
        )
        end_at = monotonic() + max(0.0, timeout)
        last_left_hits = 0
        last_p95 = 0.0
        last_gacha_text = ""
        while True:
            frame = self.capture_frame()
            if wait is not None and is_loading_dark(frame):
                if wait.over(frame, monotonic(), loading=True):
                    break
                self.info_set(f"{name} 左列关键词", "加载中")
                self.sleep(interval)
                continue
            (
                confirmed,
                last_left_hits,
                last_p95,
                last_gacha_text,
            ) = self._home_confirmation_signals(frame, f"{name} 主页确认")
            self.info_set(
                f"{name} 左列关键词",
                f"{last_left_hits}/{HOME_LEFT_COLUMN_REQUIRED_HITS}",
            )
            self.info_set(
                f"{name} 亮度p95",
                f"{last_p95:.0f}/{self._home_p95_threshold():.0f}",
            )
            self.info_set(f"{name} 主页确认 OCR", last_gacha_text or "-")
            if confirmed:
                return True
            self.clear_temporary_home_announcement_if_needed(
                left_hits=last_left_hits,
                required_left_hits=HOME_LEFT_COLUMN_REQUIRED_HITS,
                brightness=last_p95,
                brightness_threshold=self._home_p95_threshold(),
                gacha_ocr_text=last_gacha_text,
                context=name,
            )
            if wait is not None:
                if wait.over(frame, monotonic()):
                    break
            elif monotonic() > end_at:
                break
            self.sleep(interval)

        self.log_info(
            f"{name}：未确认主页（左侧按钮、画面亮度与主页入口文字未同时匹配），"
            f"left={last_left_hits}/{HOME_LEFT_COLUMN_REQUIRED_HITS}, "
            f"p95={last_p95:.0f}/{self._home_p95_threshold():.0f}, "
            f"ocr={last_gacha_text or '-'}。"
        )
        return False

    def _ocr_text(self, frame, name: str) -> str:
        try:
            boxes = self.ocr(
                frame=frame,
                threshold=float(self.config.get("日常 OCR 阈值", 0.2)),
                target_height=ocr_size.READ_HEIGHT,
                log=False,
                name=name,
            )
        except (TaskDisabledException, FinishedException):
            raise
        except Exception as exc:
            reraise_if_stopping()
            self.info_set(f"{name} OCR 错误", str(exc))
            # Audit #64: an OCR error read as "no text" silently; written to
            # the log once per name, so a problem summary shows the cause.
            reported = self.__dict__.setdefault("_ocr_error_names", set())
            if name not in reported:
                reported.add(name)
                self.log_warning(f"{name}：文字识别出错，当作未识别到文字；{exc}")
            return ""

        return " ".join(box.name for box in boxes if getattr(box, "name", ""))

    @staticmethod
    def _keyword_match_count(text: str, keywords: list[str]) -> int:
        return keyword_match_count(text, keywords)

    def _home_p95_threshold(self) -> float:
        return float(self.config.get("主页压暗阈值", HOME_DIMMED_P95_THRESHOLD_DEFAULT))
