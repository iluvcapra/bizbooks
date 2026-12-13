# pyright: reportOptionalMemberAccess=false
 
from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QPaintEvent
from PySide6.QtWidgets import QDialog, QHeaderView, QPushButton
from sqlalchemy import select

from app.core.database import initialize
from app.core.fetch import EntryRow, fetch_unbalanced_transactions
from app.core.schema import Account, Attachment, Entry, Transaction
from app.core.types import AccountSide, EntryStatus
from app.sections.daybook import DaybookSourceItem
from app.views.transaction_table import TransactionTable


@pytest.fixture
def daybook_db(tmp_path):
    """A default database with one balanced and two unbalanced transactions.

    The daybook shows the two unbalanced entries, oldest first: the
    Sales Revenue credit of Jan 2, then the Cash debit of Feb 1.
    """
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Rent Expense", side=AccountSide.DEBIT),
            Account(name="Sales Revenue", side=AccountSide.CREDIT),
        ],
    )
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        expense = session.scalars(
            select(Account).where(Account.name == "Rent Expense")
        ).one()
        revenue = session.scalars(
            select(Account).where(Account.name == "Sales Revenue")
        ).one()
        # Balanced: hidden from the daybook.
        session.add(Transaction(
            date=date(2026, 1, 15),
            entries=[
                Entry(
                    amount=Decimal("-1200.00"),
                    account=cash,
                    name="Rent payment",
                    reference="CHK-1042",
                ),
                Entry(amount=Decimal("1200.00"), account=expense, name="January rent"),
            ],
        ))
        # Unbalanced cash debit awaiting a credit leg.
        session.add(Transaction(
            date=date(2026, 2, 1),
            entries=[Entry(
                amount=Decimal("-89.99"),
                account=cash,
                name="Office supplies",
                memo="Paper and toner",
                reference="RCP-0456",
            )],
        ))
        # Unbalanced revenue credit awaiting a debit leg.
        session.add(Transaction(
            date=date(2026, 1, 2),
            entries=[Entry(
                amount=Decimal("5000.00"), account=revenue, name="Consulting invoice"
            )],
        ))
    return SimpleNamespace(
        db=db, cash_id=cash.id, expense_id=expense.id, revenue_id=revenue.id
    )


def _table_with_rows(qtbot, rows) -> TransactionTable:
    table = TransactionTable()
    qtbot.addWidget(table)
    table.load_entries(rows)
    return table


# --- Rendering ---


def test_daybook_renders_two_rows_per_entry(qtbot, daybook_db):
    rows = fetch_unbalanced_transactions()
    table = _table_with_rows(qtbot, rows)

    # Two entries, each occupying a main row plus an account sub-row.
    assert table.rowCount() == 4

    # Oldest transaction first: the Jan 2 revenue credit.
    assert table.item(0, TransactionTable.COL_DATE).text() == "2026-01-02"
    assert table.item(0, TransactionTable.COL_NAME).text() == "Consulting invoice"
    assert table.item(0, TransactionTable.COL_MEMO).text() == ""
    assert table.item(0, TransactionTable.COL_STATUS).text() == " "
    assert table.item(0, TransactionTable.COL_AMOUNT).text() == "5,000.00"

    # The sub-row shows the entry's account under the name column.
    sub = table.item(1, TransactionTable.COL_NAME)
    assert sub
    assert sub.text() == "Sales Revenue"
    assert sub.toolTip() == "Sales Revenue"

    # The Feb 1 cash debit carries its memo and reference.
    assert table
    assert table.item(2, TransactionTable.COL_DATE).text() == "2026-02-01" 
    assert table.item(2, TransactionTable.COL_NAME).text() == "Office supplies"
    assert table.item(2, TransactionTable.COL_MEMO).text() == "Paper and toner"
    assert table.item(2, TransactionTable.COL_REF).text() == "RCP-0456"
    assert table.item(2, TransactionTable.COL_AMOUNT).text() == "-89.99"
    assert table.item(3, TransactionTable.COL_NAME).text() == "Cash"


def test_daybook_paint_event(qtbot, daybook_db):
    table = _table_with_rows(qtbot, fetch_unbalanced_transactions())
    table.resize(400, 200)
    # Drawing the separators must not raise.
    table.paintEvent(QPaintEvent(QRect(0, 0, 400, 200)))


# --- Selection ---


