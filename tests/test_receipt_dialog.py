from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest
from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import QComboBox, QDialog, QLabel, QPushButton
from sqlalchemy import select

from app.core.database import initialize, session_scope
from app.core.fetch import fetch_receipt, fetch_receipts
from app.core.schema import Account, Attachment, Entry, Transaction
from app.core.types import LOCK_SYMBOL, AccountSide, ReceiptStatus
from app.ingest.receipts import import_receipts
from app.windows.receipt_dialog import ReceiptDialog

# Table columns, mirroring receipt_dialog.
_COL_NAME = 1
_COL_MEMO = 2
_COL_DEBIT = 4
_COL_CREDIT = 5


@pytest.fixture
def receipt_db(tmp_path):
    """A default database with the chart the dialog tests book against."""
    return initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(
                name="Assets",
                side=AccountSide.DEBIT,
                children=[Account(name="Cash", side=AccountSide.DEBIT)],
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
                children=[Account(name="Credit Card", side=AccountSide.CREDIT)],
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


def _dialog(qtbot, receipt_id: int) -> ReceiptDialog:
    dialog = ReceiptDialog(receipt_id)
    qtbot.addWidget(dialog)
    return dialog


def _button(dialog: ReceiptDialog, text: str) -> QPushButton:
    matches = [b for b in dialog.findChildren(QPushButton) if b.text() == text]
    assert len(matches) == 1
    return matches[0]


def _account_combo(dialog: ReceiptDialog, row: int) -> QComboBox:
    combo = dialog._table.cellWidget(row, 0)
    assert isinstance(combo, QComboBox)
    return combo


def _select_account(dialog: ReceiptDialog, row: int, account_id: int) -> None:
    combo = _account_combo(dialog, row)
    index = combo.findData(account_id)
    assert index >= 0
    combo.setCurrentIndex(index)


def _set_amount(
    dialog: ReceiptDialog, row: int, column: int, text: str
) -> None:
    item = dialog._table.item(row, column)
    assert item is not None
    item.setText(text)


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

    monkeypatch.setattr("app.windows.receipt_dialog.QMessageBox", FakeBox)
    return messages


def test_dialog_defaults_date_and_memo_from_receipt(
    qtbot, receipt_db, tmp_path
):
    receipt_id = _import_receipt(receipt_db, tmp_path, "groceries.png")
    receipt = fetch_receipt(receipt_id)
    assert receipt is not None
    dialog = _dialog(qtbot, receipt_id)

    assert dialog.windowTitle() == "Create Transaction from Receipt"
    picked = dialog._date_edit.date()
    assert (picked.year(), picked.month(), picked.day()) == (
        receipt.date.year,
        receipt.date.month,
        receipt.date.day,
    )
    assert dialog._table.rowCount() == 2
    for row in range(2):
        memo_item = dialog._table.item(row, _COL_MEMO)
        assert memo_item is not None
        assert memo_item.text() == "groceries"


def test_dialog_lists_accounts_and_disables_locked(
    qtbot, receipt_db, tmp_path
):
    with receipt_db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        cash.locked = True
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)

    combo = _account_combo(dialog, 0)
    assert combo.itemData(0) is None
    cash_id = _account_id("Cash")
    index = combo.findData(cash_id)
    assert index >= 0
    assert LOCK_SYMBOL in combo.itemText(index)
    model = cast(QStandardItemModel, combo.model())
    flags = model.flags(model.index(index, 0))
    assert not (flags & Qt.ItemFlag.ItemIsEnabled)
    # An unlocked account stays pickable.
    supplies_id = _account_id("Supplies Expense")
    supplies_index = combo.findData(supplies_id)
    assert supplies_index >= 0
    supplies_flags = model.flags(model.index(supplies_index, 0))
    assert supplies_flags & Qt.ItemFlag.ItemIsEnabled


def test_dialog_add_and_remove_rows(qtbot, receipt_db, tmp_path):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    assert dialog._table.rowCount() == 2

    _button(dialog, "Add Row").click()
    assert dialog._table.rowCount() == 3

    dialog._table.selectRow(0)
    _button(dialog, "Remove Row").click()
    assert dialog._table.rowCount() == 2


def test_dialog_totals_update(qtbot, receipt_db, tmp_path):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)

    _set_amount(dialog, 0, _COL_DEBIT, "12.50")
    _set_amount(dialog, 1, _COL_CREDIT, "12.50")
    assert dialog._debits_label.text() == "Debits: 12.50"
    assert dialog._credits_label.text() == "Credits: 12.50"
    assert dialog._balance_label.text() == "Balanced"

    _set_amount(dialog, 1, _COL_CREDIT, "10.00")
    assert dialog._balance_label.text() == "Out of balance by 2.50"


