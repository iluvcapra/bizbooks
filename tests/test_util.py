# pyright: reportOptionalMemberAccess=false
from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QWidget,
)
from sqlalchemy import select

from app.core.database import initialize
from app.core.fetch import (
    EntryRow,
    fetch_accounts,
    fetch_entries,
    fetch_ledger_transactions,
    fetch_matched_entry_ids,
)
from app.core.modify.accounts import AccountData
from app.core.schema import (
    Account,
    Attachment,
    Entry,
    ImportedTransaction,
    Transaction,
)
from app.core.types import (
    CLEARED_SYMBOL,
    MATCHED_MARK,
    RECONCILED_SYMBOL,
    AccountClass,
    AccountSide,
    EntryStatus,
    ImportStatus,
)
from app.util import (
    create_account_via_dialog,
    show_wip_dialog,
    status_item,
    toggle_status,
)
from app.views.transaction_table import TransactionTable


@pytest.fixture
def util_db(tmp_path):
    """A default database with two unbalanced transactions.

    The Jan 2 revenue credit is unset and carries an attachment; the
    Feb 1 cash debit is reconciled ("R") and locked against toggling.
    """
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Sales Revenue", side=AccountSide.CREDIT),
        ],
    )
    with db.session_scope() as session:
        cash = session.scalars(select(Account).where(Account.name == "Cash")).one()
        revenue = session.scalars(
            select(Account).where(Account.name == "Sales Revenue")
        ).one()
        session.add(
            Transaction(
                date=date(2026, 1, 2),
                entries=[
                    Entry(
                        amount=Decimal("5000.00"),
                        account=revenue,
                        name="Consulting invoice",
                    )
                ],
            )
        )
        session.add(
            Transaction(
                date=date(2026, 2, 1),
                entries=[
                    Entry(
                        amount=Decimal("-89.99"),
                        account=cash,
                        name="Office supplies",
                        status="R",
                    )
                ],
            )
        )
    # Attach a document to the oldest (Jan 2) transaction.
    rows = _rows(db)
    with db.session_scope() as session:
        session.add(
            Attachment(
                title="receipt.pdf",
                content=b"%PDF-1.4 fake",
                mime_type="application/pdf",
                owner_id=rows[0].transaction_id,
                owner_type="Transaction",
            )
        )
    return db


def _rows(db) -> list[EntryRow]:
    """The fixture's two entries as EntryRow rows, oldest first."""
    with db.session_scope() as session:
        revenue_id = session.scalars(
            select(Account.id).where(Account.name == "Sales Revenue")
        ).one()
        cash_id = session.scalars(
            select(Account.id).where(Account.name == "Cash")
        ).one()
    return fetch_entries(revenue_id) + fetch_entries(cash_id)


def _table(qtbot, rows):
    table = TransactionTable()
    qtbot.addWidget(table)
    table.load_entries(rows)
    return table


def _patch_file_dialog(monkeypatch, path):
    class FakeFileDialog:
        @staticmethod
        def getOpenFileName(*args, **kwargs):
            return (path, "")

    monkeypatch.setattr("app.util.QFileDialog", FakeFileDialog)


def _patch_message_box(monkeypatch):
    """Stub QMessageBox.warning; return the list that collects the texts."""
    messages = []

    class FakeMessageBox:
        @staticmethod
        def warning(parent, title, text, *args, **kwargs):
            messages.append(text)

    monkeypatch.setattr("app.util.QMessageBox", FakeMessageBox)
    return messages


def _patch_desktop_services(monkeypatch):
    """Stub QDesktopServices.openUrl; return the list that collects URLs."""
    opened = []

    class FakeDesktopServices:
        @staticmethod
        def openUrl(url):
            opened.append(url)

    monkeypatch.setattr("app.util.QDesktopServices", FakeDesktopServices)
    return opened


# --- toggle_status ---


def test_toggle_status_locks_reconciled():
    assert toggle_status(EntryStatus.RECONCILED) is None


