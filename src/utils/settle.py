"""连续两帧确认目标画面稳定后停留 0.1～0.3 秒。动态画面连续命中四次也可通过。"""

from __future__ import annotations

import random
from typing import Callable, Generic, TypeVar

from src.utils.mouse_guard import clock as monotonic
from src.utils.wait_limits import scene, scene_moved

SETTLE_MIN_SECONDS = 0.1
SETTLE_MAX_SECONDS = 0.3
SETTLE_POLL_SECONDS = 0.15
SETTLE_HITS = 2
# A page that keeps moving (an animated portrait) counts after this many
# looks in a row that all show it.
MOVING_HITS = 4

T = TypeVar("T")


def settle_pause(
    sleep: Callable[[float], object],
    rand: Callable[[float, float], float] = random.uniform,
) -> float:
    """The 0.1-0.3 s pause after the next screen stood still."""
    pause = float(rand(SETTLE_MIN_SECONDS, SETTLE_MAX_SECONDS))
    pause = min(SETTLE_MAX_SECONDS, max(SETTLE_MIN_SECONDS, pause))
    sleep(pause)
    return pause


class Settled(Generic[T]):
    """A look that is true only once the screen it checks has settled.

    ``capture()`` takes a picture, ``check(frame)`` says whether it shows the
    next screen (any truthy value, returned as is).  Each call is one look.
    """

    def __init__(
        self,
        capture: Callable[[], object],
        check: Callable[[object], T],
        *,
        hits: int = SETTLE_HITS,
        moving_hits: int = MOVING_HITS,
    ):
        self.capture = capture
        self.check = check
        self.hits = max(1, hits)
        self.moving_hits = max(self.hits, moving_hits)
        self.reset()

    def reset(self) -> None:
        self.shown = 0
        self.picture = None
        self.result = None

    def __call__(self) -> T | None:
        frame = self.capture()
        result = self.check(frame)
        if not result:
            self.reset()
            return None
        picture = scene(frame)
        same = self.shown > 0 and not scene_moved(self.picture, picture)
        self.shown += 1
        self.picture = picture
        self.result = result
        if self.shown >= self.moving_hits:
            return result
        if self.shown >= self.hits and same:
            return result
        return None


def wait_settled(
    capture: Callable[[], object],
    check: Callable[[object], T],
    timeout: float,
    *,
    sleep: Callable[[float], object],
    poll: float = SETTLE_POLL_SECONDS,
    clock: Callable[[], float] = monotonic,
    rand: Callable[[float, float], float] = random.uniform,
    pause: bool = True,
) -> T | None:
    """``check``'s result once the next screen settled (then the 0.1-0.3 s
    pause), else None after ``timeout``.  Looks at least twice."""
    look = Settled(capture, check)
    end_at = clock() + max(0.0, timeout)
    looks = 0
    while True:
        result = look()
        looks += 1
        if result:
            if pause:
                settle_pause(sleep, rand)
            return result
        if looks >= 2 and clock() >= end_at:
            return None
        sleep(poll)