def test_daybook_selected_entries(qtbot, daybook_db):
    rows = fetch_unbalanced_transactions()
    table = _table_with_rows(qtbot, rows)

    # Selecting a main row yields its entry exactly once, even though
    # every cell of the row carries the entry.
    table.selectRow(0)
    assert table.selected_entries() == [rows[0]]

    table.clearSelection()
    table.selectRow(2)
    assert table.selected_entries() == [rows[1]]

    # Sub-row placeholders are unselectable and carry no entry.
    table.clearSelection()
    table.selectRow(1)
    assert table.selected_entries() == []


# --- Sorting ---


def test_daybook_sort_by_amount_toggles(qtbot, daybook_db):
    table = _table_with_rows(qtbot, fetch_unbalanced_transactions())
    header = table.horizontalHeader()

    # Default: date ascending, so the Jan 2 revenue credit leads.
    assert table.item(0, TransactionTable.COL_DATE).text() == "2026-01-02"

    header.sectionClicked.emit(TransactionTable.COL_AMOUNT)
    # Amount ascending: -89.99 before 5,000.00.
    assert table.item(0, TransactionTable.COL_AMOUNT).text() == "-89.99"

    header.sectionClicked.emit(TransactionTable.COL_AMOUNT)
    # Same column again flips to descending.
    assert table.item(0, TransactionTable.COL_AMOUNT).text() == "5,000.00"


def test_daybook_sort_by_other_columns(qtbot, daybook_db):
    table = _table_with_rows(qtbot, fetch_unbalanced_transactions())
    header = table.horizontalHeader()

    # Name: "Consulting invoice" sorts before "Office supplies".
    header.sectionClicked.emit(TransactionTable.COL_NAME)
    assert table.item(0, TransactionTable.COL_NAME).text() == "Consulting invoice"

    # Ref: the revenue entry has no reference, so its empty cell leads.
    header.sectionClicked.emit(TransactionTable.COL_REF)
    assert table.item(0, TransactionTable.COL_REF).text() == ""

    # Status: both entries are unset, so the stable order is unchanged.
    header.sectionClicked.emit(TransactionTable.COL_STATUS)
    assert table.item(0, TransactionTable.COL_DATE).text() == "2026-01-02"

    # Memo: the empty memo sorts before "Paper and toner".
    header.sectionClicked.emit(TransactionTable.COL_MEMO)
    assert table.item(0, TransactionTable.COL_MEMO).text() == ""


# --- Context menu and balancing ---


def test_daybook_entry_at(qtbot, daybook_db):
    rows = fetch_unbalanced_transactions()
    table = _table_with_rows(qtbot, rows)

    assert table._entry_at(QPoint(0, table.rowViewportPosition(0))) is rows[0]
    # A sub-row position maps to its entry's main row.
    assert table._entry_at(QPoint(0, table.rowViewportPosition(0) + 1)) is rows[0]
    assert table._entry_at(QPoint(0, table.rowViewportPosition(2))) is rows[1]
    # Below the last row there is no entry.
    assert table._entry_at(QPoint(0, 99999)) is None


def test_daybook_context_menu_lists_accounts(qtbot, daybook_db):
    table = _table_with_rows(qtbot, fetch_unbalanced_transactions())
    menu = table._context_menu_for(fetch_unbalanced_transactions()[0])

    # The first action is the "Balance With" submenu.
    balance_menu = menu.actions()[0].menu()
    assert balance_menu.title() == "Balance With"  # pyright: ignore[reportAttributeAccessIssue]
    assert {action.text() for action in balance_menu.actions()} == {  # pyright: ignore[reportAttributeAccessIssue]
        "Cash",
        "Rent Expense",
        "Sales Revenue",
    }
    # "Add attachment..." is offered alongside it.
    assert any(action.text() == "Add attachment..." for action in menu.actions())


def test_daybook_show_context_menu(qtbot, daybook_db, monkeypatch):
    rows = fetch_unbalanced_transactions()
    table = _table_with_rows(qtbot, rows)

    # An empty position shows no menu at all.
    table._show_context_menu(QPoint(0, 99999))

    # Over an entry, the menu is built and exec'd at the click position.
    executed = {}

    class FakeMenu:
        def exec(self, pos=None):
            executed["pos"] = pos

    monkeypatch.setattr(table, "_context_menu_for", lambda entry: FakeMenu())
    table._show_context_menu(QPoint(5, table.rowViewportPosition(0)))
    assert executed["pos"] is not None


