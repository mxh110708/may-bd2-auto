"""Pure-vision execution loop for talent skill practice."""

from __future__ import annotations

from dataclasses import dataclass

from ok.task.exceptions import FinishedException, TaskDisabledException

from src.tasks.map_trade.action_icons import selected_skill_group
from src.tasks.map_trade.collector_constants import (
    SKILL_GROUP_RELATIVE_POINTS,
    SKILL_GROUP_SWITCH_SETTLE_SECONDS,
)
from src.tasks.map_trade.models import ScreenState
from src.tasks.map_trade.navigator_trade import BARGAIN_PAID_MESSAGE, BARGAIN_UPGRADE_MESSAGE
from src.tasks.skill_practice.detector import (
    PANEL_RELATIVE_ROI,
    TALENT_PANEL_BUTTON_RELATIVE,
    detect_field_skill_slots,
    find_upgrade_button,
    inspect_upgrade_dialog,
    measure_slot_brightness,
    read_practice_feedback,
)
from src.tasks.skill_practice.models import (
    BARGAIN_SKILL_KEY,
    FIELD_SKILL_KEYS,
    PRACTICE_SKILLS_BY_KEY,
    SAFE_CHAPTERS,
    PracticeProgress,
    clamp_interval,
)

SKILL_GROUPS = (1, 2, 3)
RETRY_PAUSE_SECONDS = 1.0
BRIGHTNESS_DROP_CONFIRM = 0.12
MAX_CONSECUTIVE_SKILL_MISSES = 2
BARGAIN_ROUND_TRIES = 2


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
        plan: dict[str, int],
        *,
        interval: float = 1.2,
        auto_use_book: bool = False,
    ):
        self.task = task
        self.vision = vision
        self.navigator = navigator
        self.interval = clamp_interval(interval)
        self.auto_use_book = bool(auto_use_book)
        self.progress = PracticeProgress(dict(plan))

    def run(self) -> tuple[bool, str]:
        if not self.progress.targets:
            return False, "未设置任何练习次数，请先选择技能并设定目标次数"

        self._publish_progress()
        field_keys = [k for k in FIELD_SKILL_KEYS if k in self.progress.targets]
        bargain_target = self.progress.targets.get(BARGAIN_SKILL_KEY, 0)

        field_ok = True
        field_message = ""
        if field_keys:
            field_ok, field_message = self._run_field_skills(field_keys)
            if self.progress.stop_reason and "付费" in self.progress.stop_reason:
                return False, self.progress.stop_reason

        bargain_ok = True
        bargain_message = ""
        if bargain_target > 0 and not (
            self.progress.stop_reason and "天赋特效药不足" in self.progress.stop_reason
        ):
            bargain_ok, bargain_message = self._run_bargain(bargain_target)

        self._publish_progress()
        summary = self.progress.summary_text()
        if field_ok and bargain_ok:
            return True, summary
        reasons = [msg for msg in (field_message, bargain_message) if msg]
        detail = "；".join(reasons)
        return False, f"{summary}（{detail}）" if detail else summary

    def _run_field_skills(self, field_keys: list[str]) -> tuple[bool, str]:
        chapter_index = 0
        current_chapter = SAFE_CHAPTERS[chapter_index]
        self.task.info_set("当前阶段", "进入第 1 章安全区")
        entered = self.navigator.select_card(current_chapter)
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
                self.task.log_warning(f"技能练习：未在快捷技能栏第 1–3 组找到「{label}」，已跳过。")

        if not located:
            reason = "未在快捷技能栏第 1–3 组找到任何已勾选的野外技能，请先将技能拖入技能栏"
            self.progress.stop_reason = reason
            return False, reason

        consecutive_misses: dict[str, int] = {key: 0 for key in located}
        while self.progress.has_remaining_field():
            chapter_label = "第 1 章" if current_chapter == "chapter1" else "第 2 章"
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
                label = PRACTICE_SKILLS_BY_KEY[item.skill_key].label
                done_now = self.progress.done[item.skill_key]
                target = self.progress.targets[item.skill_key]
                self.task.info_set(
                    "当前阶段",
                    f"{chapter_label}：施放「{label}」({done_now + 1}/{target})",
                )
                if not self._ensure_skill_group(item.group):
                    note = f"无法切换到技能栏第 {item.group} 组"
                    self.progress.skipped[item.skill_key] = note
                    self.task.log_warning(f"技能练习：{note}，跳过「{label}」。")
                    continue

                outcome, detail = self._cast_field_skill(item)
                if outcome == "paid_blocked":
                    self._press_escape()
                    reason = f"检测到付费或购买提示（{detail}），已拒绝并立即停止"
                    self.progress.stop_reason = reason
                    return False, reason
                if outcome == "out_of_pills":
                    reason = "天赋特效药不足，已自动停止（不会自动购买）"
                    self.progress.stop_reason = reason
                    return False, reason
                if outcome == "upgrade_prompt":
                    if self.auto_use_book:
                        up_ok, up_reason = self._try_auto_upgrade_field_skill(label)
                        if up_ok:
                            self._publish_progress()
                            continue
                        if up_reason and ("不足" in up_reason or "购买" in up_reason or "付费" in up_reason):
                            self.progress.stop_reason = up_reason
                            return False, up_reason
                        self.progress.skipped[item.skill_key] = up_reason or "天赋经验已满，未能自动升星"
                        self.task.log_warning(f"技能练习：「{label}」{self.progress.skipped[item.skill_key]}，已跳过。")
                        self._publish_progress()
                        continue
                    self.progress.skipped[item.skill_key] = "天赋经验已满，需先升星（未开启自动吃天赋书）"
                    self.task.log_warning(f"技能练习：「{label}」经验已满，未开启自动吃天赋书，已跳过。")
                    self._publish_progress()
                    continue
                if outcome == "cast":
                    self.progress.done[item.skill_key] += 1
                    consecutive_misses[item.skill_key] = 0
                    self._publish_progress()
                else:
                    consecutive_misses[item.skill_key] += 1
                    if consecutive_misses[item.skill_key] >= MAX_CONSECUTIVE_SKILL_MISSES:
                        note = detail or "施放无响应或当前不可用"
                        self.progress.skipped[item.skill_key] = note
                        self.task.log_warning(f"技能练习：「{label}」连续未生效（{note}），已停止该项。")
                        self._publish_progress()

            if not self.progress.has_remaining_field():
                break

            chapter_index = 1 - chapter_index
            current_chapter = SAFE_CHAPTERS[chapter_index]
            next_label = "第 1 章" if current_chapter == "chapter1" else "第 2 章"
            self.task.info_set("当前阶段", f"切图至{next_label}安全区以重置技能状态")
            switched = self.navigator.select_card(current_chapter)
            if not switched.success:
                reason = f"切换至{next_label}失败：{switched.message}"
                self.progress.stop_reason = reason
                return False, reason
            self.progress.chapter_switches += 1
            self._publish_progress()

        if field_keys and all(self.progress.done.get(key, 0) == 0 for key in field_keys):
            return False, "未能成功施放任何野外技能"
        if self.progress.skipped:
            skipped_text = "、".join(
                f"{PRACTICE_SKILLS_BY_KEY[k].label}（{r}）"
                for k, r in self.progress.skipped.items()
                if k in field_keys
            )
            return False, f"部分技能未完成：{skipped_text}"
        return True, ""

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
                    continue
                current_group = group
                frame = self._frame()
            hits = detect_field_skill_slots(frame, remaining, vision=self.vision)
            for key, hit in hits.items():
                located[key] = LocatedFieldSkill(key, group, hit.slot, hit.center_relative)
        return located

    def _ensure_skill_group(self, group: int) -> bool:
        if group not in SKILL_GROUP_RELATIVE_POINTS:
            return False
        current = selected_skill_group(self._frame())
        if current == group:
            return True
        rx, ry = SKILL_GROUP_RELATIVE_POINTS[group]
        for _ in range(2):
            self.task.click_relative(rx, ry)
            self.task.sleep(SKILL_GROUP_SWITCH_SETTLE_SECONDS)
            if selected_skill_group(self._frame()) == group:
                return True
        return selected_skill_group(self._frame()) == group

    def _cast_field_skill(self, item: LocatedFieldSkill) -> tuple[str, str]:
        rx, ry = item.center_relative
        for attempt in range(2):
            before = self._frame()
            before_brightness = measure_slot_brightness(before, item.slot)
            self.task.click_relative(rx, ry)
            self.task.sleep(self.interval)
            after = self._frame()
            feedback = read_practice_feedback(self.task, after)
            if feedback.kind == "paid_blocked":
                return "paid_blocked", feedback.text
            if feedback.kind == "out_of_pills":
                return "out_of_pills", feedback.text
            if feedback.kind == "upgrade_prompt":
                return "upgrade_prompt", feedback.text
            after_brightness = measure_slot_brightness(after, item.slot)
            dimmed = after_brightness <= 0.78 or (
                before_brightness - after_brightness >= BRIGHTNESS_DROP_CONFIRM
            )
            if feedback.kind == "activated" or dimmed:
                return "cast", feedback.text
            if feedback.kind == "unusable":
                return "miss", feedback.text
            if attempt == 0:
                self.task.sleep(RETRY_PAUSE_SECONDS)
        return "miss", ""

    def _run_bargain(self, total: int) -> tuple[bool, str]:
        in_menu = False
        round_no = 1
        tries = 0
        while round_no <= total:
            tries += 1
            if in_menu:
                self.task.info_set("当前阶段", f"砍价 ({round_no}/{total})：在商人菜单砍价")
                entered = self.navigator.bargain_in_menu(refuse_paid=True, stop_at_legend=False)
            else:
                self.task.info_set("当前阶段", f"砍价 ({round_no}/{total})：前往第 1 章商人并砍价")
                entered = self.navigator.enter_q_sp6_buy_flow(
                    bargain=True, refuse_paid=True, stop_at_legend=False
                )
            if not entered.success and entered.message == BARGAIN_PAID_MESSAGE:
                reason = f"第 {round_no} 次砍价触发付费保护：{entered.message}"
                self.progress.stop_reason = reason
                return False, reason
            failed = ""
            if not entered.success and entered.message == BARGAIN_UPGRADE_MESSAGE:
                if self.auto_use_book:
                    up_ok, up_reason = self._try_auto_upgrade_bargain()
                    if up_ok:
                        in_menu = self._back_to_bargain_menu()
                        tries = 0
                        continue
                    reason = up_reason or "砍价升星未成功，已停止（绝不自动购买）"
                    self.progress.stop_reason = reason
                    return False, reason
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

            self.task.info_set("当前阶段", f"砍价 ({round_no}/{total})：关闭商店")
            closed = self.navigator.close_discount_shop_to_menu()
            self.progress.done[BARGAIN_SKILL_KEY] = round_no
            self._publish_progress()
            round_no += 1
            tries = 0
            if closed.success:
                in_menu = True
                continue
            in_menu = self._back_to_bargain_menu()
            if not in_menu and closed.state == ScreenState.SHOP:
                reason = f"第 {round_no - 1} 次关闭商店失败：{closed.message}"
                self.progress.stop_reason = reason
                return False, reason
        return True, ""

    def _confirm_upgrade_dialog(self, label: str) -> tuple[bool, str]:
        self.task.sleep(0.8)
        status, point, text = inspect_upgrade_dialog(self.task, self._frame())
        if status == "blocked":
            self._press_escape()
            return False, f"「{label}」背包内天赋书不足或出现购买提示（{text}），已取消升星（绝不自动购买）"
        if status != "safe_confirm" or point is None:
            self._press_escape()
            return False, f"未识别到「{label}」的安全升星确认弹窗"
        self.task.click_relative(point[0], point[1])
        self.task.sleep(1.0)
        # Dismiss any completion/rank-up banner safely.
        self._press_escape()
        self.task.sleep(0.4)
        self.progress.books_used += 1
        self.task.log_info(f"技能练习：已使用背包天赋书为「{label}」升星（累计 {self.progress.books_used} 次）。")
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
        self.task.click_relative(button[0], button[1])
        return self._confirm_upgrade_dialog("砍价")

    def _try_auto_upgrade_field_skill(self, label: str) -> tuple[bool, str]:
        self.task.info_set("当前阶段", f"「{label}」经验已满，尝试使用背包天赋书升星")
        button = find_upgrade_button(self.task, self._frame(), PANEL_RELATIVE_ROI)
        opened_panel = False
        if button is None:
            self.task.click_relative(*TALENT_PANEL_BUTTON_RELATIVE)
            self.task.sleep(0.8)
            opened_panel = True
            button = find_upgrade_button(self.task, self._frame(), (0.05, 0.15, 0.95, 0.95))
        if button is None:
            if opened_panel:
                self._press_escape()
            return False, f"未在天赋界面识别到「{label}」的升星按钮"
        self.task.click_relative(button[0], button[1])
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
        except (TaskDisabledException, FinishedException):
            raise
        except Exception:
            return False

    def _press_escape(self) -> None:
        tap_escape = getattr(self.task, "tap_escape", None)
        if callable(tap_escape):
            try:
                tap_escape(after_sleep=0.0)
            except Exception:
                pass

    def _frame(self):
        next_frame = getattr(self.task, "next_frame", None)
        if callable(next_frame):
            return next_frame()
        return getattr(self.task, "frame", None)

    def _publish_progress(self) -> None:
        self.task.info_set("技能进度", self.progress.summary_text())
        self.task.info_set("切图次数", str(self.progress.chapter_switches))
