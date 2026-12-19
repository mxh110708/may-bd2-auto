"""Collapsible 「其他设置」 card for toggling a page's daily-batch switch."""

from __future__ import annotations

from src.ui.shell import data
from src.ui.shell.config_form import ConfigForm
from src.ui.shell.widgets import Card, Text, vbox


class BatchOptionsCard(Card):
    """Lazily builds the 「其他设置」 form on first expand for ``batch_key``."""

    def __init__(self, batch_key: str, parent=None):
        super().__init__(parent)
        self._batch_key = batch_key
        self.hide()

    def toggle(self) -> None:
        if self.layout() is None:
            column = vbox(self, (20, 16, 20, 16), 12)
            column.addWidget(Text("其他设置", "h3"))
            batch = data.task_by_name(data.DAILY_BATCH)
            if batch is not None and self._batch_key in batch.config:
                column.addWidget(
                    ConfigForm(
                        batch,
                        keys=[self._batch_key],
                        labels={self._batch_key: "加入一键完成日常"},
                    )
                )
        self.setVisible(not self.isVisible())
