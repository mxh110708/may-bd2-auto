"""魂之盘独立任务。识别卡带大厅、商店与战斗结算，按关卡保存布阵进度。

局内魂币与通关筹码分开处理。只恢复与当前账号和赛季匹配的对局。
禁止点击「放弃」。重置通关记录及兑换道具均须明确开启。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from itertools import count

from ok.task.exceptions import TaskDisabledException
from qfluentwidgets import FluentIcon

from src.tasks import login_resume, recovery, story_skip
from src.tasks.BaseBD2Task import RecognitionConfig
from src.tasks.RewardClaimTasks import _ClaimTaskBase
from src.tasks.soul_wager import missions, options, planner, run_state, screen, token_shop
from src.tasks.soul_wager.board import SIZE, Piece, cells_at, turned_cells
from src.tasks.soul_wager.builds import build_for
from src.tasks.soul_wager.items import item
from src.tasks.soul_wager.judge import Judge
from src.tasks.soul_wager.ocr import read_text
from src.tasks.soul_wager.run_state import Run
from src.tasks.soul_wager.teams import closest_board, known_board, season
from src.utils import accounts
from src.utils import cartridge_collection as collection
from src.utils.press_confirm import wait_for
from src.utils.wait_limits import CHANGED_LOAD_SECONDS, LOADING_MAX_SECONDS, STUCK_SECONDS

LABEL = "魂之盘"
COLLECTION_LABEL = "游戏卡珍藏集"
RUNS_KEY, BOARD_KEY = "每盘最多挑战局数", "挑战棋盘"
AGAIN_KEY = "重置并重新挑战已通关棋盘"
AGAIN_HINT = "仅对手动指定的棋盘生效。重新挑战会清除该棋盘的通关记录，从第 1 关开始。"
SHOP_KEY, WARES_KEY = "通关后自动兑换道具", "兑换清单"
SHOP_HINT = (
    "点击图片或勾选道具，按编号顺序用阿勒亚筹码兑换。取消后重新选择可排到最后。"
    "仅在魂之盘商店兑换，不使用钻石。"
)
NEXT_BOARD = "按顺序挑战未通关棋盘"
BOARD_CHOICES = [NEXT_BOARD, *(f"第 {n} 盘" for n in range(1, len(season()["boards"]) + 1))]
DEFAULT_RUNS, MAX_RUNS = 10, 50

SHELF_SCROLLS = 3
CARD_SECONDS = 3.0
MOVE_SECONDS = 3.0  # an offer sold, a level up, coins changed: under 1 s live
DRAG_SECONDS = 0.5
TURN_SECONDS = 0.6  # until a held piece shows the cells it would take
MORE_TURNS = 8  # twice round: a right click is sometimes not taken
MOVES_MAX = 80  # one stage's shop
FAILED_MOVES_MAX = 6  # of one stage: then the board is not what we think
BESIDE_MAX = 3
BESIDE_WHY = (
    "连续 {n} 次购买后未能放置到棋盘，已停止购买。请检查仓库并手动布阵，"
    "再继续挑战。若反复出现，请检查 HDR、滤镜和亮度设置，避免在布阵时移动鼠标。"
)
# Live 8-10 s at the game's x3.0; long ones of the late stages were not seen.
FIGHT_MAX_SECONDS = 300.0
FIGHT_LOOKS = 25  # 常规战斗无需每帧检查教学，约 20 秒未结算再检查。
TUTORIAL_PRESSES = 60

WON_COINS, LOST_COINS = 16, 10
REFRESH_PRICE_MOST = planner.LAST_REFRESHES // 6 + 1
MISSED_MOST = 2  # presses in vain on one piece, each over all its cells
COINS_MOST = 300  # more than a whole run hands out

LOGIN_WAITS_MAX = 3  # title screens a run goes on after

CLEARED, OUT_OF_TRIES, STOPPED = "cleared", "out of tries", "stopped"


class _SoulConfig(RecognitionConfig):
    # 分身重载失败后，不能沿用上一次的重置和兑换授权。
    clone_reload_failed = False
    coupled_keys = frozenset({BOARD_KEY, AGAIN_KEY, SHOP_KEY, WARES_KEY})


class SoulWagerTask(_ClaimTaskBase):
    config_class = _SoulConfig
    claim_log_name = "soul_wager"
    _run_account: str | None = None
    # 本任务已有局数上限，整项重试可能重复重置通关记录或兑换道具。
    frozen_retry = False
    failure_retry = False
    login_wait_label = LABEL  # the auto-login's 「等…」 line while this run waits

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = LABEL
        self.description = (
            "自动购买棋子、布阵、升级并开始战斗，按设置挑战指定棋盘或依次通关。"
            "挑战不消耗体力或钻石。无法确认来源的对局将保留。"
        )
        self.icon = FluentIcon.GAME
        self._missed: Counter[int] = Counter()  # uid -> presses in vain, this run
        self._beside = 0  # bought and left beside the board, one after another
        self.default_config[BOARD_KEY] = NEXT_BOARD
        self.config_type[BOARD_KEY] = {"type": "drop_down", "options": BOARD_CHOICES}
        self.config_description[BOARD_KEY] = "可选指定棋盘，或按顺序挑战所有未通关的棋盘。"
        self.default_config[RUNS_KEY] = DEFAULT_RUNS
        self.config_description[RUNS_KEY] = "一局内的挑战次数用完后重新开局，达到局数上限后停止。"
        self.default_config[AGAIN_KEY] = False
        self.config_description[AGAIN_KEY] = AGAIN_HINT
        self.default_config[SHOP_KEY] = False
        self.config_description[SHOP_KEY] = SHOP_HINT
        self.default_config[WARES_KEY] = []
        self.config_type[WARES_KEY] = {"type": "multi_selection", "options": token_shop.names()}
        self.config_description[WARES_KEY] = (
            "通关后领取任务筹码。仅兑换清单中的道具，按选择顺序兑换。"
        )

    # -- flow -----------------------------------------------------------------------

    def _checked_account(self) -> str:
        account = accounts.current_id()
        if accounts.unreadable() or self._run_account not in (None, account):
            message = "账号已切换或账号配置无法读取，魂之盘任务已停止。"
            login_resume.reject(self, message)
            self.log_info(message)
            raise TaskDisabledException()
        return account

    def _settings(self):
        settings = options.load(self)
        self._checked_account()
        if settings is None:
            login_resume.reject(self, options.UNAVAILABLE)
            self.log_info(options.UNAVAILABLE)
            raise TaskDisabledException()
        return settings

    def _click_reference(self, x, y, after_sleep=0.0):
        self._checked_account()
        return super()._click_reference(x, y, after_sleep)  # 不用确认：调用方复核每一步操作

    def run(self) -> bool:
        self._start_after_login = False
        run = getattr(self, "_login_run", None)
        self._run_account = run.account if run else accounts.current_id()
        try:
            self._settings()
            self.info_set("状态", f"启动{self.name}。")
            if not self.run_claim():
                return self._start_after_login
        finally:
            self._run_account = None
        self.info_set("状态", f"{self.name}完成。")
        self.log_completion(f"{self.name}：流程完成。")
        return True

    def run_claim(self) -> bool:
        self._unread = 0
        self._misfit_kept = False
        cleared: list[str] = []
        if not self._open_lobby():
            if getattr(self, "_recovery_saw_title", False) and self._wait_for_login():
                return False
            failed = self._claim_fail(f"打开{LABEL}")
            self.info_set(f"{LABEL}结果", self._why)
            return failed
        done = self._play_boards(cleared)
        names = "、".join(cleared) or ("全部棋盘此前已通关" if done else "无")
        result = f"本次通关：{names}"
        if done:
            if rewards := self._take_missions():
                result += f"。{rewards}"
            if self._settings().get(SHOP_KEY) is True:
                result += f"。{self._exchange()}"
        self.info_set(f"{LABEL}结果", result)
        home = self._go_home()
        if not home:
            self._note_why("挑战结束后未能返回主页")
        if not done or not home:
            if reason := getattr(self, "_why", ""):
                self.info_set(f"{LABEL}结果", f"{result}。{reason}")
            return self._claim_fail(f"挑战{LABEL}" if not done else f"{LABEL}返回主页")
        return True

    # -- the login: wait for it, then go on (as 自动钓鱼 does) ------------------------

    def _wait_for_login(self) -> bool:
        """The game was only being opened, or is back on its title screen: end
        this run and let the auto-login start it again on 主页.  It cannot log
        in while a run is going on.  Live 2026-12-26: started with the game
        closed, it ended on the title screen, and nothing began after the login."""
        from src.tasks.trigger.AutoLoginTask import AutoLoginTask

        login = self.executor.get_task_by_class(AutoLoginTask)
        if (
            login is None
            or not getattr(login, "_enabled", False)
            or getattr(login, "_finished", False)
        ):
            return False
        waits = getattr(self, "_login_waits", 0)
        if waits >= LOGIN_WAITS_MAX:
            self._why = f"游戏再次回到标题画面，已恢复 {waits} 次，本次停止"
            return False
        if not login_resume.wait(self, login):
            return False
        self._login_waits = waits + 1
        message = "等待自动登录进入主页后开始挑战"
        self.info_set("当前阶段", message)
        self.info_set("状态", f"{LABEL}：{message}。")
        self.log_info(f"{LABEL}：{message}。")
        return True

    @classmethod
    def release_after_login(cls, executor) -> bool:
        """The auto-login is home: start the run that waited for it."""
        task = executor.get_task_by_class(cls)
        if not login_resume.release(task, executor):
            return False
        task.log_info(f"{LABEL}：自动登录完成，开始挑战。")
        return True

    def cancel_resume(self) -> None:
        """A start by the player, or 停止 while it waits."""
        login_resume.cancel(self)
        self._login_waits = 0

    def _play_boards(self, cleared: list[str]) -> bool:
        choice = str(self._settings().get(BOARD_KEY, NEXT_BOARD))
        if choice not in BOARD_CHOICES:
            self._note_why("棋盘设置无效，请重新选择要挑战的棋盘")
            return False
        only = BOARD_CHOICES.index(choice)
        for _ in range(screen.ROWS_MAX):
            lobby = self._choose_board(only) if only else self._next_board()
            if lobby is None:
                return False
            if lobby.locked:
                self._note_why(f"「{lobby.selected}」尚未解锁，请先通关前一盘")
                return False
            if not self._known_lobby(lobby):
                return False
            if not only and not lobby.to_play:
                self.log_info(f"{LABEL}：本赛季所有棋盘均已通关。")
                return True
            if not self._play_board(lobby):
                return False
            run_state.note_board(lobby.board, True, self._checked_account())
            cleared.append(lobby.selected)
            if only or lobby.board == len(lobby.names):
                return True
        self._note_why("通关进度未按预期更新，已停止挑战")
        return False

    def _known_lobby(self, lobby) -> bool:
        boards = list(season()["boards"])
        if (
            not lobby.board
            or not 1 <= lobby.board <= len(boards)
            or lobby.selected != boards[lobby.board - 1]
            or not known_board(lobby.selected, lobby.stages)
            or not lobby.can_start
            or not 1 <= lobby.tries <= 5
        ):
            self._note_why("棋盘名称、关卡或挑战次数与本赛季数据不符，请确认游戏画面及赛季")
            return False
        return True

    def _play_board(self, lobby) -> bool:
        """Runs of one board until it is cleared."""
        runs = self._settings().get(RUNS_KEY, DEFAULT_RUNS)
        if type(runs) is not int or not 1 <= runs <= MAX_RUNS:
            self._note_why(f"每盘挑战局数必须在 1 到 {MAX_RUNS} 之间")
            return False
        for number in range(1, runs + 1):
            if number > 1:
                lobby = self._choose_board(lobby.board)
                if lobby is None:
                    return False
            run = self._start(lobby)
            if run is None:
                return False
            self.log_info(f"{LABEL}：{lobby.selected} 第 {number} 局，从第 {run.stage} 关开始。")
            end = self._play_run(run, lobby.selected, lobby.stages)
            if end == CLEARED:
                self.log_info(f"{LABEL}：{lobby.selected} 已通关（第 {number} 局）。")
                return True
            if end == STOPPED:
                return False
            self.log_info(
                f"{LABEL}：{lobby.selected} 第 {number} 局挑战次数用完，停在第 {run.stage} 关。"
            )
        self._note_why(
            f"「{lobby.selected}」已挑战 {runs} 局，尚未通关，最后一局停在第 {run.stage} 关"
        )
        return False

    def _play_run(self, run: Run, name: str, stages: int) -> str:
        self._missed.clear()
        self._beside = 0
        for _ in range(stages + run.tries):
            self.info_set(
                "当前阶段", f"第 {run.board} 盘 第 {run.stage}/{stages} 关：选购棋子并布阵"
            )
            if not self._shop(run, name, stages):
                return STOPPED
            self.info_set("当前阶段", f"第 {run.board} 盘 第 {run.stage}/{stages} 关：战斗中")
            result = self._fight()
            if result is None:
                return STOPPED
            if result.stages != stages or result.stage != run.stage - int(not result.won):
                self._note_why("结算页的关卡进度与当前对局不符，已停止挑战")
                return STOPPED
            run_state.note_fight(run, result.won, result.tries, self._checked_account())
            self.log_info(
                f"{LABEL}：第 {run.board} 盘 第 {run.stage} 关{'获胜' if result.won else '落败'}，"
                f"剩余 {result.tries} 次挑战机会。出战阵容：{run.units()}"
            )
            if result.on is None:
                run_state.forget(self._checked_account())
                if not self._press("离开", result.leave, self._lobby_or_mode, self._result):
                    self._note_why("未能从结算页返回棋盘列表")
                    return STOPPED
                return CLEARED if result.won else OUT_OF_TRIES
            if not self._press("下一关", result.on, self._shop_stage, self._result):
                self._note_why("战斗结束后未能返回商店")
                self._save_flow_diagnostic("soul_wager_next_failed")
                return STOPPED
            run.tries = result.tries
            stage = self._wait(self._shop_stage, STUCK_SECONDS)
            if stage != run.stage + result.won:
                self._note_why("商店显示的关卡进度与结算结果不符，已停止挑战")
                return STOPPED
            run.stage = stage
            run.coins = self._coins(run.coins + (WON_COINS if result.won else LOST_COINS))
            run.refreshes, run.shown = 0, None
            run_state.save(run, self._checked_account())
        self._note_why("战斗次数超过预期，已停止挑战")
        return STOPPED

    # -- ways -----------------------------------------------------------------------

    def _wait(self, check, seconds: float):
        return wait_for(check, seconds, sleep=self.sleep, poll=0.3)

    def _boxes(self, roi, name: str, frame=None) -> list:
        frame = self.capture_frame() if frame is None else frame
        return self._reference_boxes(frame, roi, f"{LABEL}{name}")

    def _press(self, name: str, point, shown, before, *, retries: int = 1) -> bool:
        return bool(
            self.press_and_confirm(
                f"{LABEL}{name}",
                lambda: self._click_reference(*point, after_sleep=0.4),
                lambda: self._wait(shown, 0),
                still_before=before,
                retries=retries,
                timeout=CHANGED_LOAD_SECONDS,
                retry_after=4.0,
            )
        )

    def _open_lobby(self) -> bool:
        if self._lobby() is not None:
            return True
        if screen.pve_point(self._boxes(screen.MODE_ROI, "模式选择")) is not None:
            if self._wait(self._lobby_past_story, LOADING_MAX_SECONDS) is not None:
                return True
            self._note_why("选择 PVE 模式后未能进入棋盘列表")
            return False
        home = self._wait_for_home_confirmation(f"{LABEL}入口前主页确认", timeout=3.0)
        if not home:  # 有备案：走回主页流程
            from src.tasks.recovery import recover_to_home

            if not recover_to_home(self):
                self._note_why("不在主页，也没能回到主页")
                return False
        self.info_set("当前阶段", f"卡带机 → {LABEL}")
        opened = self.press_and_confirm(
            "主页卡带机",
            lambda: self._click_reference(
                *collection.HOME_CARTRIDGE_MACHINE_POINT, after_sleep=0.8
            ),
            self._shelf_shown,
            still_before=lambda: not self._shelf_shown(),
            timeout=STUCK_SECONDS,
            retry_after=4.0,
        )
        if not opened and not (
            self.tap_key(collection.COLLECTION_KEY) and self._wait(self._shelf_shown, STUCK_SECONDS)
        ):
            self._note_why("已尝试卡带机入口和快捷键 P，仍未找到游戏卡珍藏集")
            self._save_flow_diagnostic("soul_wager_shelf_failed")
            return False
        point = self._card_point()
        if point is None:
            self._note_why(f"{COLLECTION_LABEL}中未找到「战斗玩法游戏卡带」")
            self._save_flow_diagnostic("soul_wager_card_failed")
            return False
        self._click_reference(*point, after_sleep=1.0)  # 不用确认：还停在珍藏集就再点一次，再等大厅
        if not self._wait(lambda: not self._shelf_shown(), 5.0):
            self._click_reference(*point, after_sleep=1.0)  # 不用确认：下面等大厅
        if self._wait(self._lobby_past_story, LOADING_MAX_SECONDS) is None:
            self._note_why(f"点击第 {screen.SHELF_COLUMN + 1} 张战斗卡带后，未找到{LABEL}棋盘列表")
            self._save_flow_diagnostic("soul_wager_lobby_failed")
            return False
        return True

    def _lobby_past_story(self):
        lobby = self._lobby()
        if lobby is not None:
            return lobby
        if story_skip.reading_of(self.capture_frame()) is not None:
            if recovery._leave_story(self, self._quick_vision(), LABEL) != "left":
                return None
            return self._lobby_or_mode()
        return self._past_mode_page()

    def _lobby_or_mode(self):
        return self._lobby() or self._past_mode_page()

    def _past_mode_page(self):
        point = screen.pve_point(self._boxes(screen.MODE_ROI, "模式选择"))
        if point is None:
            return None
        self.log_info(f"{LABEL}：已确认模式选择页，进入 PVE 模式。")
        self._click_reference(*point, after_sleep=1.0)  # 不用确认：下方核对棋盘列表
        return self._lobby()

    def _shelf_shown(self) -> bool:
        words = "".join(box.name for box in self._boxes(collection.COLLECTION_TITLE_ROI, "珍藏集"))
        return self._title_matches(words, collection.COLLECTION_TITLE_PATTERNS)

    def _card_row(self):
        boxes = self._boxes((0, 0, 1920, 1080), COLLECTION_LABEL)
        return collection.find_row_header(boxes, collection.BATTLE_ROW_PATTERNS, (1920, 1080))

    def _card_point(self) -> tuple[int, int] | None:
        notches = collection.COLLECTION_SCROLL_NOTCHES
        for step in (0, *[notches] * collection.COLLECTION_SCROLLS_UP, *[-notches] * SHELF_SCROLLS):
            if step:
                self.scroll_client(collection.COLLECTION_SCROLL_POINT, step, after_sleep=0.6)
            first = self._card_row()
            if first is None:
                continue
            self.sleep(0.3)
            second = self._card_row()
            if second is None or not collection.headers_agree(first, second):
                continue
            point = collection.row_card_point(second, screen.SHELF_COLUMN)
            if point is not None:
                return point
        return None

    def _go_home(self) -> bool:
        self.info_set("当前阶段", f"{LABEL}：返回主页")
        if self._lobby() is not None and not self._reset_dialog():
            self._click_reference(
                *screen.HOME_POINT, after_sleep=1.0
            )  # 不用确认：下一行等主页，没到就走回主页流程
            if self._wait_for_home_confirmation(f"{LABEL}返回主页", timeout=STUCK_SECONDS):
                return True
        from src.tasks.recovery import recover_to_home

        return recover_to_home(self)

    # -- 任务奖励 ---------------------------------------------------------------------

    def _mission_page(self, *, dismiss_reward: bool = False) -> missions.Page | None:
        frame = self.capture_frame()
        if frame is None or not frame.size:
            return None
        if not missions.on_page(self._boxes(missions.TITLE_ROI, "任务标题", frame)):
            return None
        body = self._boxes(missions.REWARD_ROI, "任务奖励", frame)
        if missions.reward_up(body):
            if dismiss_reward:
                self._click_reference(
                    *missions.EMPTY_POINT, after_sleep=0.6
                )  # 不用确认：只关闭已识别的奖励遮罩，下一轮重新识别任务页
            return None
        if not any(LABEL in read_text(box.name) for box in body):
            return None
        return missions.Page(
            missions.waiting(frame),
            missions.all_point(self._boxes(missions.ALL_ROI, "全部获得", frame)),
            token_shop.read_tokens(self._boxes(token_shop.TOKENS_ROI, "筹码", frame)),
        )

    def _take_missions(self) -> str:
        """只领取本玩法的免费任务奖励。没有红点时直接进入后续流程。"""
        if self._lobby() is None or not missions.badge_lit(self.capture_frame()):
            return ""
        self.info_set("当前阶段", f"{LABEL}：领取任务奖励")
        failure = "未能核实任务奖励，请在棋盘列表查看"
        if not self._press(
            "任务", missions.ICON_POINT, self._mission_page, lambda: self._lobby() is not None
        ):
            self._save_flow_diagnostic("soul_wager_missions_failed")
            return failure
        self.sleep(0.6)  # 等待任务列表展开
        before = self._wait(self._mission_page, 2.0)
        result = failure
        if before and before.waiting == 0:
            result = "暂无可领取的任务奖励"
        elif before and before.point:
            self._click_reference(
                *before.point, after_sleep=0.8
            )  # 不用确认：仅提交一次，下面等待任务页更新并核对筹码

            def taken():
                page = self._mission_page(dismiss_reward=True)
                if not page or page.waiting:
                    return None
                if (
                    before.tokens is not None
                    and page.tokens is not None
                    and page.tokens <= before.tokens
                ):
                    return None
                return page

            after = self._wait(taken, STUCK_SECONDS)
            if after:
                if before.tokens is not None and after.tokens is not None:
                    result = f"已领取任务奖励，共 {after.tokens - before.tokens} 筹码"
                else:
                    result = f"已领取 {before.waiting} 项任务奖励"
        if result == failure:
            self._save_flow_diagnostic("soul_wager_missions_failed")
        self.log_info(f"{LABEL}：{result}。")
        if self._mission_page():
            self._press("返回棋盘列表", missions.BACK_POINT, self._lobby, self._mission_page)
        return result

    # -- the token shop ---------------------------------------------------------------

    def _shop_page(self):
        """(chips, cards) of 魂之盘商店 while it is the page shown, else None."""
        frame = self.capture_frame()
        if not token_shop.on_shop(self._boxes(token_shop.TITLE_ROI, "商店标题", frame)):
            return None
        tabs = self._boxes(token_shop.TAB_ROI, "商店分页", frame)
        if not token_shop.tab_selected(frame, tabs):
            return None
        if token_shop.box_up(self._boxes(token_shop.BOX_ROI, "兑换窗口", frame)):
            return None
        if token_shop.bought_point(self._boxes(token_shop.BOUGHT_ROI, "购买完成", frame)):
            return None
        tokens = token_shop.read_tokens(self._boxes(token_shop.TOKENS_ROI, "筹码", frame))
        wares = token_shop.read_wares(self._boxes(token_shop.GRID_ROI, "商店道具", frame))
        return None if tokens is None or wares is None else (tokens, wares)

    def _window_up(self) -> bool:
        return token_shop.box_up(self._boxes(token_shop.BOX_ROI, "兑换窗口"))

    def _bought_up(self):
        return token_shop.bought_point(self._boxes(token_shop.BOUGHT_ROI, "购买完成"))

    def _close_bought(self) -> bool:
        """Press the 「购买完成」 window's button when it is up; False while it
        stays (it hides three cards and eats the next press)."""
        for _ in range(3):
            point = self._bought_up()
            if point is None:
                return True
            self._click_reference(*point, after_sleep=0.4)  # 不用确认：下一行等窗口关掉
            if self._wait(lambda: self._bought_up() is None, 2.0):
                return True
        return False

    def _amount_box(self):
        frame = self.capture_frame()
        if not token_shop.shows_chip(frame):
            return None
        return token_shop.read_box(
            self._boxes(token_shop.BOX_ROI, "兑换窗口", frame), chip_visible=True
        )

    def _wanted_wares(self) -> list[str]:
        settings = self._settings()
        if settings.get(SHOP_KEY) is not True:
            return []
        return token_shop.selection(settings.get(WARES_KEY))

    def _exchange(self) -> str:
        """仅在挑战成功、明确授权且清单有效时兑换。任一笔未核实就终止后续兑换。"""
        approved = self._wanted_wares()
        wanted = approved.copy()
        if not wanted:
            return "未开启兑换或未选择有效道具，已跳过"
        self.info_set("当前阶段", f"{LABEL}：兑换道具")
        if self._lobby() is None or not self._open_shop():
            self.log_info(f"{LABEL}：无法确认魂之盘商店，已跳过兑换。")
            return "未进入商店，已跳过兑换"
        got: list[str] = []
        reason = ""
        for _ in range(len(wanted)):

            def whole():
                seen = self._shop_page()
                if seen is None or any(one.bought is None for one in seen[1] if one.name in wanted):
                    return None
                return seen

            page = self._wait(whole, MOVE_SECONDS)
            if page is None:
                reason = "未能核实筹码余额或商品信息，已停止兑换"
                break
            tokens, wares = page
            buys = token_shop.plan(wares, tokens, wanted)
            if not buys:
                break
            ware, amount = buys[0]
            if not self._buy_ware(ware, amount, tokens, approved):
                reason = f"未能确认{ware.name}的兑换结果，请核对商店记录"
                break
            got.append(f"{ware.name}×{amount}")
            wanted.remove(ware.name)
            if not wanted:
                break
        self._leave_shop()
        words = "已兑换" + "、".join(got) if got else ""
        words = "。".join(filter(None, (words, reason))) or "筹码不足或道具已售罄，未兑换"
        self.log_info(f"{LABEL}：{words}。")
        return words

    def _open_shop(self) -> bool:
        def there():
            frame = self.capture_frame()
            return token_shop.on_shop(self._boxes(token_shop.TITLE_ROI, "商店标题", frame))

        if not self._press("商店", token_shop.BAG_POINT, there, lambda: self._lobby() is not None):
            self._save_flow_diagnostic("soul_wager_token_shop_failed")
            return False
        if self._wait(self._shop_page, MOVE_SECONDS) is not None:
            return True
        # Opened on another shop's tab: ours is in the list on the left.
        tab = token_shop.tab_point(self._boxes(token_shop.TAB_ROI, "商店分页"))
        if tab is None:
            return False
        self._click_reference(*tab, after_sleep=0.6)  # 不用确认：下一行看道具读到没有
        return self._wait(self._shop_page, MOVE_SECONDS) is not None

    def _buy_ware(self, ware, amount: int, tokens: int, approved: list[str]) -> bool:
        """Card → amount window → the amount → 「购买」, pressed once; counted
        only when the card then shows more bought and the chips went down."""

        if (
            ware.name not in approved
            or approved != self._wanted_wares()
            or not 0 < amount <= ware.left
        ):
            return False

        def opened():
            box = self._amount_box()
            return box if box is not None and box.name == ware.name else None

        def close():
            self._click_reference(
                *token_shop.CLOSE_POINT, after_sleep=0.4
            )  # 不用确认：下一行等窗口关掉
            self._wait(lambda: not self._window_up(), 2.0)

        self._click_reference(*ware.at, after_sleep=0.5)  # 不用确认：只打开一次，下面复核兑换窗口
        box = self._wait(opened, 2.0)
        if (
            box is None
            or not amount <= box.most <= ware.left
            or box.total != box.amount * ware.price
        ):
            self.log_info(f"{LABEL}：无法核实{ware.name}的兑换窗口或限购数量，已停止兑换。")
            if self._window_up():
                close()
            return False

        def shows(wanted: int):
            now = opened()
            return now if now is not None and now.amount == wanted else None

        if box.amount != amount and box.most == amount:
            self._click_reference(
                *token_shop.MAX_POINT, after_sleep=0.3
            )  # 不用确认：下一步重新识别商品、件数和筹码总价
            box = self._wait(lambda: shows(amount), 2.0)
        elif box.amount < amount:
            # 「可购买」有时显示限购余量，筹码不足以全部买下时逐次增加并复核。
            for count in range(box.amount + 1, amount + 1):
                self._click_reference(
                    *token_shop.MORE_POINT, after_sleep=0.2
                )  # 不用确认：下一行重新核实商品及数量
                box = self._wait(lambda count=count: shows(count), 2.0)
                if box is None or box.total != count * ware.price:
                    break
        total = amount * ware.price
        if (
            box is None
            or box.amount != amount
            or not amount <= box.most <= ware.left
            or box.total != total
            or total > tokens
            or box != opened()
            or approved != self._wanted_wares()
        ):
            self.log_info(f"{LABEL}：{ware.name}的兑换信息或授权发生变化，未点击购买。")
            if self._window_up():
                close()
            return False
        self._click_reference(
            *token_shop.BUY_POINT, after_sleep=0.6
        )  # 不用确认：只按一次，下面看商店变了没有

        self._wait(self._bought_up, 3.0)  # it comes about half a second after the press
        self._close_bought()

        def paid():
            page = self._shop_page()
            if page is None:
                return None
            after = next((one for one in page[1] if one.name == ware.name), None)
            done = after is not None and after.bought == ware.bought + amount
            return True if done and page[0] == tokens - total else None

        if self._wait(paid, STUCK_SECONDS):
            self.log_info(f"{LABEL}：已使用 {total} 筹码兑换 {ware.name}×{amount}。")
            return True
        if self._window_up():
            close()
        self._close_bought()
        self.log_info(
            f"{LABEL}：提交兑换后无法确认{ware.name}的限购次数或筹码余额，已停止，不会重复购买。"
        )
        self._save_flow_diagnostic("soul_wager_token_buy_failed")
        return False

    def _leave_shop(self) -> None:
        self._close_bought()
        if self._window_up():
            self._click_reference(*token_shop.CLOSE_POINT, after_sleep=0.5)  # 不用确认：下面等大厅
        self._click_reference(
            *token_shop.BACK_POINT, after_sleep=0.8
        )  # 不用确认：没回大厅就再点一次；回主页另有备案
        if self._wait(self._lobby, STUCK_SECONDS) is None:
            self._click_reference(
                *token_shop.BACK_POINT, after_sleep=0.8
            )  # 不用确认：_go_home 有回主页的备案
            self._wait(self._lobby, STUCK_SECONDS)

    # -- lobby ----------------------------------------------------------------------

    def _lobby(self):
        frame = self.capture_frame()
        listed = self._boxes(screen.LIST_ROI, "棋盘列表", frame)
        if not screen.is_lobby(listed):
            return None
        return screen.read_lobby(
            listed,
            self._boxes(screen.PANE_ROI, "关卡阶段", frame),
            self._boxes(screen.BUTTON_ROI, "挑战按钮", frame),
        )

    def _next_board(self):
        """The first board still to clear.  The game opens on the one looked
        at last, which may be a locked one (live 2026-12-25)."""
        lobby = self._choose_board(0)
        if lobby is None or lobby.to_play:
            return lobby
        for board in range(1, len(lobby.names) + 1):
            lobby = self._choose_board(board)
            if lobby is None or lobby.to_play or lobby.locked:
                return lobby
        return lobby

    def _choose_board(self, board: int):
        """The lobby with ``board`` selected; 0: the one the game selects."""

        def ready():
            lobby = self._lobby()
            whole = lobby is not None and lobby.board and (lobby.can_start or lobby.locked)
            return lobby if whole and board in (0, lobby.board) else None

        lobby = self._wait(ready, 2.0 if board else STUCK_SECONDS)
        if lobby is None and board:
            for _ in range(2):
                self._click_reference(
                    *screen.row_point(board), after_sleep=0.8
                )  # 不用确认：下一行看选中的盘，没换再点
                lobby = self._wait(ready, 3.0)
                if lobby is not None:
                    break
        if lobby is None:
            self._note_why(f"无法确认{LABEL}大厅中选中的棋盘")
            self._save_flow_diagnostic("soul_wager_board_failed")
        elif not lobby.locked:
            # Every board looked at, not only the one played: with all five
            # cleared the page showed the last one alone (4K clone 2026-12-27).
            run_state.note_board(lobby.board, bool(lobby.cleared), self._checked_account())
        return lobby

    def _start(self, lobby) -> Run | None:
        """Into the shop of a new run, or of our own one under way."""
        if not self._known_lobby(lobby):
            return None
        run = Run(lobby.board)
        if lobby.under_way:
            saved = run_state.load(self._checked_account())
            if (
                saved is None
                or saved.board != lobby.board
                or lobby.stage - saved.stage not in (0, 1)
            ):
                self._note_why(
                    f"「{lobby.selected}」有一局进行到第 {lobby.stage} 关，未找到匹配的本地存档。"
                    "已保留该对局，请手动处理后再启动任务"
                )
                return None
            run = saved
        # 不能凭先前的坐标点击挑战或确认。点击后只有确认商店出现，才能写入新存档。
        current = self._lobby()
        if current is None or replace(current, start=lobby.start) != lobby or self._reset_dialog():
            self._note_why("棋盘状态已变化或有弹窗遮挡，本次未开始挑战")
            return None
        lobby = current
        reset = lobby.cleared and not lobby.under_way
        if (
            not lobby.under_way
            and (old := run_state.load(self._checked_account()))
            and old.board == lobby.board
        ):
            run_state.forget(self._checked_account())  # 当前棋盘已没有进行中的对局，旧存档不再有效
        begin = self._ask_to_reset(lobby) if reset else lobby.start
        if begin is None:
            return None
        if not self._press("挑战", begin, self._shop_stage, None, retries=0):
            self._note_why("点击挑战后未能进入商店")
            self._save_flow_diagnostic("soul_wager_start_failed")
            return None
        if self._shop_stage() != (lobby.stage if lobby.under_way else 1):
            self._note_why("商店关卡与棋盘记录不符，已停止挑战")
            return None
        if not lobby.under_way:
            run_state.save(run, self._checked_account())
        self.sleep(1.0)  # 等待商品入场动画结束
        if reset:
            run_state.note_board(lobby.board, False, self._checked_account())
        if lobby.stage == 1 and not self._finish_tutorial():
            return None
        coins = self._coins(None)
        ours = self._gone_on_with(run, lobby, coins) if lobby.under_way else run
        if ours is None or not lobby.under_way and coins != run.coins:
            self._note_why(
                f"无法核实棋盘进度（当前魂币：{coins if coins is not None else '未识别'}，"
                f"存档：{run.coins}），已停止挑战"
            )
            self._save_flow_diagnostic("soul_wager_board_changed")
            return None
        run = ours
        if replace(run, tries=5) == Run(run.board):
            if not self._starts_as_known(run):
                return None
        elif lobby.under_way and not self._confirm_saved_unit(run):
            self._note_why("棋盘上的角色或等级与存档不符，已保留对局并停止挑战")
            return None
        run.tries = lobby.tries
        run_state.save(run, self._checked_account())
        return run

    def _gone_on_with(self, run: Run, lobby, coins: int | None) -> Run | None:
        """Our own run as the game has it now, ``coins`` being what it shows;
        None when somebody else played on.  It can have been stopped in the
        middle of a move, or in a fight before its end was written down.  Live
        2026-12-26: ended 2.5 s after a refresh, the board had a coin less
        than written down and was never gone on with."""
        then, run = run.then, replace(run, then=None)

        def shows(number: int | None) -> bool:
            return number is not None and coins == number

        if coins is None:
            return None
        before = shows(run.coins) or shows(run.shown)
        won = lobby.stage > run.stage
        fewer = lobby.tries < run.tries or (then is None and not before)
        if won or (fewer and coins == run.coins + LOST_COINS):
            more = WON_COINS if won else LOST_COINS
            run = replace(run, stage=lobby.stage, coins=run.coins + more, refreshes=0, shown=None)
            return run if coins == run.coins else None
        same = run if before else None  # nothing more was done
        if then is None:
            return same
        if then.pieces == run.pieces:  # a refresh
            made = 0 < run.coins - coins <= REFRESH_PRICE_MOST
            return replace(then, coins=coins) if made and not before else same
        had = {one.uid for one in run.pieces}
        bought = [one for one in then.pieces if one.uid not in had]
        if bought:
            if shows(then.coins) and self._look_for(then, bought[0]):
                return then
            if shows(then.coins) and not before:
                return replace(then, pieces=run.pieces)  # paid, but beside the board
            return same
        if same is None and not shows(then.coins):
            return None
        # The coins do not tell a sale or an upgrade, the unit does.
        piece = next((one for one in run.pieces if one not in then.pieces), None)
        if piece is None:
            return None
        card = self._look_for(run, piece)
        sale = len(then.pieces) < len(run.pieces)
        made = card is None if sale else card is not None and card.level > piece.level
        return then if made else run

    def _confirm_saved_unit(self, run: Run) -> bool:
        """魂币相同仍可能是另一局。用存档中的棋子位置、角色和等级交叉验证。"""
        unit = min(
            (piece for piece in run.pieces if piece.item.is_unit),
            key=lambda piece: piece.level,
            default=None,
        )
        if unit is None:
            return True  # 卖出最后一名角色后被中断，只有地块可见
        card = self._look_for(run, unit)
        return card is not None and card.level == unit.level

    def _look_for(self, run: Run, piece: Piece) -> screen.Card | None:
        found = self._find_piece(run, piece)
        self._close_card()
        self._missed.clear()
        return found and found[1]

    def _reset_dialog(self) -> tuple[int, int] | None:
        return screen.reset_confirm(self._boxes(screen.RESET_ROI, "重置窗口"))

    def _ask_to_reset(self, lobby) -> tuple[int, int] | None:
        """「重新挑战」 of a cleared board asks 「重置通关记录」 first: its record is
        gone from 「确认」 on (live 2026-12-26), so only when the player said so.
        Where that 「确认」 is."""

        def allowed():
            settings = self._settings()
            return (
                settings.get(AGAIN_KEY) is True
                and settings.get(BOARD_KEY) == BOARD_CHOICES[lobby.board]
            )

        if not allowed():
            self._note_why(
                f"「{lobby.selected}」已通关。若需重打，请指定该棋盘并启用「{AGAIN_KEY}」"
            )
            return None
        if not self._press("重新挑战", lobby.start, self._reset_dialog, None, retries=0):
            self._note_why("未识别到重置通关记录的确认窗口，已停止挑战")
            self._save_flow_diagnostic("soul_wager_again_failed")
            return None
        confirm = self._reset_dialog()
        if confirm is None or not allowed():
            self._note_why("重置选项或确认窗口已变化，未重置通关记录")
            return None
        self.log_info(f"{LABEL}：按设置重置「{lobby.selected}」的通关记录，从第 1 关重新挑战。")
        return confirm

    def _starts_as_known(self, run: Run) -> bool:
        """The unit a run starts with is where data/season.json says: a new
        season may start otherwise, and then nothing may be dragged about."""
        units = [piece for piece in run.pieces if piece.item.is_unit]
        for _ in range(3):
            found = [self._look_for(run, piece) for piece in units]
            if units and all(
                card and card.level == piece.level for piece, card in zip(units, found)
            ):
                return True
            if not self._tutorial_shown():
                break
            if not self._finish_tutorial():
                return False  # 对局归属已确认，保留存档以便手动完成教学后继续。
        run_state.forget(self._checked_account())
        self._note_why("开局棋子或等级与本赛季数据不符，未购买棋子，请检查赛季或更新工具")
        self._save_flow_diagnostic("soul_wager_start_changed")
        return False

    def _tutorial_shown(self) -> bool:
        return screen.talks(self._boxes((0, 0, 1920, 1080), "教学对话"))

    def _finish_tutorial(self) -> bool:
        """仅在本工具已确认的对局中推进教学，每次点击前重新核实对话。"""
        if not self._tutorial_shown():
            return True
        self.log_info(f"{LABEL}：已识别新手教学，正在继续对话。")
        for _ in range(TUTORIAL_PRESSES):
            self._click_reference(
                *screen.CLOSE_CARD_POINT, after_sleep=0.5
            )  # 不用确认：点击棋盘下方空白处，下面复核教学是否结束
            if not self._tutorial_shown():
                self.sleep(0.6)  # 两句之间有短暂空白
                if not self._tutorial_shown():
                    return True
        self._note_why("新手教学对话未结束，请手动完成教学后再试")
        self._save_flow_diagnostic("soul_wager_tutorial_failed")
        return False

    # -- shop -----------------------------------------------------------------------

    def _shop_stage(self) -> int | None:
        frame = self.capture_frame()
        return screen.shop_stage(
            self._boxes(screen.SHOP_TITLE_ROI, "商店", frame),
            self._boxes(screen.SHOP_BUTTONS_ROI, "开战按钮", frame),
        )

    def _coins(self, expected: int | None) -> int | None:
        """The coins on screen; what they should be when they cannot be read.
        Another number than that counts only when it is read three times: one
        「4」 for 13 (live 2026-12-26) made a refresh look as if it had failed."""
        reads: list[int] = []
        self._coins_read = True
        for _ in range(6):
            read = screen.read_coins(self._boxes(screen.COINS_ROI, "魂币"))
            if read is not None and read > (COINS_MOST if expected is None else expected + 20):
                read = None  # 「826」 for 26 (live 2026-12-25): the chip read as a digit
            if expected is not None and read != expected and str(expected).endswith(str(read)):
                read = None  # 「4」 three times for 14 (live 2026-12-26): its first digit was lost
            if read is not None:
                reads.append(read)
                if read == expected or reads.count(read) >= (2 if expected is None else 3):
                    return read
            self.sleep(0.25)
        self._coins_read = False
        return expected

    def _tags(self) -> tuple[screen.Tag, ...]:
        frame = self.capture_frame()
        return screen.read_tags(
            *(self._boxes(roi, f"价格{row}", frame) for row, roi in enumerate(screen.PRICE_ROIS, 1))
        )

    def _shop(self, run: Run, name: str, stages: int) -> bool:
        """Spend the stage's coins, one move at a time."""
        like = closest_board(name, stages, run.board)
        build, judge = build_for(like), Judge(like, run.stage)
        if run.stage == 1 and not self._finish_tutorial():
            return False
        offers = self._read_offers()
        if offers is None:
            return False
        failed = 0
        stuck: set[int] = set()
        for _ in range(MOVES_MAX):
            state = planner.State(
                coins=run.coins,
                offers=tuple(offers),
                pieces=run.pieces,
                refreshes=run.refreshes,
                last=run.stage == stages,
                tries=run.tries,
                capped=run.capped,
                stuck=frozenset(stuck),
            )
            move = planner.next_move(state, build, judge)
            if move.kind == planner.BATTLE:
                if known_board(name, stages):
                    self.log_info(
                        f"{LABEL}：第 {run.stage} 关估计胜率 {judge.chance(run.pieces):.0%}。"
                    )
                return True
            self.log_info(
                f"{LABEL}：第 {run.stage} 关剩余 {run.coins} 魂币，{move.kind}：{move.why}"
            )
            run.then = self._once_done(run, move, state)
            run_state.save(run, self._checked_account())
            coins = run.coins
            if move.kind == planner.REFRESH:
                paid = self._refresh(run, state.refresh_price)
                # Read anew also when the coins say no: buying from a list that
                # is no longer there takes something else (live 2026-12-26).
                before, offers = offers, self._read_offers()
                if offers is None:
                    return False
                changed = [one.item_id for one in before] != [one.item_id for one in offers]
                run.refreshes = run.refreshes + 1 if paid or changed else planner.LAST_REFRESHES
            elif move.kind == planner.BUY:
                offer = offers[move.slot]
                if not self._buy(run, offer, move.piece):
                    failed += 1
                # Either way it is not asked for again.
                offers[move.slot] = replace(offer, sold=True)
                if getattr(self, "_beside", 0) >= BESIDE_MAX:
                    run.then = None
                    run_state.save(run, self._checked_account())
                    why = BESIDE_WHY.format(n=self._beside)
                    self._note_why(why)
                    self.no_redo(why)  # from 主页 again it would only buy more
                    self._save_flow_diagnostic("soul_wager_beside_board")
                    return False
            elif move.kind == planner.RESERVE:
                self._reserve(move.slot)
                offers[move.slot] = replace(offers[move.slot], reserved=True)
            elif move.kind in (planner.UPGRADE, planner.SELL):
                action = self._upgrade if move.kind == planner.UPGRADE else self._sell
                if not action(run, move.piece):
                    failed += 1
                    stuck.add(move.piece.uid)
            else:
                self._note_why("无法确认下一步布阵操作，已停止挑战")
                return False
            run.then = None
            if move.kind in (planner.UPGRADE, planner.SELL):
                run.shown = coins if run.shown is None else run.shown
            elif run.coins != coins:
                run.shown = None
            run_state.save(run, self._checked_account())
            if failed >= FAILED_MOVES_MAX:
                self._note_why("多次操作未生效，棋盘状态可能与存档不符")
                self._save_flow_diagnostic("soul_wager_moves_failed")
                return False
        self._note_why("本关布阵次数超过上限，已停止挑战")
        return False

    @staticmethod
    def _once_done(run: Run, move: planner.Move, state: planner.State) -> Run | None:
        """The run as it will be when ``move`` goes as planned."""
        then, piece = replace(run, then=None), move.piece
        then.shown = None
        if move.kind == planner.REFRESH:
            then.coins -= state.refresh_price
            then.refreshes += 1
        elif move.kind == planner.BUY:
            then.coins -= state.offers[move.slot].price
            then.add(piece)
        elif move.kind == planner.UPGRADE:
            then.coins -= piece.item.upgrades[piece.level]
            then.set_level(piece.uid, piece.level + 1)
            then.shown = run.coins if run.shown is None else run.shown
        elif move.kind == planner.SELL:
            then.coins += (piece.item.price + 1) // 2
            then.remove(piece.uid)
            then.shown = run.coins if run.shown is None else run.shown
        else:
            return None  # 预约 costs nothing
        return then

    def _read_offers(self) -> list[planner.Offer] | None:
        offers = []
        for slot, tag in enumerate(self._tags()):
            card = None if tag.sold else self._open_card(screen.OFFER_POINTS[slot])
            if card is None and not tag.sold and self._tutorial_shown():
                if not self._finish_tutorial():
                    return None
                card = self._open_card(screen.OFFER_POINTS[slot])
            if card is None:
                if not tag.sold:
                    self._unread += 1
                    self.log_info(f"{LABEL}：第 {slot + 1} 个商品名称无法识别，已跳过。")
                    if self._unread == 1:
                        self._save_flow_diagnostic("soul_wager_offer_unread_failed")
                offers.append(planner.Offer(slot, run_state.START[0].item_id, 0, sold=True))
                continue
            price = item(card.item_id).price
            if tag.sale is not None and tag.sale < price:
                price = tag.sale
            offers.append(planner.Offer(slot, card.item_id, price, reserved=tag.reserved))
        self._close_card()
        self.log_info(
            f"{LABEL}：商品 "
            + "、".join(f"{one.item.name} {one.price}" for one in offers if not one.sold)
        )
        return offers

    def _open_card(self, point) -> screen.Card | None:
        """Press a figure and read its card, the same on two looks."""
        for _ in range(2):
            self._click_reference(*point, after_sleep=0.35)  # 不用确认：下面读卡片，没开再点一次
            last = []

            def read():
                card = self._card()
                same = card is not None and card in last
                last.append(card)
                return card if same else None

            card = self._wait(read, CARD_SECONDS)
            if card is not None:
                return card
        return None

    def _card(self) -> screen.Card | None:
        frame = self.capture_frame()
        for roi in screen.CARD_ROIS:
            card = screen.read_card(self._boxes(roi, "卡片", frame))
            if card is not None:
                return card
        return None

    def _close_card(self) -> None:
        for _ in range(3):
            self._click_reference(
                *screen.CLOSE_CARD_POINT, after_sleep=0.3
            )  # 不用确认：下一行看卡片还在不在
            if self._card() is None:
                return

    def _drag(self, start, end, turns: int = 0, before_drop=None) -> None:
        height, width = self.capture_frame().shape[:2]
        scale = (width / 1920, height / 1080)
        self._checked_account()
        self._post_drag(
            (round(start[0] * scale[0]), round(start[1] * scale[1])),
            (round(end[0] * scale[0]), round(end[1] * scale[1])),
            DRAG_SECONDS,
            right_clicks=turns,
            stay=True,
            **({"before_drop": before_drop} if before_drop else {}),
        )
        self.sleep(0.4)

    def _piece_left_in_hand(self) -> bool:
        words = "".join(box.name for box in self._boxes(screen.SELL_ROI, "出售区"))
        return screen.SELL_WORD in words

    def _buy(self, run: Run, offer: planner.Offer, piece: Piece) -> bool:
        end = screen.cell_point(piece.at)
        fits: list[bool] = []
        # The head of a unit hides the cell above the one it stands on.
        heads = {
            (x, y - 1) for x, y in (one.at for one in run.pieces if one.item.is_unit and one.at)
        }
        for _ in range(2):
            refused = bool(fits)  # let go over it, and the game did not take it
            fits.clear()
            frame = self.capture_frame()
            before, unseen = screen.lit_cells(frame), heads | screen.glowing_cells(frame)
            self._drag(
                screen.OFFER_POINTS[offer.slot],
                end,
                piece.turns,
                before_drop=lambda turn, before=before, unseen=unseen, refused=refused: (
                    self._turned_right(piece, turn, fits, before, unseen, refused)
                ),
            )
            sold = self._wait(lambda: self._tags()[offer.slot].sold, MOVE_SECONDS)
            if not sold:
                # A piece dropped beside its place is bought all the same, and
                # its card lies over the shop (live 2026-12-26).
                self._close_card()
                sold = self._tags()[offer.slot].sold
            if sold:
                run.coins = self._coins(run.coins - offer.price)
                if not fits:
                    self.log_info(
                        f"{LABEL}：{offer.item.name} 已购买，未能放到 {piece.at}，暂留在棋盘外。"
                    )
                    self._close_card()  # of that piece: it can lie over the next move
                    self._beside = getattr(self, "_beside", 0) + 1
                    return False
                self._beside = 0
                run.add(piece)
                return True
        self.log_info(
            f"{LABEL}：{offer.item.name} 放置失败（目标 {piece.at}，旋转 {piece.turns} 次）。"
        )
        return False

    def _turned_right(
        self,
        piece: Piece,
        turn,
        fits: list[bool],
        before=((), ()),
        unseen=frozenset(),
        refused=False,
    ) -> bool:
        """The held piece lies over the cells it was meant for: seen by the
        green under it, and turned on until it does.  The game sometimes takes
        no notice of a right click; the piece then took other cells, and what
        was bought later had no room (4K clone 2026-12-26, a lost run).

        ``before``: the green and red cells while nothing was held.  Clothes,
        not light: 鲁－小红帽's cloak made two cells red (live 2026-12-26).
        ``unseen``: cells whose light can not be told, behind the head of
        another unit or on a glowing tile.
        ``refused``: the same was let go a moment ago and not taken."""
        wanted = cells_at(piece.item_id, piece.at, piece.turns)
        hidden = {piece.at, (piece.at[0], piece.at[1] - 1)}  # behind the figure
        if piece.item.is_tile:
            # A held tile hangs a row above the cells it will take (live
            # 2026-12-26: 诅咒地块 covered the light of one of its own).
            hidden |= {(x, y - 1) for x, y in wanted}
        # Where it could stand at all, however it is turned.
        reach = {(x, y) for x in range(SIZE) for y in range(SIZE)} & {
            (piece.at[0] + x, piece.at[1] + y)
            for a, b in ((one[0] - piece.at[0], one[1] - piece.at[1]) for one in wanted)
            for x, y in ((a, b), (-b, a), (-a, -b), (b, -a))
        }
        looks: list[tuple[frozenset, frozenset]] = []
        clothes, red_clothes = frozenset(before[0]), frozenset(before[1])
        # Whether these are lit can not be seen: 达非－机智恋人 was not let go
        # over a cell behind another unit's head (live 2026-12-26).
        covered = hidden | set(unseen) | clothes | red_clothes
        turned = 0
        if refused:
            self._turn_by_all_four(piece, turn, covered)

        def fitting(dark: frozenset | set = frozenset()) -> bool:
            """Nothing speaks against this turn, and all its cells are lit but
            those of ``dark``.  Red counts as lit: it may be the figure's own
            clothes, and what may not stand there no turn would help."""
            green, red = looks[-1]
            red = (red & reach) - green - red_clothes
            # After a right click too many, red behind the figure is taken
            # for light: 拉德尔－孤独生还者 was let go half off the floor
            # (live 2026-12-26).
            astray = red - wanted - (set() if turned else hidden)
            # The light of a cell can run over into the one below (live
            # 2026-12-26); it counts where another turn would light that one.
            over = {(x, y + 1) for x, y in wanted & green} - reach
            beside = green - clothes - wanted - over - (hidden if dark else set())
            return not astray and not beside and wanted <= green | red | dark

        def look() -> bool:
            looks.append(screen.lit_cells(self.capture_frame()))
            return fitting()

        # Of its cells, those no turn next to this one would light.
        own = wanted.difference(
            *(
                {(piece.at[0] + x, piece.at[1] + y) for x, y in turned_cells(piece, turns)}
                for turns in (piece.turns + 1, piece.turns + 3)
            )
        )
        for turned in range(MORE_TURNS + 1):
            before_this = len(looks)

            def shown_once(before_this=before_this) -> bool:
                """Figures move, and hide now one cell and now another:
                帕莱特－惊悚之梦 lay right and was never let go, no single look
                saw all three (live 2026-12-27)."""
                return any(own & green - clothes for green, _red in looks[before_this:])

            # The right clicks are nearly always taken: the planned turn may
            # be hidden whole, any after it has to be seen.
            if self._wait(look, TURN_SECONDS) or (
                fitting(covered) and (not turned or not wanted <= covered or shown_once())
            ):
                fits.append(True)
                if turned:
                    self.log_info(f"{LABEL}：{piece.item.name} 额外旋转 {turned} 次后已对齐。")
                return True
            if turned < MORE_TURNS:
                turn()
        shown = "；".join(sorted({f"绿 {sorted(green)} 红 {sorted(red)}" for green, red in looks}))
        self.log_info(
            f"{LABEL}：{piece.item.name} 无法对齐目标格 {sorted(wanted)}，实际识别到{shown}。"
        )
        if not self._misfit_kept:
            self._misfit_kept = True
            self._save_flow_diagnostic("soul_wager_drag_misfit")
        return False

    def _turn_by_all_four(self, piece: Piece, turn, covered: frozenset) -> None:
        """Turn the held piece to ``piece.turns`` by its light in all four.

        About one in 25 is picked up turned already.  布莱德－使徒 was, once, on
        a cell where the only light to be seen is green in both turns: let go
        half off the board, twice, and not bought (live 2026-12-27)."""

        def differ(ahead: int, seen: frozenset, clicks: int) -> int:
            turns = piece.turns + ahead + clicks
            light = {(piece.at[0] + x, piece.at[1] + y) for x, y in turned_cells(piece, turns)}
            dark = {(x, y - 1) for x, y in light} if piece.item.is_tile else set()
            on_board = {(x, y) for x, y in light if 0 <= x < SIZE and 0 <= y < SIZE}
            return len((on_board ^ seen) - covered - dark)

        looks = []
        for clicks in range(4):
            if clicks:
                turn()
            self.sleep(TURN_SECONDS)
            looks.append(frozenset().union(*screen.lit_cells(self.capture_frame())))
        # Where they do not tell: once ahead, the way it was seen.
        ahead = min(
            (1, 2, 3, 0),
            key=lambda ahead: sum(differ(ahead, seen, n) for n, seen in enumerate(looks)),
        )
        self.log_info(f"{LABEL}：{piece.item.name} 初始朝向偏转 {ahead} 次，正在调整。")
        for _ in range((1 - ahead) % 4):  # three clicks were made
            turn()
        self.sleep(TURN_SECONDS)

    def _reserve(self, slot: int) -> None:
        self._click_reference(
            *screen.LOCK_POINTS[slot], after_sleep=0.6
        )  # 不用确认：没预约到只是少一个想要的商品

    def _refresh(self, run: Run, price: int) -> bool:
        before = run.coins
        self._click_reference(*screen.REFRESH_POINT, after_sleep=1.0)  # 不用确认：下面看魂币变少
        run.coins = self._coins(before - price)
        return run.coins < before

    def _find_piece(self, run: Run, piece: Piece):
        """Where a press opens the card of ``piece``, and the card."""
        cells = sorted(
            cells_at(piece.item_id, piece.at, piece.turns), key=lambda c: (c == piece.at, -c[1])
        )
        for cell in cells[:4]:
            point = screen.grab_point(cell)
            card = self._open_card(point)
            if card is not None and card.item_id == piece.item_id:
                return point, card
        self.log_info(f"{LABEL}：未在 {piece.at} 找到 {piece.item.name}。")
        self._missed[piece.uid] += 1
        if self._missed[piece.uid] >= MISSED_MOST:
            self._not_there(run, piece)
        return None

    def _not_there(self, run: Run, piece: Piece) -> None:
        """Do not count on it any more: its cells are free for others."""
        self.log_info(f"{LABEL}：{piece.item.name} 已不在 {piece.at}，从布阵记录中移除。")
        run.remove(piece.uid)
        del self._missed[piece.uid]  # the next one bought may get its number

    def _upgrade(self, run: Run, piece: Piece) -> bool:
        found = self._find_piece(run, piece)
        if found is None:
            return False
        _point, card = found
        run.set_level(piece.uid, card.level)
        cost = piece.item.upgrades[min(card.level, len(piece.item.upgrades) - 1)]
        if card.upgrade is None or not screen.upgrade_lit(self.capture_frame(), card.upgrade):
            coins = self._coins(None)
            if card.upgrade is not None and (coins is None or coins < cost):
                # A lone 「0」 is not read: we had fewer coins than we thought.
                run.coins = min(cost - 1, run.coins if coins is None else coins)
                self._close_card()
                return True
            self.log_info(f"{LABEL}：{piece.item.name} 已达到当前升级上限 +{card.level}。")
            self._close_card()
            run.capped |= {piece.item_id}
            return True
        self._click_reference(*card.upgrade, after_sleep=0.4)  # 不用确认：下面看等级有没有加

        def raised():
            now = self._card()
            return now if now is not None and now.level > card.level else None

        now = self._wait(raised, MOVE_SECONDS)
        self._close_card()
        before = run.coins
        run.coins = self._coins(before - cost if now is not None else before)
        if now is None and run.coins > before - cost:
            return False
        # Paid, but no 「+5」 read after the last one (live 2026-12-25).
        run.set_level(piece.uid, card.level + 1 if now is None else now.level)
        return True

    def _sell(self, run: Run, piece: Piece) -> bool:
        found = self._find_piece(run, piece)
        self._close_card()
        if found is None:
            return False
        before = run.coins

        def held(_turn) -> bool:
            self._wait(self._piece_left_in_hand, TURN_SECONDS)
            self.sleep(0.2)  # it follows the pointer a little behind
            return True  # let go either way: the word may be another in some language

        self._drag(found[0], screen.SELL_POINT, before_drop=held)
        self._wait(lambda: not self._piece_left_in_hand(), MOVE_SECONDS)
        run.coins = self._coins(before + (piece.item.price + 1) // 2)
        if run.coins <= before or not self._coins_read:
            card = self._open_card(found[0])
            self._close_card()
            if card is not None and card.item_id == piece.item_id:
                run.coins = min(run.coins, before)  # still there: nothing was paid
                return False
            if run.coins <= before:
                # It can end beside the board, and fights no more (live 2026-12-26).
                self._not_there(run, piece)
                return False
        run.remove(piece.uid)
        del self._missed[piece.uid]
        return True

    # -- fight ----------------------------------------------------------------------

    def _result(self):
        frame = self.capture_frame()
        buttons = self._boxes(screen.RESULT_BUTTONS_ROI, "结果按钮", frame)
        if not any(screen.LEAVE_WORD in read_text(box.name) for box in buttons):
            return None
        return screen.read_result(self._boxes(screen.RESULT_ROI, "战斗结果", frame), buttons)

    def _fight(self):
        self._close_card()
        if not self._shop_stage() or not self._press(
            "开战", screen.BATTLE_POINT, lambda: not self._shop_stage(), None, retries=0
        ):
            self._note_why("未能确认战斗已开始")
            self._save_flow_diagnostic("soul_wager_battle_failed")
            return None

        looks = count(1)

        def over():
            first = self._result()
            if first is None:
                if next(looks) % FIGHT_LOOKS == 0 and not self._finish_tutorial():
                    return STOPPED
                return None
            self.sleep(0.5)  # the buttons slide in
            second = self._result()
            return second if second == first else None

        result = wait_for(over, FIGHT_MAX_SECONDS, sleep=self.sleep, poll=0.8)
        if result == STOPPED:
            return None
        if result is None:
            self._note_why("等待战斗结算超时")
            self._save_flow_diagnostic("soul_wager_result_failed")
        return result


__all__ = ["SoulWagerTask"]
