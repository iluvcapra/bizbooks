from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtCore import QDate
from PySide6.QtWidgets import QDialog, QLabel
from sqlalchemy import select

from app.core.company_accounts import set_designated_accounts
from app.core.database import initialize, session_scope
from app.core.fetch import fetch_receipt, fetch_receipts
from app.core.ingest.receipts import import_receipts
from app.core.modify.receipts import (
    ReceiptDetails,
    book_receipt,
    match_receipt,
    unmatch_receipt,
)
from app.core.schema import Account, Attachment, Entry, Transaction
from app.core.types import AccountSide, ReceiptStatus
from app.gui.views.receipt_preview import ReceiptPreview
from app.gui.windows.receipt_dialog import ReceiptDialog, ReceiptKind


@pytest.fixture
def receipt_db(tmp_path):
    """A default database with the chart the dialog tests book against."""
    return initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(
                name="Assets",
                side=AccountSide.DEBIT,
                children=[
                    Account(name="Cash", side=AccountSide.DEBIT, is_cash=True)
                ],
            ),
            Account(
                name="Expenses",
                side=AccountSide.DEBIT,
                children=[
                    Account(name="Supplies Expense", side=AccountSide.DEBIT)
                ],
            ),
            Account(
                name="Liabilities",
                side=AccountSide.CREDIT,
                children=[
                    Account(
                        name="Credit Card",
                        side=AccountSide.CREDIT,
                        is_cash=True,
                    ),
                    Account(
                        name="Accounts Payable",
                        side=AccountSide.CREDIT,
                        children=[
                            Account(
                                name="Vendor Payable",
                                side=AccountSide.CREDIT,
                            )
                        ],
                    ),
                ],
            ),
        ],
    )


def _account_id(name: str) -> int:
    with session_scope() as session:
        return session.scalars(
            select(Account).where(Account.name == name)
        ).one().id


def _import_receipt(
    db,
    tmp_path: Path,
    name: str = "receipt.png",
    content: bytes = b"png bytes",
) -> int:
    path = tmp_path / name
    path.write_bytes(content)
    import_receipts([path], db)
    return fetch_receipts()[0].id


def _details(
    account_id: int,
    amount: str = "-12.50",
    *,
    name: str | None = "Paper Co",
    memo: str | None = "supplies",
    txn_date: date = date(2026, 3, 1),
) -> ReceiptDetails:
    return ReceiptDetails(
        date=txn_date,
        account_id=account_id,
        amount=Decimal(amount),
        name=name,
        memo=memo,
    )


def _add_entry(
    db,
    account_id: int,
    amount: str = "-12.50",
    *,
    name: str = "Existing",
    memo: str = "existing",
    txn_date: date = date(2026, 3, 1),
) -> tuple[int, int]:
    with db.session_scope() as session:
        txn = Transaction(date=txn_date)
        entry = Entry(
            amount=Decimal(amount),
            name=name,
            memo=memo,
            account_id=account_id,
            transaction=txn,
        )
        session.add(txn)
        session.flush()
        return txn.id, entry.id


def _dialog(qtbot, receipt_id: int) -> ReceiptDialog:
    dialog = ReceiptDialog(receipt_id)
    qtbot.addWidget(dialog)
    return dialog



def _select_account(dialog: ReceiptDialog, account_id: int) -> None:
    index = dialog._account_combo.findData(account_id)
    assert index >= 0
    dialog._account_combo.setCurrentIndex(index)


def _select_kind(dialog: ReceiptDialog, kind: ReceiptKind) -> None:
    index = dialog._kind_combo.findData(kind)
    assert index >= 0
    dialog._kind_combo.setCurrentIndex(index)


def _record_messages(monkeypatch):
    """Capture QMessageBox warnings/criticals shown by the dialog."""
    messages: list[tuple[str, str]] = []

    class FakeBox:
        @staticmethod
        def warning(parent, title, text):
            messages.append(("warning", text))

        @staticmethod
        def critical(parent, title, text):
            messages.append(("critical", text))

    monkeypatch.setattr("app.gui.windows.receipt_dialog.QMessageBox", FakeBox)
    return messages


