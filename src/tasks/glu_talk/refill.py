"""格鲁Talk 相遇次数补充。只允许已授权账号每次用 50 装饰币补充一次。"""

from __future__ import annotations

from collections import ChainMap
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

from ok.task.exceptions import TaskDisabledException

from src.tasks import run_report
from src.tasks.BaseBD2Task import RecognitionConfig
from src.tasks.glu_talk import screen
from src.tasks.run_history import day_start_ts
from src.tasks.task_config import TaskConfig, read_settings
from src.utils import accounts, click_jitter, game_day_login

LABEL = "格鲁Talk"
REFILL_ON_KEY = "用装饰币补充次数"
REFILL_COUNT_KEY = "每日补充上限"
REFILL_OPTIONS = ("1", "2", "3")
REFILL_DEFAULTS = {REFILL_ON_KEY: False, REFILL_COUNT_KEY: REFILL_OPTIONS[-1]}
COIN_PRICE = 50
DIAMOND_PRICE = 100
DIALOG_SECONDS = 4.0
CONTACT_SCROLLS = 12
SETTLE_SECONDS = 1.5
SETTINGS_ERROR = (
    "无法读写当前账号的装饰币设置，原授权可能仍然有效。请停止本机和分身任务，检查配置后重新加载。"
)


def _limit(settings) -> int:
    count = settings.get(REFILL_COUNT_KEY)
    return int(count) if settings.get(REFILL_ON_KEY) is True and count in REFILL_OPTIONS else 0


class _RefillConfig(RecognitionConfig):
    """开关和上限一起校验，避免分身沿用另一进程修改前的授权。"""

    coupled_keys = frozenset(REFILL_DEFAULTS)
    disable_key = REFILL_ON_KEY
    clone_reload_failed = False

    def __setitem__(self, key, value):
        if key in self.coupled_keys and (self.read_only_reason or self.clone_reload_failed):
            return  # 保存失败后不能只改界面中的开关。
        super().__setitem__(key, value)

    def prepare(self, saved, defaults):
        if not _limit(saved):
            saved[REFILL_ON_KEY] = False
        if saved.get(REFILL_COUNT_KEY) not in REFILL_OPTIONS:
            saved[REFILL_COUNT_KEY] = REFILL_OPTIONS[-1]
        return super().prepare(saved, defaults)


class GluTalkConfig(_RefillConfig):
    """账号 1 沿用原文件，其他账号仅将两项消费设置保存在各自的目录内。"""

    def __init__(self, name, default, validator):
        self._shown_account = accounts.current_id()
        self._other = None
        self._failed_accounts = set()
        super().__init__(name, default, validator)

    def account_warning(self):
        if (
            accounts.unreadable()
            or self.read_only_reason
            or self.clone_reload_failed
            or accounts.current_id() in self._failed_accounts
        ):
            return SETTINGS_ERROR
        return ""

    def _for_account(self, account):
        if account == accounts.FIRST_ID:
            return self
        if self._other is None or self._shown_account != account:
            path = accounts.scoped(Path(self.config_file), account)
            self._other = _RefillConfig(str(path.with_suffix("")), REFILL_DEFAULTS, self.validator)
            if self._other.read_only_reason:
                self._failed_accounts.add(account)
        return self._other

    def get(self, key, default=None):
        if key not in self.coupled_keys:
            return super().get(key, default)
        account = accounts.current_id()
        if accounts.unreadable():
            self._shown_account = None
            return REFILL_DEFAULTS[key]
        config = self._for_account(account)
        self._shown_account = account
        return dict.get(config, key, default)

    def __getitem__(self, key):
        if key in self.coupled_keys:
            return self.get(key)
        return super().__getitem__(key)

    def __setitem__(self, key, value):
        if key in self.coupled_keys:
            account = accounts.current_id()
            if self.account_warning() or self._shown_account != account:
                return  # 切号前显示的开关不能授权新账号
            config = self._for_account(account)
            if config is not self:
                config[key] = value
                if config.read_only_reason:
                    self._failed_accounts.add(account)
                return
        super().__setitem__(key, value)


