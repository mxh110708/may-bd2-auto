"""Game text pipeline tests: only Simplified Chinese & English are supported."""

import unittest

from src.utils import game_language, game_text


class GameLanguagePassthroughTest(unittest.TestCase):
    def test_client_is_never_traditional(self):
        game_language.reset()
        game_language.note_text("全部领取")
        game_language.note_text("每日任务")
        self.assertFalse(game_language.client_is_traditional())

    def test_game_text_passes_through_unchanged(self):
        self.assertEqual("全部领取", game_text.to_tool_text("全部领取"))
        self.assertEqual("Start Battle", game_text.to_tool_text("Start Battle"))
        self.assertEqual("", game_text.to_tool_text(""))


if __name__ == "__main__":
    unittest.main()
