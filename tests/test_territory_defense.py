"""Unit tests for Territory Defense sidecar client settings and PySide6 UI page."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.ui.shell.territory_defense_page import TerritoryDefensePage
from src.utils import plugin_manager, sidecar_client


class TerritoryDefenseClientTests(unittest.TestCase):
    def test_plugin_catalog_exposes_territorydefense_feature(self):
        spec = plugin_manager.get_plugin_spec(plugin_manager.DOTNET_SIDECAR_ID)
        keys = [feature.key for feature in spec.features]
        self.assertIn("territorydefense", keys)
        self.assertEqual(sidecar_client.FEATURE_TITLES["territorydefense"], "领地保卫战")

    def test_settings_normalization_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            defaults = sidecar_client.load_territorydefense_settings(root)
            self.assertEqual(defaults["mode"], "Progression")
            self.assertEqual(defaults["stageId"], 0)
            self.assertEqual(defaults["characterId"], 0)
            self.assertEqual(defaults["maxRounds"], 0)
            self.assertEqual(defaults["lootingType"], -1)
            self.assertFalse(defaults["autoDismantle"])
            self.assertTrue(defaults["dismantleGrade1"])
            self.assertFalse(defaults["dismantleGrade2"])

            saved = sidecar_client.save_territorydefense_settings(
                {
                    "mode": "Boss5Farm",
                    "stageId": 15,
                    "characterId": 102,
                    "maxRounds": 20,
                    "lootingType": 2,
                    "fieldTreasureHunt": True,
                    "progressionFieldClear": 1,
                    "autoDismantle": True,
                    "excessAction": 1,
                    "dismantleGrade1": True,
                    "dismantleGrade2": True,
                },
                root,
            )
            reloaded = sidecar_client.load_territorydefense_settings(root)
            self.assertEqual(reloaded, saved)

            clamped = sidecar_client.normalize_territorydefense_settings(
                {
                    "mode": "InvalidMode",
                    "stageId": 999,
                    "characterId": 999,
                    "maxRounds": -5,
                    "lootingType": 9,
                    "progressionFieldClear": 9,
                    "excessAction": 5,
                }
            )
            self.assertEqual(clamped["mode"], "Progression")
            self.assertEqual(clamped["stageId"], 15)
            self.assertEqual(clamped["characterId"], 0)
            self.assertEqual(clamped["maxRounds"], 0)
            self.assertEqual(clamped["lootingType"], 2)
            self.assertEqual(clamped["progressionFieldClear"], 2)
            self.assertEqual(clamped["excessAction"], 1)


class TerritoryDefensePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_page_renders_modes_and_guards_entry_and_bag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client = sidecar_client.SidecarClient(root)
            page = TerritoryDefensePage(client=client, root=root)
            self.addCleanup(page.close)

            # Default mode is Progression: rounds hidden, prog_clear visible
            self.assertFalse(page.rounds_panel.isVisibleTo(page))
            self.assertTrue(page.prog_clear_panel.isVisibleTo(page))
            self.assertFalse(page.treasure_panel.isVisibleTo(page))

            # Switch to FieldFarm: treasure panel and rounds visible
            page.mode_switch.button("FieldFarm").click()
            self.assertTrue(page.treasure_panel.isVisibleTo(page))
            self.assertTrue(page.rounds_panel.isVisibleTo(page))
            self.assertFalse(page.prog_clear_panel.isVisibleTo(page))

            # Connected but needs-entry disables Start button
            page._render_status(
                {
                    "type": "territorydefense.status",
                    "running": False,
                    "status": {
                        "connected": True,
                        "running": False,
                        "busy": False,
                        "reason": "ready",
                        "entryState": "needs-entry",
                        "artifactCount": 12,
                        "slotCap": 500,
                        "highestUnlockedStage": 10,
                        "allStagesCleared": False,
                        "stages": [
                            {"id": 1, "mode": 1, "stage": 1, "unlocked": True, "cleared": True},
                            {"id": 5, "mode": 1, "stage": 5, "unlocked": True, "cleared": False},
                        ],
                    },
                }
            )
            self.assertFalse(page.start_button.isEnabled())
            self.assertTrue(page.pre_clear_banner.isVisibleTo(page))
            self.assertEqual(page.metrics["bag"].text(), "12 / 500")

            # Connected inside TD with bag full and autoDismantle off disables Start
            page._render_status(
                {
                    "type": "territorydefense.status",
                    "running": False,
                    "status": {
                        "connected": True,
                        "running": False,
                        "busy": False,
                        "reason": "ready",
                        "entryState": "",
                        "artifactCount": 500,
                        "slotCap": 500,
                        "highestUnlockedStage": 15,
                        "allStagesCleared": True,
                    },
                }
            )
            self.assertFalse(page.start_button.isEnabled())

            # Active battle telemetry displays boss HP and rounds
            page._render_status(
                {
                    "type": "territorydefense.status",
                    "running": True,
                    "status": {
                        "connected": True,
                        "running": True,
                        "busy": True,
                        "inBattle": True,
                        "reason": "fight-boss",
                        "completedRounds": 4,
                        "dismantleCount": 1,
                        "sessionCrystals": 18450,
                        "artifactCount": 128,
                        "slotCap": 500,
                        "hp": 10200,
                        "maxHp": 12000,
                        "bossHp": 24000,
                        "bossMaxHp": 60000,
                    },
                }
            )
            self.assertEqual(page.metrics["rounds"].text(), "4 (1)")
            self.assertEqual(page.metrics["crystals"].text(), "18,450")
            self.assertIn("40%", page.metrics["vitals"].text())

    def test_no_hex_color_literals_in_territory_defense_page(self):
        import re

        src = (
            Path(__file__).resolve().parents[1]
            / "src"
            / "ui"
            / "shell"
            / "territory_defense_page.py"
        ).read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"#[0-9A-Fa-f]{6}\b", src), [])


if __name__ == "__main__":
    unittest.main()