def test_dialog_defaults_date_and_memo_from_receipt(
    qtbot, receipt_db, tmp_path
):
    receipt_id = _import_receipt(receipt_db, tmp_path, "groceries.png")
    receipt = fetch_receipt(receipt_id)
    assert receipt is not None
    dialog = _dialog(qtbot, receipt_id)

    picked = dialog._date_edit.date()
    assert (picked.year(), picked.month(), picked.day()) == (
        receipt.date.year,
        receipt.date.month,
        receipt.date.day,
    )
    assert dialog._account_combo.currentData() is None
    assert dialog._amount_edit.text() == ""
    assert dialog._name_edit.text() == ""
    assert dialog._memo_edit.text() == "groceries"


def test_dialog_disables_create_for_locked_account(
    qtbot, receipt_db, tmp_path
):
    with receipt_db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        cash.locked = True
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    cash_id = _account_id("Cash")
    card_id = _account_id("Credit Card")

    _select_account(dialog, cash_id)
    assert not dialog._create_button.isEnabled()
    assert dialog._match_button.isEnabled()

    _select_account(dialog, card_id)
    assert dialog._create_button.isEnabled()


def test_dialog_creates_transaction(qtbot, receipt_db, tmp_path):
    receipt_id = _import_receipt(receipt_db, tmp_path, "supplies.png")
    dialog = _dialog(qtbot, receipt_id)
    cash_id = _account_id("Cash")
    _select_account(dialog, cash_id)
    dialog._amount_edit.setText("12.50")
    dialog._name_edit.setText("Paper Co")
    dialog._memo_edit.setText("supplies")

    dialog._create_button.click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.created_transaction_id is not None
    receipt = fetch_receipt(receipt_id)
    assert receipt is not None
    assert receipt.status is ReceiptStatus.BOOKED
    assert receipt.entry_id is not None
    assert receipt.transaction_id == dialog.created_transaction_id
    assert receipt.amount == Decimal("-12.50")
    with receipt_db.session_scope() as session:
        txn = session.get(Transaction, dialog.created_transaction_id)
        assert txn is not None
        assert len(txn.entries) == 1
        entry = txn.entries[0]
        assert entry.account_id == cash_id
        assert entry.amount == Decimal("-12.50")
        assert entry.name == "Paper Co"
        assert entry.memo == "supplies"
        attachment = session.scalars(select(Attachment)).one()
        assert attachment.owner_type == "Entry"
        assert attachment.owner_id == entry.id


def test_dialog_uses_selected_date(qtbot, receipt_db, tmp_path):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    dialog._date_edit.setDate(QDate(2026, 4, 5))
    cash_id = _account_id("Cash")
    _select_account(dialog, cash_id)
    dialog._amount_edit.setText("5.00")

    dialog._create_button.click()

    receipt = fetch_receipt(receipt_id)
    assert receipt is not None
    assert receipt.transaction_id is not None
    with receipt_db.session_scope() as session:
        txn = session.get(Transaction, receipt.transaction_id)
        assert txn is not None
        assert txn.date == date(2026, 4, 5)


def test_dialog_matches_existing_entry(qtbot, receipt_db, tmp_path, monkeypatch):
    receipt_id = _import_receipt(receipt_db, tmp_path, "supplies.png")
    cash_id = _account_id("Cash")
    txn_id, entry_id = _add_entry(receipt_db, cash_id)
    dialog = _dialog(qtbot, receipt_id)
    _select_account(dialog, cash_id)
    dialog._amount_edit.setText("12.50")
    dialog._name_edit.setText("Paper Co")

    class FakeMatchDialog:
        def __init__(self, parent=None, **kwargs):
            self.kwargs = kwargs
            opened.append(self)

        def exec(self):
            return QDialog.DialogCode.Accepted

        def selected_entry_id(self):
            return entry_id

    opened: list[FakeMatchDialog] = []

    monkeypatch.setattr(
        "app.gui.windows.receipt_dialog.MatchDialog", FakeMatchDialog
    )

    dialog._match_button.click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.created_transaction_id is None
    picker = opened[0]
    assert picker.kwargs["account_id"] == cash_id
    assert picker.kwargs["claimed_tooltip"]
    candidates = picker.kwargs["candidates"]
    assert any(
        candidate.entry_id == entry_id and not candidate.claimed
        for candidate in candidates
    )
    receipt = fetch_receipt(receipt_id)
    assert receipt is not None
    assert receipt.status is ReceiptStatus.BOOKED
    assert receipt.entry_id == entry_id
    assert receipt.transaction_id == txn_id
    assert receipt.amount == Decimal("-12.50")
    assert receipt.name == "Paper Co"


