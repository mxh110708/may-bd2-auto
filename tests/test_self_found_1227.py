"""回归跑图时的窗口像素偏差、角色卡 3 的主线出口提示。"""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cv2

from src.tasks.map_trade import collector
from src.tasks.map_trade.models import CARD_BY_ID, CollectionResult, NavigationResult, ScreenState
from src.tasks.map_trade.navigator import Navigator
from src.tasks.map_trade.navigator_sandbox import STORY_NOT_CLEARED, story_not_cleared_failure
from src.utils import game_size, player_fix
from tests.test_game_size import Clock as SizeClock
from tests.test_game_size import PutBack, Recorder, executor, reset
from tests.test_manual_resolution_ui import _FakeBackend, _FakeDeviceManager
from tests.test_page_lookalikes import navigator_with_real_ocr

PAGES = Path(__file__).parent / "fixtures" / "map_trade" / "map_pages"


class TwoPixelsOffTest(unittest.TestCase):
    def setUp(self):
        reset()
        self.enterContext(
            mock.patch.dict(game_size._last_failed_square, at=float("-inf"), window=None)
        )
        self.addCleanup(reset)

    def _resize(self, found, gives=None, why=""):
        calls = []

        def resize(_executor, target=game_size.FIX_SIZE):
            calls.append(target)
            if why:
                return why
            size = gives or target
            found.device_manager.capture_method.width = size[0]
            found.device_manager.capture_method.height = size[1]
            game_size._to_restore.clear()
            game_size._to_restore.update(
                id=next(game_size._restore_ids),
                manager=found.device_manager,
                result="the window before",
                borderless=False,
            )
            return ""

        resize.calls = calls
        return resize

    def _run(self, size, resize_kw=None, full=False):
        found = executor(*size)
        resize = self._resize(found, **(resize_kw or {}))
        task, clock, put_back, during = Recorder(found), SizeClock(), PutBack(), []
        with mock.patch.object(game_size, "fills_screen", lambda _e: full):
            with game_size.fixed_for_run(
                task, restore=put_back, resize=resize, sleep=clock.sleep, monotonic=clock
            ):
                during.append(game_size.current_size(found))
        return task, resize, put_back, during[0]

    def test_the_players_window_is_made_exactly_1080p_and_given_back(self):
        task, resize, put_back, during = self._run((1918, 1078))
        self.assertEqual([(1920, 1080)], resize.calls)
        self.assertEqual((1920, 1080), during)
        self.assertEqual(1, len(put_back.entries))
        self.assertIn("1918×1078", task.infos[0][0])
        self.assertEqual([], task.warnings)  # nothing for the player to do

    def test_each_size_goes_to_the_one_it_misses(self):
        for size, target in (((2558, 1438), (2560, 1440)), ((3839, 2160), (3840, 2160))):
            with self.subTest(size=size):
                reset()
                self.assertEqual([target], self._run(size)[1].calls)

    def test_exact_sizes_are_not_touched(self):
        for size in game_size.SUPPORTED_SIZES:
            with self.subTest(size=size):
                task, resize, put_back, _during = self._run(size)
                self.assertEqual([], resize.calls)
                self.assertEqual([], put_back.entries)
                self.assertEqual({}, task.info)

    def test_the_games_own_full_screen_is_left_alone(self):
        self.assertEqual([], self._run((2558, 1440), full=True)[1].calls)

    def test_real_resize_and_restore_path_uses_physical_client_area(self):
        # 用虚拟 Win32 后端跑完整的窗口检查、调整、截图刷新、还原流程。
        initial = (50, 30, 1968, 1110)
        backend = _FakeBackend(rect=initial)
        manager = _FakeDeviceManager()
        window = manager.hwnd_window
        window.client_width, window.client_height = backend.client_size
        task = Recorder(SimpleNamespace(device_manager=manager))
        method = manager.capture_method = SimpleNamespace(width=1918, height=1078)

        def frame():
            method.width, method.height = backend.client_size

        method.get_frame = frame
        with (
            mock.patch("src.ui.manual_resolution.Win32WindowBackend", return_value=backend),
            mock.patch("src.utils.clone_desktop.in_clone", return_value=False),
        ):
            with game_size.fixed_for_run(task):
                self.assertEqual((1920, 1080), backend.client_size)
                self.assertEqual((1920, 1080), game_size.current_size(task.executor))
            self.assertEqual(initial, backend.rect)
            self.assertFalse(task.warnings)
            self.assertFalse(game_size._to_restore)

    def test_letterboxing_and_full_screen_do_not_resize_the_game(self):
        for client, bounds in (
            ((1918, 1200), (0, 0, 2560, 1440)),
            ((1918, 1078), (0, 0, 1918, 1078)),
        ):
            with self.subTest(client=client):
                backend = _FakeBackend(rect=(0, 0, *client), monitor_bounds=bounds)
                found = executor(1918, 1078)
                window = found.device_manager.hwnd_window
                window.hwnd, window.client_width, window.client_height = 42, *client
                resize = mock.Mock()
                with mock.patch(
                    "src.ui.manual_resolution.Win32WindowBackend", return_value=backend
                ):
                    game_size.fix_or_warn(Recorder(found), resize=resize)
                resize.assert_not_called()

    def test_clone_keeps_its_own_cover_and_drift_memory(self):
        found = executor(2559, 1440)
        found.device_manager.hwnd_window.hwnd = 42
        game_size.note_window_size(42, (2560, 1440))
        game_size.request_drift_restore(42, (3840, 2160))
        with (
            mock.patch("src.utils.clone_desktop.in_clone", return_value=True),
            mock.patch.object(game_size, "_cover_clone_window", return_value=True) as cover,
            mock.patch.object(game_size, "resize_to_fix") as resize,
            game_size.fixed_for_run(Recorder(found)),
        ):
            cover.assert_called_once_with(found)
            resize.assert_not_called()
        self.assertEqual((2560, 1440), game_size.known_supported_size(42))
        self.assertEqual((3840, 2160), game_size.pending_drift_restore(42))

    def test_a_window_that_cannot_be_changed_runs_on_without_a_warning(self):
        task, resize, _put_back, during = self._run((1918, 1078), {"why": "游戏窗口已最小化"})
        self.assertEqual((1918, 1078), during)
        self.assertEqual([], task.warnings)
        self.assertIn("游戏窗口已最小化", task.infos[0][0])
        # ... nor tried again for every item of 一键日常.
        self.assertEqual([], self._run((1918, 1078))[1].calls)

    def test_a_size_that_does_not_take_is_given_back(self):
        task, _resize, put_back, _during = self._run((1918, 1078), {"gives": (1919, 1079)})
        self.assertEqual([], task.warnings)
        self.assertIn("1919×1079", task.infos[0][0])
        self.assertEqual(1, len(put_back.entries))

    def test_why_it_matters_the_teleport_page_icon(self):
        # A real 传送页 drawn two pixels smaller: found at 1920x1080, not at
        # 1918x1078 (cubic, the sharper of the two ways to shrink it).
        nav = navigator_with_real_ocr()
        frame = cv2.imread(str(PAGES / "ruins_front_teleport_page_cn_4k_clone_1080.jpg"))
        self.assertEqual("direct_teleport", nav._detect_map_page_mode(frame).mode.value)
        small = cv2.resize(frame, (1918, 1078), interpolation=cv2.INTER_CUBIC)
        self.assertEqual("unknown", nav._detect_map_page_mode(small).mode.value)