def test_toggle_status_alternates_unset_and_cleared():
    assert toggle_status(EntryStatus.UNSET) == "C"
    assert toggle_status(EntryStatus.CLEARED) == " "


# --- status_item ---


def test_status_item_renders_the_status_character(qtbot):
    assert status_item(EntryStatus.UNSET).text() == " "
    assert status_item(EntryStatus.CLEARED).text() == CLEARED_SYMBOL
    assert status_item(EntryStatus.RECONCILED).text() == RECONCILED_SYMBOL


def test_status_item_fitid_tooltip(qtbot):
    item = status_item(EntryStatus.CLEARED, "abc123")
    assert item.toolTip() == "FITID: abc123"


def test_status_item_matched_mark(qtbot):
    # A blank status shows the mark alone; a set one keeps its character
    # and gains the mark beside it.
    assert status_item(EntryStatus.UNSET, matched=True).text() == MATCHED_MARK
    assert (
        status_item(EntryStatus.CLEARED, matched=True).text()
        == f"{CLEARED_SYMBOL}{MATCHED_MARK}"
    )
    assert (
        status_item(EntryStatus.RECONCILED, matched=True).text()
        == f"{RECONCILED_SYMBOL}{MATCHED_MARK}"
    )


def test_status_item_matched_tooltip(qtbot):
    assert status_item(EntryStatus.UNSET, matched=True).toolTip() == (
        "Matched to an imported transaction"
    )
    assert status_item(EntryStatus.CLEARED, "abc123", matched=True).toolTip() == (
        "Matched to an imported transaction\nFITID: abc123"
    )


# --- The matched flag ---


def test_entry_rows_carry_the_matched_flag(qtbot, util_db):
    """An entry an import record links to comes back matched."""
    rows = _rows(util_db)
    revenue_entry_id = rows[0].entry_id
    with util_db.session_scope() as session:
        entry = session.get(Entry, revenue_entry_id)
        session.add(
            ImportedTransaction(
                account_id=entry.account_id,
                source="QFX",
                source_key="match-me",
                date=rows[0].date,
                amount=rows[0].amount,
                status=ImportStatus.MATCHED,
                entry_id=revenue_entry_id,
            )
        )

    assert fetch_matched_entry_ids() == {revenue_entry_id}

    rows = _rows(util_db)
    assert rows[0].matched is True
    assert rows[1].matched is False

    # The ledger rows carry it too: the Jan 2 revenue entry is the
    # ledger's first entry, the Feb 1 cash entry is unmatched.
    ledger = fetch_ledger_transactions()
    assert ledger[0].entries[0].matched is True
    assert ledger[1].entries[0].matched is False


def test_table_shows_the_matched_mark(qtbot, util_db):
    rows = _rows(util_db)
    # Row 0 (Jan 2 revenue) is unset; row 1 (Feb 1 cash) is reconciled.
    marked = [rows[0]._replace(matched=True), rows[1]]
    table = _table(qtbot, marked)
    # The matched row's blank status becomes the mark alone...
    assert table.item(0, TransactionTable.COL_STATUS).text() == MATCHED_MARK
    # ...and the unmatched reconciled row keeps its character.
    assert table.item(2, TransactionTable.COL_STATUS).text() == RECONCILED_SYMBOL


# --- StatusToggleMixin._on_cell_clicked ---


def test_status_click_ignores_other_columns(qtbot, util_db):
    table = _table(qtbot, _rows(util_db))
    table._on_cell_clicked(0, TransactionTable.COL_DATE)
    assert table.item(0, TransactionTable.COL_STATUS).text() == " "


def test_status_click_ignores_cell_without_item(qtbot):
    table = TransactionTable()
    qtbot.addWidget(table)
    # No rows are loaded, so the status cell holds no item at all.
    table._on_cell_clicked(0, TransactionTable.COL_STATUS)


def test_status_click_ignores_sub_row_placeholder(qtbot, util_db):
    table = _table(qtbot, _rows(util_db))
    # Row 1 is the sub-row under the Jan 2 entry; its status cell is a
    # placeholder carrying no entry.
    table._on_cell_clicked(1, TransactionTable.COL_STATUS)
    assert table.item(0, TransactionTable.COL_STATUS).text() == " "


