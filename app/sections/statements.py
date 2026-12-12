from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple

from PySide6.QtCore import QDate, QPoint, Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.database import default_database, session_scope
from app.core.fetch import EntryRow, fetch_accounts, fetch_entries
from app.core.schema import Account
from app.ingest.qfx import import_qfx
from app.ingest.qif import import_qif
from app.source_item import SourceItem
from app.util import (
    GRIDLINE_COLOR,
    STATUS_COLUMN_WIDTH,
    AttachmentMixin,
    StatusToggleMixin,
    qdate_to_date,
    status_item,
)


class EntryTable(StatusToggleMixin, AttachmentMixin, QTableWidget):
    """Sortable table of account entries.

    Sorting is manual rather than built-in so the Balance column can
    track date order: it appears only while the table is sorted by date
    ascending. Balances come precomputed from a SQL window function over
    the account's full history, so entries hidden by a date filter still
    count.
    """

    COL_DATE = 0
    COL_REF = 1
    COL_NAME = 2
    COL_MEMO = 3
    COL_ATTACHMENT = 4
    COL_STATUS = 5
    COL_AMOUNT = 6
    COL_BALANCE = 7

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setColumnCount(8)
        self.setHorizontalHeaderLabels(
            ["Date", "Ref", "Name", "Memo", "📎", "C", "Amount", "Balance"]
        )
        self.setSortingEnabled(False)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # Native gridlines are off: Qt cannot recolor them or limit them
        # to vertical lines, so paintEvent draws light separators itself.
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)

        header = self.horizontalHeader()
        for column in (
            self.COL_DATE,
            self.COL_ATTACHMENT,
            self.COL_AMOUNT,
            self.COL_BALANCE,
        ):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        for column in (self.COL_NAME, self.COL_MEMO):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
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
        self.cellClicked.connect(self._on_cell_clicked)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)
        self.cellClicked.connect(self._on_attachment_cell_clicked)

    def load_entries(self, rows: Sequence[EntryRow]) -> None:
        self._rows = list(rows)
        self._refresh_attachment_ids()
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
        # The row's entry is tagged on its status cell.
        item = self.item(row, self.COL_STATUS)
        if item is None:
            return None
        entry = item.data(Qt.ItemDataRole.UserRole)
        return entry if isinstance(entry, EntryRow) else None

    def _context_menu_for(self, entry: EntryRow) -> QMenu:
        """Build the context menu offered for one statement entry."""
        menu = QMenu(self)
        self._add_attachment_action(menu, entry.transaction_id)
        return menu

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

    def _sort_key(self, row: EntryRow) -> date | Decimal | str:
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

    def _repaint(self) -> None:
        rows = sorted(self._rows, key=self._sort_key, reverse=not self._sort_ascending)
        show_totals = self._sort_column == self.COL_DATE and self._sort_ascending
        self.verticalHeader().setVisible(False)
        self.setColumnHidden(self.COL_BALANCE, not show_totals)
        self.setRowCount(len(rows))
        for i, row in enumerate(rows):
            self.setItem(i, self.COL_DATE, QTableWidgetItem(row.date.isoformat()))
            self.setItem(i, self.COL_REF, QTableWidgetItem(row.reference or ""))
            self.setItem(i, self.COL_NAME, QTableWidgetItem(row.name or ""))
            self.setItem(i, self.COL_MEMO, QTableWidgetItem(row.memo or ""))
            self.setItem(
                i, self.COL_ATTACHMENT, self._attachment_item(row.transaction_id)
            )
            status = status_item(row.status, row.fitid)
            status.setData(Qt.ItemDataRole.UserRole, row)
            self.setItem(i, self.COL_STATUS, status)
            self.setItem(i, self.COL_AMOUNT, self._money_item(row.amount))
            if show_totals:
                self.setItem(i, self.COL_BALANCE, self._money_item(row.balance))
        self.setColumnWidth(self.COL_REF, self.sizeHintForColumn(self.COL_DATE))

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

    @staticmethod
    def _money_item(amount: Decimal) -> QTableWidgetItem:
        item = QTableWidgetItem(f"{amount:,.2f}")
        item.setData(
            Qt.ItemDataRole.TextAlignmentRole, int(Qt.AlignmentFlag.AlignRight)
        )
        return item


