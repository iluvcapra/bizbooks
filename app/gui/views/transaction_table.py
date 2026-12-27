from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from PySide6.QtCore import QCoreApplication, QPoint, Qt, Signal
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
    CounterpartyKind,
    EntryRow,
    fetch_accounts,
)
from app.core.modify.transactions import (
    add_counterpart_entry,
    can_counter,
)
from app.core.types import CLEARED_SYMBOL, PAPERCLIP_SYMBOL, Amount
from app.gui.views.table_state import TableStateMixin
from app.util import (
    GRIDLINE_COLOR,
    STATUS_COLUMN_WIDTH,
    AttachmentMixin,
    StatusToggleMixin,
    create_account_via_dialog,
    money_item,
    status_item,
)


class TransactionTable(
    StatusToggleMixin, AttachmentMixin, TableStateMixin, QTableWidget
):
    """Sortable table of entries for the Statements view.

    Each entry occupies two rows: the main row carries the date, name,
    memo, and amount; the row beneath shows context spanning the name
    and memo columns — the transaction's counterparty. A Balance column
    tracks the running balance. Sorting is manual so the two rows of an
    entry always move together.
    """

    # Emitted after booking counterpart entries, so the host can
    # re-fetch the rows behind the table: the query that fills them
    # belongs to the host, not the table.
    entries_changed = Signal()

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
        identifier: str | None = None,
    ) -> None:
        super().__init__(parent)
        # Qualifies the persisted state so views sharing this table
        # class keep theirs separate (see TableStateMixin).
        self._state_identifier = identifier
        self.setColumnCount(8)
        labels = [
            self.tr("Date"),
            self.tr("Ref"),
            self.tr("Name"),
            self.tr("Memo"),
            PAPERCLIP_SYMBOL,
            CLEARED_SYMBOL,
            self.tr("Amount"),
            self.tr("Balance"),
        ]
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
        resize_columns = [
            self.COL_DATE,
            self.COL_ATTACHMENT,
            self.COL_AMOUNT,
            self.COL_BALANCE,
        ]
        for column in resize_columns:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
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

        self._rows: list[EntryRow] = []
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
        # The Status column is a fixed design width, not a user-adjustable
        # one. Re-assert it after the restore: a width saved before the
        # column changed would otherwise be re-applied over the new one.
        self.setColumnWidth(self.COL_STATUS, STATUS_COLUMN_WIDTH)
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

    def load_entries(self, rows: Sequence[EntryRow]) -> None:
        self._rows = list(rows)
        self._refresh_attachment_ids()
        self._repaint()

    def selected_entries(self) -> list[EntryRow]:
        """The entries whose main row is currently selected, in display order."""
        entries: list[EntryRow] = []
        seen: set[int] = set()
        for item in self.selectedItems():
            entry = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(entry, EntryRow) and id(entry) not in seen:
                seen.add(id(entry))
                entries.append(entry)
        return entries

    def _on_section_clicked(self, column: int) -> None:
        # The Balance column is a computed total, not a sortable field.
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

    def _show_context_menu(self, pos: QPoint) -> None:
        """Show the per-entry context menu at a viewport position."""
        entry = self._entry_at(pos)
        if entry is None:
            return
        menu = self._context_menu_for(entry)
        menu.exec(self.viewport().mapToGlobal(pos))

    def _entry_at(self, pos: QPoint) -> EntryRow | None:
        """The entry under a viewport position, or None if there is none."""
        row = self.rowAt(pos.y())
        if row < 0:
            return None
        # An entry spans two rows; its tag lives on the main row.
        main = row - row % 2
        item = self.item(main, self.COL_DATE)
        if item is None:
            return None
        entry = item.data(Qt.ItemDataRole.UserRole)
        return entry if isinstance(entry, EntryRow) else None

    def _context_menu_for(self, entry: EntryRow) -> QMenu:
        """Build the context menu offered for one entry."""
        menu = QMenu(self)
        # "Balance With" books a counterpart leg for an unbalanced
        # transaction: the table books it directly via
        # add_counterpart_entry, and entries_changed tells the host to
        # refresh its own rows afterwards. Balance applies to the whole
        # selection; a right-click on an unselected entry falls back to
        # that entry alone.
        selected = self.selected_entries()
        targets = selected if any(e is entry for e in selected) else [entry]
        balance_menu = menu.addMenu(self.tr("Balance With"))
        balance_menu.menuAction().setObjectName("balance_with_action")
        # Booking would fail on a transaction that does not hold exactly
        # one non-zero entry, so the submenu stays disabled until every
        # selected transaction passes can_counter.
        txn_ids = {e.transaction_id for e in targets}
        balance_menu.menuAction().setEnabled(
            all(can_counter(transaction_id) for transaction_id in txn_ids)
        )
        for account in fetch_accounts():
            action = balance_menu.addAction(account.label)
            action.setData(account.id)
            # A locked account refuses new transactions, so booking a
            # counterpart onto one is disabled.
            action.setEnabled(not account.locked)
            action.triggered.connect(
                lambda checked=False, ents=targets, aid=account.id: (
                    self._balance_transactions_with(ents, aid)
                )
            )
        # An account that doesn't exist yet can be created here and
        # balanced against straight away, for the whole selection.
        balance_menu.addSeparator()
        new_action = balance_menu.addAction(self.tr("New Account..."))
        new_action.setObjectName("new_account_action")
        new_action.triggered.connect(
            lambda checked=False, ents=targets: self._balance_with_new_accounts(ents)
        )
        menu.addSeparator()
        self._add_attachment_action(menu, entry.transaction_id)
        return menu

    def _balance_with_new_accounts(self, entries: Sequence[EntryRow]) -> None:
        """Create an account via the dialog and book it against the selection."""
        account_id = create_account_via_dialog(self)
        if account_id is not None:
            self._balance_transactions_with(entries, account_id)

    def _balance_transactions_with(
        self, entries: Sequence[EntryRow], account_id: int
    ) -> None:
        """Book each selected transaction's counterpart entry.

        One new leg goes on via add_counterpart_entry per transaction;
        entries_changed then asks the host to re-fetch its rows, since
        the query behind them belongs to the host.
        """
        # Act on each transaction once. Several selected entries can
        # share a transaction, and booking the same one twice would
        # fail: after the first leg it no longer holds exactly one
        # entry, which add_counterpart_entry requires.
        seen: set[int] = set()
        targets: list[EntryRow] = []
        for entry in entries:
            if entry.transaction_id not in seen:
                seen.add(entry.transaction_id)
                targets.append(entry)

        for entry in targets:
            add_counterpart_entry(entry.transaction_id, account_id)
        if targets:
            self.entries_changed.emit()

    def _sort_key(self, row: EntryRow) -> date | Amount | str:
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
        show_totals = self._sort_column == self.COL_DATE and self._sort_ascending
        self.setColumnHidden(self.COL_BALANCE, not show_totals)
        self.setRowCount(len(rows) * 2)
        for i, row in enumerate(rows):
            main = i * 2
            self._fill_main_row(main, row)
            self._fill_account_sub_row(main + 1, row)
            if show_totals:
                self.setItem(main, self.COL_BALANCE, money_item(row.balance))
        self.setColumnWidth(self.COL_REF, self.sizeHintForColumn(self.COL_DATE))

    def _fill_main_row(self, row_index: int, entry: EntryRow) -> None:
        """Populate the date/ref/name/memo/attachment/status/amount cells."""
        main_items = (
            QTableWidgetItem(entry.date.isoformat()),
            QTableWidgetItem(entry.reference or ""),
            QTableWidgetItem(entry.name or ""),
            QTableWidgetItem(entry.memo or ""),
            self._attachment_item(entry.transaction_id),
            status_item(entry.status, entry.fitid, entry.matched),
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

    def _fill_account_sub_row(self, row_index: int, entry: EntryRow) -> None:
        """Populate the sub-row beneath an entry.

        The sub-row shows the transaction's counterparty (or
        "(Split)"/"(None)").
        """
        text, tooltip = self._sub_row_content(entry)
        sub_item = QTableWidgetItem(text)
        sub_item.setFlags(Qt.ItemFlag.NoItemFlags)
        if tooltip is not None:
            sub_item.setToolTip(tooltip)
        sub_item.setFont(self._subtle_font())
        sub_item.setForeground(self.palette().color(QPalette.ColorRole.PlaceholderText))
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
            self.COL_BALANCE,
        ]
        for column in placeholder_columns:
            placeholder = QTableWidgetItem()
            placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
            self.setItem(row_index, column, placeholder)

    def _sub_row_content(self, entry: EntryRow) -> tuple[str, str | None]:
        """The sub-row's text and tooltip for one entry."""
        match entry.counterparty_kind:
            case CounterpartyKind.ACCOUNT:
                text = entry.counterparty_name or ""
            case CounterpartyKind.SPLIT:
                text = QCoreApplication.translate("entries", "(Split)")
            case CounterpartyKind.NONE:
                text = QCoreApplication.translate("entries", "(None)")
        return text, entry.counterparty_tooltip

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
