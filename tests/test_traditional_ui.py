"""Language pipeline tests: only Simplified Chinese (zh_CN) and English (en_US) are supported."""

from types import SimpleNamespace
import unittest

from src.ui import traditional


class TraditionalPassthroughTest(unittest.TestCase):
    def test_wrap_tr_normalizes_traditional_for_simplified_and_preserves_english(self):
        wrapped = traditional.wrap_tr(lambda _self, key: f"tr:{key}")
        self.assertEqual("tr:一键完成日常", wrapped(object(), "一键完成日常"))
        self.assertEqual(
            "tr:烂装强化分解",
            wrapped(SimpleNamespace(locale="zh_CN"), "爛装强化分解"),
        )
        self.assertEqual(
            "tr:爛装强化分解",
            wrapped(SimpleNamespace(locale="en_US"), "爛装强化分解"),
        )

    def test_locale_predicates(self):
        self.assertTrue(traditional.is_simplified("zh_CN"))
        self.assertFalse(traditional.is_traditional("zh_CN"))
        self.assertFalse(traditional.is_traditional("en_US"))

    def test_ui_text_without_app_normalizes_traditional_chars(self):
        self.assertEqual("问题反馈", traditional.ui_text("问题反馈"))
        self.assertEqual("烂装强化分解", traditional.ui_text("爛装强化分解"))


if __name__ == "__main__":
    unittest.main()
