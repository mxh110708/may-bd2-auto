import os
import unittest
from collections import UserDict
from datetime import date
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMargins
from PySide6.QtWidgets import QApplication

from src.tasks.map_trade.models import EXTRA_COOKING_RECIPES
from src.ui.shell import actions, clone_flow, data, map_page, trade
from src.ui.shell.batch_options import BatchOptionsCard
from src.ui.shell.config_form import ConfigForm
from src.ui.shell.widgets import Card, Text, Toggle


class _TrackingConfig(UserDict):
    """Record writes, including repeated assignments of the same value."""

    def __init__(self, config):
        super().__init__()
        self.data.update(config)
        self.writes: list[tuple[str, object]] = []

    def __setitem__(self, key, value):
        self.writes.append((key, value))
        super().__setitem__(key, value)

    def __delitem__(self, key):
        self.writes.append((key, "<deleted>"))
        super().__delitem__(key)


def _make_batch_task(config: dict) -> SimpleNamespace:
    tracking = _TrackingConfig(config)
    return SimpleNamespace(
        name=data.DAILY_BATCH,
        config=tracking,
        default_config=dict(config),
        config_type={},
        config_description={},
    )


def _make_map_task() -> SimpleNamespace:
    cfg = {
        map_page.RANGE_KEY: "全部",
        map_page.LIMIT_KEY: 0,
        map_page.INTERVAL_KEY: 1.2,
    }
    return SimpleNamespace(
        name=map_page.TASK_NAME,
        config=cfg,
        default_config=dict(cfg),
        config_type={},
        config_description={},
    )


def _make_trade_task() -> SimpleNamespace:
    cfg = {"买": True, "卖": True, "制作料理": True}
    return SimpleNamespace(
        name=trade.TASK_NAME,
        config=cfg,
        default_config=dict(cfg),
        config_type={
            "料理清单": {"options": ["香草牛排", "冰镇甜点", trade.LAST_DISH]},
            "5星料理": {"options": ["闪闪铁板虾"]},
            "额外料理": {"options": list(EXTRA_COOKING_RECIPES)},
        },
        config_description={},
    )


