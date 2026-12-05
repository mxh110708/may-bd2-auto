"""Language pipeline tests: only Simplified Chinese (zh_CN) and English (en_US) are supported."""

import unittest

from src.ui import traditional


class TraditionalPassthroughTest(unittest.TestCase):
    def test_wrap_tr_passes_through(self):
        wrapped = traditional.wrap_tr(lambda _self, key: f"tr:{key}")
        self.assertEqual("tr:一键完成日常", wrapped(object(), "一键完成日常"))

    def test_locale_predicates(self):
        self.assertTrue(traditional.is_simplified("zh_CN"))
        self.assertFalse(traditional.is_traditional("zh_CN"))
        self.assertFalse(traditional.is_traditional("en_US"))

    def test_ui_text_without_app_is_identity(self):
        self.assertEqual("问题反馈", traditional.ui_text("问题反馈"))


if __name__ == "__main__":
    unittest.main()