class DeadExitTest(unittest.TestCase):
    """角色卡3: 地下秘密拍卖场 -> 禁闭室."""

    MENU = "旅馆 商店 探索告示板"

    def setUp(self):
        self.card = CARD_BY_ID["Q_cp3"]
        self.town, self.auction, self.cell = self.card.targets[:3]

    def _navigator(self, nav_failure):
        header = "战斗Ⅰ地下秘密拍卖场"
        vision = SimpleNamespace(
            capture=lambda: SimpleNamespace(shape=(1440, 2560, 3)),
            click_client=lambda *_a, **_k: None,
            simplify=lambda text: text,
            ocr_text=lambda *_a, **_k: "",
            ocr_boxes=lambda *_a, **_k: [],
        )
        task = SimpleNamespace(
            sleep=lambda *_a: None, info_set=lambda *_a: None, log_info=lambda *_a: None
        )
        navigator = Navigator(task, vision)
        navigator._status = lambda *_a: None
        navigator.ensure_small_minimap = lambda: True
        navigator._open_field_map = lambda: header
        navigator._field_map_header = lambda: header
        navigator._close_field_map = lambda: None
        navigator._confirm_exit_walk_question = lambda _here: False

        def trip(*_entries):
            navigator._nav_failure = nav_failure
            return None if nav_failure else "艾琳"

        navigator._travel_via_nav_menu = trip
        navigator.current_collection_target = lambda _card: self.town.key
        return navigator

    def _walk(self, navigator):
        with mock.patch("src.tasks.map_trade.navigator_sandbox.WALK_LABEL_KNOWN_READ_TIMEOUT", 0):
            return navigator._walk_to_collection_map(self.card, self.auction, self.cell)

    def test_no_erin_on_this_card_leads_the_reason(self):
        navigator = self._navigator(story_not_cleared_failure(self.MENU))
        self.assertFalse(navigator._npc_trip_reached(self.card, "艾琳", self.town))
        result = self._walk(navigator)
        self.assertFalse(result.success)
        self.assertTrue(result.message.startswith(STORY_NOT_CLEARED), result.message)
        self.assertIn("区域地图上点禁闭室出口没有反应", result.message)

    def test_other_causes_keep_the_old_words(self):
        for failure in ("", "没按到小地图的≡按钮：-"):
            with self.subTest(failure=failure):
                navigator = self._navigator(failure)
                navigator._npc_trip_reached(self.card, "艾琳", self.town)
                self.assertEqual("区域地图上点禁闭室出口没有反应", self._walk(navigator).message)

    def test_another_cards_menu_says_nothing_about_this_one(self):
        navigator = self._navigator(story_not_cleared_failure(self.MENU))
        navigator._npc_trip_reached(CARD_BY_ID["Q_cp2"], "艾琳", CARD_BY_ID["Q_cp2"].targets[0])
        self.assertNotIn(STORY_NOT_CLEARED, self._walk(navigator).message)

    def test_a_later_success_or_unreadable_menu_clears_the_old_hint(self):
        for entry in ("艾琳", None):
            with self.subTest(entry=entry):
                navigator = self._navigator(story_not_cleared_failure(self.MENU))
                navigator._npc_trip_reached(self.card, "艾琳", self.town)
                navigator._nav_failure = "未识别到导航菜单"
                navigator._travel_via_nav_menu = lambda *_a: entry
                navigator._npc_trip_reached(self.card, "艾琳", self.town)
                self.assertNotIn(STORY_NOT_CLEARED, self._walk(navigator).message)

    def test_failed_return_after_the_first_blocked_exit_keeps_the_map_name(self):
        # 出口无响应后才尝试经艾琳返回主城，第二步失败时仍需说明具体出口。
        navigator = self._navigator(story_not_cleared_failure(self.MENU))
        navigator.prepare_collection_main_area = lambda *_a, **_kw: NavigationResult(
            False, ScreenState.SANDBOX, story_not_cleared_failure(self.MENU)
        )
        run = object.__new__(collector.Collector)
        run.task = SimpleNamespace(log_warning=mock.Mock(), info_set=mock.Mock())
        run.navigator = navigator
        run.steal_in_town = None
        run._status = run._stage = mock.Mock()
        run._go_to_collection_target = mock.Mock(return_value=self._walk(navigator))
        run._skip_card = mock.Mock()
        run._collect_maps(self.card, set(), SimpleNamespace(submaps=0))
        card, reason, _ = run._skip_card.call_args.args
        run._skipped_cards, run._skip_reasons, run._skill_skips = [card], {card.card_id: reason}, {}
        result = run._with_skipped_cards(CollectionResult(True))
        self.assertFalse(result.success)
        self.assertIn("禁闭室", result.message)
        self.assertIn("艾琳", result.message)
        self.assertNotIn("无法返回主城", result.message)
        self.assertTrue(player_fix.is_fix(run.task.log_warning.call_args.args[0]))

    def test_the_note_names_the_card_and_the_map(self):
        reasons = {
            "Q_cp2": f"回主城失败（{story_not_cleared_failure(self.MENU)}；人不在传送阵上）",
            "Q_cp3": f"前往禁闭室失败（{STORY_NOT_CLEARED}（≡菜单里没有艾琳，主线通关后才会出现）；"
            "区域地图上点禁闭室出口没有反应）",
        }
        note = collector._story_not_cleared_note([CARD_BY_ID["Q_cp2"], self.card], reasons)
        self.assertTrue(note.startswith(STORY_NOT_CLEARED))
        self.assertIn("角色卡2的≡菜单里没有艾琳，远离传送阵时无法返回主城", note)
        self.assertIn("角色卡3的≡菜单里没有艾琳，前往「禁闭室」的出口无响应", note)
        self.assertEqual(1, note.count("无法返回主城"))


if __name__ == "__main__":
    unittest.main()
