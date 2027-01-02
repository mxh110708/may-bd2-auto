"""Best-effort return to the home screen after a failed daily-batch child.

A failed child used to stop the whole batch, so one flaky page skipped every
later daily.  Recovery first lets the map navigator handle the screens it
knows (sandbox, shop, map pages, loading), then closes dialogs through their
own cancel/close text, and finally presses the top-left back arrow, which
closes every home sub-page.  All steps are bounded; when home cannot be
confirmed the batch stops as before.
"""

from __future__ import annotations

import re
from time import monotonic

import numpy as np
from ok.task.exceptions import FinishedException, TaskDisabledException
from qfluentwidgets import FluentIcon

from src.tasks import story_skip
from src.tasks.BaseBD2Task import HOME_KEY, BaseBD2Task
from src.tasks.fishing import scene as fishing_scene
from src.tasks.main_story import screen as story_screen
from src.tasks.map_trade.home_house import HOUSE_POINT, find_house
from src.tasks.map_trade.models import ScreenState
from src.tasks.map_trade.navigator import Navigator
from src.tasks.map_trade.vision import Vision
from src.tasks.task_vision_mixin import REFERENCE_HEIGHT, REFERENCE_WIDTH
from src.utils import (
    click_jitter,
    field_battle,
    home_confirmation,
    known_popups,
    special_pages,
    terms_dialog,
    territory_page,
    title_screen,
)
from src.utils.home_confirmation import HOME_LEFT_COLUMN_REQUIRED_HITS
from src.utils.press_confirm import wait_for
from src.utils.stop_exc import reraise_if_stopping
from src.utils.wait_limits import LOADING_MAX_SECONDS

# Room for the Esc steps after the back arrow and H, plus the top-right
# house presses (TOP_RIGHT_HOME_PRESSES_MAX, #518).
RECOVERY_ATTEMPTS = 10
UNKNOWN_SETTLE_SECONDS = 1.0
# After a back press, poll the cheap home check this long.
BACK_HOME_POLL_SECONDS = 1.5
# A slow PC showed home after 1.5 s; the next back press then landed on home
# and opened the field map.  Wait up to this long, unless the screen has
# already settled on another page.
BACK_HOME_WAIT_SECONDS = 4.5
# Mean grey difference (on a 1/8 thumbnail) that counts as a new screen.
FRAME_CHANGE_MIN_DIFF = 8.0
BACK_BUTTON_POINT = (150 / REFERENCE_WIDTH, 50 / REFERENCE_HEIGHT)
# In a field (广场, 箱庭) the top-left spot holds the channel button
# 「Ch.137」 instead of a back arrow: a press there opens 选择频道 (player
# v0.2.29 2026-11-03, square buttons hidden after the goddess wish: back
# opened it, 取消 closed it, eight times, and H never got its turn).
CHANNEL_BUTTON_RELATIVE_ROI = (0.0, 0.0, 320 / REFERENCE_WIDTH, 95 / REFERENCE_HEIGHT)
# 1 read as l/I/| and 0 as O are common small-text misreads; one real digit
# is still needed.
CHANNEL_BUTTON_TEXT = re.compile(r"^c[hn][.,·:]?(?=[\dIl|Oo]*\d)[\dIl|Oo]{1,4}", re.IGNORECASE)
# Second cue (any one of them is enough): the dialog that press opens.  Its
# title 「选择频道」, 「当前频道」 at its top right, or a grid of 「Ch.<n>」
# buttons.  One misread of the button itself must not start the loop of
# back press → 选择频道 → 取消 again (player report 2026-11-06, 桌面分身).
CHANNEL_DIALOG_WORDS = ("选择频道", "当前频道")
CHANNEL_DIALOG_MIN_BUTTONS = 3
# Loading between pages is black with a faint logo (p99 grey ~40 live);
# every real page has bright UI text.
TRANSITION_P99_MAX = 70.0
# Leo 2026-10-14 「顶多等8秒到10秒」: was 20 s.  The wait only lasts while
# the screen is the black loading screen, which may take longer (Leo
# 2026-10-15 「我说的10秒是卡死 或者辨识不到」「一定会超过10秒甚至15秒」).
TRANSITION_WAIT_SECONDS = LOADING_MAX_SECONDS
BLACK_WAITS_MAX = 3
# 压缩或 HDR 转换后的黑帧可能带有少量噪点。暗色地图仍按普通页面处理。
BLACK_P99_MAX = 12.0
# Top-left page title beside the back arrow ("活动", "通行证", "装备"...).
PAGE_TITLE_RELATIVE_ROI = home_confirmation.PAGE_TITLE_RELATIVE_ROI
NAVIGATOR_STATES = frozenset(
    {
        ScreenState.SANDBOX,
        ScreenState.SHOP,
        ScreenState.AREA_MAP,
        ScreenState.SANDBOX_MAP,
        ScreenState.LOADING,
    }
)
# Buttons that only ever close a dialog, never confirm a spend: chosen by
# src/utils/known_popups (取消 allowed on the way home).
CONFIRM_ONLY_TITLES = known_popups.CONFIRM_ONLY_TITLES
# A story playing (主线, 亲密度故事...): back, the house, H and Esc do
# nothing there, and Esc on its 「跳过对话」 box only cancels it (2K clone
# 2026-12-09: 亲密度 failed mid-story, ten rounds in two minutes, the screen
# never changed).  Only F2 or the top-right skip, then the identified confirmation button, leave it.
# The screen is told by main_story/screen.py's pictures (F1/F2/F3 row, the
# box's ESC / ENTER OR SPACE caps), no words, so both clients alike.
STORY_SKIP_ROUNDS = 3
STORY_DIALOG_WAIT_SECONDS = 3.0
STORY_END_WAIT_SECONDS = 8.0
# After the back arrow and H, Esc one press at a time (Leo 2026-10-12 「建议
# 还是逐步回主页」); the game's quit dialog means the top was reached.
ESCAPE_STEPS_MAX = 3
# A back press that moved to another page is followed by another back press;
# H only once back did nothing, or this many presses moved without reaching
# home (live 2K 2026-10-13: from the event stage page H did nothing on the
# event hub and cost ~10 s of the 40 s way home).
BACK_MOVES_BEFORE_HOME_KEY = 2
# 餐厅, 广场 and the fields have no top-left back arrow (the page title or
# the channel button sits there); their way home is the house at the top
# right.  Recovery never pressed it, so H was the only way out, and H needs
# the game in front (player v0.3.2 2026-11-08: scheduled start, game not in
# front, 5 top-left presses on 「格鲁菲餐厅」 did nothing, H never sent, the
# rest of the daily skipped).  A press is posted to the game window, so it
# works with the game behind other windows.  Twice at most: a house that did
# nothing twice is not this button.
TOP_RIGHT_HOME_PRESSES_MAX = 2
# 魂之盘's fight cannot be left by back, H or Esc and ends by itself in about
# a minute (growing damage from 20 s on); its result page's 「离开」 keeps the
# run.  Waited for this long on the way home, then as any unknown page.
# A fight on auto (魔兽 practice, 2K 2026-12-29) is waited out too: back and H
# do nothing there and Esc only switches the game's auto battle off.
FIGHT_WAIT_SECONDS = 150.0
# Skill pictures hide the fight's words for a moment: over after this many
# looks without them (a result page ends the wait at once).
FIGHT_OVER_LOOKS = 3
# 末日之书's ⏭ (DoomBookTask presses the same spot); a press costs nothing.
DOOM_SKIP_POINT = (1592, 52)
DOOM_SKIP_WAIT_SECONDS = 20.0
# 救赎之塔's 攻略完毕 and 末日之书's 创造新纪录 go on at a press anywhere; this
# is the spot 末日之书 uses (no button there on either page).
TAP_RESULT_POINT = (1282, 410)
# The game went back to its title screen (08:00 reset, disconnect, restart):
# src/utils/title_screen.py, also with TOUCH TO START hidden (YES-BD2 #75).
# The game's 使用条款 dialog (src/utils/terms_dialog.py): nothing is pressed
# there, Esc least of all (it closes the game at once).
TITLE_WHY = "游戏停留在标题画面，尚未登录"
TERMS_WHY = (
    "游戏停留在《棕色尘埃2》使用条款确认界面，需要您本人手动同意；"
    "工具不会代为点击，也不会按 Esc（该界面按 Esc 会直接关闭游戏）"
)