def test_daybook_attach_document(qtbot, daybook_db, monkeypatch, tmp_path):
    table = _table_with_rows(qtbot, fetch_unbalanced_transactions())
    entry = fetch_unbalanced_transactions()[0]

    doc = tmp_path / "receipt.pdf"
    doc.write_bytes(b"%PDF-1.4 fake")

    class FakeFileDialog:
        @staticmethod
        def getOpenFileName(*args, **kwargs):
            return (str(doc), "")

    monkeypatch.setattr("app.util.QFileDialog", FakeFileDialog)
    table._attach_document(entry.transaction_id)

    # The attachment landed on the entry's transaction.
    with daybook_db.db.session_scope() as session:
        attachment = session.scalars(
            select(Attachment).where(Attachment.owner_id == entry.transaction_id)
        ).one()
        assert attachment.title == "receipt.pdf"
        assert attachment.mime_type == "application/pdf"
        assert attachment.content == b"%PDF-1.4 fake"
        assert attachment.owner_type == "Transaction"


def test_daybook_attach_document_cancelled(qtbot, daybook_db, monkeypatch):
    table = _table_with_rows(qtbot, fetch_unbalanced_transactions())
    entry = fetch_unbalanced_transactions()[0]

    class FakeFileDialog:
        @staticmethod
        def getOpenFileName(*args, **kwargs):
            return ("", "")

    monkeypatch.setattr("app.util.QFileDialog", FakeFileDialog)
    table._attach_document(entry.transaction_id)

    with daybook_db.db.session_scope() as session:
        assert session.scalars(select(Attachment)).all() == []


def test_daybook_attachment_indicator(qtbot, daybook_db):
    rows = fetch_unbalanced_transactions()
    # Attach to the oldest transaction (the Jan 2 revenue credit).
    first = rows[0]
    with daybook_db.db.session_scope() as session:
        session.add(
            Attachment(
                content=b"data",
                mime_type="text/plain",
                title="note",
                owner_id=first.transaction_id,
                owner_type="Transaction",
            )
        )
    table = _table_with_rows(qtbot, fetch_unbalanced_transactions())
    # The Jan 2 entry's main row shows the paperclip.
    assert table.item(0, TransactionTable.COL_ATTACHMENT).text() == "📎"
    # The Feb 1 entry's main row (row 2) has no attachment.
    assert table.item(2, TransactionTable.COL_ATTACHMENT).text() == ""


def test_daybook_balance_action_books_entry(qtbot, daybook_db):
    rows = fetch_unbalanced_transactions()
    table = _table_with_rows(qtbot, rows)
    revenue_entry = rows[0]
    # Select the entry's row so the reset can be observed.
    table.item(0, TransactionTable.COL_DATE).setSelected(True)

    # Book the balancing debit leg against Cash.
    table._balance_transactions_with([revenue_entry], daybook_db.cash_id)

    # The transaction is balanced and leaves the daybook; the table
    # reloads to show only the remaining unbalanced entry.
    remaining = fetch_unbalanced_transactions()
    assert [row.entry_id for row in remaining] == [rows[1].entry_id]
    assert table.rowCount() == 2
    # The selection is reset even though rows remain on display.
    assert table.selected_entries() == []


def test_daybook_balance_action_books_every_selected_row(qtbot, daybook_db):
    rows = fetch_unbalanced_transactions()
    table = _table_with_rows(qtbot, rows)

    # Select both entries' main rows.
    table.item(0, TransactionTable.COL_DATE).setSelected(True)
    table.item(2, TransactionTable.COL_DATE).setSelected(True)
    assert table.selected_entries() == rows

    # One action balances every selected transaction.
    table._balance_transactions_with(table.selected_entries(), daybook_db.cash_id)

    # Both transactions are balanced and leave the daybook.
    assert fetch_unbalanced_transactions() == []
    assert table.rowCount() == 0
    # The selection is reset along with the reload.
    assert table.selected_entries() == []


def test_balance_transactions_dedupes_same_transaction(qtbot):
    # Several selected entries can share a transaction. The action must
    # run once per transaction, keeping the first selected entry, so the
    # balanced-replacement doesn't chase a keep-id an earlier pass
    # already removed.
    calls: list[tuple[int, int]] = []

    def on_balance(entry, account_id):
        calls.append((entry.entry_id, account_id))

    table = TransactionTable(on_balance=on_balance)
    qtbot.addWidget(table)

    def row(entry_id, transaction_id=100):
        return EntryRow(
            entry_id=entry_id,
            transaction_id=transaction_id,
            date=date(2026, 1, 1),
            name=None,
            memo=None,
            reference=None,
            fitid=None,
            status=EntryStatus.UNSET,
            amount=Decimal("10.00"),
            balance=Decimal("10.00"),
            counterparty_display="(None)",
            counterparty_tooltip=None,
        )

    # Same transaction: acted on once, keeping the first entry.
    table._balance_transactions_with([row(1), row(2)], 42)
    assert calls == [(1, 42)]

    # Different transactions: each is acted on.
    calls.clear()
    table._balance_transactions_with([row(1, 200), row(2, 300)], 42)
    assert calls == [(1, 42), (2, 42)]


