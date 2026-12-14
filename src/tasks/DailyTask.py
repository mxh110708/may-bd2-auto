from time import monotonic

import cv2
import numpy as np
from ok.task.exceptions import FinishedException, TaskDisabledException
from qfluentwidgets import FluentIcon

from src.tasks.BaseBD2Task import BaseBD2Task
from src.tasks.map_trade.models import TemplateSpec
from src.tasks.task_names import GUILD_NAME
from src.tasks.task_vision_mixin import REFERENCE_HEIGHT, REFERENCE_WIDTH, TaskVisionMixin
from src.utils.home_confirmation import (
    HOME_ANNOUNCEMENT_CLEAR_RELATIVE_POINT,
    HOME_DIMMED_P95_THRESHOLD_DEFAULT,
)
from src.utils.press_confirm import wait_for
from src.utils.stop_exc import reraise_if_stopping
from src.utils.wait_limits import LOADING_MAX_SECONDS, is_loading_dark, load_wait, scene_at_press

GUILD_TEMPLATE = TemplateSpec(
    name="guild",
    file_name="guild.png",
    threshold_key="公会入口阈值",
    default_threshold=0.78,
)

GUILD_MAIN_ACTIVE_TEMPLATE = TemplateSpec(
    name="guild_main_active",
    file_name="image/green/MainBotmUnionAcGE.png",
    threshold_key="公会入口阈值",
    default_threshold=0.78,
    green_mask=True,
)

GUILD_FINISHED_TEMPLATE = TemplateSpec(
    name="guild_finished",
    file_name="guild-finished.png",
    threshold_key="公会入口阈值",
    default_threshold=0.78,
)

GUILD_MAIN_FINISHED_TEMPLATE = TemplateSpec(
    name="guild_main_finished",
    file_name="image/green/MainBotmUnionGE.png",
    threshold_key="公会入口阈值",
    default_threshold=0.78,
    green_mask=True,
)

GUILD_ENTRY_TEMPLATES = (
    GUILD_TEMPLATE,
    GUILD_MAIN_ACTIVE_TEMPLATE,
    GUILD_FINISHED_TEMPLATE,
    GUILD_MAIN_FINISHED_TEMPLATE,
)

GUILD_SIGNUP_SUCCESS_TEMPLATE = TemplateSpec(
    name="guild_signup_success",
    file_name="guild-singup-success.png",
    threshold_key="公会签到成功阈值",
    default_threshold=0.76,
)

# OCR 只识别简体中文（2026-08-29 用户决策，取消繁体识别），关键字按国服
# 简体客户端实际文案书写。公会签到第二词国服实测为「奖励已发放至邮箱」。
GUILD_SUCCESS_KEYWORDS = ["签到成功", "奖励已发放至邮箱"]

# 公会页面固定文案（左侧公告/按钮与右上商店，RPT-20260901-233554 实测整页
# OCR 均可读到），用于返回主页失败时判断是否仍滞留公会页。
GUILD_PAGE_KEYWORDS = ["公告事项", "进入公会联合战", "公会商店"]

# 以下点击点均为 1920×1080 参考（_click_reference 按当前客户区归一）。
GUILD_SIGN_IN_ENTRY_REFERENCE_POINT = (370, 155)
GUILD_SIGN_IN_SUCCESS_ACKNOWLEDGE_REFERENCE_POINT = (450, 650)
BACK_BUTTON_REFERENCE_POINT = (100, 50)
GUILD_BACK_ATTEMPTS = 4
GUILD_BACK_LOOK_SECONDS = 2.0
GUILD_BACK_LAST_LOOK_SECONDS = 4.0
# The guild entry is looked for on a few frames (about 2 s, slow PCs) before
# it counts as absent; a match ends the looks at once.
GUILD_ENTRY_LOOKS = 5
GUILD_ENTRY_LOOK_SECONDS = 0.5
# A swallowed entry click leaves home up: only then is it pressed again.
GUILD_ENTRY_RETRY_SECONDS = 4.0
# Leo 2026-10-15: a 1080p run pressed the entry twice and home never changed
# (the player's second run went in; a lag, likely).  「先做补按加长 然后 多给一次
# 机会」: re-presses are held longer and there is one more of them.
GUILD_ENTRY_RETRIES = 2
GUILD_ENTRY_LONG_PRESS_SECONDS = 0.15
# A sub-step that clicked nothing on a confirmed home (no guild entry) is
# skipped, not failed.
STEP_SKIPPED = "skipped"
# The guild entry on home carries a red 「!」 at its top-right corner until the
# day's sign-in is done (guild.png / MainBotmUnionAcGE.png; the *finished*
# templates have none).  Player 2026-10-21 (v0.2.3/v0.2.4): with many popups
# on entry the guild was never entered yet the step said done, so a 「!」 still
# on home after the visit sends the step in once more.  Box share of the corner, and
# the share of red pixels there that counts as the mark (6% in guild.png,
# 25% in MainBotmUnionAcGE.png, 0 in both finished templates).
GUILD_MARK_CORNER = (0.55, 0.0, 1.0, 0.45)
GUILD_MARK_MIN_RED_SHARE = 0.03
# The 「!」 can clear a moment after home shows again.
GUILD_MARK_CLEAR_SECONDS = 3.0
# The sign-in reward panel can show a moment after the guild page: a marked
# entry stays on the page this long for it before going back.
GUILD_TOAST_LINGER_SECONDS = 3.0
# Sign-in words over a screen that is not the guild page belong to another
# popup (event login rewards say the same): tapped away, never taken as the
# sign-in, at most this often.
GUILD_POPUP_TAP_SECONDS = 1.5


