"""The Receipts view: importing receipt files and booking them."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, QPoint, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.database import default_database
from app.core.fetch import ReceiptRow, fetch_receipts
from app.core.ingest.receipts import import_receipts
from app.core.modify.receipts import discard_receipt, unmatch_receipt
from app.core.types import ReceiptStatus
from app.errors import describe_error
from app.gui.views.source_item import SourceItem
from app.gui.windows.receipt_dialog import ReceiptDialog
from app.gui.windows.transaction_window import SplitDialog
from app.i18n import format_placeholders
from app.util import money_item

# Table columns.
_COL_FILE = 0
_COL_STATUS = 1
_COL_DATE = 2
_COL_ACCOUNT = 3
_COL_AMOUNT = 4
_COL_NAME = 5
_COL_MEMO = 6
_COL_IMPORTED = 7
_COLUMN_COUNT = 8


def _status_filters() -> list[tuple[str, ReceiptStatus | None]]:
    """The status filter combo's entries: a label and the status it selects.

    The first entry clears the filter. Built on each call so the labels
    follow the active translation.
    """
    return [
        (QCoreApplication.translate("ReceiptsItem", "All statuses"), None),
        (
            QCoreApplication.translate("ReceiptsItem", "Pending"),
            ReceiptStatus.PENDING,
        ),
        (
            QCoreApplication.translate("ReceiptsItem", "Booked"),
            ReceiptStatus.BOOKED,
        ),
    ]


def _status_label(status: ReceiptStatus) -> str:
    """How *status* is spelled in the table's Status column."""
    if status is ReceiptStatus.PENDING:
        return QCoreApplication.translate("ReceiptsItem", "Pending")
    return QCoreApplication.translate("ReceiptsItem", "Booked")


