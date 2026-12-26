"""Dialog for booking a receipt against an entry."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QFont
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
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from app.core.database import default_database
from app.core.fetch import (
    fetch_account_lookup,
    fetch_accounts,
    fetch_receipt,
    fetch_receipt_content,
    fetch_receipt_match_candidates,
)
from app.core.modify.receipts import (
    ReceiptDetails,
    book_receipt,
    match_receipt,
    save_receipt_details,
)
from app.core.types import AccountSide
from app.i18n import format_placeholders
from app.views.receipt_preview import ReceiptPreview
from app.windows.match_dialog import MatchDialog
from app.windows.ui_state import UiStateMixin

# Minimum width of the form's fields, so they start out roomy rather
# than hugging their (short) content.
_FIELD_MIN_WIDTH = 300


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
    start empty. The user can save the entered details as a draft, match
    the receipt to an existing entry on the selected account, or create
    a new transaction carrying an entry for the receipt. Creating a
    transaction leaves the new transaction's id in
    ``created_transaction_id`` so the caller can open it in the split
    dialog to add counterpart legs.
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
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter, 1)

        if self._content is not None:
            preview_widget: QWidget = ReceiptPreview(
                self._content.content,
                self._content.mime_type,
                self._content.file_name,
                self,
            )
        else:
            missing = QLabel(self.tr("Preview not available"))
            missing.setAlignment(Qt.AlignmentFlag.AlignCenter)
            preview_widget = missing
        splitter.addWidget(preview_widget)

        form_widget = QWidget()
        form = QVBoxLayout(form_widget)
        form.setContentsMargins(0, 0, 0, 0)
        splitter.addWidget(form_widget)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([450, 450])
        self._splitter = splitter

        hint = QLabel(
            self.tr(
                "Save the details, match this receipt to an existing entry, "
                "or create a new transaction from it."
            )
        )
        hint.setWordWrap(True)
        form.addWidget(hint)

        fields = QFormLayout()
        # Let the field column absorb extra width when the dialog grows.
        fields.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
        )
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
        self._account_sides: dict[int, AccountSide] = {}
        if default_database() is not None:
            lookup = fetch_account_lookup()
            for account in fetch_accounts():
                self._account_combo.addItem(account.label, account.id)
                self._account_locked[account.id] = account.locked
                row = lookup.get(account.id)
                if row is not None:
                    self._account_sides[account.id] = row.side
        if self._receipt is not None and self._receipt.account_id is not None:
            index = self._account_combo.findData(self._receipt.account_id)
            if index >= 0:
                self._account_combo.setCurrentIndex(index)
        fields.addRow(self.tr("Account:"), self._account_combo)

        self._amount_edit = QLineEdit()
        self._amount_edit.setPlaceholderText("0.00")
        if self._receipt is not None and self._receipt.amount is not None:
            self._amount_edit.setText(f"{abs(self._receipt.amount):,.2f}")
        fields.addRow(self.tr("Amount:"), self._amount_edit)

        self._name_edit = QLineEdit()
        if self._receipt is not None and self._receipt.name is not None:
            self._name_edit.setText(self._receipt.name)
        fields.addRow(self.tr("Name:"), self._name_edit)

        self._memo_edit = QLineEdit()
        if self._receipt is not None and self._receipt.memo is not None:
            self._memo_edit.setText(self._receipt.memo)
        fields.addRow(self.tr("Memo:"), self._memo_edit)

        field_font = QFont()
        field_font.setPointSize(13)
        for field in (
            self._date_edit,
            self._account_combo,
            self._amount_edit,
            self._name_edit,
            self._memo_edit,
        ):
            field.setFont(field_font)
            field.setMinimumHeight(34)
            # Make the fields roomy and let them grow with the dialog:
            # each field has a minimum width and an expanding horizontal
            # policy, so widening the window widens the fields too.
            field.setMinimumWidth(_FIELD_MIN_WIDTH)
            policy = field.sizePolicy()
            policy.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
            field.setSizePolicy(policy)

        form.addStretch()

        match_button = QPushButton(self.tr("Match to Entry..."))
        match_button.clicked.connect(self._match)
        self._match_button = match_button
        create_button = QPushButton(self.tr("Create Transaction..."))
        create_button.clicked.connect(self._create)
        self._create_button = create_button
        save_button = QPushButton(self.tr("Save"))
        save_button.clicked.connect(self._save)
        self._save_button = save_button
        cancel_button = QPushButton(self.tr("Cancel"))
        cancel_button.clicked.connect(self.reject)

        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(cancel_button)
        button_row.addWidget(save_button)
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

    def _draft_details(self) -> ReceiptDetails | None:
        """Build the receipt details from the form, allowing blanks.

        The account and amount may be left unset for a draft; a
        non-empty amount must still be a valid positive value, and it is
        converted to the account's natural-balance sign.
        """
        account_id = self._selected_account_id()
        amount_text = self._amount_edit.text().strip()
        amount: Decimal | None = None
        if amount_text:
            magnitude = _parse_amount(amount_text)
            if magnitude is None:
                QMessageBox.warning(
                    self,
                    self.tr("Book Receipt"),
                    self.tr("Enter a valid positive amount."),
                )
                return None
            if account_id is None:
                QMessageBox.warning(
                    self,
                    self.tr("Book Receipt"),
                    self.tr("Select the account that paid the receipt."),
                )
                return None
            side = self._account_sides.get(account_id)
            if side is None:
                QMessageBox.warning(
                    self,
                    self.tr("Book Receipt"),
                    self.tr("Select the account that paid the receipt."),
                )
                return None
            amount = (
                -magnitude
                if side == AccountSide.DEBIT
                else magnitude
            )
        picked = self._date_edit.date()
        return ReceiptDetails(
            date=date(picked.year(), picked.month(), picked.day()),
            account_id=account_id,
            amount=amount,
            name=self._name_edit.text().strip() or None,
            memo=self._memo_edit.text().strip() or None,
        )

    def _details(self) -> ReceiptDetails | None:
        """Build the receipt details, requiring an account and amount."""
        details = self._draft_details()
        if details is None:
            return None
        if details.account_id is None:
            QMessageBox.warning(
                self,
                self.tr("Book Receipt"),
                self.tr("Select the account that paid the receipt."),
            )
            return None
        if details.amount is None:
            QMessageBox.warning(
                self,
                self.tr("Book Receipt"),
                self.tr("Enter a valid positive amount."),
            )
            return None
        return details

    def _summary(self, details: ReceiptDetails) -> str:
        """A one-line summary of the receipt for the match picker."""
        parts = [details.date.isoformat()]
        if details.amount is not None:
            parts.append(f"{details.amount:,.2f}")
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
        account_id = details.account_id
        if account_id is None:
            return
        picker = MatchDialog(
            self,
            account_id=account_id,
            summary=self._summary(details),
            candidates=fetch_receipt_match_candidates(account_id),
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

    def _save(self) -> None:
        """Save the entered details without booking the receipt."""
        if default_database() is None:
            QMessageBox.warning(
                self,
                self.tr("Book Receipt"),
                self.tr("No database is open."),
            )
            return
        details = self._draft_details()
        if details is None:
            return
        try:
            save_receipt_details(self._receipt_id, details)
        except ValueError as exc:
            QMessageBox.critical(
                self,
                self.tr("Book Receipt"),
                format_placeholders(self.tr("Saving failed:\n%1"), exc),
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
