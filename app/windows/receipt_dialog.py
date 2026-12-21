"""Dialog for booking a receipt against an entry."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.core.database import default_database
from app.core.fetch import (
    fetch_accounts,
    fetch_receipt,
    fetch_receipt_content,
    fetch_receipt_match_candidates,
)
from app.core.modify.receipts import (
    ReceiptDetails,
    book_receipt,
    match_receipt,
)
from app.i18n import format_placeholders
from app.views.receipt_preview import ReceiptPreview
from app.windows.match_dialog import MatchDialog
from app.windows.ui_state import UiStateMixin


def _parse_amount(text: str) -> Decimal | None:
    """Parse an amount cell's text into a positive magnitude.

    Returns None when the text is not a valid positive finite amount.
    """
    try:
        amount = Decimal(text.replace(",", "").lstrip("$"))
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount <= 0:
        return None
    return amount


class ReceiptDialog(UiStateMixin, QDialog):
    """Book a pending receipt against an entry.

    Shows the receipt file on the left and the receipt's own details on
    the right: the date, the account that paid, the amount, the name,
    and the memo. The date and memo default from the receipt; the rest
    start empty. The user can then either match the receipt to an
    existing entry on the selected account, or create a new transaction
    carrying an entry for the receipt. Creating a transaction leaves the
    new transaction's id in ``created_transaction_id`` so the caller can
    open it in the split dialog to add counterpart legs.
    """

    def __init__(self, receipt_id: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Book Receipt"))
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self._receipt_id = receipt_id
        self._created_transaction_id: int | None = None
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

        hint = QLabel(
            self.tr(
                "Match this receipt to an existing entry, or create a new "
                "transaction from it."
            )
        )
        hint.setWordWrap(True)
        form.addWidget(hint)

        fields = QFormLayout()
        form.addLayout(fields)

        self._date_edit = QDateEdit()
        self._date_edit.setCalendarPopup(True)
        self._date_edit.setDisplayFormat("yyyy-MM-dd")
        default_date = (
            self._receipt.date if self._receipt is not None else date.today()
        )
        self._date_edit.setDate(
            QDate(default_date.year, default_date.month, default_date.day)
        )
        fields.addRow(self.tr("Date:"), self._date_edit)

        self._account_combo = QComboBox()
        self._account_combo.addItem(self.tr("Select account..."), None)
        self._account_locked: dict[int, bool] = {}
        if default_database() is not None:
            for account in fetch_accounts():
                self._account_combo.addItem(account.label, account.id)
                self._account_locked[account.id] = account.locked
        if self._receipt is not None and self._receipt.account_id is not None:
            index = self._account_combo.findData(self._receipt.account_id)
            if index >= 0:
                self._account_combo.setCurrentIndex(index)
        fields.addRow(self.tr("Account:"), self._account_combo)

        self._amount_edit = QLineEdit()
        self._amount_edit.setPlaceholderText("0.00")
        if self._receipt is not None and self._receipt.amount is not None:
            self._amount_edit.setText(f"{self._receipt.amount:,.2f}")
        fields.addRow(self.tr("Amount:"), self._amount_edit)

        self._name_edit = QLineEdit()
        if self._receipt is not None and self._receipt.name is not None:
            self._name_edit.setText(self._receipt.name)
        fields.addRow(self.tr("Name:"), self._name_edit)

        self._memo_edit = QLineEdit()
        if self._receipt is not None and self._receipt.memo is not None:
            self._memo_edit.setText(self._receipt.memo)
        fields.addRow(self.tr("Memo:"), self._memo_edit)

        form.addStretch()

        match_button = QPushButton(self.tr("Match to Entry..."))
        match_button.clicked.connect(self._match)
        self._match_button = match_button
        create_button = QPushButton(self.tr("Create Transaction..."))
        create_button.clicked.connect(self._create)
        self._create_button = create_button
        cancel_button = QPushButton(self.tr("Cancel"))
        cancel_button.clicked.connect(self.reject)

        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(cancel_button)
        button_row.addWidget(match_button)
        button_row.addWidget(create_button)
        layout.addLayout(button_row)

        self._account_combo.currentIndexChanged.connect(
            lambda _index: self._sync_create_button()
        )
        self._sync_create_button()

        self.resize(900, 600)
        self.finished.connect(self._save_ui_state)
        self._restore_ui_state()

    @property
    def created_transaction_id(self) -> int | None:
        """The transaction created by the last Create Transaction action."""
        return self._created_transaction_id

    def _persist_enabled(self) -> bool:
        """The dialog persists while any database is open."""
        return default_database() is not None

    def _selected_account_id(self) -> int | None:
        """The account picked in the combo, or None for the placeholder."""
        data = self._account_combo.currentData()
        return int(data) if data is not None else None

    def _sync_create_button(self) -> None:
        """Creating a transaction is refused on a locked account."""
        account_id = self._selected_account_id()
        locked = (
            account_id is not None
            and self._account_locked.get(account_id, False)
        )
        self._create_button.setEnabled(not locked)

    def _details(self) -> ReceiptDetails | None:
        """Build the receipt details from the form, or None after a warning."""
        account_id = self._selected_account_id()
        if account_id is None:
            QMessageBox.warning(
                self,
                self.tr("Book Receipt"),
                self.tr("Select the account that paid the receipt."),
            )
            return None
        amount = _parse_amount(self._amount_edit.text().strip())
        if amount is None:
            QMessageBox.warning(
                self,
                self.tr("Book Receipt"),
                self.tr("Enter a valid positive amount."),
            )
            return None
        picked = self._date_edit.date()
        return ReceiptDetails(
            date=date(picked.year(), picked.month(), picked.day()),
            account_id=account_id,
            amount=amount,
            name=self._name_edit.text().strip() or None,
            memo=self._memo_edit.text().strip() or None,
        )

    def _summary(self, details: ReceiptDetails) -> str:
        """A one-line summary of the receipt for the match picker."""
        parts = [details.date.isoformat(), f"{details.amount:,.2f}"]
        if details.name:
            parts.append(details.name)
        return "  ".join(parts)

    def _match(self) -> None:
        """Pick an existing entry on the selected account and link it."""
        if default_database() is None:
            QMessageBox.warning(
                self,
                self.tr("Book Receipt"),
                self.tr("No database is open."),
            )
            return
        details = self._details()
        if details is None:
            return
        picker = MatchDialog(
            self,
            account_id=details.account_id,
            summary=self._summary(details),
            candidates=fetch_receipt_match_candidates(details.account_id),
            title=self.tr("Match Receipt to Entry"),
            claimed_tooltip=self.tr("Already has a receipt"),
        )
        if picker.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            entry_id = picker.selected_entry_id()
            match_receipt(self._receipt_id, entry_id, details)
        except ValueError as exc:
            QMessageBox.critical(
                self,
                self.tr("Book Receipt"),
                format_placeholders(self.tr("Matching failed:\n%1"), exc),
            )
            return
        self.accept()

    def _create(self) -> None:
        """Create a new transaction carrying the receipt's entry."""
        if default_database() is None:
            QMessageBox.warning(
                self,
                self.tr("Book Receipt"),
                self.tr("No database is open."),
            )
            return
        details = self._details()
        if details is None:
            return
        try:
            self._created_transaction_id = book_receipt(
                self._receipt_id, details
            )
        except ValueError as exc:
            QMessageBox.critical(
                self,
                self.tr("Book Receipt"),
                format_placeholders(self.tr("Booking failed:\n%1"), exc),
            )
            return
        self.accept()