def connection_lost(vision, frame) -> str:
    """仅诊断已确认的断线提示或标题页，不点击弹窗，也不把其他错误当作断线。"""
    if frame is None or not callable(getattr(vision, "ocr_boxes", None)):
        return ""
    try:
        boxes = vision.ocr_boxes(frame, "服务器提示")
    except Exception:
        reraise_if_stopping()
        return ""
    error = known_popups.server_error(boxes)
    if error is not None and error.disconnected:
        return f"与游戏服务器的连接已断开（{error.code}），需要重新登录"
    return TITLE_WHY if title_screen.shown(boxes, frame.shape) else ""


def _request_valid(task) -> bool:
    """自动登录回主页期间，账号变化或原任务停止后不再操作游戏。"""
    valid = getattr(task, "login_recovery_valid", None)
    return valid is None or valid()


def _handle_dialog(task, vision: Vision) -> str:
    """Close one known dialog: "dismissed", "quit" (the game's quit dialog,
    cancelled), "terms" (the 使用条款 dialog, nothing pressed), "title"
    (title screen), "battle" (a field battle being fought) or "none"."""

    frame = task.capture_frame()
    height, width = frame.shape[:2]
    boxes = vision.ocr_boxes(frame, "恢复主页弹窗")
    if terms_dialog.shown(boxes):
        return "terms"
    if title_screen.shown(boxes, frame.shape):
        return "title"
    if not _request_valid(task):
        return "cancelled"
    where = special_pages.name(boxes, height)
    if where == special_pages.FIGHT_LEAVE:
        return "manual_battle"
    if getattr(task, "FIELD_BATTLE_ESCAPE", False) and field_battle.battle_shown(boxes):
        # Back, H and Esc do nothing in a battle; Esc even ends the auto
        # battle (live 2K 2026-10-22, 跑图 第14章).  每周跑图 only (Leo
        # 2026-10-23): other tasks recover as before v0.2.7.  Its 暂停 menu
        # or run-away dialog open is the same battle (player summary
        # v0.4.19 2026-11-27): run away, never 点击继续 back into it.
        return "battle"
    if where == special_pages.FIGHT_MENU:
        return "manual_battle"
    if where in FIGHT_RESULT_PAGES or where in (
        special_pages.FIGHT, special_pages.SOUL_FIGHT, special_pages.DOOM_FIGHT
    ):
        # 只允许已知的网络报错覆盖战斗。普通的关闭、确认或返回不足以识别弹窗。
        if known_popups.server_error(boxes) is None:
            if not special_pages.obstructed(boxes) and _leave_special_page(
                task, vision, frame, boxes, where
            ):
                return "dismissed"
            return "manual_battle"
    press = known_popups.pick(boxes, allow_cancel=True)
    channel_dialog = _channel_dialog(boxes)
    if press is None:
        return "channel" if channel_dialog and _close_channel_dialog(task) else "none"
    if press.key == known_popups.NOTICE_BLANK_KEY:
        # The blank spot beside it first, Esc in turn while it stays (Leo
        # 2026-11-23 「你可以不要一直esc吗」「交叉来回也可以」).
        close_notice_list = getattr(task, "close_notice_list", None)
        if not callable(close_notice_list):
            return "none"
        return "dismissed" if close_notice_list("恢复主页") else "none"
    center = task._ocr_box_center(press.box)
    if center is None:
        return "none"
    quit_dialog = press.label != known_popups.LOBBY_LABEL and known_popups.is_quit_dialog(boxes)
    error = known_popups.server_error(boxes)
    if quit_dialog:
        task.log_info("恢复主页：游戏问要不要关闭游戏，点击「取消」，不再按 Esc。")
    elif error is not None:
        task.log_warning(
            f"恢复主页：{known_popups.server_error_note(error)}，点击「确认」关闭。",
            notify=True,
        )
    elif press.label == known_popups.LOBBY_LABEL:
        task.log_info("恢复主页：识别到「是否前往大厅」，点击「确认」返回大厅。")
    else:
        task.log_info(f"恢复主页：点击「{press.label}」关闭弹窗。")
    with click_jitter.area(task, click_jitter.relative_box(press.box, width, height)):
        task.operate_click(center[0] / width, center[1] / height, after_sleep=1.0)
    if quit_dialog:
        return "quit"
    return "channel" if channel_dialog else "dismissed"


def _leave_special_page(task, vision, frame, boxes, where) -> bool:
    """只退出已结算的玩法，或等待自动战斗结束。不代替玩家确认中断战斗。"""
    if not _request_valid(task):
        return False
    if where == special_pages.TAP_RESULT:
        task.log_info("恢复主页：已结算，点击空白处继续。")
        _click_reference(task, frame, TAP_RESULT_POINT)  # 不用确认：循环复核
        return _changed_soon(task, vision, frame)
    if where in (special_pages.FIGHT_RESULT, special_pages.SOUL_RESULT, special_pages.DOOM_RESULT):
        leave = special_pages.result_leave(boxes, frame.shape[0])
        if leave is None:
            return False
        task.log_info(f"恢复主页：检测到{where}，点击「{leave.name}」离开。")
        return _click_box(task, frame, leave)  # 不用确认：回主页循环下一轮还在结算就再按
    if where == special_pages.DOOM_FIGHT:
        task.log_info("恢复主页：末日之书正在战斗，点击右上角跳过动画，等待结算。")
        _click_reference(task, frame, DOOM_SKIP_POINT)  # 不用确认：下方等待结算
        return _fight_over(task, vision, special_pages.DOOM_FIGHT, DOOM_SKIP_WAIT_SECONDS)
    auto = where == special_pages.FIGHT and field_battle.auto_on(boxes)
    if (where == special_pages.SOUL_FIGHT or auto) and not getattr(task, "_fight_waited", False):
        task._fight_waited = True
        if auto:
            task.log_info("恢复主页：等待自动战斗结束后返回主页。")
            task.info_set("恢复主页", "等待自动战斗结束")
        else:
            task.log_info("恢复主页：等待魂之盘战斗结算，保留当前进度。")
            task.info_set("恢复主页", "等待魂之盘战斗结束")
        if _fight_over(task, vision, where, FIGHT_WAIT_SECONDS):
            return True
    return False


