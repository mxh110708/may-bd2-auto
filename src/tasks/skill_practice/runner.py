"""Pure-vision execution loop for talent skill practice."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from src.tasks.map_trade.action_icons import ACTION_SLOT_CENTERS_REFERENCE, selected_skill_group
from src.tasks.map_trade.collector_constants import (
    SKILL_GROUP_RELATIVE_POINTS,
    SKILL_GROUP_SWITCH_SETTLE_SECONDS,
)
from src.tasks.map_trade.models import NavigationResult, ScreenState
from src.tasks.map_trade.navigator_trade import (
    BARGAIN_LEGEND_MESSAGE,
    BARGAIN_PAID_MESSAGE,
    BARGAIN_PILLS_MESSAGE,
    BARGAIN_UPGRADE_MESSAGE,
    NO_BARGAIN_TALENT_MESSAGE,
)
from src.tasks.skill_practice.detector import (
    PANEL_RELATIVE_ROI,
    TALENT_PANEL_BUTTON_RELATIVE,
    detect_field_skill_slots,
    find_upgrade_button,
    inspect_upgrade_dialog,
    measure_slot_brightness,
    read_practice_feedback,
    read_slot_countdown,
)
from src.tasks.skill_practice.models import (
    BARGAIN_SKILL_KEY,
    CUSTOM_COUNT_MODE,
    MAX_LEVEL_MODE,
    MAX_LEVEL_SAFETY_CAP,
    PRACTICE_SKILLS_BY_KEY,
    SAFE_CHAPTERS,
    PracticeProgress,
    clamp_interval,
)
from src.utils.stop_exc import reraise_if_stopping

SKILL_GROUPS = (1, 2, 3)
RETRY_PAUSE_SECONDS = 1.0
BRIGHTNESS_DROP_CONFIRM = 0.12
MAX_CONSECUTIVE_SKILL_MISSES = 2
BARGAIN_ROUND_TRIES = 2
SAFETY_CAP_REASON = f"达到 {MAX_LEVEL_SAFETY_CAP} 次安全上限，未识别到练习目标"


@dataclass(frozen=True)
class LocatedFieldSkill:
    skill_key: str
    group: int
    slot: str
    center_relative: tuple[float, float]


class SkillPracticeRunner:
    """Runs field talent practice (Ch1<->Ch2 same-map batching) and bargain loop."""

    def __init__(
        self,
        task,
        vision,
        navigator,
        plan: dict[str, int] | None = None,
        *,
        mode: str | None = None,
        selected_skills: Sequence[str] | None = None,
        interval: float = 1.2,
        auto_use_book: bool = False,
    ):
        self.task = task
        self.vision = vision
        self.navigator = navigator
        self.interval = clamp_interval(interval)
        self.auto_use_book = bool(auto_use_book)
        # Count-only callers predate the mode option.
        if mode is None:
            mode = (
                CUSTOM_COUNT_MODE
                if plan is not None and selected_skills is None
                else MAX_LEVEL_MODE
            )
        self.max_level = mode == MAX_LEVEL_MODE
        if self.max_level:
            targets = {
                PRACTICE_SKILLS_BY_KEY[key].key: 0
                for key in selected_skills or ()
                if key in PRACTICE_SKILLS_BY_KEY
            }
        else:
            targets = {
                key: count for key, count in (plan or {}).items()
                if key in PRACTICE_SKILLS_BY_KEY and count > 0
            }
        self.progress = PracticeProgress(targets, mode=mode)
        self._last_upgrade_feedback = ""

    def run(self) -> tuple[bool, str]:
        if not self.progress.targets:
            message = (
                "未选择练习技能"
                if self.max_level
                else "未设置任何练习次数，请先选择技能并设定目标次数"
            )
            return False, message

        mode = "满级目标" if self.max_level else "自定义次数"
        selected = "、".join(
            PRACTICE_SKILLS_BY_KEY[key].label if self.max_level
            else f"{PRACTICE_SKILLS_BY_KEY[key].label} × {count}"
            for key, count in self.progress.targets.items()
        )
        self.task.log_info(f"天赋技能练习开始 · {mode} · {selected}")
        self._publish_progress()
        field_keys = [key for key in self.progress.targets if key != BARGAIN_SKILL_KEY]

        field_ok = True
        field_message = ""
        if field_keys:
            field_ok, field_message = self._run_field_skills(field_keys)
            if self.progress.stop_reason and "付费" in self.progress.stop_reason:
                self.task.log_info(f"天赋技能练习结束：{self.progress.stop_reason}")
                return False, self.progress.stop_reason

        bargain_ok = True
        bargain_message = ""
        if self.progress.remaining(BARGAIN_SKILL_KEY) > 0 and not any(
            word in self.progress.stop_reason for word in ("不足", "购买")
        ):
            bargain_ok, bargain_message = self._run_bargain()
            result = bargain_message or "已达目标"
            self.task.log_info(
                f"砍价结束 · 成功 {self.progress.done[BARGAIN_SKILL_KEY]} 次 · {result}"
            )

        self._publish_progress()
        summary = self.progress.summary_text()
        self.task.log_info(f"天赋技能练习结束：{summary}")
        if field_ok and bargain_ok:
            return True, summary
        reasons = [msg for msg in (field_message, bargain_message) if msg]
        detail = "；".join(reasons)
        return False, f"{summary}（{detail}）" if detail else summary

    def _run_field_skills(self, field_keys: list[str]) -> tuple[bool, str]:
        chapter_index = 0
        current_chapter = SAFE_CHAPTERS[chapter_index]
        self.task.info_set("当前阶段", "进入第 1 章安全区")
        self.task.log_info("天赋技能练习：进入第 1 章安全区。")
        entered = self._enter_safe_chapter(current_chapter)
        if not entered.success:
            reason = f"进入第 1 章失败：{entered.message}"
            self.progress.stop_reason = reason
            return False, reason

        located = self._locate_field_skills(field_keys)
        for key in field_keys:
            if key not in located:
                label = PRACTICE_SKILLS_BY_KEY[key].label
                note = "未在快捷技能栏第 1–3 组找到"
                self.progress.skipped[key] = note
                self.task.log_warning(
                    f"天赋技能练习：未在快捷技能栏第 1–3 组找到「{label}」，已跳过。"
                )

        if not located:
            reason = "未在快捷技能栏第 1–3 组找到任何已勾选的野外技能，请先将技能拖入技能栏"
            self.progress.stop_reason = reason
            return False, reason

        consecutive_misses: dict[str, int] = {key: 0 for key in located}
        while self.progress.has_remaining_field():
            chapter_label = "第 1 章" if current_chapter == "Q_sp1" else "第 2 章"
            active_skills = [
                located[key]
                for key in field_keys
                if key in located
                and key not in self.progress.skipped
                and self.progress.remaining(key) > 0
            ]
            if not active_skills:
                break

            # Sort by currently selected group first, then group number to minimize switches.
            current_group = selected_skill_group(self._frame())
            active_skills.sort(
                key=lambda item: (0 if item.group == current_group else 1, item.group, item.slot)
            )

            for item in active_skills:
                key = item.skill_key
                label = PRACTICE_SKILLS_BY_KEY[key].label
                self.task.info_set(
                    "当前阶段",
                    f"{chapter_label}：施放「{label}」({self.progress.round_text(key)})",
                )
                if not self._ensure_skill_group(item.group):
                    note = f"无法切换到技能栏第 {item.group} 组"
                    self.progress.skipped[item.skill_key] = note
                    self.task.log_warning(f"天赋技能练习：{note}，跳过「{label}」。")
                    continue

                self._note_attempt(key)
                outcome, detail = self._cast_field_skill(item)
                if outcome == "paid_blocked":
                    self._press_escape()
                    reason = f"检测到付费或购买提示（{detail}），已拒绝并立即停止"
                    self.progress.stop_reason = reason
                    return False, reason
                if outcome == "out_of_pills":
                    self._press_escape()
                    reason = "天赋特效药不足，已自动停止（不会自动购买）"
                    self.progress.stop_reason = reason
                    return False, reason
                if outcome in ("max_rank", "upgrade_prompt"):
                    rank = "已达满级" if outcome == "max_rank" else "天赋经验已满"
                    self.task.log_info(f"天赋技能练习：「{label}」{rank}。")
                reached_goal = outcome == "max_rank" or (
                    outcome == "upgrade_prompt" and not self.auto_use_book
                )
                if self.max_level and reached_goal:
                    self._complete(key, max_rank=outcome == "max_rank")
                elif outcome == "upgrade_prompt":
                    if self.auto_use_book:
                        up_ok, up_reason = self._try_auto_upgrade_field_skill(label)
                        if up_ok:
                            if self.max_level and self._last_upgrade_feedback == "max_rank":
                                self._complete(key, max_rank=True)
                            consecutive_misses[key] = 0
                        elif up_reason and any(
                            word in up_reason for word in ("不足", "购买", "付费")
                        ):
                            self.progress.stop_reason = up_reason
                            return False, up_reason
                        else:
                            self.progress.skipped[key] = up_reason or "天赋经验已满，未能自动升星"
                            self.task.log_warning(f"天赋技能练习：「{label}」{self.progress.skipped[key]}，已跳过。")
                    else:
                        self.progress.skipped[key] = "天赋经验已满，需先升星（未开启自动吃天赋书）"
                        self.task.log_warning(f"天赋技能练习：「{label}」经验已满，未开启自动吃天赋书，已跳过。")
                elif outcome == "cast":
                    round_text = self.progress.round_text(key)
                    self.progress.record_cast(key)
                    self.task.log_info(
                        f"天赋技能练习：「{label}」施放成功（"
                        f"{round_text}，{detail or '已确认生效'}）。"
                    )
                    consecutive_misses[key] = 0
                else:
                    consecutive_misses[item.skill_key] += 1
                    if consecutive_misses[item.skill_key] >= MAX_CONSECUTIVE_SKILL_MISSES:
                        note = detail or "施放无响应或当前不可用"
                        self.progress.skipped[item.skill_key] = note
                        self.task.log_warning(f"天赋技能练习：「{label}」连续未生效（{note}），已停止该项。")
                self._check_safety_cap(key)
                self._publish_progress()

            if not self.progress.has_remaining_field():
                break

            chapter_index = 1 - chapter_index
            current_chapter = SAFE_CHAPTERS[chapter_index]
            next_label = "第 1 章" if current_chapter == "Q_sp1" else "第 2 章"
            self.task.info_set("当前阶段", f"切图至{next_label}安全区以重置技能状态")
            self.task.log_info(f"天赋技能练习：切换至{next_label}安全区，刷新技能冷却。")
            switched = self._enter_safe_chapter(current_chapter)
            if not switched.success:
                reason = f"切换至{next_label}失败：{switched.message}"
                self.progress.stop_reason = reason
                return False, reason
            self.progress.chapter_switches += 1
            pending = [
                key
                for key in field_keys
                if self.progress.remaining(key) > 0 and key not in self.progress.skipped
            ]
            located = self._locate_field_skills(pending)
            for key in pending:
                if key not in located:
                    self.progress.skipped[key] = "切图后未在快捷技能栏找到"
            self._publish_progress()

        if (
            not any(self.progress.done[key] or key in self.progress.completed for key in field_keys)
            and not self.max_level
        ):
            return False, "未能成功施放任何野外技能"
        if self.progress.skipped:
            skipped_text = "、".join(
                f"{PRACTICE_SKILLS_BY_KEY[k].label}（{r}）"
                for k, r in self.progress.skipped.items()
                if k in field_keys
            )
            return False, f"部分技能未完成：{skipped_text}"
        return True, ""

    def _enter_safe_chapter(self, chapter: str) -> NavigationResult:
        ensure_window = getattr(self.task, "ensure_practice_window", None)
        if callable(ensure_window) and not ensure_window():
            return NavigationResult(False, ScreenState.UNKNOWN, "无法切换到游戏窗口")
        return self.navigator.select_card(chapter)

    def _note_attempt(self, key: str) -> None:
        if self.max_level:
            self.progress.attempts[key] = self.progress.attempts.get(key, 0) + 1

    def _check_safety_cap(self, key: str) -> None:
        if (
            self.max_level and self.progress.attempts[key] >= MAX_LEVEL_SAFETY_CAP
            and key not in self.progress.completed
        ):
            self.progress.skipped.setdefault(key, SAFETY_CAP_REASON)

    def _complete(self, key: str, *, max_rank: bool = False) -> None:
        self.progress.completed.add(key)
        if max_rank:
            self.progress.max_rank.add(key)

    def _locate_field_skills(self, field_keys: list[str]) -> dict[str, LocatedFieldSkill]:
        wanted = set(field_keys)
        located: dict[str, LocatedFieldSkill] = {}
        frame = self._frame()
        current_group = selected_skill_group(frame)
        scan_order = list(SKILL_GROUPS)
        if current_group in scan_order:
            scan_order.remove(current_group)
            scan_order.insert(0, current_group)

        for group in scan_order:
            remaining = wanted - set(located)
            if not remaining:
                break
            if group != current_group:
                if not self._ensure_skill_group(group):
                    self.task.log_info(f"天赋技能练习：快捷技能栏第 {group} 组切换未确认。")
                    continue
                current_group = group
                frame = self._frame()
            hits = detect_field_skill_slots(frame, remaining, vision=self.vision)
            for key, hit in hits.items():
                located[key] = LocatedFieldSkill(key, group, hit.slot, hit.center_relative)
            labels = "、".join(
                f"「{PRACTICE_SKILLS_BY_KEY[key].label}」槽位 "
                f"{tuple(ACTION_SLOT_CENTERS_REFERENCE).index(hit.slot) + 1}"
                for key, hit in hits.items()
            )
            self.task.log_info(
                f"天赋技能练习：快捷技能栏第 {group} 组 · {labels or '未找到待练技能'}。"
            )
        return located

    def _ensure_skill_group(self, group: int) -> bool:
        if group not in SKILL_GROUP_RELATIVE_POINTS:
            return False
        current = selected_skill_group(self._frame())
        if current == group:
            return True
        rx, ry = SKILL_GROUP_RELATIVE_POINTS[group]
        for _ in range(2):
            self.task.click_relative(rx, ry)  # 不用确认：下方核对天赋组是否切换成功
            self.task.sleep(SKILL_GROUP_SWITCH_SETTLE_SECONDS)
            if selected_skill_group(self._frame()) == group:
                return True
        return selected_skill_group(self._frame()) == group

    def _cast_field_skill(self, item: LocatedFieldSkill) -> tuple[str, str]:
        rx, ry = item.center_relative
        for attempt in range(1 if self.max_level else 2):
            before = self._frame()
            if before is None:
                return "miss", "未能读取技能栏画面"
            before_brightness = measure_slot_brightness(before, item.slot)
            self.task.click_relative(rx, ry)  # 不用确认：下方检查反馈和技能栏变化
            self.task.sleep(self.interval)
            after = self._frame()
            if after is None:
                return "miss", "未能读取技能施放后的游戏画面"
            feedback = read_practice_feedback(self.task, after, include_dialog=True)
            if feedback.kind == "paid_blocked":
                return "paid_blocked", feedback.text
            if feedback.kind == "out_of_pills":
                return "out_of_pills", feedback.text
            if feedback.kind == "upgrade_prompt":
                return "upgrade_prompt", feedback.text
            if self.max_level and feedback.kind == "max_rank":
                return "max_rank", feedback.text
            after_brightness = measure_slot_brightness(after, item.slot)
            dimmed = before_brightness > 0.78 >= after_brightness or (
                before_brightness - after_brightness >= BRIGHTNESS_DROP_CONFIRM
            )
            if dimmed:
                return "cast", "图标变暗，已确认冷却"
            if feedback.kind == "activated":
                return "cast", "已识别施放反馈，未读到冷却倒计时"
            if feedback.kind == "unusable":
                return "miss", feedback.text
            if not feedback.kind:
                before_cd = read_slot_countdown(self.task, before, item.slot)
                after_cd = read_slot_countdown(self.task, after, item.slot)
                if after_cd is not None and after_cd > (before_cd or 0):
                    return "cast", f"倒计时 {after_cd}s"
            if not self.max_level and attempt == 0:
                self.task.sleep(RETRY_PAUSE_SECONDS)
        return "miss", ""

    def _run_bargain(self) -> tuple[bool, str]:
        key = BARGAIN_SKILL_KEY
        in_menu = False
        tries = 0
        # The navigator already applies the practice guard when stopping at 传说.
        guard = {} if self.max_level else {"guard_practice": True}
        while self.progress.remaining(key) > 0:
            round_no = self.progress.done[key] + 1
            round_text = self.progress.round_text(key)
            tries += 1
            self._note_attempt(key)
            if in_menu:
                self.task.info_set("当前阶段", f"砍价 ({round_text})：在商人菜单砍价")
                entered = self.navigator.bargain_in_menu(
                    refuse_paid=True, stop_at_legend=self.max_level, **guard
                )
            else:
                self.task.info_set("当前阶段", f"砍价 ({round_text})：前往第 1 章商人并砍价")
                self.task.log_info(f"砍价（{round_text}）：前往第 1 章商人。")
                entered = self.navigator.enter_q_sp6_buy_flow(
                    bargain=True, refuse_paid=True, stop_at_legend=self.max_level, **guard,
                )
            if not entered.success and entered.message == NO_BARGAIN_TALENT_MESSAGE:
                # 导航已关闭商人菜单，不能再按一次返回。
                self.progress.stop_reason = entered.message
                return False, entered.message
            if not entered.success and entered.message == BARGAIN_PAID_MESSAGE:
                self._press_escape()
                reason = f"第 {round_no} 次砍价触发付费保护：{entered.message}"
                self.progress.stop_reason = reason
                return False, reason
            if not entered.success and entered.message == BARGAIN_PILLS_MESSAGE:
                self._press_escape()
                self.progress.stop_reason = entered.message
                return False, entered.message
            failed = ""
            if self.max_level and not entered.success and entered.message == BARGAIN_LEGEND_MESSAGE:
                self.task.log_info("砍价已达传说等级。")
                self._complete(key, max_rank=True)
                return True, ""
            if not entered.success and entered.message == BARGAIN_UPGRADE_MESSAGE:
                self.task.log_info("砍价天赋经验已满。")
                if self.auto_use_book:
                    up_ok, up_reason = self._try_auto_upgrade_bargain()
                    if up_ok:
                        if self.max_level and self._last_upgrade_feedback == "max_rank":
                            self._complete(key, max_rank=True)
                            return True, ""
                        in_menu = self._back_to_bargain_menu()
                        tries = 0
                        continue
                    reason = up_reason or "砍价升星未成功，已停止（绝不自动购买）"
                    self.task.log_info(f"砍价升星已跳过：{reason}")
                    self.progress.stop_reason = reason
                    return False, reason
                if self.max_level:
                    self._complete(key)
                    return True, ""
                failed = "游戏提示需先升星才能继续砍价（可开启「自动使用背包天赋书升星」）"
            elif not entered.success:
                failed = entered.message
            elif entered.state != ScreenState.SHOP:
                failed = f"砍价后未进入商店页（{entered.state.value}）"
            if failed:
                if tries >= BARGAIN_ROUND_TRIES:
                    reason = f"第 {round_no} 次砍价失败：{failed}"
                    self.progress.stop_reason = reason
                    return False, reason
                in_menu = self._back_to_bargain_menu()
                continue

            self.task.info_set("当前阶段", f"砍价 ({round_text})：关闭商店")
            closed = self.navigator.close_discount_shop_to_menu()
            self.progress.record_cast(key)
            self.task.log_info(f"砍价（{round_text}）成功，已进入折扣商店。")
            self._publish_progress()
            tries = 0
            if closed.success:
                in_menu = True
                continue
            in_menu = self._back_to_bargain_menu()
            if not in_menu and closed.state == ScreenState.SHOP:
                reason = f"第 {round_no} 次关闭商店失败：{closed.message}"
                self.progress.stop_reason = reason
                return False, reason
        self._check_safety_cap(key)
        if key in self.progress.skipped:
            return False, self.progress.skipped[key]
        return True, ""

    def _confirm_upgrade_dialog(self, label: str) -> tuple[bool, str]:
        self._last_upgrade_feedback = ""
        self.task.sleep(0.8)
        status, point, text = inspect_upgrade_dialog(self.task, self._frame())
        if status == "blocked":
            self._press_escape()
            return (
                False,
                f"「{label}」背包内天赋书不足或出现购买提示（{text}），已取消升星（绝不自动购买）",
            )
        if status != "safe_confirm" or point is None:
            self.task.log_info(f"天赋技能练习：「{label}」未找到可安全使用的背包天赋书，跳过升星。")
            self._press_escape()
            return False, f"未识别到「{label}」的安全升星确认弹窗"
        self.task.click_relative(
            point[0], point[1]
        )  # 不用确认：提交背包天赋书只点击一次，避免重复消耗
        self.task.sleep(1.0)
        feedback = read_practice_feedback(self.task, self._frame(), include_dialog=True)
        self._last_upgrade_feedback = feedback.kind
        if feedback.kind in ("paid_blocked", "out_of_pills"):
            self._press_escape()
            return False, f"「{label}」升星后出现购买或道具不足提示（{feedback.text}），已停止"
        # Dismiss any completion/rank-up banner safely.
        self._press_escape()
        self.task.sleep(0.4)
        self.progress.books_used += 1
        self.task.log_info(
            f"天赋技能练习：已使用背包天赋书为「{label}」升星"
            f"（累计 {self.progress.books_used} 次）。"
        )
        return True, ""

    def _try_auto_upgrade_bargain(self) -> tuple[bool, str]:
        self.task.info_set("当前阶段", "砍价经验已满，尝试使用背包天赋书升星")
        button = find_upgrade_button(self.task, self._frame(), PANEL_RELATIVE_ROI)
        if button is None:
            self._back_to_bargain_menu()
            self.task.sleep(0.6)
            button = find_upgrade_button(self.task, self._frame(), PANEL_RELATIVE_ROI)
        if button is None:
            return False, "未在商人天赋栏识别到「升星」按钮"
        self.task.click_relative(button[0], button[1])  # 不用确认：下一步检查升星确认弹窗
        return self._confirm_upgrade_dialog("砍价")

    def _try_auto_upgrade_field_skill(self, label: str) -> tuple[bool, str]:
        self.task.info_set("当前阶段", f"「{label}」经验已满，尝试使用背包天赋书升星")
        button = find_upgrade_button(self.task, self._frame(), PANEL_RELATIVE_ROI)
        opened_panel = False
        if button is None:
            self.task.log_info(f"天赋技能练习：打开天赋页查找「{label}」的升星入口。")
            self.task.click_relative(
                *TALENT_PANEL_BUTTON_RELATIVE
            )  # 不用确认：下方在面板内识别升星按钮
            self.task.sleep(0.8)
            opened_panel = True
            button = find_upgrade_button(self.task, self._frame(), (0.05, 0.15, 0.95, 0.95))
        if button is None:
            if opened_panel:
                self._press_escape()
            return False, f"未在天赋界面识别到「{label}」的升星按钮"
        self.task.click_relative(button[0], button[1])  # 不用确认：下一步检查升星确认弹窗
        ok, reason = self._confirm_upgrade_dialog(label)
        if opened_panel:
            self._press_escape()
            self.task.sleep(0.3)
        return ok, reason

    def _back_to_bargain_menu(self) -> bool:
        back = getattr(self.navigator, "back_to_bargain_menu", None)
        if not callable(back):
            return False
        try:
            return bool(back())
        except Exception:
            reraise_if_stopping()
            return False

    def _press_escape(self) -> None:
        tap_escape = getattr(self.task, "tap_escape", None)
        if callable(tap_escape):
            try:
                tap_escape(after_sleep=0.0)
            except Exception:
                reraise_if_stopping()

    def _frame(self):
        next_frame = getattr(self.task, "next_frame", None)
        if callable(next_frame):
            return next_frame()
        return getattr(self.task, "frame", None)

    def _publish_progress(self) -> None:
        self.task.info_set("技能进度", self.progress.summary_text())
        self.task.info_set("切图次数", str(self.progress.chapter_switches))
