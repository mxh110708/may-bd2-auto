"""Tests for Stage 2: selective plugin install, Alas 3-layer nav, auto talent book, clone bridge, and Read Game State UX."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMainWindow, QStackedWidget

from src.tasks.map_trade.models import NavigationResult, ScreenState
from src.tasks.map_trade.navigator_trade import BARGAIN_LEGEND_MESSAGE, BARGAIN_UPGRADE_MESSAGE
from src.tasks.skill_practice import detector
from src.tasks.skill_practice.runner import SkillPracticeRunner
from src.ui.shell import (
    about_page,
    clone_flow,
    fishing_page,
    home,
    lastnight_page,
    map_page,
    plugins_page,
    sidebar,
    skill_practice_page,
    soul_page,
    task_page,
    territory_defense_page,
    territory_page,
    tool_catalog,
    trade,
)
from src.utils import clone_desktop, plugin_manager, sidecar_client

PLUGIN_ID = plugin_manager.DOTNET_SIDECAR_ID


class _Box:
    def __init__(self, name: str, x: float, y: float, width: float = 80.0, height: float = 30.0):
        self.name = name
        self.x = x
        self.y = y
        self.width = width
        self.height = height


class Stage2RefactorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _make_sidecar_zip(self) -> Path:
        spec = plugin_manager.get_plugin_spec(PLUGIN_ID)
        path = self.root / "sidecar.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(spec.entry_rel, b"fake exe")
            archive.writestr(spec.manifest_rel, json.dumps({"version": "0.6.7"}))
        return path

    def test_selective_plugin_install_and_per_feature_toggle(self):
        zip_path = self._make_sidecar_zip()
        plugin_manager.install_from_zip(
            PLUGIN_ID,
            zip_path,
            root=self.root,
            selected_features=["fishing", "territorydefense"],
        )
        self.assertEqual(
            ["fishing", "territorydefense"],
            [f.key for f in plugin_manager.active_features(self.root)],
        )
        plugin_manager.set_feature_enabled(PLUGIN_ID, "soul", True, self.root)
        self.assertEqual(
            ["soul", "fishing", "territorydefense"],
            [f.key for f in plugin_manager.active_features(self.root)],
        )
        plugin_manager.set_feature_enabled(PLUGIN_ID, "fishing", False, self.root)
        self.assertEqual(
            ["soul", "territorydefense"],
            [f.key for f in plugin_manager.active_features(self.root)],
        )

    def test_plugins_page_preinstall_selection_and_postinstall_toggles(self):
        changed = mock.Mock()
        win = QMainWindow()
        self.addCleanup(win.close)
        page = plugins_page.PluginsPage(changed, self.root, win)
        page.feature_checks["soul"].setChecked(False)
        page.feature_checks["lastnight"].setChecked(False)
        page.feature_checks["territory"].setChecked(False)
        self.assertEqual(["fishing", "territorydefense"], page.selected_install_features())
        self.assertIn("2", page.online_button.text())

        with mock.patch.object(
            plugins_page.QFileDialog,
            "getOpenFileName",
            return_value=(str(self._make_sidecar_zip()), ""),
        ):
            page.local_button.click()

        self.assertEqual(
            ["fishing", "territorydefense"],
            [f.key for f in plugin_manager.active_features(self.root)],
        )
        self.assertTrue(page.feature_toggles["fishing"].isChecked())
        self.assertFalse(page.feature_toggles["soul"].isChecked())

        page.feature_toggles["soul"].click()
        self.assertIn("soul", plugin_manager.enabled_feature_keys(PLUGIN_ID, self.root))

    def test_holistic_two_workspace_sidebar_and_concrete_task_tree(self):
        sb = sidebar.Sidebar()
        sb.sync_plugin_items(
            [("fishing", "自动钓鱼", "droplet"), ("territorydefense", "领地保卫战", "shield")]
        )
        # No redundant report or tools hub pages.
        self.assertNotIn("report", sb.items)
        self.assertNotIn("tools", sb.items)

        # Distinct icons between Layer-1 system rail and Layer-2 settings item.
        self.assertEqual("sliders-horizontal", sb.rail_buttons["system"]._icon)
        self.assertEqual("settings", sb.items["settings"]._icon)
        self.assertNotEqual(sb.rail_buttons["system"]._icon, sb.items["settings"]._icon)

        # Legible sidebar typography (>= 12px rail, >= 13px group & nav items).
        self.assertGreaterEqual(sb.rail_buttons["tasks"].label_pixel_size(), 12)
        self.assertGreaterEqual(sb.groups["daily_tasks"].header.title_pixel_size(), 13)
        self.assertGreaterEqual(sb.items["home"]._label_font().pixelSize(), 13)

        # Concrete tasks live under daily_tasks & weekly_tasks without overlap.
        self.assertIn("task:自动PVP", sb.items)
        self.assertIn("trade", sb.items)
        self.assertIn("map", sb.items)
        self.assertIn("task:偷窃", sb.items)
        self.assertFalse(sb.groups["daily_tasks"].is_expanded())

        sb.select("task:自动PVP")
        self.assertEqual("tasks", sb.active_rail())
        self.assertTrue(sb.groups["daily_tasks"].is_expanded())
        self.assertEqual("task:自动PVP", sb._selected)

        sb.groups["plugin_tools"].set_expanded(False)
        sb.select("territorydefense")
        self.assertEqual("tasks", sb.active_rail())
        self.assertTrue(sb.groups["plugin_tools"].is_expanded())

        sb.select("plugins")
        self.assertEqual("system", sb.active_rail())

        sb.select("map")
        self.assertEqual("tasks", sb.active_rail())
        self.assertTrue(sb.groups["weekly_tasks"].is_expanded())

    def test_home_quick_section_and_unified_about_plugin_updates(self):
        plugin_manager.install_from_zip(
            PLUGIN_ID,
            self._make_sidecar_zip(),
            root=self.root,
            selected_features=["fishing", "territorydefense"],
        )
        navigated = []
        entries = tool_catalog.all_tool_entries(self.root)
        entry_keys = {e.key for e in entries}
        self.assertIn("fishing", entry_keys)
        self.assertIn("territorydefense", entry_keys)
        self.assertNotIn("soul", entry_keys)
        self.assertIn("skill_practice", entry_keys)

        with mock.patch.object(
            plugin_manager,
            "active_features",
            return_value=plugin_manager.active_features(self.root),
        ):
            hp = home.HomePage(lambda *_: None, navigated.append)
            self.assertFalse(hasattr(hp, "report_button"))
            self.assertFalse(hasattr(hp, "last_card"))
            self.assertIn("fishing", hp._tool_tiles)
            self.assertIn("territorydefense", hp._tool_tiles)
            self.assertIn("skill_practice", hp._tool_tiles)

        # Unified Version & Updates page persists plugin auto-update.
        ap = about_page.AboutPage(SimpleNamespace(about_tab=None), plugin_root=self.root)
        self.assertTrue(ap.plugin_auto_update_toggle.isEnabled())
        self.assertFalse(ap.plugin_auto_update_toggle.isChecked())
        ap.plugin_auto_update_toggle.click()
        self.assertTrue(plugin_manager.is_auto_update_enabled(PLUGIN_ID, self.root))

    def test_task_page_switches_between_overview_and_single_task_detail(self):
        navigated = []
        tp = task_page.TaskPage("t", "日常编排", batch_name=None, navigate=navigated.append)
        self.assertEqual("overview", tp._mode)
        self.assertFalse(tp.overview_view.isHidden())
        self.assertTrue(tp.detail_view.isHidden())
        tp._row_clicked("跑商")
        tp._row_clicked("每周跑图")
        tp._row_clicked("自动PVP")
        self.assertEqual(["trade", "map", "task:自动PVP"], navigated)

    def test_connect_button_renamed_to_read_game_state_and_clone_buttons_present(self):
        client = sidecar_client.SidecarClient(self.root)
        stack = QStackedWidget()
        with (
            mock.patch.object(clone_flow, "available", return_value=True),
            mock.patch.object(sidecar_client.subprocess, "Popen"),
        ):
            fp = fishing_page.FishingPage(client, self.root, stack)
            tp = territory_page.TerritoryPage(client, self.root, stack)
            tdp = territory_defense_page.TerritoryDefensePage(client, self.root, stack)
            sp = soul_page.SoulPage(client, self.root, stack)
            lnp = lastnight_page.LastNightPage(client, self.root, stack)
            skp = skill_practice_page.SkillPracticePage(stack)
            trp = trade.TradePage()
            mp = map_page.MapPage()

            for page in (fp, tp, tdp):
                self.assertEqual("读取游戏状态", page.connect_button.text())
                self.assertTrue(bool(page.connect_button.toolTip()))
                self.assertIsNotNone(page.clone_button)
                self.assertFalse(page.clone_button.isHidden())

            for page in (sp, lnp, skp, trp, mp):
                self.assertIsNotNone(page.clone_button)
                self.assertFalse(page.clone_button.isHidden())

            self.assertIn("restarting-stage", territory_defense_page._STATE_LABELS)

    def test_clone_desktop_sidecar_ipc_roundtrip(self):
        with mock.patch.object(clone_desktop, "DATA_DIR", self.root), mock.patch.object(
            clone_desktop, "SIDECAR_CMD_FILE", self.root / "clone-sidecar-cmd.json"
        ), mock.patch.object(
            clone_desktop, "SIDECAR_STATUS_FILE", self.root / "clone-sidecar-status.json"
        ):
            clone_desktop.send_sidecar_command("fishing", "start", {"resume": True})
            cmd = clone_desktop.take_sidecar_command()
            self.assertEqual("fishing", cmd["feature"])
            self.assertEqual("start", cmd["action"])
            self.assertIsNone(clone_desktop.take_sidecar_command())

            clone_desktop.write_sidecar_status({"busy": True, "active_feature": "fishing", "features": {}})
            status = clone_desktop.read_sidecar_status()
            self.assertTrue(status["busy"])
            self.assertEqual("fishing", status["active_feature"])

    def test_inspect_upgrade_dialog_strict_no_buy_guard(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        safe_task = SimpleNamespace(
            frame=frame,
            box_of_screen=lambda *a: a,
            ocr=lambda **_: [
                _Box("消耗初级天赋技能书", 800, 420),
                _Box("取消", 820, 680),
                _Box("升星", 1080, 680),
            ],
        )
        kind, pt, _ = detector.inspect_upgrade_dialog(safe_task, frame)
        self.assertEqual("safe_confirm", kind)
        self.assertIsNotNone(pt)

        blocked_task = SimpleNamespace(
            frame=frame,
            box_of_screen=lambda *a: a,
            ocr=lambda **_: [
                _Box("天赋技能书不足，是否前往商店购买", 800, 420),
                _Box("确定", 1080, 680),
            ],
        )
        kind, pt, _ = detector.inspect_upgrade_dialog(blocked_task, frame)
        self.assertEqual("blocked", kind)
        self.assertIsNone(pt)

    def test_skill_practice_runner_auto_use_book_bargain_safe_and_blocked(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        clicks = []
        keys = []

        def make_task(ocr_seq):
            it = iter(ocr_seq)
            return SimpleNamespace(
                frame=frame,
                next_frame=lambda: frame,
                box_of_screen=lambda *a: a,
                ocr=lambda **_: next(it, []),
                click_relative=lambda rx, ry: clicks.append((rx, ry)),
                tap_escape=lambda after_sleep=0.0: keys.append("esc") or True,
                sleep=lambda _s: None,
                info_set=lambda *a: None,
                log_info=lambda *a: None,
                log_warning=lambda *a: None,
            )

        # Case 1: safe upgrade succeeds and bargain completes
        calls = {"n": 0}

        def enter_bargain(**_):
            calls["n"] += 1
            if calls["n"] == 1:
                return NavigationResult(False, ScreenState.SANDBOX, BARGAIN_UPGRADE_MESSAGE)
            return NavigationResult(True, ScreenState.SHOP, "ok")

        nav = SimpleNamespace(
            enter_q_sp6_buy_flow=enter_bargain,
            bargain_in_menu=lambda **_: NavigationResult(True, ScreenState.SHOP, "ok"),
            close_discount_shop_to_menu=lambda: NavigationResult(True, ScreenState.SANDBOX, "ok"),
            back_to_bargain_menu=lambda: True,
        )
        task_ok = make_task(
            [
                [_Box("升星", 260, 995)],
                [_Box("消耗天赋技能书", 800, 420), _Box("升星", 1060, 680)],
            ]
        )
        runner_ok = SkillPracticeRunner(
            task_ok, None, nav, {"bargain": 1}, mode="custom_count", auto_use_book=True,
        )
        ok, summary = runner_ok.run()
        self.assertTrue(ok)
        self.assertEqual(1, runner_ok.progress.books_used)
        self.assertIn("自动升星 1 次", summary)

        # Case 2: shortage/buy dialog strictly aborts with ESC
        keys.clear()
        nav_blocked = SimpleNamespace(
            enter_q_sp6_buy_flow=lambda **_: NavigationResult(False, ScreenState.SANDBOX, BARGAIN_UPGRADE_MESSAGE),
            bargain_in_menu=lambda **_: NavigationResult(False, ScreenState.SANDBOX, BARGAIN_UPGRADE_MESSAGE),
            close_discount_shop_to_menu=lambda: NavigationResult(True, ScreenState.SANDBOX, "ok"),
            back_to_bargain_menu=lambda: True,
        )
        task_blk = make_task(
            [
                [_Box("升星", 260, 995)],
                [_Box("天赋技能书不足，消耗钻石购买", 800, 420), _Box("购买", 1060, 680)],
            ]
        )
        runner_blk = SkillPracticeRunner(task_blk, None, nav_blocked, {"bargain": 1}, auto_use_book=True)
        ok, msg = runner_blk.run()
        self.assertFalse(ok)
        self.assertEqual(0, runner_blk.progress.books_used)
        self.assertIn("esc", keys)
        self.assertIn("绝不自动购买", msg)

    def test_max_level_auto_upgrade_uses_backpack_books_across_tiers(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        skill = SimpleNamespace(skill_key="search", group=1, slot="a")
        upgrade = [_Box("升星", 260, 995)]
        confirm = [_Box("消耗天赋技能书", 800, 420), _Box("升星", 1060, 680)]
        blocked = [_Box("天赋技能书不足，消耗钻石购买", 800, 420), _Box("购买", 1060, 680)]
        for has_books in (True, False):
            with self.subTest(has_books=has_books):
                task = SimpleNamespace(
                    next_frame=lambda: frame, box_of_screen=lambda *a: a,
                    ocr=mock.Mock(side_effect=[upgrade, confirm, upgrade, confirm if has_books else blocked]),
                    click_relative=mock.Mock(), tap_escape=mock.Mock(), sleep=mock.Mock(),
                    info_set=mock.Mock(), log_info=mock.Mock(), log_warning=mock.Mock(),
                )
                nav = mock.Mock()
                nav.select_card.return_value = NavigationResult(True, ScreenState.SANDBOX, "ok")
                runner = SkillPracticeRunner(
                    task, None, nav, mode="max_level", selected_skills=["search", "bargain"], auto_use_book=True,
                )
                runner._locate_field_skills = mock.Mock(return_value={"search": skill})
                runner._ensure_skill_group = mock.Mock(return_value=True)
                runner._cast_field_skill = mock.Mock(side_effect=[
                    ("cast", ""), ("upgrade_prompt", "升星"), ("cast", ""), ("upgrade_prompt", "升星"),
                ])
                nav.enter_q_sp6_buy_flow.return_value = NavigationResult(
                    False, ScreenState.MERCHANT_DIALOG, BARGAIN_LEGEND_MESSAGE,
                )
                with (
                    mock.patch("src.tasks.skill_practice.runner.selected_skill_group", return_value=1),
                    mock.patch("src.tasks.skill_practice.runner.read_practice_feedback", side_effect=[
                        detector.PracticeFeedback("", "升星成功"),
                        detector.classify_feedback_text("探查达到 Lv5 传说"),
                    ]),
                ):
                    ok, message = runner.run()
                self.assertEqual(ok, has_books)
                self.assertEqual(runner.progress.books_used, 2 if has_books else 1)
                self.assertEqual(runner.progress.done["search"], 2)
                self.assertEqual(nav.select_card.call_args_list, [
                    mock.call("Q_sp1"), mock.call("Q_sp2"), mock.call("Q_sp1"), mock.call("Q_sp2"),
                ])
                self.assertEqual(task.tap_escape.call_args_list, [mock.call(after_sleep=0.0)] * 2)
                self.assertEqual(task.click_relative.call_count, 4 if has_books else 3)
                if has_books:
                    self.assertEqual(runner.progress.completed, {"search", "bargain"})
                    self.assertIn("探查 已施放 2 次（已满级）", message)
                else:
                    self.assertEqual(runner.progress.completed, set())
                    self.assertIn("背包内天赋书不足", message)
                    nav.enter_q_sp6_buy_flow.assert_not_called()

    def test_max_level_bargain_stays_at_merchant_across_multiple_upgrades(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        upgrade = NavigationResult(False, ScreenState.MERCHANT_DIALOG, BARGAIN_UPGRADE_MESSAGE)
        legend = NavigationResult(False, ScreenState.MERCHANT_DIALOG, BARGAIN_LEGEND_MESSAGE)
        nav = mock.Mock()
        nav.enter_q_sp6_buy_flow.return_value = upgrade
        nav.bargain_in_menu.side_effect = [upgrade, legend]
        nav.back_to_bargain_menu.return_value = True
        task = SimpleNamespace(
            next_frame=lambda: frame, box_of_screen=lambda *a: a,
            ocr=mock.Mock(side_effect=[
                [_Box("升星", 260, 995)],
                [_Box("消耗天赋技能书", 800, 420), _Box("升星", 1060, 680)],
            ] * 2),
            click_relative=mock.Mock(), tap_escape=mock.Mock(), sleep=mock.Mock(),
            info_set=mock.Mock(), log_info=mock.Mock(),
        )
        runner = SkillPracticeRunner(task, None, nav, selected_skills=["bargain"], auto_use_book=True)
        with mock.patch("src.tasks.skill_practice.runner.read_practice_feedback", return_value=detector.PracticeFeedback("", "升星成功")):
            ok, summary = runner.run()
        self.assertTrue(ok)
        self.assertEqual(runner.progress.completed, {"bargain"})
        self.assertEqual(runner.progress.books_used, 2)
        self.assertIn("已满级", summary)
        nav.enter_q_sp6_buy_flow.assert_called_once_with(bargain=True, refuse_paid=True, stop_at_legend=True)
        self.assertEqual(nav.bargain_in_menu.call_args_list, [
            mock.call(refuse_paid=True, stop_at_legend=True),
            mock.call(refuse_paid=True, stop_at_legend=True),
        ])


if __name__ == "__main__":
    unittest.main()