FIGHT_RESULT_PAGES = (
    special_pages.SOUL_RESULT,
    special_pages.FIGHT_RESULT,
    special_pages.DOOM_RESULT,
    special_pages.TAP_RESULT,
)


def _fight_over(task, vision, fight: str, seconds: float) -> bool:
    """Wait until ``fight`` is off the screen."""
    gone = 0

    def over() -> bool:
        nonlocal gone
        if not _request_valid(task):
            return True
        frame = vision.capture()
        if frame is None or not frame.size:
            gone = 0
            return False
        now = special_page(vision, frame)
        gone = 0 if now == fight else gone + 1
        return now in FIGHT_RESULT_PAGES or gone >= FIGHT_OVER_LOOKS

    ended = wait_for(over, seconds, sleep=task.sleep, poll=1.0, clock=monotonic)
    return bool(ended and _request_valid(task))


def _click_box(task, frame, box) -> bool:
    center = task._ocr_box_center(box) if box is not None else None
    if center is None:
        return False
    height, width = frame.shape[:2]
    with click_jitter.area(task, click_jitter.relative_box(box, width, height)):
        task.operate_click(
            center[0] / width, center[1] / height, after_sleep=1.0
        )  # 不用确认：循环复核
    return True


def _changed_soon(task, vision, before) -> bool:
    """Another page within two seconds (else back, H and Esc get their turn)."""
    first = _thumb(before)
    return bool(
        wait_for(
            lambda: _frames_differ(first, _thumb(vision.capture())),
            2.0,
            sleep=task.sleep,
            poll=0.5,
            clock=monotonic,
        )
    )


def _channel_dialog(boxes) -> bool:
    """The game's 选择频道 dialog: its title or 当前频道, or several 「Ch.<n>」
    buttons."""
    texts = [re.sub(r"\s+", "", str(getattr(box, "name", ""))) for box in boxes]
    joined = "".join(texts)
    if any(word in joined for word in CHANNEL_DIALOG_WORDS):
        return True
    return sum(1 for text in texts if CHANNEL_BUTTON_TEXT.match(text)) >= CHANNEL_DIALOG_MIN_BUTTONS


def _close_channel_dialog(task) -> bool:
    """取消 unread on the 选择频道 dialog: Esc closes it (harmless)."""
    tap_escape = getattr(task, "tap_escape", None)
    if not callable(tap_escape):
        return False
    task.log_info("恢复主页：选择频道的「取消」未识别到，按 Esc 关掉。")
    return bool(tap_escape(after_sleep=1.0))


def _rearm_auto_login(task) -> bool:
    """Let the login trigger run again; True when it is enabled."""

    try:
        from src.tasks.trigger.AutoLoginTask import AutoLoginTask

        login = task.executor.get_task_by_class(AutoLoginTask)
    except Exception:
        reraise_if_stopping()
        return False
    if login is None or not bool(getattr(login, "_enabled", False)):
        return False
    if getattr(login, "_finished", False):
        login._reset_login_state("游戏回到了标题画面，重新自动登录。")
    else:
        wake = getattr(login, "wake_from_rest", None)
        if callable(wake):
            wake("游戏回到了标题画面，重新开始识别登录画面。")
    return True


def _home_now(navigator) -> bool:
    """The left-column home check (~0.06 s), not the ~0.8 s classification."""

    signals = getattr(navigator, "_home_confirmation_signals", None)
    vision = getattr(navigator, "vision", None)
    if signals is None or vision is None:
        return False
    return bool(signals(vision.capture())[0])


def home_now(task) -> bool:
    """主页 shows right now (the cheap left-column check)."""
    vision = Vision(task)
    return _home_now(Navigator(task, vision))


def _wait_home_briefly(task, navigator, timeout: float) -> bool:
    end_at = monotonic() + timeout
    while True:
        if _home_now(navigator):
            return True
        if monotonic() >= end_at:
            return False
        task.sleep(0.3)


def _thumb(frame):
    if frame is None or getattr(frame, "size", 0) == 0:
        return None
    return frame[::8, ::8, :3].mean(axis=2)


def _frames_differ(first, second) -> bool:
    if first is None or second is None or first.shape != second.shape:
        return False
    return float(np.abs(first - second).mean()) >= FRAME_CHANGE_MIN_DIFF


def _wait_after_back(task, navigator, before) -> bool:
    """After a back press: True on home; False once another page has settled.

    Returns as soon as home shows; a screen that changed from the pre-press
    frame and then held still for 2 looks is a sub-page, so the next press
    need not wait the full time.
    """

    before_thumb = _thumb(before)
    end_at = monotonic() + BACK_HOME_WAIT_SECONDS
    last = None
    settled = 0
    while True:
        if _home_now(navigator):
            return True
        if monotonic() >= end_at:
            return False
        current = _thumb(navigator.vision.capture())
        changed = (
            _frames_differ(before_thumb, current)
            and float(np.percentile(current, 99)) >= TRANSITION_P99_MAX
        )
        still = last is not None and current is not None and not _frames_differ(last, current)
        settled = settled + 1 if changed and still else 0
        if settled >= 2:
            return False
        last = current
        task.sleep(0.3)


def _transition_frame(frame, *, threshold=TRANSITION_P99_MAX) -> bool:
    """Nearly black: the loading screen between pages (only a faint logo)."""

    if frame is None or frame.size == 0:
        return False
    gray = frame[:, :, :3].mean(axis=2)
    return float(np.percentile(gray, 99)) < threshold


def _wait_transition(task, navigator, *, threshold=TRANSITION_P99_MAX) -> bool:
    """Wait out a black transition; True once it ended (any screen)."""

    end_at = monotonic() + TRANSITION_WAIT_SECONDS
    task.info_set("恢复主页", "等待画面切换")
    while monotonic() < end_at:
        task.sleep(0.5)
        if not _transition_frame(navigator.vision.capture(), threshold=threshold):
            return True
    return False


def _capture_anew(task) -> None:
    """持续收到黑帧时，常规的无帧超时不会触发。只重建支持重启的采集。"""
    from src.compat.windows_graphics import start_again

    manager = getattr(getattr(task, "executor", None), "device_manager", None)
    capture = getattr(manager, "capture_method", None)
    try:
        if start_again(capture, restart=True):
            task.log_info("恢复主页：画面持续全黑，已重新建立游戏画面采集。")
    except Exception as exc:
        reraise_if_stopping()
        task.log_info(f"恢复主页：重新建立游戏画面采集失败：{exc}")


