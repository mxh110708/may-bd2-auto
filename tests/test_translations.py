import gettext
import re
import unittest
from pathlib import Path

from scripts.compile_translations import compile_catalog, read_catalog

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
CATALOG_ROOT = REPOSITORY_ROOT / "i18n"
LANGUAGES = ("en_US",)


def _catalog(language: str) -> Path:
    return CATALOG_ROOT / language / "LC_MESSAGES" / "ok.po"


class TranslationCatalogTests(unittest.TestCase):
    def test_english_catalog_loads_and_translates_project_ui(self):
        translation = gettext.translation("ok", CATALOG_ROOT, languages=["en_US"])

        self.assertEqual("Run All Dailies", translation.gettext("一键完成日常"))
        self.assertEqual("Quick Hunt", translation.gettext("快速狩猎"))
        self.assertEqual("Mirror Wars battle multiplier", translation.gettext("竞技场战斗倍数"))

    def test_game_names_follow_souseha(self):
        # Leo (2026-10-03): game words use the BD2DB (souseha) wording.
        expected = {
            "en_US": {"火晶片": "Firechip", "压制": "Overpower", "香草牛排": "Herb Steak"},
        }
        for language, words in expected.items():
            translation = gettext.translation("ok", CATALOG_ROOT, languages=[language])
            for source, target in words.items():
                self.assertEqual(target, translation.gettext(source), (language, source))

    def test_opt_in_and_special_task_settings_have_english_labels(self):
        from types import SimpleNamespace

        from src.tasks.FishingTask import STOP_CHOICES, FishingTask
        from src.tasks.FreeDiamondTask import FreeDiamondTask
        from src.tasks.GatherTask import STOP_CHOICES as GATHER_STOP_CHOICES
        from src.tasks.GatherTask import GatherTask
        from src.tasks.glu_talk.refill import REFILL_DEFAULTS
        from src.tasks.GluTalkTask import GluTalkTask
        from src.tasks.powder_plan import GEARS
        from src.tasks.PowderTask import PowderTask
        from src.tasks.soul_wager import token_shop
        from src.tasks.soul_wager.teams import season
        from src.tasks.SoulWagerTask import BOARD_CHOICES, SoulWagerTask

        tr = gettext.translation("ok", CATALOG_ROOT, languages=["en_US"]).gettext
        words = [*STOP_CHOICES, *BOARD_CHOICES, *token_shop.names(), *season()["boards"]]
        words.extend([*GATHER_STOP_CHOICES, *REFILL_DEFAULTS, *(gear.name for gear in GEARS)])
        for task_class in (
            FishingTask,
            FreeDiamondTask,
            GluTalkTask,
            SoulWagerTask,
            GatherTask,
            PowderTask,
        ):
            task = task_class(SimpleNamespace(scene=None), SimpleNamespace())
            words.extend([task.name, task.description, *task.config_description.values()])
        for word in words:
            if re.search(r"[一-龥]", word):
                with self.subTest(word=word):
                    self.assertNotRegex(tr(word), r"[一-龥]")

    def test_templates_keep_their_blanks(self):
        for language in LANGUAGES:
            for msgid, message in read_catalog(_catalog(language)).items():
                self.assertEqual(
                    sorted(re.findall(r"\{[a-z]+\}", msgid)),
                    sorted(re.findall(r"\{[a-z]+\}", message)),
                    (language, msgid),
                )

    def test_compiled_catalog_matches_po_source(self):
        for language in LANGUAGES:
            source = _catalog(language)
            messages = read_catalog(source)

            self.assertTrue(all(message for msgid, message in messages.items() if msgid))
            self.assertEqual(
                compile_catalog(messages), source.with_suffix(".mo").read_bytes(), language
            )


class StaleContinuationTests(unittest.TestCase):
    # 12-05 v0.5.14: hand-edited entries kept the old translation's wrapped
    # lines under a new one-line msgstr, so gettext joined both and English,
    # Japanese and Korean players read the new text plus the old, opposite one.
    def test_filled_one_line_msgstr_has_no_continuation(self):
        for language in LANGUAGES:
            lines = _catalog(language).read_text(encoding="utf-8").splitlines()
            for number, line in enumerate(lines[:-1], 1):
                if re.fullmatch(r'msgstr ".+"', line.strip()):
                    self.assertFalse(
                        lines[number].strip().startswith('"'),
                        f"{language} ok.po line {number + 1}: old text left under a new msgstr",
                    )


if __name__ == "__main__":
    unittest.main()