def test_dialog_match_cancel_leaves_receipt_pending(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    cash_id = _account_id("Cash")
    dialog = _dialog(qtbot, receipt_id)
    _select_account(dialog, cash_id)
    dialog._amount_edit.setText("12.50")

    class FakeMatchDialog:
        def __init__(self, parent=None, **kwargs):
            pass

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr(
        "app.gui.windows.receipt_dialog.MatchDialog", FakeMatchDialog
    )

    dialog._match_button.click()

    assert dialog.result() != QDialog.DialogCode.Accepted
    receipt = fetch_receipt(receipt_id)
    assert receipt is not None
    assert receipt.status is ReceiptStatus.PENDING


def test_dialog_prefills_saved_details(qtbot, receipt_db, tmp_path):
    receipt_id = _import_receipt(receipt_db, tmp_path, "supplies.png")
    cash_id = _account_id("Cash")
    _, entry_id = _add_entry(receipt_db, cash_id)
    match_receipt(receipt_id, entry_id, _details(cash_id))
    unmatch_receipt(receipt_id)

    dialog = _dialog(qtbot, receipt_id)

    assert dialog._account_combo.currentData() == cash_id
    assert dialog._amount_edit.text() == "12.50"
    assert dialog._name_edit.text() == "Paper Co"
    assert dialog._memo_edit.text() == "supplies"


def test_dialog_rejects_missing_account(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    dialog._amount_edit.setText("10.00")
    messages = _record_messages(monkeypatch)

    dialog._create_button.click()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert messages[0][0] == "warning"


def test_dialog_rejects_invalid_amount(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    _select_account(dialog, _account_id("Cash"))
    dialog._amount_edit.setText("abc")
    messages = _record_messages(monkeypatch)

    dialog._create_button.click()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert messages[0][0] == "warning"


def test_dialog_reports_booking_failure(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    cash_id = _account_id("Cash")
    book_receipt(receipt_id, _details(cash_id))
    dialog = _dialog(qtbot, receipt_id)
    _select_account(dialog, cash_id)
    dialog._amount_edit.setText("10.00")
    messages = _record_messages(monkeypatch)

    dialog._create_button.click()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert messages[0][0] == "critical"


def test_dialog_reports_matching_failure(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    cash_id = _account_id("Cash")
    dialog = _dialog(qtbot, receipt_id)
    _select_account(dialog, cash_id)
    dialog._amount_edit.setText("10.00")
    messages = _record_messages(monkeypatch)

    class FakeMatchDialog:
        def __init__(self, parent=None, **kwargs):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        def selected_entry_id(self):
            return 999

    monkeypatch.setattr(
        "app.gui.windows.receipt_dialog.MatchDialog", FakeMatchDialog
    )

    dialog._match_button.click()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert messages[0][0] == "critical"


def test_dialog_save_persists_details_without_booking(
    qtbot, receipt_db, tmp_path
):
    receipt_id = _import_receipt(receipt_db, tmp_path, "supplies.png")
    dialog = _dialog(qtbot, receipt_id)
    cash_id = _account_id("Cash")
    _select_account(dialog, cash_id)
    dialog._amount_edit.setText("12.50")
    dialog._name_edit.setText("Paper Co")
    dialog._memo_edit.setText("supplies")

    dialog._save_button.click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.created_transaction_id is None
    saved = fetch_receipt(receipt_id)
    assert saved is not None
    assert saved.status is ReceiptStatus.PENDING
    assert saved.entry_id is None
    assert saved.transaction_id is None
    assert saved.account_id == cash_id
    assert saved.amount == Decimal("-12.50")
    assert saved.name == "Paper Co"
    assert saved.memo == "supplies"


def test_dialog_save_allows_blank_account_and_amount(
    qtbot, receipt_db, tmp_path
):
    receipt_id = _import_receipt(receipt_db, tmp_path, "supplies.png")
    dialog = _dialog(qtbot, receipt_id)
    dialog._name_edit.setText("Paper Co")
    dialog._memo_edit.setText("supplies")

    dialog._save_button.click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    saved = fetch_receipt(receipt_id)
    assert saved is not None
    assert saved.status is ReceiptStatus.PENDING
    assert saved.account_id is None
    assert saved.amount is None
    assert saved.name == "Paper Co"
    assert saved.memo == "supplies"


def test_dialog_save_rejects_invalid_amount(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    dialog._amount_edit.setText("abc")
    messages = _record_messages(monkeypatch)

    dialog._save_button.click()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert messages[0][0] == "warning"


def test_dialog_uses_natural_balance_amount_for_credit_account(
    qtbot, receipt_db, tmp_path
):
    receipt_id = _import_receipt(receipt_db, tmp_path, "lunch.png")
    dialog = _dialog(qtbot, receipt_id)
    card_id = _account_id("Credit Card")
    _select_account(dialog, card_id)
    dialog._amount_edit.setText("20.00")

    dialog._save_button.click()

    saved = fetch_receipt(receipt_id)
    assert saved is not None
    assert saved.amount == Decimal("20.00")


def test_dialog_save_requires_account_when_amount_entered(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    dialog._amount_edit.setText("10.00")
    messages = _record_messages(monkeypatch)

    dialog._save_button.click()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert messages[0][0] == "warning"


def test_dialog_preview_falls_back_for_invalid_image(
    qtbot, receipt_db, tmp_path
):
    receipt_id = _import_receipt(
        receipt_db, tmp_path, "broken.png", b"not an image"
    )
    dialog = _dialog(qtbot, receipt_id)

    preview = dialog._splitter.widget(0)
    assert isinstance(preview, ReceiptPreview)
    assert isinstance(preview._preview, QLabel)
    assert preview._preview.text()


def test_dialog_without_database_warns(qtbot, monkeypatch):
    # No initialize(): the dialog opens with no receipt data and no
    # account choices, and booking warns about the missing database.
    dialog = ReceiptDialog(1)
    qtbot.addWidget(dialog)
    messages = _record_messages(monkeypatch)

    dialog._create_button.click()

    assert messages[0][0] == "warning"


def test_dialog_purchase_filters_to_cash_accounts(qtbot, receipt_db, tmp_path):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)

    offered = {
        dialog._account_combo.itemData(index)
        for index in range(dialog._account_combo.count())
    }
    assert _account_id("Cash") in offered
    assert _account_id("Credit Card") in offered
    assert _account_id("Supplies Expense") not in offered
    assert _account_id("Accounts Payable") not in offered


def test_dialog_refund_flips_sign_on_bank_account(qtbot, receipt_db, tmp_path):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    _select_kind(dialog, ReceiptKind.REFUND)
    _select_account(dialog, _account_id("Cash"))
    dialog._amount_edit.setText("12.50")

    dialog._save_button.click()

    saved = fetch_receipt(receipt_id)
    assert saved is not None
    assert saved.amount == Decimal("12.50")


def test_dialog_refund_flips_sign_on_credit_card(qtbot, receipt_db, tmp_path):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    _select_kind(dialog, ReceiptKind.REFUND)
    _select_account(dialog, _account_id("Credit Card"))
    dialog._amount_edit.setText("20.00")

    dialog._save_button.click()

    saved = fetch_receipt(receipt_id)
    assert saved is not None
    assert saved.amount == Decimal("-20.00")


def test_dialog_bill_filters_to_designated_ap_subtree(
    qtbot, receipt_db, tmp_path
):
    ap_id = _account_id("Accounts Payable")
    vendor_id = _account_id("Vendor Payable")
    set_designated_accounts(ap_id, None)
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    _select_kind(dialog, ReceiptKind.BILL)

    offered = {
        dialog._account_combo.itemData(index)
        for index in range(dialog._account_combo.count())
    }
    assert offered == {None, ap_id, vendor_id}


def test_dialog_bill_credits_ap(qtbot, receipt_db, tmp_path):
    ap_id = _account_id("Accounts Payable")
    set_designated_accounts(ap_id, None)
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    _select_kind(dialog, ReceiptKind.BILL)
    _select_account(dialog, ap_id)
    dialog._amount_edit.setText("12.50")

    dialog._save_button.click()

    saved = fetch_receipt(receipt_id)
    assert saved is not None
    assert saved.amount == Decimal("12.50")


def test_dialog_bill_without_designated_ap_offers_nothing(
    qtbot, receipt_db, tmp_path
):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    _select_kind(dialog, ReceiptKind.BILL)

    assert dialog._account_combo.count() == 1
    assert dialog._account_combo.currentData() is None
    assert "company settings" in dialog._kind_hint.text()


def test_dialog_kind_switch_keeps_eligible_account(
    qtbot, receipt_db, tmp_path
):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    cash_id = _account_id("Cash")
    _select_account(dialog, cash_id)

    _select_kind(dialog, ReceiptKind.REFUND)
    assert dialog._account_combo.currentData() == cash_id

    _select_kind(dialog, ReceiptKind.BILL)
    assert dialog._account_combo.currentData() is None


def test_dialog_matching_marks_wrong_direction(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    cash_id = _account_id("Cash")
    _, refund_entry_id = _add_entry(receipt_db, cash_id, "12.50")
    _, purchase_entry_id = _add_entry(receipt_db, cash_id, "-12.50")
    dialog = _dialog(qtbot, receipt_id)
    _select_kind(dialog, ReceiptKind.REFUND)
    _select_account(dialog, cash_id)
    dialog._amount_edit.setText("12.50")

    opened: list = []

    class FakeMatchDialog:
        def __init__(self, parent=None, **kwargs):
            self.kwargs = kwargs
            opened.append(self)

        def exec(self):
            return QDialog.DialogCode.Rejected

        def selected_entry_id(self):
            return refund_entry_id

    monkeypatch.setattr(
        "app.gui.windows.receipt_dialog.MatchDialog", FakeMatchDialog
    )

    dialog._match_button.click()

    candidates = {
        candidate.entry_id: candidate
        for candidate in opened[0].kwargs["candidates"]
    }
    assert candidates[refund_entry_id].wrong_direction is False
    assert candidates[purchase_entry_id].wrong_direction is True


def test_dialog_infers_refund_kind_from_saved_amount(
    qtbot, receipt_db, tmp_path
):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    cash_id = _account_id("Cash")
    dialog = _dialog(qtbot, receipt_id)
    _select_kind(dialog, ReceiptKind.REFUND)
    _select_account(dialog, cash_id)
    dialog._amount_edit.setText("12.50")
    dialog._save_button.click()

    reopened = _dialog(qtbot, receipt_id)

    assert reopened._selected_kind() is ReceiptKind.REFUND
    assert reopened._account_combo.currentData() == cash_id


def test_dialog_infers_bill_kind_from_saved_ap_account(
    qtbot, receipt_db, tmp_path
):
    ap_id = _account_id("Accounts Payable")
    set_designated_accounts(ap_id, None)
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    _select_kind(dialog, ReceiptKind.BILL)
    _select_account(dialog, ap_id)
    dialog._amount_edit.setText("12.50")
    dialog._save_button.click()

    reopened = _dialog(qtbot, receipt_id)

    assert reopened._selected_kind() is ReceiptKind.BILL
    assert reopened._account_combo.currentData() == ap_id