def _recover_black_screen(task, navigator) -> bool:
    """全黑期间不点击返回。首次等待超时后只重建一次采集。"""
    for attempt in range(BLACK_WAITS_MAX):
        if attempt == 1:
            _capture_anew(task)
        if _wait_transition(task, navigator, threshold=BLACK_P99_MAX):
            return True
    task._recovery_why = _with_windows_facts(
        task,
        f"游戏画面持续黑屏，已等待 {BLACK_WAITS_MAX * TRANSITION_WAIT_SECONDS:.0f} 秒。"
        "请检查游戏窗口，若游戏本身也黑屏，请重启游戏后再运行任务",
    )
    task.log_warning(f"恢复主页：{task._recovery_why}。", notify=True)
    _keep_failure_picture(task, navigator)
    return False


def in_game_page(task) -> bool:
    """The game is past login: home, a field/shop/map, or a titled page.

    Starting the daily batch on, say, the event page left it waiting for an
    auto-login that never came (live 2026-09-29): login screens have none of
    these, so recovery may take such a frame home instead.
    """

    vision = Vision(task)
    navigator = Navigator(task, vision)
    frame = vision.capture()
    if frame is None or _transition_frame(frame):
        return False
    confirmed, left_hits, _p95, _gacha = navigator._home_confirmation_signals(frame)
    # Home itself, or home dimmed under a dialog (一键收菜 left open by a
    # stopped run): the left-column labels still read through the dimming.
    if confirmed or left_hits >= HOME_LEFT_COLUMN_REQUIRED_HITS:
        return True
    if navigator.classify(frame) in NAVIGATOR_STATES - {ScreenState.LOADING}:
        return True
    title = vision.ocr_text(frame, "页面标题", relative_roi=PAGE_TITLE_RELATIVE_ROI)
    task.info_set("页面标题 OCR", title or "-")
    if re.search(r"[一-鿿]{2,}", str(title)):
        return True
    territory = vision.ocr_boxes(frame, "领地标题", relative_roi=territory_page.TITLE_RELATIVE_ROI)
    if territory_page.named(territory, frame.shape):
        return True
    return fishing_screen(vision, frame) != "" or bool(special_page(vision, frame))


def special_page(vision, frame) -> str:
    if frame is None or not frame.size:
        return ""
    return special_pages.name(vision.ocr_boxes(frame, "特殊玩法画面"), frame.shape[0])


# 钓鱼 (live 4K 2026-12-09, round 3): 一键日常 started on the boat waited
# for a login 180 s and more ("长时间未识别到登录页，也未确认在游戏内"): the
# fishing scene has no page title and none of the navigator's pages.  Its
# way home is the anchor (H) → 「返回码头」 确认 → 码头 → the 码头's house.
FISHING_LEAVE_STEPS = 6  # boat → dialog → 码头 → 主页 is 3; once more each
FISHING_DOCK_SECONDS = 20.0


def _words(vision, frame, name: str, roi) -> list:
    """OCR boxes in ``roi`` (1920x1080 reference px), as 简中 text."""
    # Vision's relative_roi is left, top, right, bottom (live 2K round 5:
    # passed as x, y, w, h it read x600-720 of the dialog and found nothing).
    x, y, w, h = roi
    relative = (
        x / REFERENCE_WIDTH,
        y / REFERENCE_HEIGHT,
        (x + w) / REFERENCE_WIDTH,
        (y + h) / REFERENCE_HEIGHT,
    )
    try:
        boxes = vision.ocr_boxes(frame, name, relative_roi=relative)
    except (TaskDisabledException, FinishedException):
        raise
    except Exception:
        reraise_if_stopping()
        return []
    return boxes


def fishing_screen(vision, frame) -> str:
    """ "dialog" (返回码头 asked), "dock" (码头), "scene" (the boat) or ""."""
    if frame is None:
        return ""
    dialog = _words(vision, frame, "恢复主页钓鱼弹窗", fishing_scene.DIALOG_ROI)
    text = "".join(str(box.name) for box in dialog)
    if any(word in text for word in fishing_scene.RETURN_DOCK_WORDS):
        return "dialog"
    if known_popups.server_error(dialog) is not None:
        # 「魚的體力尚未耗盡。，error:150402」 over the boat (2K 12-14): H does
        # nothing under it, its 确认 first.
        return "notice"
    top = "".join(
        str(box.name)
        for box in _words(vision, frame, "恢复主页钓鱼场景", fishing_scene.SCENE_WORDS_ROI)
    )
    if any(word in top for word in fishing_scene.SCENE_WORDS):
        return "scene"
    title = "".join(
        str(box.name) for box in _words(vision, frame, "恢复主页码头标题", fishing_scene.TITLE_ROI)
    )
    if any(word in title for word in fishing_scene.MAP_TITLE):
        return ""
    if any(word in title for word in fishing_scene.DOCK_TITLE):
        return "dock"
    # 雪景下白色标题容易漏识别，改为同时确认两个码头按钮。
    buttons = "".join(
        str(box.name)
        for box in _words(vision, frame, "恢复主页码头按钮", fishing_scene.DOCK_BUTTONS_ROI)
    )
    if all(word in buttons for word in fishing_scene.DOCK_BUTTONS):
        return "dock"
    return ""


def _click_reference(task, frame, point) -> None:
    task.operate_click(
        point[0] / REFERENCE_WIDTH, point[1] / REFERENCE_HEIGHT, after_sleep=1.0
    )  # 不用确认：调用处下一轮回主页循环再看


