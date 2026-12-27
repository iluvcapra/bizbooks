"""Dialog for booking a receipt against an entry."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from enum import Enum, auto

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

from app.core.company_accounts import get_designated_accounts
from app.core.database import default_database
from app.core.fetch import (
    AccountMenuItem,
    MatchCandidate,
    fetch_account_lookup,
    fetch_account_subtree_ids,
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
from app.errors import describe_error
from app.gui.views.receipt_preview import ReceiptPreview
from app.gui.windows.match_dialog import MatchDialog
from app.gui.windows.ui_state import UiStateMixin
from app.i18n import format_placeholders

# Minimum width of the form's fields, so they start out roomy rather
# than hugging their (short) content.
_FIELD_MIN_WIDTH = 300


class ReceiptKind(Enum):
    """How the receipt's amount is interpreted; UI-only for now."""

    PURCHASE = auto()
    BILL = auto()
    REFUND = auto()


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
    the right: the type (Purchase, Bill, or Refund), the date, the
    account, the amount, the name, and the memo. The type filters the
    account picker — Purchase and Refund offer cash accounts, Bill offers
    the designated accounts payable account and its children — and sets
    the amount's direction: Purchase and Bill credit the selected
    account, while Refund debits it. The type is UI-only and is not
    persisted. The date and memo default from the receipt; the rest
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

        self._accounts: list[AccountMenuItem] = []
        self._account_locked: dict[int, bool] = {}
        self._account_sides: dict[int, AccountSide] = {}
        self._account_is_cash: dict[int, bool] = {}
        self._ap_account_ids: set[int] = set()
        if default_database() is not None:
            self._accounts = fetch_accounts()
            lookup = fetch_account_lookup()
            for account in self._accounts:
                self._account_locked[account.id] = account.locked
                self._account_is_cash[account.id] = account.is_cash
                row = lookup.get(account.id)
                if row is not None:
                    self._account_sides[account.id] = row.side
            designated = get_designated_accounts()
            if designated.accounts_payable_id is not None:
                self._ap_account_ids = fetch_account_subtree_ids(
                    designated.accounts_payable_id
                )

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

        self._kind_combo = QComboBox()
        self._kind_combo.addItem(self.tr("Purchase"), ReceiptKind.PURCHASE)
        self._kind_combo.addItem(self.tr("Bill"), ReceiptKind.BILL)
        self._kind_combo.addItem(self.tr("Refund"), ReceiptKind.REFUND)
        initial_kind = self._initial_kind()
        initial_index = self._kind_combo.findData(initial_kind)
        if initial_index >= 0:
            self._kind_combo.setCurrentIndex(initial_index)
        fields.addRow(self.tr("Type:"), self._kind_combo)
        self._kind_hint = QLabel()
        self._kind_hint.setWordWrap(True)
        fields.addRow(self._kind_hint)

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
        preferred_account_id = (
            self._receipt.account_id if self._receipt is not None else None
        )
        self._populate_accounts(initial_kind, preferred_account_id)
        self._update_kind_hint()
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
            self._kind_combo,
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
        self._kind_combo.currentIndexChanged.connect(self._on_kind_changed)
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

    def _selected_kind(self) -> ReceiptKind:
        """The kind picked in the type menu."""
        kind = self._kind_combo.currentData()
        return kind if isinstance(kind, ReceiptKind) else ReceiptKind.PURCHASE

    def _is_eligible(self, account_id: int, kind: ReceiptKind) -> bool:
        """Whether *account_id* may be booked for *kind*."""
        if kind is ReceiptKind.BILL:
            return account_id in self._ap_account_ids
        return self._account_is_cash.get(account_id, False)

    def _populate_accounts(
        self, kind: ReceiptKind, preferred_account_id: int | None = None
    ) -> None:
        """Fill the account picker with the accounts *kind* allows."""
        self._account_combo.blockSignals(True)
        self._account_combo.clear()
        self._account_combo.addItem(self.tr("Select account..."), None)
        for account in self._accounts:
            if self._is_eligible(account.id, kind):
                self._account_combo.addItem(account.label, account.id)
        if preferred_account_id is not None:
            index = self._account_combo.findData(preferred_account_id)
            if index >= 0:
                self._account_combo.setCurrentIndex(index)
        self._account_combo.blockSignals(False)

    def _on_kind_changed(self, _index: int) -> None:
        """Refilter the account picker when the type changes."""
        current_id = self._selected_account_id()
        self._populate_accounts(self._selected_kind(), current_id)
        self._update_kind_hint()
        self._sync_create_button()

    def _update_kind_hint(self) -> None:
        """Explain the selected kind, or why no account is available."""
        kind = self._selected_kind()
        eligible = [
            account
            for account in self._accounts
            if self._is_eligible(account.id, kind)
        ]
        if not eligible:
            if kind is ReceiptKind.BILL:
                text = self.tr(
                    "No accounts payable account is designated in "
                    "company settings."
                )
            else:
                text = self.tr(
                    "No cash accounts are marked in the chart of accounts."
                )
        elif kind is ReceiptKind.BILL:
            text = self.tr(
                "Bought on credit; booked to the designated accounts "
                "payable account."
            )
        elif kind is ReceiptKind.REFUND:
            text = self.tr(
                "Money returned to a cash, bank, or credit card account."
            )
        else:
            text = self.tr("Paid from a cash, bank, or credit card account.")
        self._kind_hint.setText(text)

    def _initial_kind(self) -> ReceiptKind:
        """Infer the kind for a saved receipt, defaulting to Purchase."""
        if self._receipt is None or self._receipt.account_id is None:
            return ReceiptKind.PURCHASE
        account_id = self._receipt.account_id
        if account_id in self._ap_account_ids:
            return ReceiptKind.BILL
        if not self._account_is_cash.get(account_id, False):
            return ReceiptKind.PURCHASE
        amount = self._receipt.amount
        side = self._account_sides.get(account_id)
        if amount is None or side is None:
            return ReceiptKind.PURCHASE
        purchase_sign = -1 if side is AccountSide.DEBIT else 1
        if (amount > 0 and purchase_sign < 0) or (
            amount < 0 and purchase_sign > 0
        ):
            return ReceiptKind.REFUND
        return ReceiptKind.PURCHASE

    def _signed_amount(
        self, magnitude: Decimal, side: AccountSide, kind: ReceiptKind
    ) -> Decimal:
        """Sign *magnitude* relative to the account's natural balance.

        Purchase and Bill credit the selected account (money out); Refund
        debits it (money in).
        """
        is_debit = kind is ReceiptKind.REFUND
        if (side is AccountSide.DEBIT) == is_debit:
            return magnitude
        return -magnitude

    def _missing_account_message(self) -> str:
        """The warning shown when no account is selected."""
        kind = self._selected_kind()
        if kind is ReceiptKind.BILL:
            return self.tr("Select the accounts payable account.")
        if kind is ReceiptKind.REFUND:
            return self.tr("Select the account that received the refund.")
        return self.tr("Select the account that paid the receipt.")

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
        converted to the account's natural-balance sign according to the
        selected type.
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
                    self._missing_account_message(),
                )
                return None
            side = self._account_sides.get(account_id)
            if side is None:
                QMessageBox.warning(
                    self,
                    self.tr("Book Receipt"),
                    self._missing_account_message(),
                )
                return None
            amount = self._signed_amount(
                magnitude, side, self._selected_kind()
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
                self._missing_account_message(),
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
        parts = [self._kind_combo.currentText(), details.date.isoformat()]
        if details.amount is not None:
            parts.append(f"{details.amount:,.2f}")
        if details.name:
            parts.append(details.name)
        return "  ".join(parts)

    def _match_candidates(
        self, account_id: int, amount: Decimal
    ) -> list[MatchCandidate]:
        """The account's entries, marking those in the wrong direction."""
        return [
            candidate._replace(wrong_direction=True)
            if candidate.amount * amount <= 0
            else candidate
            for candidate in fetch_receipt_match_candidates(account_id)
        ]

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
        amount = details.amount
        if amount is None:
            return
        picker = MatchDialog(
            self,
            account_id=account_id,
            summary=self._summary(details),
            candidates=self._match_candidates(account_id, amount),
            title=self.tr("Match Receipt to Entry"),
            claimed_tooltip=self.tr("Already has a receipt"),
            wrong_direction_tooltip=self.tr(
                "Wrong direction for this receipt"
            ),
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
                format_placeholders(
                    self.tr("Matching failed:\n%1"), describe_error(exc)
                ),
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
                format_placeholders(
                    self.tr("Saving failed:\n%1"), describe_error(exc)
                ),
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
                format_placeholders(
                    self.tr("Booking failed:\n%1"), describe_error(exc)
                ),
            )
            return
        self.accept()