class BatchOptionsPagesTest(unittest.TestCase):
    pages = (
        (map_page.MapPage, "每周跑图", False),
        (trade.TradePage, "跑商", True),
    )

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _patch_shell(self, batch_task):
        tasks = {
            data.DAILY_BATCH: batch_task,
            map_page.TASK_NAME: _make_map_task(),
            trade.TASK_NAME: _make_trade_task(),
        }
        patches = (
            (data, "task_by_name", lambda name: tasks.get(name)),
            (data, "current_task", lambda: None),
            (data, "done_today", lambda _name: False),
            (data, "trade_phases_done", lambda: {}),
            (data, "map_progress", lambda: None),
            (data, "sale_date", lambda now=None: date(2026, 11, 10)),
            (actions, "can_start", lambda: True),
            (clone_flow, "available", lambda: False),
            (clone_flow, "busy_in_clone", lambda: False),
            (trade.TradePage, "_refresh_bargain", lambda _self: None),
        )
        for target, name, value in patches:
            self.enterContext(mock.patch.object(target, name, value))

    def _open_page(self, page_cls):
        page = page_cls()
        self.addCleanup(page.close)
        self.addCleanup(page._timer.stop)
        page.show()
        self.app.processEvents()
        return page

    def test_initial_state_is_hidden_and_unbuilt_for_both_pages(self):
        batch = _make_batch_task({map_page.BATCH_KEY: False, trade.BATCH_KEY: True})
        self._patch_shell(batch)

        for page_cls, key, _ in self.pages:
            with self.subTest(page=key):
                page = self._open_page(page_cls)
                self.assertIsInstance(page.more, Card)
                self.assertEqual(page.body.indexOf(page.more), 1)
                self.assertFalse(page.more.isVisible())
                self.assertTrue(page.more.isHidden())
                self.assertIsNone(page.more.layout())
                self.assertEqual(page.more.findChildren(ConfigForm), [])
                self.assertEqual(page.more.findChildren(Toggle), [])
        self.assertEqual(batch.config.writes, [])

    def test_first_expand_builds_expected_layout_title_form_and_toggle(self):
        batch = _make_batch_task({map_page.BATCH_KEY: False, trade.BATCH_KEY: True})
        self._patch_shell(batch)

        for page_cls, expected_key, expected_checked in self.pages:
            with self.subTest(page=expected_key):
                page = self._open_page(page_cls)
                page.more_button.click()
                self.app.processEvents()

                self.assertTrue(page.more.isVisible())
                layout = page.more.layout()
                self.assertIsNotNone(layout)
                self.assertEqual(layout.contentsMargins(), QMargins(20, 16, 20, 16))
                self.assertEqual(layout.spacing(), 12)

                title = layout.itemAt(0).widget()
                self.assertIsInstance(title, Text)
                self.assertEqual(title.text(), "其他设置")
                self.assertEqual(title.property("role"), "h3")

                forms = page.more.findChildren(ConfigForm)
                self.assertEqual(len(forms), 1)
                form = forms[0]
                self.assertIs(form.task, batch)
                self.assertEqual(form.keys, [expected_key])
                self.assertEqual([w.text() for w in form.findChildren(Text)], ["加入一键完成日常"])

                toggles = form.findChildren(Toggle)
                self.assertEqual(len(toggles), 1)
                self.assertEqual(toggles[0].isChecked(), expected_checked)
        self.assertEqual(batch.config.writes, [])

    def test_repeated_open_and_close_reuses_widgets_and_does_not_duplicate_signals(self):
        batch = _make_batch_task({"每周跑图": False, "跑商": True})
        self._patch_shell(batch)
        for page_cls, expected_key, initial_value in self.pages:
            with self.subTest(page=expected_key):
                page = self._open_page(page_cls)

                page.more_button.click()
                self.assertTrue(page.more.isVisible())
                layout_ref = page.more.layout()
                form_ref = page.more.findChildren(ConfigForm)[0]
                toggle_ref = form_ref.findChildren(Toggle)[0]

                for expected_visible in (False, True, False, True):
                    page.more_button.click()
                    self.assertEqual(page.more.isVisible(), expected_visible)

                self.assertIs(page.more.layout(), layout_ref)
                self.assertEqual(page.more.findChildren(ConfigForm), [form_ref])
                self.assertEqual(page.more.findChildren(Toggle), [toggle_ref])
                titles = [w for w in page.more.findChildren(Text) if w.text() == "其他设置"]
                self.assertEqual(len(titles), 1)

                toggle_ref.click()
                self.assertEqual(batch.config.writes, [(expected_key, not initial_value)])
                self.assertEqual(batch.config[expected_key], not initial_value)
                batch.config.writes.clear()

    def test_missing_batch_task_shows_header_without_form_or_crash(self):
        self._patch_shell(None)

        for page_cls, key, _ in self.pages:
            with self.subTest(page=key):
                page = self._open_page(page_cls)
                self.assertIsNone(page.more.layout())
                self.assertFalse(page.more.isVisible())

                page.more_button.click()
                self.assertTrue(page.more.isVisible())
                layout_ref = page.more.layout()
                self.assertIsNotNone(layout_ref)
                titles = [w for w in page.more.findChildren(Text) if w.text() == "其他设置"]
                self.assertEqual(len(titles), 1)
                self.assertEqual(page.more.findChildren(ConfigForm), [])
                self.assertEqual(page.more.findChildren(Toggle), [])

                page.more_button.click()
                self.assertFalse(page.more.isVisible())
                page.more_button.click()
                self.assertTrue(page.more.isVisible())
                self.assertIs(page.more.layout(), layout_ref)
                self.assertEqual(page.more.findChildren(ConfigForm), [])

    def test_missing_batch_key_in_config_creates_no_form_and_does_not_write(self):
        batch = _make_batch_task({"无关项": True})
        self._patch_shell(batch)

        for page_cls, missing_key, _ in self.pages:
            with self.subTest(page=missing_key):
                page = self._open_page(page_cls)
                page.more_button.click()
                page.more_button.click()
                page.more_button.click()
                self.assertTrue(page.more.isVisible())
                titles = [w for w in page.more.findChildren(Text) if w.text() == "其他设置"]
                self.assertEqual(len(titles), 1)
                self.assertEqual(page.more.findChildren(ConfigForm), [])
                self.assertEqual(page.more.findChildren(Toggle), [])
                self.assertNotIn(missing_key, batch.config)
        self.assertEqual(batch.config.writes, [])

    def test_both_pages_keep_independent_state_and_only_modify_their_own_key(self):
        batch = _make_batch_task({"每周跑图": False, "跑商": True, "其他项": "keep"})
        self._patch_shell(batch)

        map_p = self._open_page(map_page.MapPage)
        trade_p = self._open_page(trade.TradePage)

        self.assertIsNot(map_p.more, trade_p.more)
        self.assertIsNot(map_p.more_button, trade_p.more_button)

        map_p.more_button.click()
        self.assertTrue(map_p.more.isVisible())
        self.assertFalse(trade_p.more.isVisible())
        self.assertIsNone(trade_p.more.layout())

        trade_p.more_button.click()
        self.assertTrue(trade_p.more.isVisible())

        map_form = map_p.more.findChildren(ConfigForm)[0]
        trade_form = trade_p.more.findChildren(ConfigForm)[0]
        map_toggle = map_form.findChildren(Toggle)[0]
        trade_toggle = trade_form.findChildren(Toggle)[0]

        self.assertIsNot(map_form, trade_form)
        self.assertIsNot(map_toggle, trade_toggle)
        self.assertFalse(map_toggle.isChecked())
        self.assertTrue(trade_toggle.isChecked())

        map_toggle.click()
        self.assertEqual(batch.config.writes, [("每周跑图", True)])
        self.assertEqual(dict(batch.config), {"每周跑图": True, "跑商": True, "其他项": "keep"})
        self.assertTrue(trade_toggle.isChecked())
        map_p.refresh()
        self.assertEqual(map_p.status.text(), "已纳入一键日常")

        batch.config.writes.clear()
        trade_toggle.click()
        self.assertEqual(batch.config.writes, [("跑商", False)])
        self.assertEqual(dict(batch.config), {"每周跑图": True, "跑商": False, "其他项": "keep"})
        self.assertTrue(map_toggle.isChecked())

        batch.config.writes.clear()
        map_toggle.click()
        self.assertEqual(batch.config.writes, [("每周跑图", False)])
        self.assertEqual(dict(batch.config), {"每周跑图": False, "跑商": False, "其他项": "keep"})
        map_p.refresh()
        self.assertEqual(map_p.status.text(), "未纳入一键日常")

    def test_pages_use_distinct_batch_options_cards_from_shared_module(self):
        batch = _make_batch_task({"每周跑图": True, "跑商": False})
        self._patch_shell(batch)

        map_p = self._open_page(map_page.MapPage)
        trade_p = self._open_page(trade.TradePage)

        self.assertEqual(BatchOptionsCard.__module__, "src.ui.shell.batch_options")
        self.assertIsInstance(map_p.more, BatchOptionsCard)
        self.assertIsInstance(trade_p.more, BatchOptionsCard)
        self.assertIsNot(map_p.more, trade_p.more)
        self.assertEqual(map_p.more._batch_key, "每周跑图")
        self.assertEqual(trade_p.more._batch_key, "跑商")

        standalone = BatchOptionsCard("每周跑图")
        self.addCleanup(standalone.close)
        self.assertTrue(standalone.isHidden())
        self.assertIsNone(standalone.layout())
        standalone.toggle()
        self.assertTrue(standalone.isVisible())
        self.assertEqual(len(standalone.findChildren(ConfigForm)), 1)
        standalone.toggle()
        self.assertFalse(standalone.isVisible())
        self.assertEqual(len(standalone.findChildren(ConfigForm)), 1)


if __name__ == "__main__":
    unittest.main()
