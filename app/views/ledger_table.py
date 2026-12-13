from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QPainter,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from app.core.fetch import LedgerEntry, LedgerTransaction
from app.core.types import AccountSide
from app.util import GRIDLINE_COLOR, money_cell, money_pair
from app.views.table_state import TableStateMixin

# Custom item role carrying a cell's badge text; the table's Name-column
# delegate paints it as a red lozenge.
BADGE_ROLE = Qt.ItemDataRole.UserRole + 1

# Fill color of the lozenge badge.
BADGE_COLOR = "#c0392b"


class _BadgeDelegate(QStyledItemDelegate):
    """Paints items carrying badge text as a red lozenge.

    Cells without badge text paint normally.
    """

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        badge = index.data(BADGE_ROLE)
        if not badge:
            super().paint(painter, option, index)
            return
        painter.save()
        rect = option.rect.adjusted(4, 3, -4, -3)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(BADGE_COLOR))
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        painter.setPen(QColor("white"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(badge))
        painter.restore()


class LedgerTable(TableStateMixin, QTableWidget):
    """Table of transactions, one block of rows per transaction.

    Each transaction occupies a main row plus one sub-row per entry:
    the main row carries the date — transactions have no name — and
    each sub-row shows one entry's name, memo, account, and its amount
    as a Debit/Credit pair. Sub-row cells are unselectable, so a click
    selects the transaction's main row alone.

    Sorting is manual so each transaction's block moves together; the
    active sort and the column widths persist across rebuilds and
    sessions (see TableStateMixin). Double-clicking anywhere in a
    transaction's block emits ``transaction_opened`` with its id.
    """

    transaction_opened = Signal(int)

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
        # Native sorting is off: _repaint orders the transaction blocks
        # itself, so a block's rows always move together.
        self.setSortingEnabled(False)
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
        header.sectionClicked.connect(self._on_section_clicked)
        self.cellDoubleClicked.connect(self._on_cell_double_clicked)
        self._header = header
        # The Name column paints unbalanced transactions' badge.
        self.setItemDelegateForColumn(self.COL_NAME, _BadgeDelegate(self))

        self._transactions: list[LedgerTransaction] = []
        # One transaction per table row, parallel to the painted rows,
        # so a double-click can map back to its transaction.
        self._row_txns: list[LedgerTransaction] = []
        self._sort_column = self.COL_DATE
        self._sort_ascending = True
        header.setSortIndicatorShown(True)
        header.setSortIndicator(self._sort_column, Qt.SortOrder.AscendingOrder)

        # Restore the persisted state before wiring the saves, so the
        # fresh initial values don't clobber the saved ones (see
        # TableStateMixin).
        self._restore_table_state()
        header.sortIndicatorChanged.connect(self._save_sort)
        header.sectionResized.connect(self._on_width_section_resized)

    def load_transactions(self, transactions: Sequence[LedgerTransaction]) -> None:
        self._transactions = list(transactions)
        self._repaint()

    def _restore_sort(self, column: int, order: Qt.SortOrder) -> None:
        """Apply the saved sort to the table's own row ordering.

        Native sorting is off and _repaint orders the blocks itself, so
        the saved column and order go to _sort_column / _sort_ascending
        and the header indicator.
        """
        self._sort_column = column
        self._sort_ascending = order == Qt.SortOrder.AscendingOrder
        self._header.setSortIndicator(column, order)

    def _on_section_clicked(self, column: int) -> None:
        """Toggle the sort when the Date header is clicked.

        Only the transaction's date is well-defined at the block level;
        the entry columns belong to individual legs, so clicks there
        are ignored.
        """
        if column != self.COL_DATE:
            return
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

    def _on_width_section_resized(
        self, logical: int, old_size: int, new_size: int
    ) -> None:
        """Save widths when the user-resizable column changes.

        Name is the resizable column; the others resize programmatically
        — a repaint, a mode change — so their changes don't save.
        """
        if logical == self.COL_NAME:
            self._save_column_widths()

    def _repaint(self) -> None:
        transactions = sorted(
            self._transactions,
            key=lambda txn: txn.date,
            reverse=not self._sort_ascending,
        )
        self.setRowCount(sum(1 + len(txn.entries) for txn in transactions))
        row = 0
        self._row_txns = []
        for txn in transactions:
            self._fill_transaction_row(row, txn)
            row += 1
            self._row_txns.append(txn)
            for entry in txn.entries:
                self._fill_entry_sub_row(row, entry)
                row += 1
                self._row_txns.append(txn)

    def _on_cell_double_clicked(self, row: int, column: int) -> None:
        """Open the transaction whose block covers the clicked row."""
        if 0 <= row < len(self._row_txns):
            self.transaction_opened.emit(self._row_txns[row].transaction_id)

    def _fill_transaction_row(self, row_index: int, txn: LedgerTransaction) -> None:
        """Populate the transaction's main row: date and blanks.

        Transactions have no name; the remaining cells stay empty,
        since those belong to the entries below. An unbalanced
        transaction carries the lozenge badge in the Name column.
        """
        name_item = QTableWidgetItem("")
        if not txn.is_balanced:
            name_item.setData(BADGE_ROLE, "Unbalanced")
        main_items = (
            QTableWidgetItem(txn.date.isoformat()),
            name_item,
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