def test_status_click_leaves_reconciled_entry_locked(qtbot, util_db):
    table = _table(qtbot, _rows(util_db))
    # Row 2 is the Feb 1 entry, reconciled.
    table._on_cell_clicked(2, TransactionTable.COL_STATUS)
    assert table.item(2, TransactionTable.COL_STATUS).text() == RECONCILED_SYMBOL
    rows = _rows(util_db)
    assert rows[1].status == "R"


def test_status_click_toggles_and_persists(qtbot, util_db):
    table = _table(qtbot, _rows(util_db))

    # " " flips to "C" and persists.
    table._on_cell_clicked(0, TransactionTable.COL_STATUS)
    assert table.item(0, TransactionTable.COL_STATUS).text() == CLEARED_SYMBOL
    assert _rows(util_db)[0].status == "C"

    # "C" flips back to " ".
    table._on_cell_clicked(0, TransactionTable.COL_STATUS)
    assert table.item(0, TransactionTable.COL_STATUS).text() == " "
    assert _rows(util_db)[0].status == " "


# --- AttachmentMixin._attach_document error paths ---


def test_attach_document_warns_on_unreadable_file(
    qtbot, util_db, monkeypatch, tmp_path
):
    table = _table(qtbot, _rows(util_db))
    _patch_file_dialog(monkeypatch, str(tmp_path / "missing.pdf"))
    messages = _patch_message_box(monkeypatch)

    table._attach_document(1)

    assert len(messages) == 1
    assert messages[0].startswith("Could not read file:")
    # Only the fixture's receipt.pdf exists; the failed read added nothing.
    with util_db.session_scope() as session:
        titles = [a.title for a in session.scalars(select(Attachment))]
    assert titles == ["receipt.pdf"]


def test_attach_document_warns_without_database(qtbot, monkeypatch, tmp_path):
    table = TransactionTable()
    qtbot.addWidget(table)
    doc = tmp_path / "note.txt"
    doc.write_text("hello")
    _patch_file_dialog(monkeypatch, str(doc))
    messages = _patch_message_box(monkeypatch)

    table._attach_document(1)

    assert messages == ["No database is open."]


# --- AttachmentMixin._on_attachment_cell_clicked ---


def test_attachment_click_ignores_other_columns(qtbot, util_db, monkeypatch):
    table = _table(qtbot, _rows(util_db))
    opened = _patch_desktop_services(monkeypatch)
    table._on_attachment_cell_clicked(0, TransactionTable.COL_NAME)
    assert opened == []


def test_attachment_click_ignores_cell_without_item(qtbot, monkeypatch):
    table = TransactionTable()
    qtbot.addWidget(table)
    opened = _patch_desktop_services(monkeypatch)
    table._on_attachment_cell_clicked(0, TransactionTable.COL_ATTACHMENT)
    assert opened == []


def test_attachment_click_ignores_sub_row_placeholder(qtbot, util_db, monkeypatch):
    table = _table(qtbot, _rows(util_db))
    opened = _patch_desktop_services(monkeypatch)
    # Row 1 is the sub-row; its attachment cell is a placeholder.
    table._on_attachment_cell_clicked(1, TransactionTable.COL_ATTACHMENT)
    assert opened == []


def test_attachment_click_opens_document(qtbot, util_db, monkeypatch):
    table = _table(qtbot, _rows(util_db))
    opened = _patch_desktop_services(monkeypatch)
    table._on_attachment_cell_clicked(0, TransactionTable.COL_ATTACHMENT)
    assert len(opened) == 1
    path = Path(opened[0].toLocalFile())
    assert path.name == "receipt.pdf"
    assert path.read_bytes() == b"%PDF-1.4 fake"


# --- AttachmentMixin._open_attachment ---