class ReceiptsItem(SourceItem):
    """The Receipts view: importing receipt files and booking them.

    The Import Receipts button loads PNG, JPEG, HEIC, and PDF files as
    pending receipts. Selecting a pending receipt and choosing Book
    Receipt opens a dialog with the file preview and the receipt's own
    details; the user can match it to an existing entry on the ledger or
    create a new transaction from it. Booked receipts stay in the list
    and open their transaction in the split dialog; unmatching returns a
    receipt to pending, and discarding a pending receipt removes it and
    its file.
    """

    def __init__(self) -> None:
        super().__init__(QStyle.StandardPixmap.SP_FileDialogContentsView)
        # Set by the host window to refresh the source's pending-receipt
        # badge after an import or a booking changes the counts.
        self.on_counts_changed: Callable[[], None] | None = None
        # Set by the last detail() call: the table the rows live in, and
        # the reload the action handlers run after a database change.
        self._table: QTableWidget
        self._reload_receipts: Callable[[], None]
        self._search_edit: QLineEdit
        self._status_combo: QComboBox
        self._rows: list[ReceiptRow] = []
        self._book_button: QPushButton | None = None
        self._discard_button: QPushButton | None = None
        self._view_button: QPushButton | None = None
        self._unmatch_button: QPushButton | None = None

    @property
    def name(self) -> str:
        return QCoreApplication.translate("sources", "Receipts")

    def detail(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)

        search_edit = QLineEdit()
        search_edit.setPlaceholderText(
            QCoreApplication.translate("ReceiptsItem", "Search receipts...")
        )
        search_edit.setClearButtonEnabled(True)
        self._search_edit = search_edit

        status_combo = QComboBox()
        for label, status in _status_filters():
            status_combo.addItem(label, status)
        self._status_combo = status_combo

        filter_row = QHBoxLayout()
        filter_row.addWidget(search_edit, 1)
        filter_row.addWidget(status_combo)
        layout.addLayout(filter_row)

        table = QTableWidget(0, _COLUMN_COUNT)
        table.setHorizontalHeaderLabels(
            [
                QCoreApplication.translate("ReceiptsItem", "File"),
                QCoreApplication.translate("ReceiptsItem", "Status"),
                QCoreApplication.translate("ReceiptsItem", "Date"),
                QCoreApplication.translate("ReceiptsItem", "Account"),
                QCoreApplication.translate("ReceiptsItem", "Amount"),
                QCoreApplication.translate("ReceiptsItem", "Name"),
                QCoreApplication.translate("ReceiptsItem", "Memo"),
                QCoreApplication.translate("ReceiptsItem", "Imported"),
            ]
        )
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(_COL_FILE, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(
            _COL_STATUS, QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(
            _COL_DATE, QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(
            _COL_ACCOUNT, QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(
            _COL_AMOUNT, QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(_COL_NAME, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(_COL_MEMO, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(
            _COL_IMPORTED, QHeaderView.ResizeMode.ResizeToContents
        )
        layout.addWidget(table, 1)
        self._table = table

        def reload_receipts() -> None:
            self._rows = fetch_receipts(
                status=status_combo.currentData(),
                search=search_edit.text().strip() or None,
            )
            table.setRowCount(len(self._rows))
            for row, receipt in enumerate(self._rows):
                self._fill_row(table, row, receipt)
            self._sync_buttons()
            self._notify_counts()

        self._reload_receipts = reload_receipts

        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(
            lambda pos: self._show_context_menu(table, pos)
        )
        table.itemSelectionChanged.connect(self._sync_buttons)
        table.cellDoubleClicked.connect(self._on_row_double_clicked)

        search_edit.textChanged.connect(lambda _text: reload_receipts())
        status_combo.currentIndexChanged.connect(
            lambda _index: reload_receipts()
        )

        view_button = QPushButton(
            QCoreApplication.translate("ReceiptsItem", "View Transaction...")
        )
        view_button.clicked.connect(self._view_selected_transaction)
        self._view_button = view_button
        unmatch_button = QPushButton(
            QCoreApplication.translate("ReceiptsItem", "Unmatch...")
        )
        unmatch_button.clicked.connect(self._unmatch_selected)
        self._unmatch_button = unmatch_button
        discard_button = QPushButton(
            QCoreApplication.translate("ReceiptsItem", "Discard...")
        )
        discard_button.clicked.connect(self._discard_selected)
        self._discard_button = discard_button
        book_button = QPushButton(
            QCoreApplication.translate("ReceiptsItem", "Book Receipt...")
        )
        book_button.clicked.connect(self._book_selected)
        self._book_button = book_button
        import_button = QPushButton(
            QCoreApplication.translate("ReceiptsItem", "Import Receipts...")
        )
        import_button.setObjectName("import_receipts_button")
        import_button.clicked.connect(
            lambda checked=False: self._run_import(container)
        )
        self._import_button = import_button

        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(view_button)
        button_row.addWidget(unmatch_button)
        button_row.addWidget(discard_button)
        button_row.addWidget(book_button)
        button_row.addWidget(import_button)
        layout.addLayout(button_row)

        reload_receipts()
        return container

    def _fill_row(
        self, table: QTableWidget, row: int, receipt: ReceiptRow
    ) -> None:
        """Write one receipt into the table's *row*."""
        values = [
            receipt.file_name,
            _status_label(receipt.status),
            receipt.date.isoformat(),
            receipt.account_name or "",
            None,  # the amount cell is a money item
            receipt.name or "",
            receipt.memo or "",
            receipt.imported_at.date().isoformat(),
        ]
        for column, value in enumerate(values):
            item = (
                money_item(receipt.amount)
                if column == _COL_AMOUNT and receipt.amount is not None
                else QTableWidgetItem(value or "")
            )
            table.setItem(row, column, item)
        file_item = table.item(row, _COL_FILE)
        if file_item is not None:
            file_item.setData(Qt.ItemDataRole.UserRole, receipt.id)

    def _receipt_at(self, row: int) -> ReceiptRow | None:
        """The receipt in *row*, or None when the row is out of range."""
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def _selected_receipt(self) -> ReceiptRow | None:
        """The receipt in the selected row, or None when nothing is selected."""
        rows = {item.row() for item in self._table.selectedItems()}
        if not rows:
            return None
        return self._receipt_at(min(rows))

    def _sync_buttons(self) -> None:
        """Enable the action buttons for the selected receipt's state."""
        receipt = self._selected_receipt()
        pending = receipt is not None and receipt.status is ReceiptStatus.PENDING
        booked = receipt is not None and receipt.status is ReceiptStatus.BOOKED
        if self._book_button is not None:
            self._book_button.setEnabled(pending)
        if self._discard_button is not None:
            self._discard_button.setEnabled(pending)
        if self._view_button is not None:
            self._view_button.setEnabled(
                booked
                and receipt is not None
                and receipt.transaction_id is not None
            )
        if self._unmatch_button is not None:
            self._unmatch_button.setEnabled(booked)

    def _on_row_double_clicked(self, row: int, _column: int) -> None:
        """Open the receipt's booking dialog or its transaction."""
        receipt = self._receipt_at(row)
        if receipt is None:
            return
        if receipt.status is ReceiptStatus.PENDING:
            self._book_receipt_for(receipt.id)
        elif receipt.transaction_id is not None:
            self._view_transaction(receipt.transaction_id)

    def _book_selected(self) -> None:
        receipt = self._selected_receipt()
        if receipt is not None:
            self._book_receipt_for(receipt.id)

    def _discard_selected(self) -> None:
        receipt = self._selected_receipt()
        if receipt is not None:
            self._discard_receipt(receipt.id)

    def _unmatch_selected(self) -> None:
        receipt = self._selected_receipt()
        if receipt is not None:
            self._unmatch_receipt(receipt.id)

    def _view_selected_transaction(self) -> None:
        receipt = self._selected_receipt()
        if receipt is not None and receipt.transaction_id is not None:
            self._view_transaction(receipt.transaction_id)

    def _run_import(self, parent: QWidget) -> None:
        """Import receipt files picked in a file dialog."""
        paths, _ = QFileDialog.getOpenFileNames(
            parent,
            QCoreApplication.translate("ReceiptsItem", "Import Receipts"),
            "",
            QCoreApplication.translate(
                "ReceiptsItem",
                "Receipt files (*.png *.jpg *.jpeg *.heic *.heif *.pdf);;"
                "All files (*)",
            ),
        )
        if not paths:
            return
        db = default_database()
        if db is None:
            QMessageBox.warning(
                parent,
                QCoreApplication.translate("ReceiptsItem", "Import"),
                QCoreApplication.translate(
                    "ReceiptsItem", "No database is open."
                ),
            )
            return
        try:
            result = import_receipts(paths, db)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(
                parent,
                QCoreApplication.translate("ReceiptsItem", "Import"),
                format_placeholders(
                    QCoreApplication.translate(
                        "ReceiptsItem", "Import failed:\n%1"
                    ),
                    describe_error(exc),
                ),
            )
            return
        self._reload_receipts()
        if result.imported == 1:
            message = QCoreApplication.translate(
                "ReceiptsItem", "Imported 1 receipt"
            )
        else:
            message = format_placeholders(
                QCoreApplication.translate(
                    "ReceiptsItem", "Imported %1 receipts"
                ),
                result.imported,
            )
        QMessageBox.information(
            parent,
            QCoreApplication.translate("ReceiptsItem", "Import"),
            message + ".",
        )

    def _book_receipt_for(self, receipt_id: int) -> None:
        """Open the booking dialog; on success, open a new transaction."""
        dialog = ReceiptDialog(receipt_id, self._table)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._reload_receipts()
        if dialog.created_transaction_id is not None:
            SplitDialog(dialog.created_transaction_id, self._table).exec()
            self._reload_receipts()

    def _view_transaction(self, transaction_id: int) -> None:
        """Open the transaction in the split dialog; reload afterwards.

        The transaction may be deleted there, which returns its receipt to
        pending, so the list is reloaded either way.
        """
        SplitDialog(transaction_id, self._table).exec()
        self._reload_receipts()

    def _unmatch_receipt(self, receipt_id: int) -> None:
        """Unlink a booked receipt from its entry."""
        try:
            unmatch_receipt(receipt_id)
        except ValueError as exc:
            QMessageBox.warning(
                self._table,
                QCoreApplication.translate("ReceiptsItem", "Unmatch Receipt"),
                describe_error(exc),
            )
            return
        self._reload_receipts()

    def _discard_receipt(self, receipt_id: int) -> None:
        """Confirm and discard a pending receipt."""
        answer = QMessageBox.question(
            self._table,
            QCoreApplication.translate("ReceiptsItem", "Discard Receipt"),
            QCoreApplication.translate(
                "ReceiptsItem", "Discard this receipt? This cannot be undone."
            ),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            discard_receipt(receipt_id)
        except ValueError as exc:
            QMessageBox.warning(
                self._table,
                QCoreApplication.translate("ReceiptsItem", "Discard Receipt"),
                describe_error(exc),
            )
            return
        self._reload_receipts()

    def _show_context_menu(self, table: QTableWidget, pos: QPoint) -> None:
        """Offer the actions that apply to the receipt under the cursor."""
        receipt = self._receipt_at(table.rowAt(pos.y()))
        if receipt is None:
            return
        menu = QMenu(table)
        if receipt.status is ReceiptStatus.PENDING:
            book_action = menu.addAction(
                QCoreApplication.translate("ReceiptsItem", "Book Receipt...")
            )
            book_action.triggered.connect(
                lambda checked=False, rid=receipt.id: self._book_receipt_for(rid)
            )
            discard_action = menu.addAction(
                QCoreApplication.translate("ReceiptsItem", "Discard...")
            )
            discard_action.triggered.connect(
                lambda checked=False, rid=receipt.id: self._discard_receipt(rid)
            )
        else:
            if receipt.transaction_id is not None:
                transaction_id = receipt.transaction_id
                view_action = menu.addAction(
                    QCoreApplication.translate(
                        "ReceiptsItem", "View Transaction..."
                    )
                )
                view_action.triggered.connect(
                    lambda checked=False, tid=transaction_id: (
                        self._view_transaction(tid)
                    )
                )
            unmatch_action = menu.addAction(
                QCoreApplication.translate("ReceiptsItem", "Unmatch...")
            )
            unmatch_action.triggered.connect(
                lambda checked=False, rid=receipt.id: self._unmatch_receipt(rid)
            )
        menu.exec(table.viewport().mapToGlobal(pos))

    def _notify_counts(self) -> None:
        """Tell the host window the pending-receipt count may have changed."""
        if self.on_counts_changed is not None:
            self.on_counts_changed()