def _leave_fishing(task, vision, keys: list | None = None) -> bool:
    """One step off the fishing boat toward 主页; True when it pressed."""
    capture = getattr(vision, "capture", None)
    if not callable(getattr(vision, "ocr_boxes", None)) or not callable(capture):
        return False
    frame = capture()
    where = fishing_screen(vision, frame)
    if not where:
        return False
    if where == "dialog":
        boxes = _words(vision, frame, "恢复主页钓鱼弹窗", fishing_scene.DIALOG_ROI)
        button = next(
            (b for b in boxes if any(w in str(b.name) for w in fishing_scene.CONFIRM_WORDS)), None
        )
        center = task._ocr_box_center(button) if button is not None else None
        task.log_info("恢复主页：在钓鱼的船上，「返回码头」点「确认」。")
        if center is None:
            return False
        height, width = frame.shape[:2]
        task.operate_click(
            center[0] / width, center[1] / height, after_sleep=1.0
        )  # 不用确认：下面等码头标题，回主页循环再看
        # 回码头 has a loading screen (~5 s live).
        wait_for(
            lambda: fishing_screen(vision, vision.capture()) == "dock",
            FISHING_DOCK_SECONDS,
            sleep=task.sleep,
            poll=0.5,
            clock=monotonic,
        )
        return True
    if where == "notice":
        boxes = _words(vision, frame, "恢复主页钓鱼弹窗", fishing_scene.DIALOG_ROI)
        error = known_popups.server_error(boxes)
        center = task._ocr_box_center(error.confirm) if error is not None else None
        if center is None:
            return False
        task.log_info(
            f"恢复主页：在钓鱼的船上，{known_popups.server_error_note(error)}，点「确认」关掉。"
        )
        height, width = frame.shape[:2]
        task.operate_click(
            center[0] / width, center[1] / height, after_sleep=1.0
        )  # 不用确认：循环复核
        return True
    if where == "dock":
        task.log_info("恢复主页：在钓鱼码头，点右上角回主页。")
        _click_reference(
            task, frame, fishing_scene.DOCK_HOME_POINT
        )  # 不用确认：回主页循环下一轮看主页
        return True
    tap_key = getattr(task, "tap_key", None)
    tap_escape = getattr(task, "tap_escape", None)
    keys = [] if keys is None else keys
    if keys and keys[-1] == "H" and callable(tap_escape):
        # H did nothing last time: a boat without its HUD (after a server
        # notice, 2K 12-14 13:37) takes Esc to 返回码头.
        task.log_info("恢复主页：在钓鱼的船上，按 H 没反应，改按 Esc 叫出「返回码头」。")
        keys.append("Esc")
        tap_escape(after_sleep=1.0)  # 不用确认：下一轮看返回码头对话框
        return True
    keys.append("H")
    task.log_info("恢复主页：在钓鱼的船上，按 H（船锚）回码头。")
    if not (
        callable(tap_key) and tap_key(HOME_KEY, after_sleep=1.0)
    ):  # 不用确认：下一轮看返回码头对话框
        _click_reference(
            task, frame, fishing_scene.ANCHOR_POINT
        )  # 不用确认：下一轮看返回码头对话框
    return True


def field_shown(task) -> bool:
    """The field (箱庭) is on screen now: templates only, no OCR, so the
    auto-login can look on every clearing round (see in_game_page)."""

    vision = Vision(task)
    frame = vision.capture()
    if frame is None or _transition_frame(frame):
        return False
    return Navigator(task, vision).sandbox_cues_shown(frame)


def recover_to_home(task, attempts: int = RECOVERY_ATTEMPTS) -> bool:
    """Try to bring the game back to the confirmed home screen.

    The stuck-screen watch (frozen_screen.py) rests meanwhile: waiting out a
    loading screen or a dialog here is the way out, not being stuck.
    """
    watch = getattr(task, "_frozen_watch", None)
    if watch is None:
        home = _recover_to_home(task, attempts)
        if home:
            task._navigator_dead_screen = None
        return home
    watch.paused += 1
    home = False
    try:
        home = _recover_to_home(task, attempts)
        if home:
            task._navigator_dead_screen = None
        return home
    finally:
        watch.paused -= 1
        watch.pressed()
        if home:
            # Home reached: a stuck screen caught earlier as a plain error is
            # over.  Left fired, the next look raised it again and the step
            # run from home failed at once (player v0.2.27 2026-11-02, 料理).
            watch.fired = False
            watch.loading_hold = False


def channel_button_at_back(vision, frame) -> bool:
    """The field's channel button 「Ch.<n>」 sits where the back arrow is
    pressed."""
    try:
        boxes = vision.ocr_boxes(
            frame, "恢复主页频道按钮", relative_roi=CHANNEL_BUTTON_RELATIVE_ROI
        )
    except (TaskDisabledException, FinishedException):
        raise
    except Exception:
        reraise_if_stopping()
        return False
    return any(
        CHANNEL_BUTTON_TEXT.match(re.sub(r"\s+", "", str(getattr(box, "name", ""))))
        for box in boxes
    )


def top_right_home_button(vision, frame):
    """Where the top-right house (主页) is pressed, or None (the house or
    the 「H」 badge under it: src/tasks/map_trade/home_house.py)."""
    return find_house(vision, frame)


def _press_top_right_home(task, navigator, frame, blind: bool = False) -> bool | None:
    """Press the top-right house when one shows.  None: no house; True: home
    reached; False: pressed, home not (yet) confirmed.  ``blind``: nothing
    read, press where the house always sits (only on a page that has no
    top-left back arrow, where that spot is the house)."""
    found = top_right_home_button(navigator.vision, frame)
    if found is not None:
        task.log_info(
            "恢复主页：点击右上角主页按钮（认到"
            f"{'小房子' if found.cue == 'house' else '下面的 H 字'}，"
            f"{found.score:.2f}；用鼠标，游戏不在最前面也能点）。"
        )
        navigator.vision.click_client(
            found.center, frame.shape, after_sleep=0.5
        )  # 不用确认：下一行等主页，没到主页会再按一次
    elif blind:
        task.log_info("恢复主页：左上角没有返回、右上角小房子被挡住认不到，按小房子的固定位置。")
        task.operate_click(
            *HOUSE_POINT, after_sleep=0.5
        )  # 不用确认：下一行等主页；只在没有左上返回的页面
    else:
        return None
    return _wait_after_back(task, navigator, frame)


def note_navigator_changed_nothing(task, navigator) -> bool:
    """After a failed ``navigator.return_home()``: when its presses changed
    nothing, keep this screen on the task so recovery does not press the
    same again here (True when kept)."""
    if not getattr(navigator, "return_home_changed_nothing", False):
        return False
    try:
        task._navigator_dead_screen = _thumb(navigator.vision.capture())
    except (TaskDisabledException, FinishedException):
        raise
    except Exception:
        reraise_if_stopping()
        return False
    return task._navigator_dead_screen is not None


def _navigator_may_help(task, navigator) -> bool:
    """The trade navigator's way home, unless it already pressed on this
    very screen and nothing changed (kept on the task, so the redo's own
    recovery does not press it again either)."""
    dead = getattr(task, "_navigator_dead_screen", None)
    if dead is None:
        return True
    now = _thumb(navigator.vision.capture())
    if now is None or dead.shape != now.shape or _frames_differ(dead, now):
        task._navigator_dead_screen = None  # another screen: worth a try
        return True
    return False


def _leave_task_fight(task) -> str:
    """A task's own fight screen, left its own way before anything else is
    pressed: "none", "left" or "stuck" (``task.leave_own_fight``).

    塔洛斯 (YES-BD2 #90, player 2026-11-20): on its fight screen the top
    right is ‖, where the house sits on other pages, and its 暂停 menu ends
    in 点击继续, which reads as a popup to close.  The way home pressed the
    blind house (暂停 opened), closed the menu by 点击继续, pressed back,
    H and Esc, which do nothing in a fight, and went round again: eleven
    minutes, stages 5-10, until the player stopped it."""
    leave = getattr(task, "leave_own_fight", None)
    if not callable(leave):
        return "none"
    try:
        return str(leave() or "none")
    except (TaskDisabledException, FinishedException):
        raise
    except Exception as exc:
        reraise_if_stopping()
        task.log_info(f"恢复主页：看是不是还在战斗里时出错：{exc!r}")
        return "none"