class RefillStopped(Exception):
    """已失去授权或提交结果不明，结束本次任务。"""


@dataclass(frozen=True)
class RefillView:
    """One picture of the dialog, everything on it read."""

    used: int
    limit: int
    number: int
    price: int
    coins: int
    diamonds: int
    button: tuple[int, int]
    excluded: str

    def same_as(self, other: RefillView | None) -> bool:
        return (
            other is not None
            and self.excluded == other.excluded
            and (self.used, self.limit, self.number, self.price, self.coins, self.diamonds)
            == (other.used, other.limit, other.number, other.price, other.coins, other.diamonds)
            and max(abs(a - b) for a, b in zip(self.button, other.button)) <= 4
        )


class RefillMixin:
    _pending_refill = None

    def _start_refills(self) -> None:
        self._refilled = 0
        self._no_times: list[str] = []
        runner = getattr(getattr(self, "_executor", None), "current_task", None)
        run = getattr(runner, "_login_run", None)
        # 一键日常的子任务可以是禁用状态，实际执行和响应停止的是外层任务。
        self._refill_runner = runner
        self._refill_run = run
        self._refill_account = run.account if run else accounts.current_id()
        self._refill_day = day_start_ts()
        self._refill_limit = self._refill_wanted()
        self._expected_used = None
        self._refill_at_event = None

    def _refill_wanted(self) -> int:
        """定时时段或分身内存中的设置不能独立授权消费。"""
        account = accounts.current_id()
        config = self.config.maps[-1] if isinstance(self.config, ChainMap) else self.config
        if (
            accounts.unreadable()
            or getattr(config, "clone_reload_failed", False)
            or getattr(config, "read_only_reason", "")
            or (isinstance(config, GluTalkConfig) and config.account_warning())
        ):
            return 0
        if isinstance(config, TaskConfig):
            try:
                config = read_settings(accounts.scoped(Path(config.config_file), account)) or {}
            except (OSError, ValueError):
                return 0
        return _limit(config)

    def _check_account(self):
        if accounts.unreadable() or self._refill_account != accounts.current_id():
            self.info_set("状态", "格鲁Talk：账号已切换或无法读取，已停止任务。")
            raise TaskDisabledException()
        runner = getattr(getattr(self, "_executor", None), "current_task", None)
        run = getattr(runner, "_login_run", None)
        if (
            runner is not self._refill_runner
            or run is not self._refill_run
            or getattr(runner, "_enabled", True) is False
            or (run is not None and not run.matches())
        ):
            self.info_set("状态", "格鲁Talk：本次任务已停止或已被替换，已取消补充。")
            raise TaskDisabledException()

    def _authorized(self) -> bool:
        wanted = (
            0 < self._refill_limit == self._refill_wanted()
            and self._refill_day == day_start_ts()
            and not game_day_login.on_old_day()
        )
        self._check_account()  # 读取磁盘授权期间也可能收到停止请求。
        return wanted

    def _refill(self) -> bool | None:
        """剩余次数为零时检查是否有适用的联系人。未开启时不打开补充页。"""
        if (
            self._refilled >= self._refill_limit
            or self._refill_at_event == self._events
            or not self._authorized()
        ):
            return None
        self.info_set("当前阶段", f"{LABEL}：核对装饰币补充条件")
        names = self._half_way_names()
        names.extend(name for name in self._no_times if not screen.name_in(name, names))
        # 角色名无法识别时 _row_name 用行号代替，只能用于聊天列表去重。
        names = [name for name in names if screen.known_contact(name)]
        if not names:
            return self._no_refill("没有可用补充次数的角色")
        frame = self.capture_frame()
        if (
            not screen.exhausted(
                frame,
                self._reference_boxes(frame, screen.COUNT_ROI, "今日剩余相遇"),
                self._reference_boxes(frame, screen.COUNT_DIGIT_ROI, "剩余相遇数字"),
            )
            or not self._authorized()
        ):
            return self._no_refill("剩余次数或账号设置已变化")
        if not self._open_refill():
            self._save_flow_diagnostic("glu_talk_refill_open_failed")
            result = self._no_refill("未能识别相遇次数补充窗口")
        else:
            result = self._buy_one(names)
        if not self._close_refill():
            self._save_flow_diagnostic("glu_talk_refill_close_failed")
            raise RefillStopped("未能关闭相遇次数补充窗口")
        return result

    def _no_refill(self, why: str) -> None:
        self.log_info(f"{LABEL}：已跳过装饰币补充，{why}。")
        self.info_set("装饰币补充次数", f"{self._refilled} 次，{why}")
        run_report.add_current_note(f"未补充相遇次数：{why}")

    def _buy_one(self, names: list[str]) -> bool | None:
        used = screen.refill_used(self._refill_head())
        if used is None:
            return self._no_refill("未能核实每日补充次数")
        if used[0] >= self._refill_limit:
            self.info_set("装饰币补充次数", f"今日已补充 {used[0]} 次，已达上限")
            return None
        if not self._authorized():
            return self._no_refill("账号设置已变化")
        if self._expected_used is not None and self._expected_used != used[0]:
            return self._no_refill("每日补充次数与上一笔结果不一致")
        self._click_reference(
            *screen.REFILL_MIN_POINT, after_sleep=0.5
        )  # 不用确认：下方核对数量与价格
        before = self._wait(self._refill_view, 2.0)
        if before is None or before.number != 1 or before.used != used[0]:
            self._save_flow_diagnostic("glu_talk_refill_unclear")
            return self._no_refill("未能核实补充数量、货币或价格")
        if before.coins < before.price:
            return self._no_refill(f"装饰币不足，当前 {before.coins}，需要 {before.price}")
        if all(screen.named_in(name, before.excluded) for name in names):
            return self._no_refill("剩余角色不适用补充次数")
        self.sleep(0.4)
        checked_at = monotonic()
        if not before.same_as(self._refill_view()) or not self._authorized():
            return self._no_refill("未能核实补充窗口或授权是否一致")
        self._refill_at_event = self._events
        self._pending_refill = checked_at
        try:
            with click_jitter.exact(self):
                self._click_reference(
                    *before.button, after_sleep=SETTLE_SECONDS
                )  # 不用确认：只提交一次，下面核对两种余额和补充次数
        finally:
            self._pending_refill = None
        self._check_bought(before)
        return True

    def operate(self, func, block=True, restore_cursor=True, cursor=True):
        """等待鼠标空闲后，点击前再次核对授权和识别时效。"""
        checked_at = self._pending_refill
        if checked_at is None:
            if getattr(self, "_refill_limit", 0):
                self._check_account()
            return super().operate(func, block, restore_cursor, cursor)

        def guarded():
            # 输入锁内不执行截图、网络等待或 OCR。若等待用户操作导致证据过期，则停止。
            if not self._authorized() or monotonic() - checked_at > 2.0:
                raise RefillStopped("补充窗口或账号授权已变化，已取消补充")
            return func()

        return super().operate(guarded, block, restore_cursor, cursor)

    def _check_bought(self, before: RefillView) -> None:
        self._check_account()
        if not self._refill_shown():
            if not self._window_open() or not self._open_refill():
                raise RefillStopped("提交后未能核实补充窗口，请检查余额和相遇次数")
        frame = self.capture_frame()
        money = self._money(frame)
        used = screen.refill_used(self._refill_head(frame))
        if money and money[1] < before.diamonds:
            raise RefillStopped(f"钻石从 {before.diamonds} 变成 {money[1]}，请检查交易记录")
        if used != (before.used + 1, before.limit) or money != (
            before.coins - before.price,
            before.diamonds,
        ):
            raise RefillStopped("未能核实装饰币、钻石余额或补充次数，请检查交易记录")
        self._expected_used = used[0]
        self._refilled += 1
        self.info_set("装饰币补充次数", f"{self._refilled} 次")
        self.log_info(f"{LABEL}：已消耗 {before.price} 装饰币补充 1 次，今日已补充 {used[0]} 次。")

    def _refill_head(self, frame=None) -> list:
        frame = self.capture_frame() if frame is None else frame
        return self._reference_boxes(frame, screen.REFILL_HEAD_ROI, "今日相遇次数补充")

    def _refill_shown(self) -> bool:
        return not self._window_open() and screen.refill_used(self._refill_head()) is not None

    def _open_refill(self) -> bool:
        if self._refill_shown():
            return True
        if not self._window_open():
            return False
        return bool(
            self.press_and_confirm(
                "补充次数「＋」",
                lambda: self._click_reference(*screen.REFILL_POINT, after_sleep=0.8),
                self._refill_shown,
                still_before=self._window_open,
                timeout=DIALOG_SECONDS,
            )
        )

    def _close_refill(self) -> bool:
        if self._window_open():
            return True
        if self._refill_shown():
            self.press_and_confirm(
                "关闭补充次数",
                lambda: self._click_reference(*screen.REFILL_CLOSE_POINT, after_sleep=0.6),
                self._window_open,
                retries=0,
                still_before=self._refill_shown,
            )
        if not self._window_open():
            self.tap_escape(after_sleep=1.0)
        return self._window_open()

    def _refill_view(self) -> RefillView | None:
        """Everything the dialog says, None when any part is not clear."""
        frame = self.capture_frame()
        if screen.window_lit(frame):
            return None
        buttons = screen.refill_buttons(frame)
        if set(buttons) != {screen.COIN, screen.DIAMOND}:
            return None
        used = screen.refill_used(self._refill_head(frame))
        number = screen.refill_number(
            self._reference_boxes(frame, screen.REFILL_NUMBER_ROI, "补充数量")
        )
        if used is None or number is None:
            return None
        for kind, unit in ((screen.COIN, COIN_PRICE), (screen.DIAMOND, DIAMOND_PRICE)):
            roi = screen.price_box(frame, buttons[kind])
            if roi is None:
                return None
            price = screen.whole_number(self._reference_boxes(frame, roi, f"{kind}价格"))
            if price != number * unit:
                return None
        excluded = screen.excluded_costume(
            self._reference_boxes(frame, screen.REFILL_NOTE_ROI, "补充次数说明")
        )
        money = self._money(frame)
        if money is None or excluded is None:
            return None
        x, y, w, h = buttons[screen.COIN]
        return RefillView(
            *used, number, number * COIN_PRICE, *money, (x + w // 2, y + h // 2), excluded
        )

    def _money(self, frame=None) -> tuple[int, int] | None:
        """(装饰币, 钻石) at the top right, each told by its own picture."""
        frame = self.capture_frame() if frame is None else frame
        places = screen.money_places(frame)
        if set(places) != {screen.COIN, screen.DIAMOND}:
            return None
        values = [
            screen.whole_number(self._reference_boxes(frame, places[kind], f"{kind}余额"))
            for kind in (screen.COIN, screen.DIAMOND)
        ]
        return None if None in values else (values[0], values[1])

    # -- who can still talk -------------------------------------------------------------

    def _half_way_names(self) -> list[str]:
        """Contacts met and not yet MAX, the whole list from its top."""
        if not self._show_tab("联系人", screen.CONTACTS_TAB_POINT, self._contacts_shown):
            self.log_info(f"{LABEL}：未能切换到联系人页，无法核实适用角色。")
            return []
        self.scroll_client(screen.LIST_SCROLL_POINT, 1, count=30, interval=0.05, after_sleep=0.8)
        names: list[str] = []
        for _step in range(CONTACT_SCROLLS):
            frame = self.capture_frame()
            for row in screen.half_way_rows(frame):
                name = self._row_name(frame, row)
                if not screen.name_in(name, names):
                    names.append(name)
            before = self._region_thumbs(frame, (screen.CONTACTS_ROI,))
            self.scroll_client(
                screen.LIST_SCROLL_POINT, -1, count=2, interval=0.05, after_sleep=0.8
            )
            if not self._thumbs_changed(
                before, self._region_thumbs(self.capture_frame(), (screen.CONTACTS_ROI,))
            ):
                break
        self.info_set("尚未完成对话的角色", "、".join(names) or "没有")
        return names
