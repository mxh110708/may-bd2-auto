"""识别首次进入卡带时的剧情和跳过确认框。"""

from __future__ import annotations

from ok.task.exceptions import FinishedException, TaskDisabledException

from src.tasks.main_story import screen as story_screen
from src.tasks.task_vision_mixin import REFERENCE_HEIGHT, REFERENCE_WIDTH
from src.utils.mouse_guard import clock as step_clock
from src.utils.stop_exc import reraise_if_stopping

END_WAIT_SECONDS = 8.0
POLL_SECONDS = 0.3
SKIP = story_screen.Kind.SKIP
SKIP_DIALOG = story_screen.Kind.SKIP_DIALOG


def reading_of(frame):
    """The story on ``frame``: its F1/F2/F3 row (SKIP) or its 「跳过对话」 box
    (SKIP_DIALOG), else None."""
    if frame is None or getattr(frame, "size", 0) == 0:
        return None
    reading = story_screen.read_pictures(story_screen.to_1080(frame))
    if reading is not None and reading.kind in (SKIP, SKIP_DIALOG):
        return reading
    return None


def reading_now(vision):
    """``reading_of`` the screen now; None when it could not be read."""
    try:
        return reading_of(vision.capture())
    except (TaskDisabledException, FinishedException):
        raise
    except Exception:
        reraise_if_stopping()
        return None


def says_skip_box(text) -> bool:
    """The box's own words, for a box the tool did not open itself: its
    Esc / Enter keys alone could sit under another question."""
    flat = "".join(str(text or "").split())
    return any(word in flat for word in story_screen.SKIP_DIALOG_WORDS)


def wait_story(task, vision, done, seconds: float, clock=None):
    """Look until ``done(reading)``; (True, reading) or (False, last reading)."""
    clock = clock or step_clock
    end_at = clock() + seconds  # 自己等：故事的跳过框/故事结束只靠图片认，不是普通页面
    while True:
        reading = reading_now(vision)
        if done(reading):
            return True, reading
        if clock() >= end_at:
            return False, reading
        task.sleep(POLL_SECONDS)


def click_1080(task, point, name: str) -> None:
    task.operate_click(
        point[0] / REFERENCE_WIDTH, point[1] / REFERENCE_HEIGHT, name=name, after_sleep=0.5
    )  # 不用确认：调用处接着等跳过框/故事结束


def confirm_box(task, vision, reading, where: str) -> str:
    """仅点击已识别的剧情确认按钮，等待过场结束。"""
    if reading.kind != SKIP_DIALOG or reading.point is None:
        return "stuck"
    click_1080(task, reading.point, f"{where}：确认跳过剧情")  # 不用确认：下方等待剧情退出
    ended, _ = wait_story(task, vision, lambda r: r is None, END_WAIT_SECONDS)
    return "left" if ended else "stuck"