def _story_reading(vision):
    """The story's own screen now: its F1/F2/F3 row (SKIP) or its 「跳过对话」
    box (SKIP_DIALOG), else None."""
    try:
        frame = vision.capture()
        if frame is None or getattr(frame, "size", 0) == 0:
            return None
        reading = story_screen.read_pictures(story_screen.to_1080(frame))
    except (TaskDisabledException, FinishedException):
        raise
    except Exception:
        reraise_if_stopping()
        return None
    if reading is not None and reading.kind in (
        story_screen.Kind.SKIP,
        story_screen.Kind.SKIP_DIALOG,
    ):
        return reading
    return None


def _wait_story(task, vision, done, seconds: float):
    return story_skip.wait_story(task, vision, done, seconds, clock=monotonic)


def _click_1080(task, point, name: str) -> None:
    task.operate_click(
        point[0] / REFERENCE_WIDTH, point[1] / REFERENCE_HEIGHT, name=name, after_sleep=0.5
    )  # 不用确认：调用处接着等跳过框/故事结束


def _leave_story(task, vision, where: str = "恢复主页") -> str:
    """Skip a story that is playing: "none" (no story), "left" or "stuck".
    F2 (or the skip button when F2 brings no box), then the visually confirmed skip button."""
    reading = _story_reading(vision)
    if reading is None:
        return "none"
    dialog = story_screen.Kind.SKIP_DIALOG
    if reading.kind != dialog:
        # 末日之书战斗的右上角也有与剧情相同的跳过、暂停图标。
        if special_page(vision, vision.capture()) == special_pages.DOOM_FIGHT:
            return "none"
        task.log_info(f"{where}：检测到剧情播放，尝试使用 F2 跳过。")
        tap = getattr(task, "tap_key", None)
        if callable(tap):
            tap("F2", after_sleep=0.3)
        shown, found = _wait_story(
            task, vision, lambda r: r is not None and r.kind == dialog, STORY_DIALOG_WAIT_SECONDS
        )
        if not shown and found is not None and found.point is not None:
            task.log_info(f"{where}：未出现跳过对话弹窗，改用右上角的跳过按钮。")
            _click_1080(task, found.point, f"{where}：故事跳过按钮")  # 不用确认：下一行等跳过框
            shown, found = _wait_story(
                task,
                vision,
                lambda r: r is not None and r.kind == dialog,
                STORY_DIALOG_WAIT_SECONDS,
            )
        if not shown:
            return "stuck"
        reading = found
    if reading.point is None:
        task.log_info(f"{where}：未定位到跳过对话确认按钮，本次暂不操作。")
        return "stuck"
    task.log_info(f"{where}：已识别跳过对话弹窗，点击确认。")
    _click_1080(task, reading.point, f"{where}：跳过对话确认")  # 不用确认：下一行检查故事是否结束
    # About 1 s of black, then the page the story was opened from.
    ended, _found = _wait_story(task, vision, lambda r: r is None, STORY_END_WAIT_SECONDS)
    if ended:
        task.log_info(f"{where}：剧情已跳过。")
        return "left"
    return "stuck"


