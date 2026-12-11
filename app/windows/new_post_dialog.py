from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.fetch import UnassignedEntryRow
from app.util import money_item


class NewPostDialog(QDialog):
    """Modal dialog listing the daybook entries selected for posting."""

    def __init__(
        self, entries: Sequence[UnassignedEntryRow], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("New Post")
        self.setWindowModality(Qt.WindowModality.ApplicationModal)

        layout = QVBoxLayout(self)
        table = QTableWidget(len(entries), 5, self)
        table.setHorizontalHeaderLabels(["Date", "Ref", "Name", "Memo", "Amount"])
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.verticalHeader().setVisible(False)

        header = table.horizontalHeader()
        for column in (0, 4):
            header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        for column in (2, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)

        for i, entry in enumerate(entries):
            table.setItem(i, 0, QTableWidgetItem(entry.date.isoformat()))
            table.setItem(i, 1, QTableWidgetItem(entry.reference or ""))
            table.setItem(i, 2, QTableWidgetItem(entry.name or ""))
            table.setItem(i, 3, QTableWidgetItem(entry.memo or ""))
            table.setItem(i, 4, money_item(entry.amount))
        layout.addWidget(table)

        self.resize(640, 360)