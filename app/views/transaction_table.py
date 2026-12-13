from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date
from typing import cast

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QMenu,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from app.core.fetch import (
    DaybookRow,
    EntryRow,
    fetch_accounts,
    fetch_unbalanced_transactions,
)
from app.core.mutate import add_balancing_entry
from app.core.types import Amount
from app.util import (
    GRIDLINE_COLOR,
    STATUS_COLUMN_WIDTH,
    AttachmentMixin,
    StatusToggleMixin,
    money_item,
    status_item,
)
from app.views.table_state import TableStateMixin


class TransactionTable(StatusToggleMixin, AttachmentMixin, TableStateMixin, QTableWidget):
    """Sortable table of entries, shared by the Daybook and Statements views.

    Each entry occupies two rows: the main row carries the date, name,
    memo, and amount; the row beneath shows context spanning the name
    and memo columns. The daybook shows the entry's own account there;
    statements show the transaction's counterparty. An optional Balance
    column tracks the running balance. Sorting is manual so the two rows
    of an entry always move together.
    """

    COL_DATE = 0
    COL_REF = 1
    COL_NAME = 2
    COL_MEMO = 3
    COL_ATTACHMENT = 4
    COL_STATUS = 5
    COL_AMOUNT = 6
    COL_BALANCE = 7

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        show_balance: bool = False,
        two_row_entries: bool = True,
        balance_with_accounts: bool = True,
        on_balance: Callable[[DaybookRow | EntryRow, int], None] | None = None,
        identifier: str | None = None,
    ) -> None:
        super().__init__(parent)
        self._show_balance = show_balance
        self._two_row_entries = two_row_entries
        self._balance_with_accounts = balance_with_accounts
        self._on_balance = on_balance
        # Qualifies the persisted state so views sharing this table
        # class keep theirs separate (see TableStateMixin).
        self._state_identifier = identifier
        self.setColumnCount(8 if show_balance else 7)
        labels = ["Date", "Ref", "Name", "Memo", "📎", "C", "Amount"]
        if show_balance:
            labels.append("Balance")
        self.setHorizontalHeaderLabels(labels)
        self.setSortingEnabled(False)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # Native gridlines are off: Qt cannot recolor them or limit them
        # to vertical lines, so paintEvent draws light separators itself.
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.verticalHeader().setVisible(False)

        header = self.horizontalHeader()
        resize_columns = [self.COL_DATE, self.COL_ATTACHMENT, self.COL_AMOUNT]
        if show_balance:
            resize_columns.append(self.COL_BALANCE)
        for column in resize_columns:
            header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        # Name is user-resizable; its width is saved on change (see
        # _on_width_section_resized). Memo stretches to make up the
        # difference, so the table always fills the viewport.
        header.setSectionResizeMode(self.COL_NAME, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(self.COL_MEMO, QHeaderView.ResizeMode.Stretch)
        # Ref is fixed and tracks the Date column's width.
        header.setSectionResizeMode(self.COL_REF, QHeaderView.ResizeMode.Fixed)
        # Status is a narrow fixed column.
        header.setSectionResizeMode(self.COL_STATUS, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(self.COL_STATUS, STATUS_COLUMN_WIDTH)
        header.sectionResized.connect(self._sync_ref_width)
        header.sectionClicked.connect(self._on_section_clicked)
        self._header = header

        self._rows: list[DaybookRow | EntryRow] = []
        self._sort_column = self.COL_DATE
        self._sort_ascending = True
        header.setSortIndicatorShown(True)
        header.setSortIndicator(self._sort_column, Qt.SortOrder.AscendingOrder)

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)
        self.cellClicked.connect(self._on_cell_clicked)
        self.cellClicked.connect(self._on_attachment_cell_clicked)

        # Restore the persisted state before wiring the saves, so the
        # fresh initial values don't clobber the saved ones (see
        # TableStateMixin).
        self._restore_table_state()
        self._header.sortIndicatorChanged.connect(self._save_sort)
        self._header.sectionResized.connect(self._on_width_section_resized)

    def _restore_sort(self, column: int, order: Qt.SortOrder) -> None:
        """Apply the saved sort to the table's own row ordering.

        Native sorting is off and _repaint orders the rows itself, so
        the saved column and order go to _sort_column / _sort_ascending
        and the header indicator.
        """
        self._sort_column = column
        self._sort_ascending = order == Qt.SortOrder.AscendingOrder
        self._header.setSortIndicator(column, order)

    def load_entries(self, rows: Sequence[DaybookRow | EntryRow]) -> None:
        self._rows = list(rows)
        self._refresh_attachment_ids()
        self._repaint()

    def selected_entries(self) -> list[DaybookRow | EntryRow]:
        """The entries whose main row is currently selected, in display order."""
        entries: list[DaybookRow | EntryRow] = []
        seen: set[int] = set()
        for item in self.selectedItems():
            entry = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(entry, (DaybookRow, EntryRow)) and id(entry) not in seen:
                seen.add(id(entry))
                entries.append(entry)
        return entries

    def _on_section_clicked(self, column: int) -> None:
        # The Balance column is a computed total, not a sortable field.
        if self._show_balance and column == self.COL_BALANCE:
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

    def _show_context_menu(self, pos: QPoint) -> None:
        """Show the per-entry context menu at a viewport position."""
        entry = self._entry_at(pos)
        if entry is None:
            return
        menu = self._context_menu_for(entry)
        menu.exec(self.viewport().mapToGlobal(pos))

    def _entry_at(self, pos: QPoint) -> DaybookRow | EntryRow | None:
        """The entry under a viewport position, or None if there is none."""
        row = self.rowAt(pos.y())
        if row < 0:
            return None
        # In two-row mode an entry spans two rows; its tag lives on the
        # main row. Single-row mode maps each row to its own entry.
        main = row - row % 2 if self._two_row_entries else row
        item = self.item(main, self.COL_DATE)
        if item is None:
            return None
        entry = item.data(Qt.ItemDataRole.UserRole)
        return entry if isinstance(entry, (DaybookRow, EntryRow)) else None

    def _context_menu_for(self, entry: DaybookRow | EntryRow) -> QMenu:
        """Build the context menu offered for one entry."""
        menu = QMenu(self)
        # "Balance With" books a counterpart leg for an unbalanced
        # transaction. The daybook handles it itself; other views can
        # supply on_balance to book the leg and refresh their own rows.
        if self._balance_with_accounts:
            # Balance applies to the whole selection; a right-click on
            # an unselected entry falls back to that entry alone.
            selected = self.selected_entries()
            targets = selected if any(e is entry for e in selected) else [entry]
            balance_menu = menu.addMenu("Balance With")
            for account_id, display_name in fetch_accounts():
                action = balance_menu.addAction(display_name)
                action.setData(account_id)
                action.triggered.connect(
                    lambda checked=False, ents=targets, aid=account_id:
                    self._balance_transactions_with(ents, aid)
                )
            menu.addSeparator()
        self._add_attachment_action(menu, entry.transaction_id)
        return menu

    def _balance_transactions_with(
        self, entries: Sequence[DaybookRow | EntryRow], account_id: int
    ) -> None:
        """Book a balancing entry against *account_id* for each entry, then refresh."""
        # Act on each transaction once. Several selected entries can
        # share a transaction; keeping only the first means the
        # balanced-replacement runs once, instead of a later keep-id
        # pointing at an entry an earlier pass already removed.
        seen: set[int] = set()
        targets: list[DaybookRow | EntryRow] = []
        for entry in entries:
            if entry.transaction_id not in seen:
                seen.add(entry.transaction_id)
                targets.append(entry)

        if self._on_balance is not None:
            for entry in targets:
                self._on_balance(entry, account_id)
            return
        # The daybook default: the entry's own account names the flow in
        # the memo, and the table refreshes with the unbalanced entries.
        for entry in targets:
            source_name = entry.account_name if isinstance(entry, DaybookRow) else None
            add_balancing_entry(
                entry.transaction_id,
                account_id,
                entry.entry_id,
                name=entry.name,
                source_account_name=source_name,
            )
        # Reset the selection so it doesn't linger on rows that now
        # hold different entries after the reload.
        self.clearSelection()
        self.load_entries(fetch_unbalanced_transactions())

    def _sort_key(self, row: DaybookRow | EntryRow) -> date | Amount | str:
        if self._sort_column == self.COL_DATE:
            return row.date
        if self._sort_column == self.COL_AMOUNT:
            return row.amount
        if self._sort_column == self.COL_NAME:
            return (row.name or "").casefold()
        if self._sort_column == self.COL_REF:
            return (row.reference or "").casefold()
        if self._sort_column == self.COL_STATUS:
            return row.status
        return (row.memo or "").casefold()

    def _sync_ref_width(self, logical: int, old_size: int, new_size: int) -> None:
        """Keep the Ref column as wide as the Date column."""
        if logical == self.COL_DATE:
            self.setColumnWidth(self.COL_REF, new_size)

    def _on_width_section_resized(
        self, logical: int, old_size: int, new_size: int
    ) -> None:
        """Save widths when the user-resizable column changes.

        Name is the resizable column; the others resize programmatically
        — Memo stretches to fit the viewport, Ref tracks the Date
        column's content width — so their changes don't save.
        """
        if logical == self.COL_NAME:
            self._save_column_widths()

    def _repaint(self) -> None:
        rows = sorted(self._rows, key=self._sort_key, reverse=not self._sort_ascending)
        # The Balance column tracks date order: it appears only while the
        # table is sorted by date ascending.
        show_totals = (
            self._show_balance
            and self._sort_column == self.COL_DATE
            and self._sort_ascending
        )
        if self._show_balance:
            self.setColumnHidden(self.COL_BALANCE, not show_totals)
        if self._two_row_entries:
            self.setRowCount(len(rows) * 2)
            for i, row in enumerate(rows):
                main = i * 2
                self._fill_main_row(main, row)
                self._fill_account_sub_row(main + 1, row)
                if show_totals:
                    self.setItem(
                        main, self.COL_BALANCE, money_item(cast(EntryRow, row).balance)
                    )
        else:
            self.setRowCount(len(rows))
            for i, row in enumerate(rows):
                self._fill_main_row(i, row)
                if show_totals:
                    self.setItem(
                        i, self.COL_BALANCE, money_item(cast(EntryRow, row).balance)
                    )
        self.setColumnWidth(self.COL_REF, self.sizeHintForColumn(self.COL_DATE))

    def _fill_main_row(self, row_index: int, entry: DaybookRow | EntryRow) -> None:
        """Populate the date/ref/name/memo/attachment/status/amount cells."""
        main_items = (
            QTableWidgetItem(entry.date.isoformat()),
            QTableWidgetItem(entry.reference or ""),
            QTableWidgetItem(entry.name or ""),
            QTableWidgetItem(entry.memo or ""),
            self._attachment_item(entry.transaction_id),
            status_item(entry.status, entry.fitid),
            money_item(entry.amount),
        )
        for column, item in enumerate(main_items):
            # Tag every cell of the main row with its entry so the
            # selection can be mapped back to entries later. The
            # attachment cell instead carries the transaction id so a
            # click on it can open the attachment.
            item.setData(
                Qt.ItemDataRole.UserRole,
                entry.transaction_id if column == self.COL_ATTACHMENT else entry,
            )
            self.setItem(row_index, column, item)

    def _fill_account_sub_row(
        self, row_index: int, entry: DaybookRow | EntryRow
    ) -> None:
        """Populate the sub-row beneath an entry.

        The daybook shows the entry's own account; statements show the
        transaction's counterparty (or "(Split)"/"(None)").
        """
        text, tooltip = self._sub_row_content(entry)
        sub_item = QTableWidgetItem(text)
        sub_item.setFlags(Qt.ItemFlag.NoItemFlags)
        if tooltip is not None:
            sub_item.setToolTip(tooltip)
        sub_item.setFont(self._subtle_font())
        sub_item.setForeground(
            self.palette().color(QPalette.ColorRole.PlaceholderText)
        )
        self.setItem(row_index, self.COL_NAME, sub_item)
        self.setSpan(row_index, self.COL_NAME, 1, 2)
        # Empty, unselectable cells so a click anywhere on the sub-row
        # — including its empty date, ref, attachment, status, amount,
        # and balance cells — never selects it.
        placeholder_columns = [
            self.COL_DATE,
            self.COL_REF,
            self.COL_ATTACHMENT,
            self.COL_STATUS,
            self.COL_AMOUNT,
        ]
        if self._show_balance:
            placeholder_columns.append(self.COL_BALANCE)
        for column in placeholder_columns:
            placeholder = QTableWidgetItem()
            placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
            self.setItem(row_index, column, placeholder)

    def _sub_row_content(
        self, entry: DaybookRow | EntryRow
    ) -> tuple[str, str | None]:
        """The sub-row's text and tooltip for one entry."""
        if isinstance(entry, DaybookRow):
            return entry.account_name, entry.account_full_name
        return entry.counterparty_display, entry.counterparty_tooltip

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

    def _subtle_font(self) -> QFont:
        font = self.font()
        font.setItalic(True)
        return font