# --- Column width sync ---


def test_daybook_sync_ref_width(qtbot, daybook_db):
    table = _table_with_rows(qtbot, fetch_unbalanced_transactions())
    header = table.horizontalHeader()

    header.sectionResized.emit(TransactionTable.COL_DATE, 100, 123)
    assert table.columnWidth(TransactionTable.COL_REF) == 123

    # Resizing other columns leaves the Ref column alone.
    header.sectionResized.emit(TransactionTable.COL_NAME, 50, 200)
    assert table.columnWidth(TransactionTable.COL_REF) == 123


# --- The detail view ---


def test_daybook_detail_split_button(qtbot, daybook_db, monkeypatch):
    container = DaybookSourceItem().detail()
    qtbot.addWidget(container)

    table = container.findChild(TransactionTable)
    assert table is not None
    assert table.rowCount() == 4

    split_buttons = [
        button
        for button in container.findChildren(QPushButton)
        if button.text() == "Split..."
    ]
    assert len(split_buttons) == 1
    split_button = split_buttons[0]

    # Disabled until an entry is selected.
    assert not split_button.isEnabled()
    table.selectRow(0)
    assert split_button.isEnabled()
    selected = table.selected_entries()

    # Clicking Split opens the new-split dialog with the selection.
    opened = {}

    class FakeDialog:
        def __init__(self, entries, parent=None):
            opened["entries"] = list(entries)

        def exec(self):
            opened["executed"] = True

    monkeypatch.setattr("app.sections.daybook.SplitDialog", FakeDialog)
    split_button.click()
    assert opened["entries"] == selected
    assert opened.get("executed")


def test_daybook_table_name_is_resizable(qtbot, daybook_db):
    """The daybook's Name column is user-resizable.

    Name is Interactive so the user can drag it; Memo stretches to make
    up the difference so the table fills the viewport.
    """
    container = DaybookSourceItem().detail()
    qtbot.addWidget(container)

    table = container.findChild(TransactionTable)
    assert table is not None
    header = table.horizontalHeader()
    assert (
        header.sectionResizeMode(TransactionTable.COL_NAME)
        == QHeaderView.ResizeMode.Interactive
    )
    assert (
        header.sectionResizeMode(TransactionTable.COL_MEMO)
        == QHeaderView.ResizeMode.Stretch
    )


def _split_button(container):
    buttons = [
        button
        for button in container.findChildren(QPushButton)
        if button.text() == "Split..."
    ]
    assert len(buttons) == 1
    return buttons[0]


def test_daybook_detail_reloads_after_post(qtbot, daybook_db, monkeypatch):
    container = DaybookSourceItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(TransactionTable)

    class AcceptedDialog:
        def __init__(self, entries, parent=None):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr("app.sections.daybook.SplitDialog", AcceptedDialog)
    # A posted split balances its transaction, which leaves the daybook.
    monkeypatch.setattr(
        "app.sections.daybook.fetch_unbalanced_transactions", list
    )

    table.selectRow(0)
    _split_button(container).click()

    assert table.rowCount() == 0


def test_daybook_detail_keeps_rows_when_cancelled(qtbot, daybook_db, monkeypatch):
    container = DaybookSourceItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(TransactionTable)

    class CancelledDialog:
        def __init__(self, entries, parent=None):
            pass

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr("app.sections.daybook.SplitDialog", CancelledDialog)

    table.selectRow(0)
    _split_button(container).click()

    # No reload happened: the unbalanced entries are still on display.
    assert table.rowCount() == 4


def test_daybook_status_toggle(qtbot, daybook_db):
    table = _table_with_rows(qtbot, fetch_unbalanced_transactions())

    # Clicking the status cell flips " " to "C" and persists it.
    table._on_cell_clicked(0, TransactionTable.COL_STATUS)
    assert table.item(0, TransactionTable.COL_STATUS).text() == "C"

    rows = fetch_unbalanced_transactions()
    assert rows[0].status == "C"