def test_dialog_books_balanced_transaction(qtbot, receipt_db, tmp_path):
    receipt_id = _import_receipt(receipt_db, tmp_path, "supplies.png")
    dialog = _dialog(qtbot, receipt_id)
    expense_id = _account_id("Supplies Expense")
    cash_id = _account_id("Cash")
    _select_account(dialog, 0, expense_id)
    _set_amount(dialog, 0, _COL_DEBIT, "12.50")
    name_item = dialog._table.item(0, _COL_NAME)
    assert name_item is not None
    name_item.setText("Paper Co")
    _select_account(dialog, 1, cash_id)
    _set_amount(dialog, 1, _COL_CREDIT, "12.50")

    _button(dialog, "Create Transaction").click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    receipt = fetch_receipt(receipt_id)
    assert receipt is not None
    assert receipt.status is ReceiptStatus.BOOKED
    assert receipt.transaction_id is not None
    with receipt_db.session_scope() as session:
        txn = session.get(Transaction, receipt.transaction_id)
        assert txn is not None
        assert txn.is_balanced
        assert len(txn.entries) == 2
        expense_leg = session.scalars(
            select(Entry).where(Entry.account_id == expense_id)
        ).one()
        cash_leg = session.scalars(
            select(Entry).where(Entry.account_id == cash_id)
        ).one()
        assert expense_leg.amount == Decimal("12.50")
        assert cash_leg.amount == Decimal("-12.50")
        assert expense_leg.name == "Paper Co"
        assert expense_leg.memo == "supplies"
        attachment = session.scalars(select(Attachment)).one()
        assert attachment.owner_type == "Transaction"
        assert attachment.owner_id == txn.id


def test_dialog_uses_selected_date(qtbot, receipt_db, tmp_path):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    dialog._date_edit.setDate(QDate(2026, 4, 5))
    expense_id = _account_id("Supplies Expense")
    cash_id = _account_id("Cash")
    _select_account(dialog, 0, expense_id)
    _set_amount(dialog, 0, _COL_DEBIT, "5.00")
    _select_account(dialog, 1, cash_id)
    _set_amount(dialog, 1, _COL_CREDIT, "5.00")

    _button(dialog, "Create Transaction").click()

    receipt = fetch_receipt(receipt_id)
    assert receipt is not None
    assert receipt.transaction_id is not None
    with receipt_db.session_scope() as session:
        txn = session.get(Transaction, receipt.transaction_id)
        assert txn is not None
        assert txn.date == date(2026, 4, 5)


def test_dialog_rejects_unbalanced_legs(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    expense_id = _account_id("Supplies Expense")
    cash_id = _account_id("Cash")
    _select_account(dialog, 0, expense_id)
    _set_amount(dialog, 0, _COL_DEBIT, "10.00")
    _select_account(dialog, 1, cash_id)
    _set_amount(dialog, 1, _COL_CREDIT, "5.00")
    messages = _record_messages(monkeypatch)

    _button(dialog, "Create Transaction").click()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert messages[0][0] == "warning"
    assert "balance" in messages[0][1]
    receipt = fetch_receipt(receipt_id)
    assert receipt is not None
    assert receipt.status is ReceiptStatus.PENDING


def test_dialog_rejects_missing_account(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    _set_amount(dialog, 0, _COL_DEBIT, "10.00")
    _set_amount(dialog, 1, _COL_CREDIT, "10.00")
    messages = _record_messages(monkeypatch)

    _button(dialog, "Create Transaction").click()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert messages[0][0] == "warning"
    assert "account" in messages[0][1]


def test_dialog_rejects_missing_amount(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    expense_id = _account_id("Supplies Expense")
    cash_id = _account_id("Cash")
    _select_account(dialog, 0, expense_id)
    _select_account(dialog, 1, cash_id)
    messages = _record_messages(monkeypatch)

    _button(dialog, "Create Transaction").click()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert messages[0][0] == "warning"
    assert "amount" in messages[0][1]


def test_dialog_rejects_both_debit_and_credit(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    expense_id = _account_id("Supplies Expense")
    cash_id = _account_id("Cash")
    _select_account(dialog, 0, expense_id)
    _set_amount(dialog, 0, _COL_DEBIT, "10.00")
    _set_amount(dialog, 0, _COL_CREDIT, "10.00")
    _select_account(dialog, 1, cash_id)
    _set_amount(dialog, 1, _COL_CREDIT, "10.00")
    messages = _record_messages(monkeypatch)

    _button(dialog, "Create Transaction").click()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert messages[0][0] == "warning"
    assert "either" in messages[0][1]


def test_dialog_rejects_invalid_amount(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    expense_id = _account_id("Supplies Expense")
    cash_id = _account_id("Cash")
    _select_account(dialog, 0, expense_id)
    _set_amount(dialog, 0, _COL_DEBIT, "abc")
    _select_account(dialog, 1, cash_id)
    _set_amount(dialog, 1, _COL_CREDIT, "10.00")
    messages = _record_messages(monkeypatch)

    _button(dialog, "Create Transaction").click()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert messages[0][0] == "warning"
    assert "positive amount" in messages[0][1]


def test_dialog_requires_at_least_one_row(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path)
    dialog = _dialog(qtbot, receipt_id)
    dialog._table.selectAll()
    _button(dialog, "Remove Row").click()
    assert dialog._table.rowCount() == 0
    messages = _record_messages(monkeypatch)

    _button(dialog, "Create Transaction").click()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert messages[0][0] == "warning"
    assert "at least one row" in messages[0][1]


def test_dialog_preview_falls_back_for_invalid_image(
    qtbot, receipt_db, tmp_path
):
    receipt_id = _import_receipt(
        receipt_db, tmp_path, "broken.png", b"not an image"
    )
    dialog = _dialog(qtbot, receipt_id)

    labels = [label.text() for label in dialog.findChildren(QLabel)]
    assert "Preview not available" in labels


def test_dialog_without_database_skips_persistence(qtbot):
    # No initialize(): the dialog opens with no receipt data and no
    # account choices, and closing it touches no database.
    dialog = ReceiptDialog(1)
    qtbot.addWidget(dialog)
    dialog.accept()