def _recover_to_home(task, attempts: int) -> bool:
    vision = Vision(task)
    navigator = Navigator(task, vision)
    task._recovery_saw_title = False
    task._recovery_why = ""
    task._fight_waited = False
    channel_seen = False
    keys_released = False
    home_key_pressed = False
    back_did_nothing = False
    # The trade navigator's own presses changed nothing on this screen.
    navigator_gave_up = False
    back_moved = 0
    escape_presses = 0
    escape_stopped = False
    real_back_pressed = False
    house_presses = 0
    house_blind_pressed = False
    announcement_clears = 0
    fishing_steps = 0
    boat_keys: list[str] = []  # H / Esc pressed on the boat, in turn
    story_rounds = 0
    for attempt in range(1, attempts + 1):
        if not _request_valid(task):
            return False
        if _home_now(navigator):
            return True
        if attempt == 1:
            _note_leaving_step(task, navigator)
        fight = _leave_task_fight(task)
        if fight == "left":
            continue
        if fight == "stuck":
            task._recovery_why = "还在战斗画面里，按右上角暂停 → 离开退不出这场战斗"
            task.log_warning(f"恢复主页：{task._recovery_why}。", notify=True)
            _keep_failure_picture(task, navigator)
            return False
        if story_rounds < STORY_SKIP_ROUNDS:
            # Before back / H / Esc, which a story ignores (its box's 取消 must
            # not be taken for a dialog's way out either).
            story = _leave_story(task, getattr(navigator, "vision", vision))
            if story != "none":
                story_rounds += 1
                continue
        state = navigator.classify()
        task.info_set("恢复主页", f"第{attempt}次：{state.value}")
        if state == ScreenState.HOME:
            return True
        # The boat reads as a field (SANDBOX: its anchor's 「H」 sits where
        # the field's home button is, live 2K round 5); the field's way home
        # opened 返回码头 and the next round cancelled it, for 5 minutes.
        if (
            (state not in NAVIGATOR_STATES or state == ScreenState.SANDBOX)
            and fishing_steps < FISHING_LEAVE_STEPS
            and _leave_fishing(task, getattr(navigator, "vision", None), boat_keys)
        ):
            fishing_steps += 1
            continue
        # 加载状态会被导航器提前接管，需先排除长时间没有内容的黑帧。
        if state == ScreenState.LOADING and _transition_frame(
            navigator.vision.capture(), threshold=BLACK_P99_MAX
        ):
            if not _recover_black_screen(task, navigator):  # 有备案：再次采集后复查黑屏
                return False
            continue
        may_help = state in NAVIGATOR_STATES and _navigator_may_help(task, navigator)
        if state in NAVIGATOR_STATES and not may_help and not navigator_gave_up:
            # Pressed on this very screen already, and nothing changed.
            navigator_gave_up = back_did_nothing = True
            if state == ScreenState.SHOP:
                break  # the shop has no other way out (see below)
            task.log_info("恢复主页：这个画面跑商自己的返回已经按过没反应，直接改按 H 和 Esc。")
        if may_help:
            navigator_gave_up = False
            try:
                if navigator.return_home().success:
                    task._navigator_dead_screen = None
                    return True
            except (TaskDisabledException, FinishedException):
                raise
            except Exception as exc:  # navigator paths assume trade context
                reraise_if_stopping()
                task.log_warning(f"恢复主页：导航返回失败：{exc}")
            if note_navigator_changed_nothing(task, navigator):
                # Its presses (back, 补按, Esc) all left this screen as it
                # was: called again it presses the same (player v0.4.6
                # 2026-11-20: ten times here, ten more in the task's redo,
                # 41 minutes on the 出售 page).  H and Esc below instead.
                navigator_gave_up = back_did_nothing = True
                if state == ScreenState.SHOP:
                    break  # the shop has no other way out (see below)
                task.log_info("恢复主页：跑商自己的返回按了没反应，画面没变，改按 H 和 Esc。")
            continue
        outcome = _handle_dialog(task, vision)
        if outcome == "cancelled" or not _request_valid(task):
            return False
        if outcome == "manual_battle":
            task._recovery_why = "无法安全退出当前战斗或结算页，请手动处理后继续"
            task.log_warning(f"恢复主页：{task._recovery_why}。", notify=True)
            return False
        if outcome == "terms":
            # Like the title screen: the login goes on once the player has
            # agreed, and a waiting 一键日常 then carries on from here.
            task._recovery_saw_title = True
            rearmed = _rearm_auto_login(task)
            task._recovery_why = TERMS_WHY
            task.log_warning(
                f"恢复主页：{TERMS_WHY}。"
                + ("同意后自动登录会接着登录。" if rearmed else "同意后请手动登录。"),
                notify=True,
            )
            _keep_failure_picture(task, navigator)
            return False
        if outcome == "title":
            # Clicking here does nothing useful; auto-login takes over.
            task._recovery_saw_title = True
            rearmed = _rearm_auto_login(task)
            task._recovery_why = TITLE_WHY
            task.log_warning(
                "恢复主页：游戏回到了标题画面"
                + ("，交给自动登录。" if rearmed else "，请手动登录。"),
                notify=True,
            )
            return False
        if outcome == "quit":
            # Esc reached a top page: the game asked to quit, cancelled.
            escape_stopped = True
            continue
        if outcome == "dismissed":
            continue
        if outcome == "channel":
            # The top-left press opened 选择频道: that spot is the channel
            # button, whatever its own read said.  Never press it again.
            if not channel_seen:
                task.log_info(
                    "恢复主页：左上角点开了选择频道，那里是频道按钮，不再点它，改按 H 和 Esc。"
                )
            channel_seen = True
            back_did_nothing = True
            if home_key_pressed and not keys_released:
                # H went before the channel was known: once more after the
                # movement keys are let go.
                home_key_pressed = False
            continue
        if outcome == "battle":
            leave = getattr(task, "leave_field_battle", None)
            left = leave("恢复主页") if callable(leave) else "none"
            if left not in ("left", "none"):
                task.log_warning(f"恢复主页：撞到怪进了战斗，{left}，回不到主页。", notify=True)
                _keep_failure_picture(task, navigator)
                return False
            continue
        frame = navigator.vision.capture()
        # Capped: taps that did not bring 主页 were not on a notice, and the
        # back arrow, H and Esc below must still get their turn (player 4K
        # v0.4.1 2026-11-19: 10 taps on the 通行证 page, never a back press).
        if navigator.clear_home_announcement(frame, announcement_clears):
            announcement_clears += 1
            _wait_home_briefly(task, navigator, BACK_HOME_POLL_SECONDS)
            continue
        if _transition_frame(frame):
            # 优先识别钓场、对话框和公告，避免将有明确操作入口的暗色页面当作黑屏。
            if _transition_frame(frame, threshold=BLACK_P99_MAX):
                if not _recover_black_screen(task, navigator):  # 有备案：再次采集后复查黑屏
                    return False
                continue
            if _wait_transition(task, navigator):
                continue
        # One unclassified frame may just be an animation over the home
        # screen; the back arrow on home would open the field map instead.
        # After our own back press the settle is already covered below.
        if attempt == 1 and _wait_home_briefly(task, navigator, UNKNOWN_SETTLE_SECONDS):
            return True
        # Look again (2 frames) before a further press: home that showed late
        # after the last press must not get another back press.
        if attempt > 1 and _wait_home_briefly(task, navigator, 0.3):
            return True
        if house_presses < TOP_RIGHT_HOME_PRESSES_MAX:
            # Before back, H and Esc: a house at the top right is this page's
            # own way home, and a mouse press needs no front.  Unread (guests
            # walking behind it) on a page whose top-left press did nothing
            # (餐厅: the page title sits there), that spot is the house: its
            # fixed spot, once (4K live test 2026-11-09).  Not in a
            # field (channel button): its HUD may be hidden and a press there
            # walks the character.
            blind = (
                (
                    back_did_nothing or back_moved >= BACK_MOVES_BEFORE_HOME_KEY
                )  # when H would come next
                and not channel_seen
                and not house_blind_pressed
                # A trade page (the shop's top right holds its 「%」 button
                # where the house would be): never pressed blind there.
                and not navigator_gave_up
            )
            pressed = _press_top_right_home(
                task, navigator, navigator.vision.capture(), blind=blind
            )  # 不用确认：没回主页最多再按一次，再走返回/H/Esc
            if pressed:
                return True
            if pressed is not None:
                house_presses += 1
                house_blind_pressed = house_blind_pressed or blind
                continue
        if (
            attempt > 1
            and not home_key_pressed
            and (back_did_nothing or back_moved >= BACK_MOVES_BEFORE_HOME_KEY)
            and callable(getattr(task, "tap_key", None))
        ):
            # A back press did not bring 主页 and the screen reads as none
            # of the known pages (HDR, a field the navigator doesn't know,
            # 餐厅...): the game's own H once (Leo 2026-10-11 「在餐厅也可以按
            # H回主页」「凡事总要有备用方案 不要失败就卡死」).
            home_key_pressed = True
            release = getattr(task, "release_move_keys", None)
            if callable(release):
                # A field with its 主页/H hidden: a movement key the game
                # still holds keeps it so and H does nothing (4K live test
                # 2026-11-04, player v0.2.29 frames look the same).  Not
                # tied to the 「Ch.」 read: with W held the game ignores
                # clicks too, so 选择频道 never opens to say so (4K 桌面分身
                # 2026-11-06).  A tap of each is harmless elsewhere.
                task.log_info(
                    "恢复主页：场景上方的主页按钮被收起来了，先把移动键各按一下放开。"
                    if channel_seen
                    else "恢复主页：按 H 前先把移动键各按一下放开（被按住时 H 没反应）。"
                )
                release(after_sleep=0.5)
                keys_released = True
            task.log_info("恢复主页：返回没回到主页，改按快捷键 H。")
            if task.tap_key(HOME_KEY, after_sleep=0.5) and _wait_after_back(
                task, navigator, frame
            ):
                return True
            continue
        if (
            back_did_nothing
            and home_key_pressed
            and not escape_stopped
            and escape_presses < ESCAPE_STEPS_MAX
            and callable(getattr(task, "tap_escape", None))
        ):
            # The back arrow changed nothing (a page without one, a popup
            # without 取消/关闭): one Esc, then look again before the next
            # (Leo 2026-10-12 「建议还是逐步回主页」).
            escape_presses += 1
            task.log_info(f"恢复主页：返回没有反应，按一次 Esc（第{escape_presses}次）。")
            if task.tap_escape(after_sleep=0.5) and _wait_after_back(task, navigator, frame):
                return True
            back_did_nothing = False
            continue
        if channel_seen or channel_button_at_back(vision, frame):
            # Not a back arrow: the field's channel button.  H, then Esc.
            # Once seen (its read or the dialog it opened) it stays so: a
            # later misread must not press it again.
            if not channel_seen:
                task.log_info(
                    "恢复主页：左上角是频道按钮（在广场等场景里），不点它，改按 H 和 Esc。"
                )
            channel_seen = True
            back_did_nothing = True
            continue
        real_click = getattr(task, "real_mouse_click", None)
        if escape_presses and not real_back_pressed and callable(real_click):
            # Back, H and Esc have all left this screen as it was: the back
            # once with the real mouse (player v0.4.26 2026-12-02: after a
            # remote stream ended the game took no posted click, while the
            # player's own mouse still worked).  Never on a channel button
            # (handled above): only the back arrow, a harmless press.
            real_back_pressed = True
            if real_click(BACK_BUTTON_POINT, "恢复主页：左上角返回"):  # 不用确认：下一行看结果
                if _wait_after_back(task, navigator, frame):
                    return True
                back_did_nothing = not _frames_differ(
                    _thumb(frame), _thumb(navigator.vision.capture())
                )
                continue
        task.log_info("恢复主页：点击左上角返回。")
        task.operate_click(*BACK_BUTTON_POINT, after_sleep=0.5)
        # Live 2026-09-27: a fixed 1.5 s sleep plus a full classification per
        # press made leaving the event take 15 s.
        if _wait_after_back(task, navigator, frame):
            return True
        back_did_nothing = not _frames_differ(
            _thumb(frame), _thumb(navigator.vision.capture())
        )
        if not back_did_nothing:
            back_moved += 1
    if navigator.classify() == ScreenState.HOME:
        return True
    if navigator_gave_up and state == ScreenState.SHOP:
        # The shop's only ways out are its back and Esc, both just pressed
        # (back, 补按, Esc) with nothing changed; H does nothing in a shop
        # (Leo 2026-11-20 「在这个介面按H是没有用的」).  Stop with the reason
        # instead of pressing on (player v0.4.6: 41 minutes).
        task._recovery_why = _with_windows_facts(
            task,
            "商店页的返回、补按、Esc 和真鼠标点返回都没反应，画面一直没变，回不到主页"
            if getattr(task, "real_mouse_click", None)
            else "商店页的返回、补按和 Esc 都没反应，画面一直没变，回不到主页",
        )
        task.log_warning(f"恢复主页：{task._recovery_why}。", notify=True)
        _keep_failure_picture(task, navigator)
        return False
    if channel_seen and house_presses:
        # The house showed and was pressed, as were H and Esc: the game took
        # none of them (player v0.5.33 2026-12-08, beside 洛兹 in the square:
        # the stop line said the house had not shown, which sent the report
        # the wrong way).  What Windows saw goes with it.
        task._recovery_why = _with_windows_facts(
            task,
            f"还在广场之类的场景里，右上角主页按钮点了 {house_presses} 次、放开移动键、"
            "按 H 和 Esc 都没回到主页，游戏对按键和点击都没反应",
        )
        task.log_warning(f"恢复主页：{task._recovery_why}。", notify=True)
    elif channel_seen:
        task._recovery_why = _with_windows_facts(
            task,
            "还在广场之类的场景里，画面上方的主页按钮没有出现，"
            "放开移动键、按 H 和 Esc 也没回到主页",
        )
        task.log_warning(f"恢复主页：{task._recovery_why}。", notify=True)
    elif navigator_gave_up or real_back_pressed:
        task._recovery_why = _with_windows_facts(
            task, "返回、补按、H 和 Esc 都按了，画面一直停在同一页没变"
        )
        task.log_warning(f"恢复主页：{task._recovery_why}。", notify=True)
    _keep_failure_picture(task, navigator)
    return False


