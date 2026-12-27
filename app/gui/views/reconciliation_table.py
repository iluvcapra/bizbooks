from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPalette, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from app.core.fetch import ReconciliationEntryRow
from app.core.types import CLEARED_SYMBOL, Amount, EntryStatus
from app.gui.views.table_state import TableStateMixin
from app.util import (
    GRIDLINE_COLOR,
    STATUS_COLUMN_WIDTH,
    money_item,
    status_item,
)


class ReconciliationTable(TableStateMixin, QTableWidget):
    """Sortable table of un-reconciled entries for one account.

    The Status column is the draft selection: clicking it asks the host
    to add or remove the entry from the in-progress reconciliation.
    Entries dated after the statement date stay visible but are muted
    and cannot be toggled. The Balance column tracks the running cleared
    balance and appears only while sorted by date ascending.
    """

    # Emitted when the user clicks an eligible entry's status cell. The
    # host persists the selection and reloads the rows.
    entry_toggled = Signal(int, bool)

    COL_DATE = 0
    COL_REF = 1
    COL_NAME = 2
    COL_MEMO = 3
    COL_STATUS = 4
    COL_AMOUNT = 5
    COL_BALANCE = 6

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setColumnCount(7)
        labels = [
            self.tr("Date"),
            self.tr("Ref"),
            self.tr("Name"),
            self.tr("Memo"),
            CLEARED_SYMBOL,
            self.tr("Amount"),
            self.tr("Balance"),
        ]
        self.setHorizontalHeaderLabels(labels)
        self.setSortingEnabled(False)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        # Native gridlines are off: paintEvent draws light separators.
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.verticalHeader().setVisible(False)

        header = self.horizontalHeader()
        for column in (
            self.COL_DATE,
            self.COL_STATUS,
            self.COL_AMOUNT,
            self.COL_BALANCE,
        ):
            header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        header.setSectionResizeMode(
            self.COL_NAME, QHeaderView.ResizeMode.Interactive
        )
        header.setSectionResizeMode(
            self.COL_MEMO, QHeaderView.ResizeMode.Stretch
        )
        header.setSectionResizeMode(
            self.COL_REF, QHeaderView.ResizeMode.Fixed
        )
        header.setSectionResizeMode(
            self.COL_STATUS, QHeaderView.ResizeMode.Fixed
        )
        self.setColumnWidth(self.COL_STATUS, STATUS_COLUMN_WIDTH)
        header.sectionResized.connect(self._sync_ref_width)
        header.sectionClicked.connect(self._on_section_clicked)
        self._header = header

        self._rows: list[ReconciliationEntryRow] = []
        self._interactive = True
        self._sort_column = self.COL_DATE
        self._sort_ascending = True
        header.setSortIndicatorShown(True)
        header.setSortIndicator(
            self._sort_column, Qt.SortOrder.AscendingOrder
        )

        self.cellClicked.connect(self._on_cell_clicked)

        self._restore_table_state()
        self.setColumnWidth(self.COL_STATUS, STATUS_COLUMN_WIDTH)
        self._header.sortIndicatorChanged.connect(self._save_sort)
        self._header.sectionResized.connect(self._on_width_section_resized)

    def set_interactive(self, enabled: bool) -> None:
        """Allow or refuse status toggling (e.g. while locked or previewing)."""
        self._interactive = enabled

    def load_entries(self, rows: Sequence[ReconciliationEntryRow]) -> None:
        self._rows = list(rows)
        self._repaint()

    def _restore_sort(self, column: int, order: Qt.SortOrder) -> None:
        self._sort_column = column
        self._sort_ascending = order == Qt.SortOrder.AscendingOrder
        self._header.setSortIndicator(column, order)

    def _on_section_clicked(self, column: int) -> None:
        if column == self.COL_BALANCE:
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

    def _sort_key(self, row: ReconciliationEntryRow) -> date | Amount | str | bool:
        if self._sort_column == self.COL_DATE:
            return row.date
        if self._sort_column == self.COL_AMOUNT:
            return row.amount
        if self._sort_column == self.COL_NAME:
            return (row.name or "").casefold()
        if self._sort_column == self.COL_REF:
            return (row.reference or "").casefold()
        if self._sort_column == self.COL_STATUS:
            return row.selected
        return (row.memo or "").casefold()

    def _sync_ref_width(self, logical: int, old_size: int, new_size: int) -> None:
        if logical == self.COL_DATE:
            self.setColumnWidth(self.COL_REF, new_size)

    def _on_width_section_resized(
        self, logical: int, old_size: int, new_size: int
    ) -> None:
        if logical == self.COL_NAME:
            self._save_column_widths()

    def _repaint(self) -> None:
        rows = sorted(
            self._rows,
            key=self._sort_key,
            reverse=not self._sort_ascending,
        )
        show_totals = (
            self._sort_column == self.COL_DATE and self._sort_ascending
        )
        self.setColumnHidden(self.COL_BALANCE, not show_totals)
        self.setRowCount(len(rows))
        muted = self.palette().color(QPalette.ColorRole.PlaceholderText)
        for i, row in enumerate(rows):
            items = [
                QTableWidgetItem(row.date.isoformat()),
                QTableWidgetItem(row.reference or ""),
                QTableWidgetItem(row.name or ""),
                QTableWidgetItem(row.memo or ""),
                self._status_cell(row),
                money_item(row.amount),
                (
                    money_item(row.cleared_balance)
                    if show_totals and row.cleared_balance is not None
                    else QTableWidgetItem("")
                ),
            ]
            for column, item in enumerate(items):
                item.setData(Qt.ItemDataRole.UserRole, row)
                if not row.included:
                    item.setForeground(muted)
                self.setItem(i, column, item)
        self.setColumnWidth(
            self.COL_REF, self.sizeHintForColumn(self.COL_DATE)
        )

    def _status_cell(self, row: ReconciliationEntryRow) -> QTableWidgetItem:
        """The status cell: draft selection for included entries, ledger
        status for entries after the statement date."""
        if row.included:
            display = (
                EntryStatus.CLEARED if row.selected else EntryStatus.UNSET
            )
        else:
            display = row.status
        item = status_item(display, row.fitid, row.matched)
        if row.included:
            self._append_tooltip(
                item, self.tr("Click to include or exclude this entry")
            )
        else:
            self._append_tooltip(
                item,
                self.tr(
                    "After the statement date; not included in this reconciliation"
                ),
            )
        return item

    @staticmethod
    def _append_tooltip(item: QTableWidgetItem, text: str) -> None:
        existing = item.toolTip()
        item.setToolTip(f"{existing}\n{text}" if existing else text)

    def _on_cell_clicked(self, row: int, column: int) -> None:
        if column != self.COL_STATUS or not self._interactive:
            return
        item = self.item(row, self.COL_STATUS)
        if item is None:
            return
        entry = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(entry, ReconciliationEntryRow):
            return
        if not entry.included:
            return
        self.entry_toggled.emit(entry.entry_id, not entry.selected)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setPen(QPen(QColor(GRIDLINE_COLOR)))
        bottom = self.viewport().height()
        for column in range(1, self.columnCount()):
            if self.isColumnHidden(column):
                continue
            x = self.columnViewportPosition(column)
            painter.drawLine(x, 0, x, bottom)