class _ViewSettings(NamedTuple):
    """Detail-view settings worth restoring on the next rebuild."""

    account_id: int
    start: QDate
    end: QDate
    start_active: bool
    end_active: bool


class StatementsSourceItem(SourceItem):
    def __init__(self) -> None:
        super().__init__("Statements", QStyle.StandardPixmap.SP_FileIcon)
        # Account to preselect in the next detail view, if requested.
        self._pending_account_id: int | None = None
        # Settings from the last visit, restored when the detail view is
        # rebuilt (e.g. after switching to another source and back).
        self._saved_settings: _ViewSettings | None = None

    def request_account(self, account_id: int) -> None:
        """Ask the next detail view to preselect this account."""
        self._pending_account_id = account_id

    def detail(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)

        selector_row = QHBoxLayout()
        selector_row.addWidget(QLabel("Account:"))
        account_combo = QComboBox()
        selector_row.addWidget(account_combo, 1)
        layout.addLayout(selector_row)

        filter_row = QHBoxLayout()
        range_button = QPushButton("Range")
        range_menu = QMenu(range_button)
        range_button.setMenu(range_menu)
        filter_row.addWidget(range_button)
        filter_row.addWidget(QLabel("From:"))
        start_edit = QDateEdit()
        start_edit.setCalendarPopup(True)
        start_edit.setDisplayFormat("yyyy-MM-dd")
        filter_row.addWidget(start_edit)
        start_check = QCheckBox()
        filter_row.addWidget(start_check)
        filter_row.addStretch(1)
        filter_row.addWidget(QLabel("To:"))
        end_edit = QDateEdit()
        end_edit.setCalendarPopup(True)
        end_edit.setDisplayFormat("yyyy-MM-dd")
        filter_row.addWidget(end_edit)
        end_check = QCheckBox()
        filter_row.addWidget(end_check)
        layout.addLayout(filter_row)

        table = EntryTable()
        layout.addWidget(table, 1)

        import_button = QPushButton("Import...")
        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(import_button)
        layout.addLayout(button_row)

        accounts = fetch_accounts()
        for account_id, display_name in accounts:
            account_combo.addItem(display_name, account_id)

        def remember_settings() -> None:
            """Record the current controls so a rebuilt view restores them."""
            index = account_combo.currentIndex()
            if index < 0:
                return
            self._saved_settings = _ViewSettings(
                account_id=int(account_combo.itemData(index)),
                start=start_edit.date(),
                end=end_edit.date(),
                start_active=start_check.isChecked(),
                end_active=end_check.isChecked(),
            )

        def reload_entries() -> None:
            index = account_combo.currentIndex()
            if index < 0:
                return
            account_id = int(account_combo.itemData(index))
            remember_settings()
            start = (
                qdate_to_date(start_edit.date()) if start_check.isChecked() else None
            )
            end = qdate_to_date(end_edit.date()) if end_check.isChecked() else None
            table.load_entries(fetch_entries(account_id, start, end))

        def on_start_date_changed(_value: QDate) -> None:
            remember_settings()
            if start_check.isChecked():
                reload_entries()

        def on_end_date_changed(_value: QDate) -> None:
            remember_settings()
            if end_check.isChecked():
                reload_entries()

        def apply_range(start: QDate | None, end: QDate | None) -> None:
            """Set both date fields and activate the filters in one reload."""
            start_edit.blockSignals(True)
            end_edit.blockSignals(True)
            start_check.blockSignals(True)
            end_check.blockSignals(True)
            if start:
                start_edit.setDate(start)
                start_check.setChecked(True)
            else:
                start_check.setChecked(False)

            if end:
                end_edit.setDate(end)
                end_check.setChecked(True)
            else:
                end_check.setChecked(False)

            start_edit.blockSignals(False)
            end_edit.blockSignals(False)
            start_check.blockSignals(False)
            end_check.blockSignals(False)
            reload_entries()

        def run_import() -> None:
            """Import QIF/QFX transactions into the selected account."""
            index = account_combo.currentIndex()
            if index < 0:
                return
            account_id = int(account_combo.itemData(index))
            path, _ = QFileDialog.getOpenFileName(
                container,
                "Import transactions",
                "",
                "Quicken files (*.qif *.qfx);;All files (*)",
            )
            if not path:
                return
            suffix = Path(path).suffix.lower()
            if suffix == ".qfx":
                importer = import_qfx
            elif suffix == ".qif":
                importer = import_qif
            else:
                QMessageBox.warning(
                    container, "Import", f"Unsupported file type: {path}"
                )
                return
            db = default_database()
            if db is None:
                QMessageBox.warning(container, "Import", "No database is open.")
                return
            with session_scope() as session:
                account = session.get(Account, account_id)
            if account is None:
                QMessageBox.warning(
                    container, "Import", "The selected account no longer exists."
                )
                return
            try:
                result = importer(path, account, db)
            except (OSError, ValueError, ArithmeticError) as exc:
                QMessageBox.critical(container, "Import", f"Import failed:\n{exc}")
                return
            reload_entries()
            message = (
                f"Imported {result.imported}"
                f" transaction{'' if result.imported == 1 else 's'}"
            )
            if result.skipped:
                message += (
                    f", skipped {result.skipped}"
                    f" duplicate{'' if result.skipped == 1 else 's'}"
                )
            QMessageBox.information(container, "Import", message + ".")

        # Default filter: "All Entries" (no date filters active). Settings
        # saved from an earlier visit take precedence.
        today = QDate.currentDate()
        first_of_month = QDate(today.year(), today.month(), 1)
        last_of_month = first_of_month.addMonths(1).addDays(-1)
        saved = self._saved_settings
        if saved is not None:
            start_edit.setDate(saved.start)
            end_edit.setDate(saved.end)
            start_check.setChecked(saved.start_active)
            end_check.setChecked(saved.end_active)
        else:
            start_check.setChecked(False)
            end_check.setChecked(False)

        range_menu.addAction("All Entries", lambda: apply_range(None, None))
        range_menu.addAction(
            "This Month", lambda: apply_range(first_of_month, last_of_month)
        )
        range_menu.addAction(
            "This Month to Date", lambda: apply_range(first_of_month, today)
        )
        range_menu.addAction(
            "This Year",
            lambda: apply_range(QDate(today.year(), 1, 1), QDate(today.year(), 12, 31)),
        )
        range_menu.addAction(
            "This Year to Date",
            lambda: apply_range(QDate(today.year(), 1, 1), today),
        )
        range_menu.addAction("Custom", lambda: apply_range(None, None))
        account_combo.currentIndexChanged.connect(reload_entries)
        import_button.clicked.connect(run_import)
        start_edit.dateChanged.connect(on_start_date_changed)
        end_edit.dateChanged.connect(on_end_date_changed)
        start_check.toggled.connect(reload_entries)
        end_check.toggled.connect(reload_entries)

        # An explicit request (e.g. "View statement") wins over the saved
        # account; otherwise restore the account from the last visit.
        pending = self._pending_account_id
        self._pending_account_id = None
        wanted = pending
        if wanted is None and self._saved_settings is not None:
            wanted = self._saved_settings.account_id
        if wanted is not None:
            index = account_combo.findData(wanted)
            if index >= 0:
                # Signals stay blocked: the reload below picks up the
                # selection, avoiding a duplicate query per rebuild.
                account_combo.blockSignals(True)
                account_combo.setCurrentIndex(index)
                account_combo.blockSignals(False)

        reload_entries()

        return container
