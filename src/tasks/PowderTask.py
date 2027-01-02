"""按清单制作 N 级装备并强化，由游戏分解本批达到目标等级的装备。

仅使用装备制作页专属的「装备制作数量」布局，不进入背包的批量强化。
强化前持久化当前批次，核对本次结果后才继续。每轮仅接受一次显式启动。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from time import monotonic as real_time

from ok.task.exceptions import FinishedException, TaskDisabledException
from qfluentwidgets import FluentIcon

from src.tasks import powder_plan as plan
from src.tasks import powder_screen as screen
from src.tasks import problem_report
from src.tasks.claim_page import BACK_BUTTON_POINT
from src.tasks.CraftGearTask import (
    CRAFT_COUNT_ROW,
    CRAFT_LIST_SCROLL_POINT,
    ENHANCE_SETTINGS_TEXT,
    LIST_VISIBLE_BOTTOM,
    N_FIRST_CELL_DY,
    N_FIRST_CELL_X,
    RECIPE_BUTTONS_ROI,
    RECIPE_TITLE_LINE_Y,
    RECIPE_TITLE_ROI,
    RESULT_CONFIRM_ROI,
    SECTION_HEADER_ROI,
    NGearCraftMixin,
    is_n_recipe,
    n_first_cell,
)
from src.tasks.enhance_dialog import (
    AUTO_DISMANTLE_SWITCH_POINT,
    AUTO_DISMANTLE_SWITCH_ROI,
    COUNT_DIGIT_ROI,
    COUNT_ROW_ROI,
    COUNT_STEP_POINTS,
    ENHANCE_START_ROI,
    RESULT_ROI,
    TARGET_DIGIT_ROI,
    TARGET_ROW_LABEL,
    TARGET_ROW_ROI,
    YELLOW_ON_RATIO,
    EnhanceDialogMixin,
    crop_reference,
    lone_digits,
    row_label_seen,
    yellow_ratio,
)
from src.tasks.GearTasks import EQUIPMENT_TITLE_KEYWORDS, DailyRefineTask
from src.utils import accounts, click_jitter, player_fix
from src.utils.mouse_guard import clock as monotonic  # 等鼠标、等游戏出画面的时间不算
from src.utils.ocr_utils import normalize_ocr_text
from src.utils.stop_exc import reraise_if_stopping
from src.utils.wait_limits import LOADING_MAX_SECONDS, STUCK_SECONDS, StillTimer

LABEL = "自动搓粉"
PLAN_KEY = plan.PLAN_KEY
SETTINGS_PANEL = (570, 220, 780, 640)
GOLD_COIN_ROI = (592, 629, 44, 35)
CRAFT_COST_ROI = (628, 630, 155, 34)  # +9 的 2,000 件批次可超过一百万金币。
SPEND_WORDS = re.compile(
    r"购买|購買|钻石|鑽石|充值|补充|補充|支付|付款|付费|付費|儲值|储值|[￥¥$＄€₩£円원]"
    r"|buy|purchase|diamond|topup|(?:rmb|hkd|cny|twd|usd|jpy|krw|nt\$)",
    re.IGNORECASE,
)
SUBMISSION_SECONDS = 2.0
_RESULT = re.compile(r"制作的(\d[\d,]*)[个件]装备中[^制]*?目标强化值的(\d[\d,]*)[个件]装备")


class PowderStopped(Exception):
    """无法继续本批时保留记录和当前画面。"""


@dataclass(frozen=True)
class StartView:
    button: object
    gold: int
    captured_at: float

    def matches(self, other: StartView | None) -> bool:
        return (
            other is not None
            and self.gold == other.gold
            and abs(self.button.x - other.button.x) <= 8
            and abs(self.button.y - other.button.y) <= 8
        )


def _payment_hint(boxes) -> bool:
    """同时检查原始识别和简体文本，防止转换时丢失币种或价格符号。"""
    for key in ("name", "game_raw"):
        text = "".join(normalize_ocr_text(getattr(b, key, "") or "") for b in boxes)
        if SPEND_WORDS.search(text):
            return True
    return False


def _gold_amount(boxes) -> int | None:
    if len(boxes) != 1:
        return None
    text = normalize_ocr_text(boxes[0].name).replace("，", ",")
    raw = normalize_ocr_text(getattr(boxes[0], "game_raw", "") or text).replace("，", ",")
    for value in (raw, text):
        if not re.fullmatch(r"[1-9]\d{0,8}|[1-9]\d{0,2}(?:[,，]\d{3}){1,2}", value):
            return None
    amount = plan.amount_read(text)
    return amount if amount == plan.amount_read(raw) else None


def parse_craft_result(text: str) -> tuple[int, int] | None:
    """必须读到本批的制作数量和达到目标后分解的数量。"""
    words = normalize_ocr_text(text).replace("，", ",")
    matches = _RESULT.findall(words)
    if len(matches) != 1:
        return None
    made, broken = matches[0]
    if not all(re.fullmatch(r"\d{1,5}|\d{1,2},\d{3}", n) for n in (made, broken)):
        return None
    return int(made.replace(",", "")), int(broken.replace(",", ""))


def _only_button(boxes, text: str):
    if len(boxes) != 1 or normalize_ocr_text(boxes[0].name) != text:
        return None
    raw = normalize_ocr_text(getattr(boxes[0], "game_raw", "") or "")
    return None if _payment_hint(boxes) or re.search(r"\d", raw) else boxes[0]


# The craft list has the bag's grid: 8 columns, 126 px apart (1920x1080).
CELL_STEP = 126
CELL_COLUMNS = 8
R_TO_N_HEADER = 302  # two rows of R recipes lie between the two headers
# 装备制作数量: the buttons under the row (最大, +10, 100 ...), read off the
# screen, so each 强化 makes as many as the game takes (Leo 2026-12-22 「真的要
# 搓粉都是用個幾萬件的」).  The row above it holds the number and − / +.
COUNT_BUTTONS_ROI = (840, 608, 440, 52)
MOST_WORDS = ("最大", "MAX")
LEAST_WORDS = ("最小", "MIN")
COUNT_PRESS_GAP = 0.15
COUNT_ROUNDS = 6
# − / + one at a time at most this often per round; what is left over is made
# by the next 强化.
COUNT_SINGLE_PRESSES = 60
# Both rows have a slider that jumps to where its track is pressed (2K clone,
# 2026-12-28, every level and 17 counts read back): 50 px a level from +1,
# 5 pieces a px from 1 up to 2,000.  The number is read afterwards all the same.
LEVEL_TRACK = (860, 50, 345)  # x of the first, step, y
COUNT_TRACK = (860, 5, 587)  # x of the first, pieces a px, y
COUNT_TRACK_MOST = 2000  # its right end; more than that is asked with 最大
COUNT_TRACK_WORTH = 6  # nearer than this, − / + is as quick
# The recipe page (2K clone, 2026-12-22): the two ores show 「拥有/需要」, the
# 天赋特效药 only their total, in the top right corner.
STOCK_ROI = (180, 740, 760, 90)
MEDICINE_ROI = (1560, 30, 260, 55)
SHORT_WORDS = ("不足", "不够")
# The result window's own text, without the recipe page beside it.
RESULT_TEXT_ROI = (625, 260, 670, 390)
# Looking at a few pixels (powder_screen) costs nothing, so it is done often;
# reading text is not.  Whatever is not seen in time is read as before.
LOOK_GAP = 0.03
PAGE_SECONDS = 2.0
ROW_SECONDS = 0.6
READ_GAP = 3.0
# So many pages in a row not told by their pixels: other colours on this PC.
UNSEEN_MOST = 3
UNSEEN_SLEEP = 1.0
SETTLE = 0.12  # a number is drawn on the frame after its press
# What a batch press came to.
CRAFTED, NOT_STARTED, NO_RESULT = "crafted", "not_started", "no_result"


def n_cell_below_r(boxes) -> tuple[int, int] | None:
    """The N section's first cell from the R header above it: the lone thin
    「N」 is not always read (2K clone picture, 2026-12-22).  A wrong place
    only opens a recipe whose name does not match, and is left again."""
    headers = [box for box in boxes if normalize_ocr_text(box.name) == "r"]
    if len(headers) != 1:
        return None
    cy = round(headers[0].y + headers[0].height / 2 + R_TO_N_HEADER + N_FIRST_CELL_DY)
    return (N_FIRST_CELL_X, cy) if cy <= LIST_VISIBLE_BOTTOM else None


def cell_point(first: tuple[int, int], place: int) -> tuple[int, int]:
    """Centre of the ``place``-th cell (0-based) of the N section."""
    return (
        N_FIRST_CELL_X + CELL_STEP * (place % CELL_COLUMNS),
        first[1] + CELL_STEP * (place // CELL_COLUMNS),
    )


def count_shown(row_value: int | None, digit_text: str) -> int | None:
    """装备制作数量 from its two reads of one frame.  Three digits and more
    must read the same twice: a number cut short would craft too many."""
    if digit_text and not re.fullmatch(r"\d{1,5}|\d{1,2},\d{3}", digit_text):
        return None
    digits = digit_text.replace(",", "")
    alone = int(digits) if digits else None
    if row_value is None or alone is None:
        value = alone if row_value is None else row_value
        return value if value is not None and value < 100 else None
    if row_value == alone:
        return alone
    return None


def _dialog_value(boxes, label: str, digit_text: str) -> int | None:
    """允许漏读小数字，遇到多项、残缺或两次识别冲突时一律停止。"""
    if _payment_hint(boxes) or not row_label_seen(boxes, label):
        return None
    numbers = []
    for box in boxes:
        text = normalize_ocr_text(box.name)
        raw = normalize_ocr_text(getattr(box, "game_raw", "") or text)
        if not any(ch.isdigit() for ch in raw + text):
            continue
        if raw != text or not re.fullmatch(r"\d{1,5}|\d{1,2},\d{3}", text):
            return None
        numbers.append(int(text.replace(",", "")))
    if len(numbers) > 1:
        return None
    return count_shown(numbers[0] if numbers else None, lone_digits(digit_text))


def count_buttons(boxes) -> list[tuple[str, int, object]]:
    """(kind, number, box) of the buttons under the count row: "most",
    "least", "by" (+10 / -10) and "to" (a plain number)."""
    found = []
    for box in boxes:
        text = normalize_ocr_text(str(box.name)).upper().replace(",", "").replace("＋", "+")
        text = re.sub("[－–—一]", "-", text)
        if any(word in text for word in MOST_WORDS):
            found.append(("most", 0, box))
        elif any(word in text for word in LEAST_WORDS):
            found.append(("least", 1, box))
        elif re.fullmatch(r"[+-]\d{1,5}", text):
            found.append(("by", int(text), box))
        elif re.fullmatch(r"\d{1,5}", text):
            found.append(("to", int(text), box))
    return found


def recipe_gear(boxes) -> plan.Gear | None:
    """The N recipe named on the title line; None when it is not one for sure."""
    if not is_n_recipe(boxes):
        return None
    low, high = RECIPE_TITLE_LINE_Y
    line = [box for box in boxes if low <= box.y + box.height / 2 <= high]
    return plan.gear_named(" ".join(str(box.name) for box in sorted(line, key=lambda box: box.x)))


class PowderTask(NGearCraftMixin, EnhanceDialogMixin, DailyRefineTask):
    claim_log_name = "powder"
    frozen_retry = False
    failure_retry = False
    recover_home_on_failure = False  # 保留不明弹窗，避免通用恢复误点确认。

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = LABEL
        self.description = (
            "按清单制作 N 级装备并强化，达到目标等级后由游戏自动分解。仅处理本轮新制作的装备。"
        )
        self.icon = FluentIcon.DEVELOPER_TOOLS
        self.visible = False  # run from the 搓粉 page
        self.default_config.update({PLAN_KEY: {}})
        self.config_description.update(
            {PLAN_KEY: "在自动搓粉页选择装备，分别设置目标强化等级和制作数量。"}
        )
        self.progress = plan.Progress()
        self._forget_screens()

    def _forget_screens(self) -> None:
        """What this run has read and need not read again while the pixels
        are the same."""
        self._game_most: int | None = None  # 装备制作数量 the game stopped at
        self._level_picture = None  # (level, its row)
        self._count_picture = None  # (pieces, its row)
        self._most_button = None
        self._recipe_picture = None
        self._unseen = 0  # pages not told by their pixels, one after another

    def status_bar_step(self) -> str:
        return "搓粉中"

    # -- entry ------------------------------------------------------------------

    def run_claim(self) -> bool:
        self._why = ""
        self._forget_screens()
        self._account = accounts.current_id()
        self._submitting = None
        try:
            self._orders = plan.orders(plan.load(self))
            if not self._orders:
                raise PowderStopped("搓粉清单为空或无法读取，请检查装备、等级和制作数量")
            self._check_run()
            self.progress = plan.claim_round(self._orders, account=self._account)
            return self._execute(self._orders)
        except (OSError, ValueError, PowderStopped) as exc:
            reraise_if_stopping()
            why = (
                str(exc)
                if isinstance(exc, (PowderStopped, ValueError))
                else "无法保存搓粉进度，请检查配置目录"
            )
            self._note_why(why)
            self.no_redo(why)
            return self._claim_fail("执行搓粉清单")

    def _check_run(self) -> None:
        run = getattr(self, "_login_run", None)
        if (
            getattr(self, "_enabled", True) is False
            or (run is not None and not run.matches())
            or accounts.unreadable()
            or self._account != accounts.current_id()
        ):
            raise PowderStopped("任务已停止或工具账号已变化，请核对搓粉进度")
        if plan.orders(plan.load(self)) != self._orders:
            raise PowderStopped("搓粉设置已变化或无法读取，已停止制作")

    def _check_submission(self) -> None:
        self._check_run()
        current = plan.load_progress(plan.progress_path(self._account))
        if current.error or not current.pending or current != self.progress:
            raise PowderStopped("本轮搓粉记录已变化，已停止制作，请核对背包")

    def _wait_player_mouse(self) -> float:
        waited = super()._wait_player_mouse()
        if waited and getattr(self, "_submitting", None):
            level, count, before = self._submitting
            refreshed = self._confirmed_start(level, count)
            if not before.matches(refreshed):
                raise PowderStopped("等待鼠标空闲期间强化设置已变化，请核对背包")
            self._submitting = level, count, refreshed
        return waited

    def operate(self, func, block=True, restore_cursor=True, cursor=True):
        if not getattr(self, "_submitting", False):
            return super().operate(func, block, restore_cursor, cursor)

        def checked():
            # 等玩家松开鼠标或切回窗口后，仍须核对账号、设置和本轮提交记录。
            self._check_submission()
            if real_time() - self._submitting[2].captured_at > SUBMISSION_SECONDS:
                raise PowderStopped("等待输入时间过长，请核对强化设置和背包")
            return func()

        return super().operate(checked, block, restore_cursor, cursor)

    def _execute(self, rows) -> bool:
        self._show_progress(rows)
        if not self._crafting_already():
            if not self._open_equipment_bag(grid_view=False):
                return self._claim_fail("打开背包装备页")
            if not self._open_craft_page():  # 有备案：按钮等 5 秒、点三次，每次等标题
                return self._claim_fail("打开装备制作")

        problems = []
        for row in rows:
            self._check_run()
            problem = self._make(row, rows)
            if problem:
                problems.append(f"{row.gear.name}：{problem}")
                if self.progress.pending is not None:
                    raise PowderStopped(problems[-1])
        failed = "；".join(problems)
        if failed:
            self._note_why(failed)
        self._log_summary(rows)
        if screen.page_of(self.capture_frame()) == "recipe":
            self._back_to_list()  # the way back to the bag waits for the bag at every step
        if not self._craft_back_to_bag():
            return self._claim_fail("制作强化" if failed else "返回背包")
        home = self._leave_to_home("背包", EQUIPMENT_TITLE_KEYWORDS)
        return self._claim_fail("制作强化") if failed else home

    def _go_home_before_run(self) -> None:
        """Not from a recipe page: the run begins right there."""
        try:
            if self._crafting_already():
                self._recovery_saw_title = False
                problem_report.forget_give_up()
                self.log_info(f"{LABEL}：已进入装备制作页，直接核对配方。")
                return
        except (TaskDisabledException, FinishedException):
            raise
        except Exception as error:
            reraise_if_stopping()
            self.log_info(f"{LABEL}：未能识别装备制作页，尝试返回主页（{error}）。")
        super()._go_home_before_run()

    def _crafting_already(self) -> bool:
        """The player stands on a recipe, nothing open over it: begin right
        there (Leo 2026-12-28 「假設我已經進這個頁面了」)."""
        if screen.page_of(self.capture_frame()) != "recipe":
            return False
        title = self._title_text()
        return "制作" in title and "装备" in title

    # -- progress ---------------------------------------------------------------

    def _save_progress(self) -> None:
        plan.save_progress(self.progress, account=self._account)

    def _show_progress(self, rows) -> None:
        self.info_set(
            "搓粉进度",
            "、".join(
                f"{row.gear.name} {min(row.count, self.progress.made(row.gear.id))}/{row.count}"
                for row in rows
            ),
        )

    def _log_summary(self, rows) -> None:
        done = [(row, self.progress.row(row.gear.id)) for row in rows]
        powder = sum(entry["powder"] for _row, entry in done)
        lines = "、".join(f"{row.gear.name} {entry['made']}/{row.count}" for row, entry in done)
        self.log_info(f"{LABEL}：{lines}，得到精炼粉末 {powder}。")
        self.info_set("精炼粉末", powder)

    # -- one recipe -------------------------------------------------------------

    def _make(self, row: plan.Order, rows) -> str:
        """Craft what is left of one row; "" when done, else what stopped it."""
        self.info_set("当前阶段", f"打开 {row.gear.name}")
        if not self._open_recipe(row.gear):
            return "未在制作列表中识别到该装备"
        self._game_most = self._count_picture = None
        stock = self._stock(row.gear)
        while self.progress.left(row):
            self._check_run()
            count = made = self.progress.left(row)
            enough = plan.craftable(stock)
            if enough is None:
                return "无法核实配方材料和天赋特效药数量，已取消制作"
            if enough == 0:
                return self._short_of_materials(row)
            count = min(count, enough)
            problem = self._batch(row, count, stock)
            if problem:
                return problem
            self._show_progress(rows)
            made -= self.progress.left(row)
            if self.progress.left(row):
                stock = self._stock_after(row.gear, stock, made)
        return ""

    def _stock_after(self, gear: plan.Gear, stock, made: int):
        """The materials after ``made`` pieces: worked out while there is
        plenty, read off the page again when it gets near the end."""
        left = tuple((have - need * made, need) for have, need in stock)
        enough = plan.craftable(left)
        if enough is None or enough < 2 * max(made, 1):
            return self._stock(gear)
        return left

    def _short_of_materials(self, row: plan.Order) -> str:
        reason = player_fix.text(
            f"{row.gear.name}的材料或金币不足，还差 {self.progress.left(row)} 件",
            "请核对剩余数量后调整清单，再次开始将从零计数",
        )
        self.log_warning(f"{LABEL}：{reason}")
        self.no_redo(reason)
        return reason

    def _page_within(self, page: str, seconds: float = PAGE_SECONDS):
        """The first frame with this page up (powder_screen.page_of), or
        None: then it is read, as on a screen with other colours."""
        if self._unseen >= UNSEEN_MOST:
            self.sleep(min(seconds, UNSEEN_SLEEP))
            return None
        end_at = monotonic() + seconds  # 自己等：只看几个像素，没看到就交给调用处读字
        while True:
            frame = self.capture_frame()
            if screen.page_of(frame) == page:
                self._unseen = 0
                return frame
            if monotonic() >= end_at:
                self._unseen += 1
                return None
            self.sleep(LOOK_GAP)

    def _on_recipe(self, gear: plan.Gear) -> bool:
        """每批都重新识别配方名称，不以缓存的相似图片作为制作依据。"""
        self._page_within("recipe")
        opened, shown = self._recipe_shown()
        return opened and shown is gear

    def _recipe_shown(self) -> tuple[bool, plan.Gear | None]:
        """(a recipe page is open, which N recipe it is for sure)."""
        page_open, end_at = False, monotonic() + 4.0  # 自己等：等待配方标题与按钮同时出现
        while True:
            frame = self.capture_frame()
            buttons = self._reference_boxes(frame, RECIPE_BUTTONS_ROI, "制作按钮")
            if any(normalize_ocr_text(box.name) == ENHANCE_SETTINGS_TEXT for box in buttons):
                page_open = True  # the title can lag behind the buttons
                title = self._reference_boxes(frame, RECIPE_TITLE_ROI, "制作装备名称")
                self.info_set("制作装备", self._boxes_text(title) or "-")
                gear = recipe_gear(title)
                if gear is not None:
                    return True, gear
            if monotonic() >= end_at:
                return page_open, None
            self.sleep(0.4)

    def _n_section(self) -> tuple[int, int] | None:
        """The N section's first cell, with the list scrolled to its end."""
        for _attempt in range(2):
            self.scroll_client(
                CRAFT_LIST_SCROLL_POINT, -1, count=30, interval=0.03, after_sleep=0.2
            )
            boxes = self._reference_boxes(self._still_list(), SECTION_HEADER_ROI, "装备分区")
            first = n_first_cell(boxes) or n_cell_below_r(boxes)
            if first is not None:
                return first
        self.log_info(f"{LABEL}：未识别到 N 级装备分区。")
        return None

    def _still_list(self):
        """The list once it has stopped rolling (about 1.2 s at most)."""
        frame = self.capture_frame()
        for _look in range(10):
            self.sleep(0.1)
            before, frame = frame, self.capture_frame()
            if screen.same_pixels(
                *(screen.picture(seen, SECTION_HEADER_ROI) for seen in (before, frame))
            ):
                break
        return frame

    def _places(self, gear: plan.Gear) -> list[int]:
        """Cells to look at: where it was last time, then the ones not known
        to be another recipe, then the rest."""
        known = self.progress.cells
        own = known.get(gear.id)
        taken = {place for gear_id, place in known.items() if gear_id != gear.id}
        places = range(len(plan.GEARS))
        return sorted(places, key=lambda place: (place != own, place in taken, place))

    def _open_recipe(self, gear: plan.Gear) -> bool:
        """Open the recipe with exactly this name; any other is closed again."""
        page_open, shown = self._recipe_shown() if self._recipe_open() else (False, None)
        if shown is gear:
            return True
        if page_open and not self._back_to_list():
            return False
        for place in self._places(gear):
            first = self._n_section()
            if first is None:
                return False
            page_open, shown = False, None
            for _attempt in range(2):
                # Again only while no recipe opened: a retry never lands on
                # the recipe page's own controls.
                point = cell_point(first, place)
                if point[1] > LIST_VISIBLE_BOTTOM:
                    return False
                self._click_reference(*point)  # 不用确认：下方核对配方页
                self._page_within("recipe")
                page_open, shown = self._recipe_shown()
                if page_open:
                    break
            if shown is not None and self.progress.cells.get(shown.id) != place:
                self.progress.cells[shown.id] = place
                self._save_progress()
            if shown is gear:
                return True
            if page_open and not self._back_to_list():
                return False
        self.log_info(f"{LABEL}：未能核实 N 级装备「{gear.name}」的配方，已取消制作。")
        return False

    def _recipe_open(self) -> bool:
        boxes = self._reference_boxes(self.capture_frame(), RECIPE_BUTTONS_ROI, "制作按钮")
        return self._box_with(boxes, (ENHANCE_SETTINGS_TEXT,)) is not None

    def _back_to_list(self) -> bool:
        for _attempt in range(2):
            self._click_reference(
                *BACK_BUTTON_POINT, after_sleep=0.4
            )  # 不用确认：循环两次，还在配方页再按
            if self._wait_until(
                lambda: not self._recipe_open() and "制作" in self._title_text(), 4.0
            ):
                return True
            if not self._recipe_open():
                break  # further back than the list: another press would leave the bag
        self.log_info(f"{LABEL}：未能返回装备制作列表。")
        return False

    def _stock(self, gear: plan.Gear) -> tuple[tuple[int, int], ...]:
        """(owned, needed for one) of the two ores and 天赋特效药;
        () unless all three read."""
        *ores, medicine_each = gear.needs
        for attempt in range(2):
            frame = self.capture_frame()
            boxes = self._reference_boxes(frame, STOCK_ROI, "制作材料")
            boxes = sorted(boxes, key=lambda box: box.x)
            pairs = [pair for box in boxes for pair in plan.stock_read(box.name)]
            medicine = plan.amount_read(
                self._boxes_text(self._reference_boxes(frame, MEDICINE_ROI, "天赋特效药"))
            )
            if medicine is not None and [need for _have, need in pairs] == ores:
                pairs.append((medicine, medicine_each))
                self.info_set("制作材料", "、".join(f"{have}/{need}" for have, need in pairs))
                return tuple(pairs)
            if attempt == 0:
                self.sleep(0.4)
        return ()

    # -- one batch --------------------------------------------------------------

    def _batch(self, row: plan.Order, count: int, stock) -> str:
        """Craft, enhance and dismantle ``count`` pieces with one press."""
        if not self._on_recipe(row.gear):
            return "配方与所选装备不符，已取消制作"
        if not self._open_settings(row.gear):
            raise PowderStopped("未能核实强化设置窗口，已停止制作")
        count = self._same_settings(row.level, count) or self._new_settings(row.level, count)
        if not count:
            raise PowderStopped("未能确认目标等级或制作数量，已停止制作")
        first = self._confirmed_start(row.level, count)
        if first is None:
            raise PowderStopped("无法核实制作数量、强化等级、金币或自动分解设置，已停止制作")
        self.sleep(SETTLE)
        self._check_run()
        self.progress.pending = {
            "id": row.gear.id,
            "level": row.level,
            "count": count,
            "stock": [list(pair) for pair in stock],
        }
        self._save_progress()
        # 文件锁可能被另一个桌面持有。先写入本批，再取得最后一帧提交依据。
        start = self._confirmed_start(row.level, count)
        if not first.matches(start):  # 有备案：持久化前后各核对一次
            self.progress.pending = None  # 尚未发出输入，版本未变化时才能撤销本批。
            self._save_progress()
            raise PowderStopped("配方、强化设置、金币或按钮位置已变化，已停止制作")
        self.info_set("制作金币", start.gold)
        self.info_set("当前阶段", f"{row.gear.name}：制作、强化并分解 {count} 件")
        self._check_submission()
        self._submitting = (row.level, count, start)
        try:
            with click_jitter.exact(self):
                self._click_reference_box(
                    start.button, after_sleep=0
                )  # 不用确认：单次提交，等待结果
        finally:
            self._submitting = None
        outcome, text = self._wait_result()
        if outcome != CRAFTED or not self._count_result(row, count, text):
            if outcome == NOT_STARTED and text:
                return self._short_of_materials(row)
            return "未能核实本批制作结果，请检查背包，工具不会重复提交"
        if not self._close_result():
            raise PowderStopped("制作结果窗口未正常关闭，请手动核对")
        return ""

    def _settings_text(self, frame) -> str:
        panel = self._roi_boxes(frame, SETTINGS_PANEL, "强化设置")
        text = normalize_ocr_text(self._boxes_text(panel))
        if _payment_hint(panel):
            return ""
        return text if "强化设置" in text else ""

    def _confirmed_start(self, level: int, count: int) -> StartView | None:
        """配方名、自动分解、等级、制作数量、金币和强化按钮必须在同一帧内匹配。"""
        captured_at = real_time()
        frame = self.capture_frame()
        if not screen.valid(frame) or not screen.gold_coin(frame, GOLD_COIN_ROI):
            return None
        if not screen.same_recipe_title(self._recipe_picture, frame):  # 有备案：双帧核对配方
            return None
        if yellow_ratio(crop_reference(frame, AUTO_DISMANTLE_SWITCH_ROI)) <= YELLOW_ON_RATIO:
            return None
        text = self._settings_text(frame)
        if not text or "金额上限" in text or "已选择装备" in text:
            return None
        gold = _gold_amount(self._roi_boxes(frame, CRAFT_COST_ROI, "制作费用"))
        if gold is None:
            return None
        targets = self._roi_boxes(frame, TARGET_ROW_ROI, TARGET_ROW_LABEL)
        target = self._lone_read(frame, TARGET_DIGIT_ROI, "目标等级数字")
        if _dialog_value(targets, TARGET_ROW_LABEL, target) != level:
            return None
        read = self._roi_boxes(frame, COUNT_ROW_ROI, CRAFT_COUNT_ROW)
        digits = self._lone_read(frame, COUNT_DIGIT_ROI, "制作数量数字")
        if _dialog_value(read, CRAFT_COUNT_ROW, digits) != count:
            return None
        buttons = self._reference_boxes(frame, ENHANCE_START_ROI, "强化按钮")
        button = _only_button(buttons, "强化")
        return StartView(button, gold, captured_at) if button is not None else None

    def _open_settings(self, gear: plan.Gear) -> bool:
        for _attempt in range(2):
            frame = self.capture_frame()
            title = self._reference_boxes(frame, RECIPE_TITLE_ROI, "制作装备名称")
            if recipe_gear(title) is not gear:
                return False
            buttons = self._reference_boxes(frame, RECIPE_BUTTONS_ROI, "制作按钮")
            matches = [b for b in buttons if normalize_ocr_text(b.name) == ENHANCE_SETTINGS_TEXT]
            if len(matches) != 1 or _payment_hint(buttons):
                return False
            self._recipe_picture = screen.picture(frame, screen.RECIPE_NAME)
            self._click_reference_box(matches[0], after_sleep=0)  # 不用确认：下方核对设置窗口
            if self._page_within("settings") is not None or self._wait_dialog():
                frame = self.capture_frame()
                return screen.valid(frame) and bool(self._settings_text(frame))
        return False

    def _switch_dismantle_on(self) -> bool:
        """自动分解 pressed once; the slower way looks again and may press again."""
        if self._auto_dismantle_on():
            return True
        self._click_reference(
            *AUTO_DISMANTLE_SWITCH_POINT
        )  # 不用确认：下面看开关变黄，没变走原来的做法
        return self._wait_until(self._auto_dismantle_on, PAGE_SECONDS, LOOK_GAP)

    def _press_track(self, x: int, y: int) -> None:
        """A slider: a few pixels beside it are another number, so 点击随机偏移
        does not count here."""
        with click_jitter.exact(self):
            self._click_reference(x, y)  # 不用确认：调用处读等级、读件数，不对再补

    def _press_level(self, level: int) -> None:
        x, step, y = LEVEL_TRACK
        self._press_track(x + step * (level - 1), y)  # 不用确认：下方核对强化等级

    def _slide_count(self, wanted: int) -> int | None:
        x, pieces, y = COUNT_TRACK
        self._press_track(x + round((wanted - 1) / pieces), y)  # 不用确认：点完读件数，不对再补
        self.sleep(SETTLE)
        return self._count_shown()

    def _same_settings(self, level: int, wanted: int) -> int:
        """The settings of the round before once more: the same presses, and
        both rows must then be the very same pixels as when they were read.
        Returns the number of pieces, 0 when they have to be read."""
        kept_level, kept_count = self._level_picture, self._count_picture
        if kept_level is None or kept_count is None or kept_level[0] != level:
            return 0
        if min(wanted, self._game_most or wanted) != kept_count[0]:
            return 0
        if not self._switch_dismantle_on():
            return 0
        same = self._row_same
        if not same(screen.LEVEL_ROW, kept_level[1]):
            self._press_level(level)  # 不用确认：下面看等级那一行，不对就读字重设
        if not same(screen.COUNT_ROW, kept_count[1]):
            most = self._most_button
            if most is None or kept_count[0] not in (self._game_most, COUNT_TRACK_MOST):
                return 0  # not a count 最大 gives
            self._click_reference_box(most, after_sleep=0)  # 不用确认：下面看件数，不对就读字重设
        if self._wait_until(
            lambda: same(screen.LEVEL_ROW, kept_level[1]) and same(screen.COUNT_ROW, kept_count[1]),
            ROW_SECONDS,
            LOOK_GAP,
        ):
            return kept_count[0]
        return 0

    def _row_same(self, row, kept) -> bool:
        return screen.same_text(kept, screen.picture(self.capture_frame(), row))

    def _new_settings(self, level: int, wanted: int) -> int:
        """自动分解 on, the level and the count set and read; the number of
        pieces, 0 when something could not be set."""
        # Only the window's layout with 自动分解 on has the count row, and that
        # row is read below by its label.
        if not self._switch_dismantle_on() and not self._enable_auto_dismantle(
            LABEL, CRAFT_COUNT_ROW
        ):
            return 0
        kept = self._level_picture
        if not (
            kept is not None and kept[0] == level and self._row_same(screen.LEVEL_ROW, kept[1])
        ):
            if not self._set_level(level):
                return 0
        count = self._set_batch_count(wanted)
        if count:
            frame = self.capture_frame()
            if screen.page_of(frame) == "settings":
                self._level_picture = (level, screen.picture(frame, screen.LEVEL_ROW))
                self._count_picture = (count, screen.picture(frame, screen.COUNT_ROW))
        return count

    def _set_level(self, level: int) -> bool:
        if self._target_value() == level:  # the game keeps the last one
            self.info_set("目标强化等级", level)
            return True
        self._press_level(level)  # 不用确认：下方核对强化等级
        self.sleep(SETTLE)
        if self._target_value() == level:
            self.info_set("目标强化等级", level)
            return True
        return self._set_target_level(level, LABEL)

    def _count_shown(self) -> int | None:
        row_text = digits = ""
        for attempt in range(3):
            frame = self.capture_frame()
            boxes = self._roi_boxes(frame, COUNT_ROW_ROI, CRAFT_COUNT_ROW)
            row_text = self._boxes_text(boxes)
            digits = self._lone_read(frame, COUNT_DIGIT_ROI, f"{CRAFT_COUNT_ROW}数字")
            value = _dialog_value(boxes, CRAFT_COUNT_ROW, digits)
            if value is not None:
                return value
            if attempt < 2:
                self.sleep(0.4)
        self.log_info(
            f"{LABEL}：无法识别{CRAFT_COUNT_ROW}（整行「{row_text}」，数字「{digits}」）。"
        )
        return None

    def _press_count(self, box, times: int = 1) -> int | None:
        for _press in range(times):
            self._click_reference_box(
                box, after_sleep=COUNT_PRESS_GAP
            )  # 不用确认：点完读件数，不对再补
        self.sleep(SETTLE)
        return self._count_shown()

    def _set_batch_count(self, wanted: int) -> int:
        """Set 装备制作数量 as near to ``wanted`` as the game lets it, never
        above; returns the number shown at the end, 0 when it could not be
        read.  The game stops the row at its own most and at what the
        materials are enough for."""
        buttons = count_buttons(
            self._reference_boxes(self.capture_frame(), COUNT_BUTTONS_ROI, "件数按钮")
        )
        self.info_set("件数按钮", " ".join(str(box.name) for _kind, _number, box in buttons) or "-")
        shown = self._count_shown()
        most = self._most_button = next(
            (box for kind, _number, box in buttons if kind == "most"), None
        )
        if self._game_most is not None:
            wanted = min(wanted, self._game_most)
        if (
            shown is not None
            and wanted < COUNT_TRACK_MOST
            and abs(wanted - shown) > COUNT_TRACK_WORTH
        ):
            shown = self._slide_count(wanted)  # 不用确认：里面点完读件数，不对下面再补
        if most is not None and shown is not None and wanted - shown > COUNT_TRACK_WORTH:
            before = shown
            for _attempt in range(2):  # a dropped press leaves the number as it was
                shown = self._press_count(most)  # 不用确认：里面点完读件数，没变再点一次
                if shown != before:
                    break
            if shown is not None and before < shown < wanted:
                wanted = self._game_most = shown
            elif shown is not None and shown > wanted:
                shown = self._from_below(buttons, wanted, shown)
        for _round in range(COUNT_ROUNDS):
            if shown is None or shown == wanted:
                break
            before = shown
            shown = self._step_count(buttons, wanted, shown)
            if shown == before and shown < wanted:
                self._game_most = shown  # not tried again for the next batch
                break
        if shown is None or not 1 <= shown <= wanted:
            self.log_info(f"{LABEL}：未能设置{CRAFT_COUNT_ROW}，计划 {wanted}，识别结果 {shown}。")
            return 0
        self.info_set(CRAFT_COUNT_ROW, shown)
        return shown

    def _from_below(self, buttons, wanted: int, shown: int) -> int | None:
        """最大 went past ``wanted``: back to the lowest when that is nearer."""
        least = next((box for kind, _number, box in buttons if kind == "least"), None)
        if least is not None and wanted < shown - wanted:
            return self._press_count(least)  # 不用确认：该方法读取最新件数，外层提交前再核对
        return shown

    def _step_count(self, buttons, wanted: int, shown: int) -> int | None:
        """One round nearer to ``wanted``: a fixed number, then +10s, then + / −.
        Past it and back by one is fine: 1 to 100 is +100 and −, not 99 times +
        (87 s, 2K 2026-12-22)."""
        gap = wanted - shown
        nearer = [
            (abs(wanted - number), box)
            for kind, number, box in buttons
            if kind == "to" and number <= wanted and abs(wanted - number) < abs(gap)
        ]
        if nearer:
            return self._press_count(
                min(nearer, key=lambda found: found[0])[1]
            )  # 不用确认：里面点完读件数，不对再补
        steps = []
        for kind, number, box in buttons:
            if kind == "by" and number * gap > 0 and abs(number) > 1:
                times = max(1, round(gap / number))
                steps.append((times + abs(gap - times * number), times, box))
        if steps:
            presses, times, box = min(steps, key=lambda found: found[0])
            if presses < abs(gap):
                return self._press_count(
                    box, min(times, COUNT_SINGLE_PRESSES)
                )  # 不用确认：里面点完读件数，不对再补
        point = COUNT_STEP_POINTS["plus" if gap > 0 else "minus"]
        for _press in range(min(abs(gap), COUNT_SINGLE_PRESSES)):
            self._click_reference(
                *point, after_sleep=COUNT_PRESS_GAP
            )  # 不用确认：点完读件数，不对再补
        self.sleep(SETTLE)
        return self._count_shown()

    def _wait_result(self) -> tuple[str, str]:
        """消费只点一次，材料不足、画面静止与超时均不自动重试。"""
        begin = monotonic()
        end_at = begin + LOADING_MAX_SECONDS  # 自己等：区分结果、材料不足和未响应
        read_at = begin + READ_GAP
        still = StillTimer()
        while True:
            frame = self.capture_frame()
            if not screen.valid(frame):
                return NO_RESULT, ""
            page, now = screen.page_of(frame), monotonic()
            if page == "result" or now >= read_at:
                text = self._result_text(frame)
                if "强化结果" in text or "分解结果" in text:
                    self.info_set("制作结果", text[:80])
                    return CRAFTED, text
                if any(word in text for word in SHORT_WORDS):
                    return NOT_STARTED, text
                read_at = now + READ_GAP
            if still.still_for(frame, monotonic()) >= STUCK_SECONDS or monotonic() >= end_at:
                return NO_RESULT, ""
            self.sleep(LOOK_GAP)

    def _result_text(self, frame) -> str:
        text = ""
        for roi in (RESULT_TEXT_ROI, RESULT_ROI):
            boxes = self._roi_boxes(frame, roi, "强化结果")
            if _payment_hint(boxes):
                raise PowderStopped("结果窗口出现额外付费提示，请手动核对背包")
            if parse_craft_result(text) is None:
                text = normalize_ocr_text(self._boxes_text(boxes))
        return text

    def _count_result(self, row: plan.Order, count: int, text: str) -> bool:
        read = parse_craft_result(text)
        if read is None or read[0] != count or not 0 <= read[1] <= count:
            return False
        crafted, dismantled = read
        powder = plan.POWDER[row.level] * dismantled
        shown = plan.powder_read(text)
        estimated = shown is None or not powder <= shown <= powder * 3
        if not estimated:
            powder = shown
        self.progress.add(row.gear.id, crafted, dismantled, powder)
        self._save_progress()
        suffix = "（估算）" if estimated else ""
        self.log_info(
            f"{LABEL}：{row.gear.name}已制作 {crafted} 件，分解 {dismantled} 件，"
            f"获得精炼粉末 {powder}{suffix}。"
        )
        if dismantled < crafted:
            self.log_warning(
                f"{LABEL}：{row.gear.name}有 {crafted - dismantled} 件未达到 +{row.level}，"
                "已保留在背包中。"
            )
        return True

    def _close_result(self) -> bool:
        for _ in range(4):
            if self._page_within("recipe") is not None and self._recipe_open():
                return True
            frame = self.capture_frame()
            text = self._result_text(frame)
            if "强化结果" not in text and "分解结果" not in text:
                if self._recipe_open():
                    return True
                self.sleep(0.4)
                continue
            buttons = self._reference_boxes(frame, RESULT_CONFIRM_ROI, "确认按钮")
            confirm = _only_button(buttons, "确认")
            if confirm is None or parse_craft_result(text) is None:
                return False
            self._check_run()
            self._click_reference_box(confirm, after_sleep=0.5)  # 不用确认：循环复核结果窗口
        return False