def test_open_attachment_without_attachment_does_nothing(qtbot, util_db, monkeypatch):
    table = _table(qtbot, _rows(util_db))
    opened = _patch_desktop_services(monkeypatch)
    rows = _rows(util_db)
    # The Feb 1 transaction has no attachment.
    table._open_attachment(rows[1].transaction_id)
    assert opened == []


def test_open_attachment_prefers_the_oldest(qtbot, util_db, monkeypatch):
    table = _table(qtbot, _rows(util_db))
    opened = _patch_desktop_services(monkeypatch)
    rows = _rows(util_db)
    txn_id = rows[0].transaction_id
    # A second attachment on the same transaction; the first (receipt.pdf)
    # has the lower id and must win.
    with util_db.session_scope() as session:
        session.add(
            Attachment(
                title="second.txt",
                content=b"second",
                mime_type="text/plain",
                owner_id=txn_id,
                owner_type="Transaction",
            )
        )
    table._open_attachment(txn_id)
    assert len(opened) == 1
    assert Path(opened[0].toLocalFile()).name == "receipt.pdf"


# --- show_wip_dialog ---


def test_show_wip_dialog(qtbot, monkeypatch):
    captured = []

    def fake_exec(self):
        captured.append(self)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(QDialog, "exec", fake_exec)

    parent = QWidget()
    qtbot.addWidget(parent)
    show_wip_dialog(parent, "New Account")

    assert len(captured) == 1
    dialog = captured[0]
    # The dialog is a transient child of *parent*; it is not registered with
    # qtbot because its Python reference (captured) dies with this function,
    # and pytest-qt would then try to close an already-deleted C++ object.
    assert dialog.windowTitle() == "New Account"
    assert dialog.parent() is parent
    assert [label.text() for label in dialog.findChildren(QLabel)] == [
        "This feature is a work in progress."
    ]
    boxes = dialog.findChildren(QDialogButtonBox)
    assert len(boxes) == 1
    ok_button = boxes[0].button(QDialogButtonBox.StandardButton.Ok)
    assert ok_button is not None
    # Pressing OK accepts the dialog.
    ok_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted


# --- create_account_via_dialog ---


def test_create_account_via_dialog_cancel(qtbot, initialized_db, monkeypatch):
    """Cancelling the dialog creates nothing and returns None."""

    class CancelledDialog:
        def __init__(self, parent=None, allow_lock=True):
            pass

        def exec(self):
            return QDialog.DialogCode.Rejected

        def account_data(self):
            raise AssertionError("account_data must not be read on cancel")

    monkeypatch.setattr("app.util.AccountDialog", CancelledDialog)
    assert create_account_via_dialog(QWidget()) is None


def test_create_account_via_dialog_creates(qtbot, initialized_db, monkeypatch):
    """Accepting creates the account and returns its id."""

    class AcceptedDialog:
        def __init__(self, parent=None, allow_lock=True):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        def account_data(self):
            return AccountData(
                name="Misc Expense",
                side=AccountSide.DEBIT,
                account_class=AccountClass.OPERATING,
            )

    monkeypatch.setattr("app.util.AccountDialog", AcceptedDialog)
    new_id = create_account_via_dialog(QWidget())

    assert new_id is not None
    assert "Misc Expense" in [account.indented_display_name for account in fetch_accounts()]


def test_create_account_via_dialog_warns_on_failure(qtbot, initialized_db, monkeypatch):
    """A refused creation shows a warning and returns None."""

    class RefusedDialog:
        def __init__(self, parent=None, allow_lock=True):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        def account_data(self):
            # The colon makes create_account refuse the name.
            return AccountData(name="Bad:Name", side=AccountSide.DEBIT)

    monkeypatch.setattr("app.util.AccountDialog", RefusedDialog)
    messages: list[str] = []

    class FakeMessageBox:
        @staticmethod
        def warning(parent, title, text, *args, **kwargs):
            messages.append(text)

    monkeypatch.setattr("app.util.QMessageBox", FakeMessageBox)
    assert create_account_via_dialog(QWidget()) is None
    assert messages
