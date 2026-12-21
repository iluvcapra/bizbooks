"""Dialog for booking a receipt as a transaction."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import cast

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateEdit,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.database import default_database
from app.core.fetch import fetch_accounts, fetch_receipt, fetch_receipt_content
from app.core.modify.receipts import book_receipt
from app.core.modify.transactions import SplitLeg
from app.i18n import format_placeholders
from app.util import money_cell
from app.views.receipt_preview import ReceiptPreview
from app.windows.ui_state import UiStateMixin

# Table columns.
_COL_ACCOUNT = 0
_COL_NAME = 1
_COL_MEMO = 2
_COL_REF = 3
_COL_DEBIT = 4
_COL_CREDIT = 5
_COLUMN_COUNT = 6


def _parse_money(text: str) -> Decimal | None:
    """Parse a money cell's text into a non-negative magnitude.

    Returns None when the text is not a valid amount or is negative,
    since the column already picks the side.
    """
    try:
        amount = Decimal(text.replace(",", "").lstrip("$"))
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount < 0:
        return None
    return amount


class ReceiptDialog(UiStateMixin, QDialog):
    """Book a pending receipt as a transaction.

    Shows the receipt file on the left and a multi-leg transaction form
    on the right. The date defaults to the receipt's import-time date
    and each leg's memo defaults to the receipt's file name. The user
    picks accounts and enters debit/credit amounts; the legs must
    balance before the receipt can be booked.
    """

    def __init__(self, receipt_id: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Create Transaction from Receipt"))
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self._receipt_id = receipt_id
        # Without an open database there is nothing to fetch; the dialog
        # still opens so booking can warn about the missing database.
        if default_database() is not None:
            self._receipt = fetch_receipt(receipt_id)
            self._content = fetch_receipt_content(receipt_id)
        else:
            self._receipt = None
            self._content = None

        layout = QVBoxLayout(self)
        body = QHBoxLayout()
        layout.addLayout(body, 1)

        if self._content is not None:
            preview = ReceiptPreview(
                self._content.content,
                self._content.mime_type,
                self._content.file_name,
                self,
            )
            body.addWidget(preview, 1)
        else:
            missing = QLabel(self.tr("Preview not available"))
            missing.setAlignment(Qt.AlignmentFlag.AlignCenter)
            body.addWidget(missing, 1)

        form = QVBoxLayout()
        body.addLayout(form, 1)

        date_row = QHBoxLayout()
        date_row.addWidget(QLabel(self.tr("Date:")))
        self._date_edit = QDateEdit()
        self._date_edit.setCalendarPopup(True)
        self._date_edit.setDisplayFormat("yyyy-MM-dd")
        default_date = (
            self._receipt.date if self._receipt is not None else date.today()
        )
        self._date_edit.setDate(
            QDate(default_date.year, default_date.month, default_date.day)
        )
        date_row.addWidget(self._date_edit)
        date_row.addStretch()
        form.addLayout(date_row)

        self._table = QTableWidget(0, _COLUMN_COUNT)
        self._table.setHorizontalHeaderLabels(
            [
                self.tr("Account"),
                self.tr("Name"),
                self.tr("Memo"),
                self.tr("Ref"),
                self.tr("Debit"),
                self.tr("Credit"),
            ]
        )
        self._table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._table.verticalHeader().setVisible(False)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(
            _COL_ACCOUNT, QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(
            _COL_NAME, QHeaderView.ResizeMode.Interactive
        )
        header.setSectionResizeMode(_COL_MEMO, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(_COL_REF, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(
            _COL_DEBIT, QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(
            _COL_CREDIT, QHeaderView.ResizeMode.ResizeToContents
        )
        form.addWidget(self._table, 1)

        totals_row = QHBoxLayout()
        self._debits_label = QLabel()
        self._credits_label = QLabel()
        self._balance_label = QLabel()
        totals_row.addWidget(self._debits_label)
        totals_row.addSpacing(16)
        totals_row.addWidget(self._credits_label)
        totals_row.addStretch()
        totals_row.addWidget(self._balance_label)
        form.addLayout(totals_row)

        add_row_button = QPushButton(self.tr("Add Row"))
        add_row_button.clicked.connect(lambda checked=False: self._add_row())
        self._remove_button = QPushButton(self.tr("Remove Row"))
        self._remove_button.setEnabled(False)
        self._remove_button.clicked.connect(self._remove_selected_rows)
        create_button = QPushButton(self.tr("Create Transaction"))
        create_button.clicked.connect(self._book)
        cancel_button = QPushButton(self.tr("Cancel"))
        cancel_button.clicked.connect(self.reject)

        button_row = QHBoxLayout()
        button_row.addWidget(add_row_button)
        button_row.addWidget(self._remove_button)
        button_row.addStretch()
        button_row.addWidget(cancel_button)
        button_row.addWidget(create_button)
        form.addLayout(button_row)

        self._table.itemSelectionChanged.connect(self._sync_remove_button)
        self._table.cellChanged.connect(
            lambda _row, _column: self._update_totals()
        )

        default_memo = self._receipt.memo if self._receipt is not None else ""
        self._add_row(memo=default_memo or "")
        self._add_row(memo=default_memo or "")
        self._update_totals()

        self.resize(900, 600)
        self.finished.connect(self._save_ui_state)
        self._restore_ui_state()

    def _persist_enabled(self) -> bool:
        """The dialog persists while any database is open."""
        return default_database() is not None

    def _account_combo(self) -> QComboBox:
        """A picker for one leg's account, with locked accounts disabled."""
        combo = QComboBox()
        combo.addItem(self.tr("Select account..."), None)
        if default_database() is None:
            return combo
        for account in fetch_accounts():
            combo.addItem(account.label, account.id)
            if account.locked:
                model = cast(QStandardItemModel, combo.model())
                item = model.item(combo.count() - 1)
                if item is not None:
                    item.setFlags(Qt.ItemFlag.NoItemFlags)
        return combo

    def _add_row(self, *, memo: str = "") -> None:
        """Append an empty leg row, pre-filling its memo."""
        row = self._table.rowCount()
        self._table.insertRow(row)
        self._table.setCellWidget(row, _COL_ACCOUNT, self._account_combo())
        self._table.setItem(row, _COL_NAME, QTableWidgetItem(""))
        self._table.setItem(row, _COL_MEMO, QTableWidgetItem(memo))
        self._table.setItem(row, _COL_REF, QTableWidgetItem(""))
        self._table.setItem(row, _COL_DEBIT, money_cell(""))
        self._table.setItem(row, _COL_CREDIT, money_cell(""))
        self._update_totals()

    def _remove_selected_rows(self) -> None:
        """Remove the selected leg rows."""
        rows = sorted(
            {item.row() for item in self._table.selectedItems()}, reverse=True
        )
        for row in rows:
            self._table.removeRow(row)
        self._update_totals()
        self._sync_remove_button()

    def _sync_remove_button(self) -> None:
        """Remove stays enabled while a row is selected."""
        self._remove_button.setEnabled(bool(self._table.selectedItems()))

    def _update_totals(self) -> None:
        """Recompute the debit/credit totals and the balance indicator."""
        debits = Decimal(0)
        credits = Decimal(0)
        invalid = False
        for row in range(self._table.rowCount()):
            debit_item = self._table.item(row, _COL_DEBIT)
            credit_item = self._table.item(row, _COL_CREDIT)
            debit_text = debit_item.text().strip() if debit_item else ""
            credit_text = credit_item.text().strip() if credit_item else ""
            if debit_text and credit_text:
                invalid = True
            if debit_text:
                value = _parse_money(debit_text)
                if value is None:
                    invalid = True
                else:
                    debits += value
            if credit_text:
                value = _parse_money(credit_text)
                if value is None:
                    invalid = True
                else:
                    credits += value
        self._debits_label.setText(
            format_placeholders(self.tr("Debits: %1"), f"{debits:,.2f}")
        )
        self._credits_label.setText(
            format_placeholders(self.tr("Credits: %1"), f"{credits:,.2f}")
        )
        if invalid:
            self._balance_label.setText(self.tr("Invalid amount"))
        elif debits == credits:
            self._balance_label.setText(self.tr("Balanced"))
        else:
            self._balance_label.setText(
                format_placeholders(
                    self.tr("Out of balance by %1"),
                    f"{abs(debits - credits):,.2f}",
                )
            )

    def _build_legs(self) -> list[SplitLeg] | None:
        """Build the SplitLeg list from the table, or None after a warning."""
        if self._table.rowCount() == 0:
            QMessageBox.warning(
                self,
                self.tr("Create Transaction"),
                self.tr("Add at least one row before booking."),
            )
            return None
        legs: list[SplitLeg] = []
        for row in range(self._table.rowCount()):
            combo = self._table.cellWidget(row, _COL_ACCOUNT)
            account_id = (
                combo.currentData() if isinstance(combo, QComboBox) else None
            )
            if account_id is None:
                QMessageBox.warning(
                    self,
                    self.tr("Create Transaction"),
                    self.tr("Assign an account to every row before booking."),
                )
                return None
            debit_item = self._table.item(row, _COL_DEBIT)
            credit_item = self._table.item(row, _COL_CREDIT)
            debit_text = debit_item.text().strip() if debit_item else ""
            credit_text = credit_item.text().strip() if credit_item else ""
            if not debit_text and not credit_text:
                QMessageBox.warning(
                    self,
                    self.tr("Create Transaction"),
                    self.tr("Enter a debit or credit amount for every row."),
                )
                return None
            if debit_text and credit_text:
                QMessageBox.warning(
                    self,
                    self.tr("Create Transaction"),
                    self.tr("Enter either a debit or a credit, not both."),
                )
                return None
            amount = _parse_money(debit_text or credit_text)
            if amount is None or amount <= 0:
                QMessageBox.warning(
                    self,
                    self.tr("Create Transaction"),
                    self.tr("Enter a valid positive amount for every row."),
                )
                return None
            signed = amount if debit_text else -amount
            name_item = self._table.item(row, _COL_NAME)
            memo_item = self._table.item(row, _COL_MEMO)
            ref_item = self._table.item(row, _COL_REF)
            legs.append(
                SplitLeg(
                    account_id=int(account_id),
                    amount=signed,
                    name=(
                        (name_item.text().strip() or None)
                        if name_item
                        else None
                    ),
                    memo=(
                        (memo_item.text().strip() or None)
                        if memo_item
                        else None
                    ),
                    reference=(
                        (ref_item.text().strip() or None)
                        if ref_item
                        else None
                    ),
                )
            )
        if sum((leg.amount for leg in legs), Decimal(0)) != 0:
            QMessageBox.warning(
                self,
                self.tr("Create Transaction"),
                self.tr("Debits and credits must balance before booking."),
            )
            return None
        return legs

    def _book(self) -> None:
        """Book the receipt as a transaction and close on success."""
        if default_database() is None:
            QMessageBox.warning(
                self,
                self.tr("Create Transaction"),
                self.tr("No database is open."),
            )
            return
        legs = self._build_legs()
        if legs is None:
            return
        picked = self._date_edit.date()
        txn_date = date(picked.year(), picked.month(), picked.day())
        try:
            book_receipt(self._receipt_id, txn_date, legs)
        except ValueError as exc:
            QMessageBox.critical(
                self,
                self.tr("Create Transaction"),
                format_placeholders(self.tr("Booking failed:\n%1"), exc),
            )
            return
        self.accept()
