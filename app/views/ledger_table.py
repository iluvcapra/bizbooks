from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QColor,
    QPainter,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from app.core.fetch import LedgerEntry, LedgerTransaction
from app.core.types import AccountSide
from app.util import GRIDLINE_COLOR, money_cell, money_pair


class LedgerTable(QTableWidget):
    """Table of balanced transactions, one block of rows per transaction.

    Each transaction occupies a main row plus one sub-row per entry:
    the main row carries the date — transactions have no name — and
    each sub-row shows one entry's name, memo, account, and its amount
    as a Debit/Credit pair. Sub-row cells are unselectable, so a click
    selects the transaction's main row alone.
    """

    COL_DATE = 0
    COL_NAME = 1
    COL_MEMO = 2
    COL_ACCOUNT = 3
    COL_DEBIT = 4
    COL_CREDIT = 5

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setColumnCount(6)
        self.setHorizontalHeaderLabels(
            ["Date", "Name", "Memo", "Account", "Debit", "Credit"]
        )
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # Native gridlines are off: Qt cannot recolor them or limit them
        # to vertical lines, so paintEvent draws light separators itself.
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.verticalHeader().setVisible(False)

        header = self.horizontalHeader()
        header.setSectionResizeMode(
            self.COL_DATE, QHeaderView.ResizeMode.ResizeToContents
        )
        # Name is user-resizable; Memo stretches to make up the
        # difference, so the table always fills the viewport.
        header.setSectionResizeMode(self.COL_NAME, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(self.COL_MEMO, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(
            self.COL_ACCOUNT, QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(
            self.COL_DEBIT, QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(
            self.COL_CREDIT, QHeaderView.ResizeMode.ResizeToContents
        )

        self._transactions: list[LedgerTransaction] = []

    def load_transactions(self, transactions: Sequence[LedgerTransaction]) -> None:
        self._transactions = list(transactions)
        self._repaint()

    def _repaint(self) -> None:
        self.setRowCount(sum(1 + len(txn.entries) for txn in self._transactions))
        row = 0
        for txn in self._transactions:
            self._fill_transaction_row(row, txn)
            row += 1
            for entry in txn.entries:
                self._fill_entry_sub_row(row, entry)
                row += 1

    def _fill_transaction_row(self, row_index: int, txn: LedgerTransaction) -> None:
        """Populate the transaction's main row: date and blanks.

        Transactions have no name; the remaining cells stay empty,
        since those belong to the entries below.
        """
        main_items = (
            QTableWidgetItem(txn.date.isoformat()),
            QTableWidgetItem(""),
            QTableWidgetItem(""),
            QTableWidgetItem(""),
            QTableWidgetItem(""),
            QTableWidgetItem(""),
        )
        for column, item in enumerate(main_items):
            # Tag every cell of the main row with its transaction so the
            # selection can be mapped back to transactions later.
            item.setData(Qt.ItemDataRole.UserRole, txn)
            self.setItem(row_index, column, item)

    def _fill_entry_sub_row(self, row_index: int, entry: LedgerEntry) -> None:
        """Populate one entry's sub-row beneath its transaction.

        The account name carries the entry's full name path as a
        tooltip. Every cell is unselectable so a click never selects a
        sub-row, yet stays enabled so its text paints in the default
        color.
        """
        # Empty, unselectable cell so a click on the sub-row's date
        # never selects it.
        placeholder = QTableWidgetItem()
        placeholder.setFlags(Qt.ItemFlag.ItemIsEnabled)
        self.setItem(row_index, self.COL_DATE, placeholder)

        account_item = QTableWidgetItem(entry.account_name)
        if entry.account_full_name:
            account_item.setToolTip(entry.account_full_name)
        self._fill_sub_row_item(row_index, self.COL_ACCOUNT, account_item)
        self._fill_sub_row_item(
            row_index, self.COL_NAME, QTableWidgetItem(entry.name or "")
        )
        self._fill_sub_row_item(
            row_index, self.COL_MEMO, QTableWidgetItem(entry.memo or "")
        )
        # The entry's amount rides its account's natural scale; the
        # Debit/Credit pair wants the ledger scale (debits positive),
        # so credit-side amounts flip (see Transaction.is_balanced).
        ledger_amount = (
            entry.amount if entry.side == AccountSide.DEBIT else -entry.amount
        )
        debit_text, credit_text = money_pair(ledger_amount)
        self._fill_sub_row_item(row_index, self.COL_DEBIT, money_cell(debit_text))
        self._fill_sub_row_item(row_index, self.COL_CREDIT, money_cell(credit_text))

    def _fill_sub_row_item(
        self, row_index: int, column: int, item: QTableWidgetItem
    ) -> None:
        """Place a sub-row cell, unselectable but enabled.

        NoItemFlags would also clear ItemIsEnabled, and Qt paints
        disabled items' text grayed out; ItemIsEnabled alone keeps the
        cell out of the selection while its text paints normally.
        """
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        self.setItem(row_index, column, item)

    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw light vertical separators between the columns."""
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setPen(QPen(QColor(GRIDLINE_COLOR)))
        bottom = self.viewport().height()
        for column in range(1, self.columnCount()):
            if self.isColumnHidden(column):
                continue
            x = self.columnViewportPosition(column)
            painter.drawLine(x, 0, x, bottom)