class DailyTask(TaskVisionMixin, BaseBD2Task):
    recover_home_on_failure = True
    start_from_home = True
    frozen_retry = True

    vision_threshold_key = "快速狩猎模板阈值"

    ocr_threshold_key = "日常 OCR 阈值"

    status_keys = [
        "状态",
        "当前任务",
        "公会判断",
        "公会入口",
        "公会入口模板",
        "公会入口红点",
        "公会入口阈值",
        "公会签到 loading 状态",
        "公会签到_loading_appear",
        "公会签到_loading_gone",
        "guild_sign_in_early 模板",
        "guild_sign_in 模板",
        "公会签到成功",
        "公会签到成功阈值",
        "公会签到 OCR",
        "公会签到返回主页 小屋按钮",
        "公会签到返回主页 亮度",
        "公会签到返回主页 抽抽乐 OCR",
        "公会签到返回主页结果",
        "加载页面阈值",
        "主页压暗阈值",
        "日常 OCR 阈值",
        "loading 出现等待秒数",
        "loading 消失等待秒数",
        "公会签到成功等待秒数",
        "主页确认等待秒数",
        "完成",
        "失败",
        "跳过",
        "匹配错误",
        "Log",
        "Warning",
        "Error",
    ]

    status_key_labels = {
        "公会签到_loading_appear": "公会 loading 出现",
        "公会签到_loading_gone": "公会 loading 消失",
        "guild_sign_in_early 模板": "公会签到成功早期模板",
        "guild_sign_in 模板": "公会签到成功模板",
    }
    # Reset both fields before each sign-in attempt.
    _step_why = ""
    _home_lost_after_done = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = GUILD_NAME
        self.description = "进入公会领取每日签到奖励。"
        self.icon = FluentIcon.CAR
        self.group_name = "日常/周常"
        self.group_icon = FluentIcon.CALENDAR
        self.visible = True
        self._init_vision_state()
        self.default_config.update(
            {
                '公会入口阈值': 0.78,
                '公会签到成功阈值': 0.76,
                '加载页面阈值': 0.72,
                '主页压暗阈值': HOME_DIMMED_P95_THRESHOLD_DEFAULT,
                '日常 OCR 阈值': 0.2,
                'loading 出现等待秒数': 6.0,
                'loading 消失等待秒数': LOADING_MAX_SECONDS,
                '公会签到成功等待秒数': 8.0,
                '主页确认等待秒数': 10.0,
            }
        )

    def run(self):
        self._why = ""
        self.info_set("状态", "公会签到启动。")
        self.info_set("当前任务", "公会签到")
        self.log_info("开始日常子任务：公会签到")
        result = self._attempt_sign_in()
        if not result and self._wait_for_home_confirmation("公会签到失败后主页确认", timeout=3.0):
            self.log_info("公会签到：没成功，已回到主页，再试一次。")
            result = self._attempt_sign_in()

        completed, failed, skipped = [], [], []
        if result == STEP_SKIPPED:
            skipped.append("公会签到")
        elif result:
            completed.append("公会签到")
            if self._home_lost_after_done:
                # Allow failure cleanup to return home without repeating a completed sign-in.
                self.no_redo("公会签到已完成，但未能返回主页")
        else:
            failed.append("公会签到")
            self._why = "公会签到：" + (self._step_why or "原因没有记录到，请看摘要里的游戏画面")

        self.info_set("完成", str(completed))
        self.info_set("失败", str(failed))
        self.info_set("跳过", str(skipped))
        self.info_set("状态", f"任务失败：{self._why}。" if self._why else "公会签到结束。")
        self.log_completion(f"公会签到结束：完成={completed}, 失败={failed}, 跳过={skipped}")
        return not self._why

    def _attempt_sign_in(self) -> bool | str:
        self._step_why = ""
        self._home_lost_after_done = False
        try:
            return self.run_guild_sign_in()
        except (TaskDisabledException, FinishedException):
            raise
        except Exception as exc:
            reraise_if_stopping()
            self.log_error("日常子任务失败：公会签到", exc)
            return self._step_failed(f"程序出错（{exc}）")

    def _step_failed(self, why: str) -> bool:
        """Note why the running sub-step failed; the first reason wins."""
        if not getattr(self, "_step_why", ""):
            self._step_why = why
        return False

    def _home_after_done(self, name: str) -> bool:
        """签到成功与返回主页的结果分开记录，避免重复签到。"""
        if not self.home_after_done(name):
            self._home_lost_after_done = True
        return True

    def _find_guild_entry(self):
        """Best guild entry match, looked for on a few frames."""
        for look in range(GUILD_ENTRY_LOOKS):
            if look:
                self.sleep(GUILD_ENTRY_LOOK_SECONDS)
            frame = self.capture_frame()
            guild, guild_spec = self._match_best(frame, GUILD_ENTRY_TEMPLATES)
            self.info_set("公会入口", f"{guild.score:.3f}")
            self.info_set("公会入口模板", guild_spec.file_name)
            if self._passes(guild, guild_spec):
                return True, frame
        return False, frame

    def run_guild_sign_in(self) -> bool | str:
        if not self._wait_for_home_confirmation("公会签到入口前主页确认"):
            return self._step_failed("开始前不在主页（可能被弹窗挡住）")

        guild_ready, frame = self._find_guild_entry()
        if not guild_ready:
            self._status_set("公会判断", "未识别到公会入口")
            self._status_set("公会签到成功", "否")
            if self._frame_confirms_home(frame, "公会入口"):
                self.log_info("公会签到：未找到公会入口（可能未加入公会），跳过公会签到。")
                return STEP_SKIPPED
            self.log_info("公会签到：未检测到公会入口模板，且画面已不是主页，不点击公会按钮。")
            return self._step_failed("未识别出公会入口，画面也不是主页")

        marked = self._guild_entry_marked(frame)
        self._status_set("公会入口红点", "有" if marked else "无")
        result = self._visit_guild(linger=bool(marked))
        if result is not True or not marked or self._home_lost_after_done:
            return result
        # Entering the guild page is the sign-in (Leo 2026-10-21 「进到公会就会
        # 算签到成功」).  The 「!」 still on home after the visit means the page
        # was not really reached (popups): the guild is entered once more,
        # and the step stands on that visit seeing the guild page.
        if not self._guild_mark_stays():
            self.log_info("公会签到：主页公会图标的红色「!」已消失，签到完成。")
            return True
        self.log_info("公会签到：回到主页后公会图标的红色「!」还在，再进一次公会。")
        if not self._find_guild_entry()[0]:
            return self._step_failed("回到主页后公会图标的红色「!」还在，也未识别出公会入口")
        return self._visit_guild(linger=True)

    def _guild_entry_marked(self, frame) -> bool | None:
        """Whether the guild entry shows its red 「!」; None when not seen."""
        if getattr(frame, "ndim", 0) < 3:
            return None
        match, spec = self._match_best(frame, GUILD_ENTRY_TEMPLATES)
        if not self._passes(match, spec):
            return None
        (x, y), (w, h) = match.position, match.size
        left, top, right, bottom = GUILD_MARK_CORNER
        height, width = frame.shape[:2]
        x0, x1 = max(0, int(x + w * left)), min(width, int(x + w * right))
        y0, y1 = max(0, int(y + h * top)), min(height, int(y + h * bottom))
        if x1 - x0 < 2 or y1 - y0 < 2:
            return False
        hsv = cv2.cvtColor(np.ascontiguousarray(frame[y0:y1, x0:x1, :3]), cv2.COLOR_BGR2HSV)
        red = ((hsv[..., 0] <= 8) | (hsv[..., 0] >= 172)) & (hsv[..., 1] >= 150) & (
            hsv[..., 2] >= 150
        )
        return float(red.mean()) >= GUILD_MARK_MIN_RED_SHARE

    def _guild_mark_stays(self) -> bool:
        """True while home's guild entry still shows the 「!」 (or is not seen)."""
        end_at = monotonic() + GUILD_MARK_CLEAR_SECONDS
        while True:
            marked = self._guild_entry_marked(self.capture_frame())
            if marked is False:
                return False
            if monotonic() >= end_at:
                if marked is None:
                    self.log_info("公会签到：回到主页后未识别出公会图标，无法确认签到。")
                return True
            self.sleep(0.5)

    def _visit_guild(self, linger: bool) -> bool:
        """Enter the guild page from home and come back.

        ``linger``: the entry was marked, so the sign-in panel is waited for
        briefly when the page shows first."""
        self._status_set("公会判断", "已识别入口，进入公会")
        self._sleep_after_recognition()
        seen = [None, ""]

        def on_guild_page():
            seen[:] = self._wait_guild_page(0.0)
            return seen[0]

        presses = []

        def press_entry():
            if presses:  # a re-press, held longer: a short click can be lost
                x, y = GUILD_SIGN_IN_ENTRY_REFERENCE_POINT
                self.operate_click(  # 不用确认：press_and_confirm 看公会页面
                    x / REFERENCE_WIDTH,
                    y / REFERENCE_HEIGHT,
                    down_time=GUILD_ENTRY_LONG_PRESS_SECONDS,
                    after_sleep=0.5,
                )
            else:
                self._click_reference(
                    *GUILD_SIGN_IN_ENTRY_REFERENCE_POINT, after_sleep=0.5
                )  # 不用确认：同上
            presses.append(1)

        # A click the game swallowed leaves home up: only then press again.
        entered = self.press_and_confirm(
            "公会签到：公会入口",
            press_entry,
            on_guild_page,
            still_before=self._home_still_showing,
            timeout=GUILD_ENTRY_RETRY_SECONDS,
            retries=GUILD_ENTRY_RETRIES,
        )
        # Entering the guild page is the sign-in (user, 2026-09-27); the
        # 签到成功 toast only shows on the day's first visit, so waiting for it
        # cost ~15 s on every later run.  The page's fixed UI is the proof.
        state, text = seen if entered else self._wait_guild_page(
            float(self.config.get("loading 出现等待秒数", 6.0))
            + float(self.config.get("公会签到成功等待秒数", 8.0)),
            load=True,
        )
        self.info_set("公会签到 OCR", text or "-")
        self._status_set("公会签到成功", "是" if state else "否")
        if state is None:
            self.log_info(
                f"公会签到：公会入口按了{len(presses)}次都没看到公会页面"
                "（游戏没反应或可能未加入公会），未签到。"
            )
            return self._step_failed(f"公会入口按了{len(presses)}次都没进入公会页面")
        if state == "toast":
            self.log_info("公会签到：检测到签到成功提示。")
            self._sleep_after_recognition()
            self._click_reference(  # 不用确认：关签到提示，下面回主页会再确认
                *GUILD_SIGN_IN_SUCCESS_ACKNOWLEDGE_REFERENCE_POINT, after_sleep=0.5
            )
        elif linger and self._wait_guild_toast(GUILD_TOAST_LINGER_SECONDS):
            self.log_info("公会签到：进入公会页面后出现签到成功提示。")
        else:
            self.log_info("公会签到：已进入公会页面（今日签到提示已出现过或未弹出）。")
        # Entering the guild page is the sign-in: a popup over home on the
        # way back does not undo it.
        if not self._return_home_from_guild():
            return self._home_after_done("公会签到")
        return True

    def _wait_guild_toast(self, timeout: float) -> bool:
        """Wait on the guild page for the sign-in panel; tap it away when shown."""
        if not wait_for(
            lambda: self._wait_guild_page(0.0)[0] == "toast", timeout, sleep=self.sleep, poll=0.5
        ):
            return False
        self._sleep_after_recognition()
        self._click_reference(  # 不用确认：之后返回主页并看公会图标的「!」
            *GUILD_SIGN_IN_SUCCESS_ACKNOWLEDGE_REFERENCE_POINT, after_sleep=0.5
        )
        return True

    def _wait_guild_page(self, timeout: float, load: bool = False) -> tuple[str | None, str]:
        """"toast" (签到成功 shown), "page" (guild page UI) or None.

        The sign-in words count only over the guild page itself: event login
        popups use the same words (player 2026-10-21, many popups on entry:
        the step said done and the guild was never entered).  Such a popup
        is tapped away on a blank spot.

        ``load``: the page comes after the guild loading screen (load_wait)."""
        end_at = monotonic() + timeout
        wait = load_wait(monotonic(), timeout, before=scene_at_press(self)) if load else None
        text = ""
        while True:
            frame = self.capture_frame()
            text = self._ocr_text(frame, name="公会页面")
            page_hits = self._keyword_match_count(text, GUILD_PAGE_KEYWORDS)
            toast = self._keyword_match_count(text, GUILD_SUCCESS_KEYWORDS) >= 1
            if toast and page_hits >= 1:
                return "toast", text
            if page_hits >= 2:
                return "page", text
            if toast:
                self._tap_away_popup()  # 不用确认：循环里弹窗还在会再点（同处 2 秒内不重点）
            if wait is not None:
                if wait.over(frame, monotonic(), loading=is_loading_dark(frame)):
                    return None, text
            elif monotonic() >= end_at:
                return None, text
            self.sleep(0.5)

    def _tap_away_popup(self) -> None:
        """Tap the blank spot under a popup that is not the guild page."""
        now = monotonic()
        last = getattr(self, "_popup_tapped_at", None)
        if last is not None and now - last < GUILD_POPUP_TAP_SECONDS:
            return
        self._popup_tapped_at = now
        # A popup the shared closer knows first (live 2K 2026-10-22: the
        # 公告 list over 主页 carries 签到 words; the blank spot is outside it
        # and the run stood still until stopped).
        if self.close_known_popup("公会签到", info_only=True):
            return
        self.log_info("公会签到：看到「签到成功」类文字但不是公会页面（别的弹窗），点空白处关掉。")
        self.operate_click(  # 不用确认：调用方接着看公会页面或主页
            *HOME_ANNOUNCEMENT_CLEAR_RELATIVE_POINT, after_sleep=0.5
        )

    def _return_home_from_guild(self) -> bool:
        """Leave the guild page with bounded back-click retries.

        返回键点击可能被切页动画吞掉（BUG-20260901-02：单击定胜负让游戏
        滞留公会页面，本批与后续批次的公会任务全部失败）；主页确认失败且
        全帧 OCR 仍能读到公会页面关键字时才补点返回键，最多 4 次。

        桌面分身 1080p 2026-10-18: the first two presses right after the
        sign-in were both swallowed and each waited 4 s for home (11 s in
        all).  Home shows within 2 s once a press works, so the look after
        a press is 2 s; the last press keeps the 4 s look.
        """
        home_ok = False
        for attempt in range(1, GUILD_BACK_ATTEMPTS + 1):
            self._click_reference(
                *BACK_BUTTON_REFERENCE_POINT, after_sleep=1.0
            )  # 不用确认：循环里没回主页再按（最多 4 次）
            last = attempt >= GUILD_BACK_ATTEMPTS
            look = GUILD_BACK_LAST_LOOK_SECONDS if last else GUILD_BACK_LOOK_SECONDS
            if self._wait_for_home_confirmation("公会签到返回主页", timeout=look):
                home_ok = True
                break
            if last:
                break
            text = self._ocr_text(self.capture_frame(), name="公会签到返回页面")
            if self._keyword_match_count(text, GUILD_PAGE_KEYWORDS) < 1:
                # Off the guild page but home not confirmed: an event popup
                # dims home (2K 桌面分身 2026-10-16: 万圣节每日钻石通行证 7-day
                # login popup covered the left column; the sign-in itself
                # had worked).  Tap the blank spot once, as for the login
                # notices, and look again.
                if not self.close_known_popup("公会签到返回主页", info_only=True):
                    self.log_info("公会签到：已离开公会页面，但主页被弹窗挡住，点空白处关掉再确认。")
                    self.operate_click(  # 不用确认：下一行看主页
                        *HOME_ANNOUNCEMENT_CLEAR_RELATIVE_POINT, after_sleep=1.0
                    )
                home_ok = self._wait_for_home_confirmation("公会签到返回主页", timeout=4.0)
                break
            self.log_info(
                f"公会签到：第{attempt}次返回未生效（仍在公会页面），补点返回键。"
            )
        self._status_set("公会签到返回主页结果", "通过" if home_ok else "失败")
        return home_ok

    def _home_still_showing(self, looks: int = 2) -> bool:
        """Home on ``looks`` frames in a row, read only (never clicks)."""
        for look in range(looks):
            if look:
                self.sleep(0.35)
            if not self._home_confirmation_signals(self.capture_frame(), "入口重试 抽抽乐")[0]:
                return False
        return True
