from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.fetch import UnassignedEntryRow, fetch_unassigned_entries
from app.source_item import SourceItem


class DaybookTable(QTableWidget):
    """Table of entries not yet part of a transaction.

    Each entry occupies two rows: the main row carries the date, name,
    memo, and amount; the row beneath shows the entry's account name
    spanning the name and memo columns. Sorting is manual so the two
    rows of an entry always move together.
    """

    COL_DATE = 0
    COL_REF = 1
    COL_NAME = 2
    COL_MEMO = 3
    COL_AMOUNT = 4

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setColumnCount(5)
        self.setHorizontalHeaderLabels(["Date", "Ref", "Name", "Memo", "Amount"])
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.verticalHeader().setVisible(False)

        header = self.horizontalHeader()
        for column in (self.COL_DATE, self.COL_AMOUNT):
            header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        for column in (self.COL_NAME, self.COL_MEMO):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        # Ref is fixed and tracks the Date column's width.
        header.setSectionResizeMode(self.COL_REF, QHeaderView.ResizeMode.Fixed)
        header.sectionResized.connect(self._sync_ref_width)
        header.sectionClicked.connect(self._on_section_clicked)
        self._header = header

        self._rows: list[UnassignedEntryRow] = []
        self._sort_column = self.COL_DATE
        self._sort_ascending = True
        header.setSortIndicatorShown(True)
        header.setSortIndicator(self._sort_column, Qt.SortOrder.AscendingOrder)

    def load_entries(self, rows: Sequence[UnassignedEntryRow]) -> None:
        self._rows = list(rows)
        self._repaint()

    def _on_section_clicked(self, column: int) -> None:
        if column == self._sort_column:
            self._sort_ascending = not self._sort_ascending
        else:
            self._sort_column = column
            self._sort_ascending = True
        order = (
            Qt.SortOrder.AscendingOrder
            if self._sort_ascending
            else Qt.SortOrder.DescendingOrder
        )
        self._header.setSortIndicator(column, order)
        self._repaint()

    def _sort_key(self, row: UnassignedEntryRow) -> date | Decimal | str:
        if self._sort_column == self.COL_DATE:
            return row.date
        if self._sort_column == self.COL_AMOUNT:
            return row.amount
        if self._sort_column == self.COL_NAME:
            return (row.name or "").casefold()
        if self._sort_column == self.COL_REF:
            return (row.reference or "").casefold()
        return (row.memo or "").casefold()

    def _sync_ref_width(self, logical: int, old_size: int, new_size: int) -> None:
        """Keep the Ref column as wide as the Date column."""
        if logical == self.COL_DATE:
            self.setColumnWidth(self.COL_REF, new_size)

    def _repaint(self) -> None:
        rows = sorted(self._rows, key=self._sort_key, reverse=not self._sort_ascending)
        self.setRowCount(len(rows) * 2)
        for i, row in enumerate(rows):
            main = i * 2
            sub = main + 1
            self.setItem(main, self.COL_DATE, QTableWidgetItem(row.date.isoformat()))
            self.setItem(main, self.COL_REF, QTableWidgetItem(row.reference or ""))
            self.setItem(main, self.COL_NAME, QTableWidgetItem(row.name or ""))
            self.setItem(main, self.COL_MEMO, QTableWidgetItem(row.memo or ""))
            self.setItem(main, self.COL_AMOUNT, self._money_item(row.amount))

            account_item = QTableWidgetItem(row.account_name)
            account_item.setFlags(Qt.ItemFlag.NoItemFlags)
            account_item.setToolTip(row.account_full_name)
            account_item.setFont(self._subtle_font())
            account_item.setForeground(
                self.palette().color(QPalette.ColorRole.PlaceholderText)
            )
            self.setItem(sub, self.COL_NAME, account_item)
            self.setSpan(sub, self.COL_NAME, 1, 2)
            # Empty, unselectable cells so a click anywhere on the sub-row
            # — including its empty date, ref, and amount cells — never
            # selects it.
            for column in (self.COL_DATE, self.COL_REF, self.COL_AMOUNT):
                placeholder = QTableWidgetItem()
                placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
                self.setItem(sub, column, placeholder)
        self.setColumnWidth(self.COL_REF, self.sizeHintForColumn(self.COL_DATE))

    def _subtle_font(self) -> QFont:
        font = self.font()
        font.setItalic(True)
        return font

    @staticmethod
    def _money_item(amount: Decimal) -> QTableWidgetItem:
        item = QTableWidgetItem(f"{amount:,.2f}")
        item.setData(
            Qt.ItemDataRole.TextAlignmentRole, int(Qt.AlignmentFlag.AlignRight)
        )
        return item


class DaybookSourceItem(SourceItem):
    """The Daybook View

    The Daybook displays all entries that are not yet a part of a balanced transaction.

    """

    def __init__(self) -> None:
        super().__init__("Daybook", QStyle.StandardPixmap.SP_FileIcon)

    def detail(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)

        table = DaybookTable()
        layout.addWidget(table)

        table.load_entries(fetch_unassigned_entries())

        return container