def _with_windows_facts(task, why: str) -> str:
    """``why`` and what Windows said about the game taking input, so the stop
    line itself says it (the 问题摘要 shows only that line: player v0.4.26
    2026-12-02 had no 「Windows 那边看到」 in it)."""
    words = getattr(task, "game_input_facts_words", None)
    try:
        facts = words() if callable(words) else ""
    except (TaskDisabledException, FinishedException):
        raise
    except Exception:
        reraise_if_stopping()
        facts = ""
    return f"{why}（Windows 那边看到：{facts}）" if facts else why


def _note_leaving_step(task, navigator) -> None:
    """The screen the task is leaving, for its 问题摘要 if it fails."""
    try:
        from src.tasks import problem_report

        problem_report.note_leaving_step(task, navigator.vision.capture())
    except (TaskDisabledException, FinishedException):
        raise
    except Exception:
        reraise_if_stopping()
        pass  # the record must never break the way home


def _keep_failure_picture(task, navigator) -> None:
    """Keep the screen recovery could not leave (kept 7 days with the report
    pictures): unknown dialogs (network retry, day change, maintenance) can
    only be handled once a real one has been seen."""
    try:
        from src.tasks import run_report

        path = run_report.save_picture(navigator.vision.capture(), "recovery")
    except (TaskDisabledException, FinishedException):
        raise
    except Exception as exc:
        reraise_if_stopping()
        path, why = None, repr(exc)
    else:
        why = "保存失败"
    if path:
        task.log_info(f"恢复主页：回不到主页，已保存当时画面：{path}")
    else:
        task.log_info(f"恢复主页：回不到主页，当时画面没存下来：{why}")


class ReturnHomeTask(BaseBD2Task):
    """One-click recovery: bring the game back to the home screen."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "回到主页"
        self.description = "关闭弹窗、按返回或从地图回城，把游戏带回主页。卡住时可手动执行。"
        self.icon = FluentIcon.HOME
        self.group_name = "日常/周常"
        self.group_icon = FluentIcon.CALENDAR
        self.visible = True

    def run(self):
        if self._way_home():
            self.info_set("状态", "已回到主页。")
            return True
        if self.wait_for_login():
            return True
        self._why = str(getattr(self, "_recovery_why", "") or "")
        self.info_set("状态", "回到主页失败。")
        return False


class FieldBattleEscapeTestTask(BaseBD2Task):
    """Developer check of the field-battle escape (Leo 2026-10-22): walk into
    a monster by hand, then run this; it runs away (or presses 离开 on the
    result) once and says how it went.  Hidden from the tool's task list."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "野外战斗逃跑测试"
        self.FIELD_BATTLE_ESCAPE = True
        self.description = "在战斗画面执行一次：按 Esc 找「逃跑」并逃跑（开发用）。"
        self.visible = False

    def run(self):
        left = self.leave_field_battle("逃跑测试")
        self.log_info(f"逃跑测试结果：{left}")
        self.info_set("状态", left)
        return left == "left"
