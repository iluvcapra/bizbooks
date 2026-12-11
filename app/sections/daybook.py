from __future__ import annotations

from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.fetch import fetch_unassigned_entries
from app.source_item import SourceItem


class DaybookSourceItem(SourceItem):
    """The Daybook View

    The Daybook displays all entries that are not yet a part of a balanced transaction.

    """

    def __init__(self) -> None:
        super().__init__("Daybook", QStyle.StandardPixmap.SP_FileIcon)

    def detail(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)

        table = QTableWidget()
        table.setColumnCount(5)
        table.setHorizontalHeaderLabels(
            ["Date", "Account", "Name", "Memo", "Amount"]
        )
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.verticalHeader().setVisible(False)

        header = table.horizontalHeader()
        for column in (0, 4):
            header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        for column in (1, 2, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)

        rows = fetch_unassigned_entries()
        table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            table.setItem(i, 0, QTableWidgetItem(row.date.isoformat()))
            table.setItem(i, 1, QTableWidgetItem(row.account_name))
            table.setItem(i, 2, QTableWidgetItem(row.name or ""))
            table.setItem(i, 3, QTableWidgetItem(row.memo or ""))
            table.setItem(i, 4, self._money_item(row.amount))

        layout.addWidget(table)

        return container

    @staticmethod
    def _money_item(amount: Decimal) -> QTableWidgetItem:
        item = QTableWidgetItem(f"{amount:,.2f}")
        item.setData(
            Qt.ItemDataRole.TextAlignmentRole, int(Qt.AlignmentFlag.AlignRight)
        )
        return item