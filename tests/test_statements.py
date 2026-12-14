# pyright: reportOptionalMemberAccess=false
from __future__ import annotations

import copy
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from PySide6.QtCore import QDate, QPoint, QRect, Qt
from PySide6.QtGui import QPaintEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QMenu,
    QPushButton,
)
from sqlalchemy import select

import app.sections.statements as statements_mod
from app.core.database import initialize
from app.core.fetch import fetch_accounts, fetch_entries
from app.core.sample_data import SAMPLE_ACCOUNTS, SAMPLE_ENTRIES
from app.core.schema import Account, Attachment, Entry, Transaction
from app.core.settings import get_setting
from app.core.types import AccountSide
from app.sections.statements import StatementsSourceItem
from app.util import money_item
from app.views.transaction_table import TransactionTable

QFX_PATH = str(Path(__file__).parent / "test_files" / "sample-bank-statement.qfx")


@pytest.fixture
def seeded_db(tmp_path):
    """A default database with the sample chart plus sample entries.

    SAMPLE_ENTRIES holds shared template objects, so they are deep-copied
    before seeding to keep each test's database independent.
    """
    return initialize(
        tmp_path / "test.books",
        SAMPLE_ACCOUNTS,
        copy.deepcopy(SAMPLE_ENTRIES),
    )


@pytest.fixture
def counterparty_db(tmp_path):
    """A database exercising the three counterparty cases.

    Cash holds one entry in each of three transactions: a two-leg
    transfer (counterparty is the other account), a three-leg split
    (counterparty is "(Split)"), and a single-leg entry (counterparty
    is "(None)").
    """
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Savings", side=AccountSide.DEBIT),
            Account(name="Expenses", side=AccountSide.DEBIT),
        ],
    )
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        savings = session.scalars(
            select(Account).where(Account.name == "Savings")
        ).one()
        expenses = session.scalars(
            select(Account).where(Account.name == "Expenses")
        ).one()
        cash_id = cash.id
        # Two-leg transfer: the Cash entry's counterparty is Savings.
        session.add(Transaction(
            date=date(2026, 1, 1),
            entries=[
                Entry(amount=Decimal("100.00"), account=cash, name="Transfer in"),
                Entry(amount=Decimal("-100.00"), account=savings, name="Transfer out"),
            ],
        ))
        # Three-leg split: the Cash entry's counterparty is "(Split)".
        session.add(Transaction(
            date=date(2026, 2, 1),
            entries=[
                Entry(amount=Decimal("100.00"), account=cash, name="Split in"),
                Entry(amount=Decimal("-50.00"), account=savings, name="Split part 1"),
                Entry(amount=Decimal("-50.00"), account=expenses, name="Split part 2"),
            ],
        ))
        # Single-leg entry: the Cash entry's counterparty is "(None)".
        session.add(Transaction(
            date=date(2026, 3, 1),
            entries=[
                Entry(amount=Decimal("100.00"), account=cash, name="Unbalanced"),
            ],
        ))
    return SimpleNamespace(db=db, cash_id=cash_id)


def _account_id(db, name: str) -> int:
    with db.session_scope() as session:
        return session.scalars(
            select(Account).where(Account.name == name)
        ).one().id


def _cash_detail(qtbot, seeded_db):
    """Build the Statements detail view with Cash preselected."""
    cash_id = _account_id(seeded_db, "Cash")
    item = StatementsSourceItem()
    item.request_account(cash_id)
    container = item.detail()
    qtbot.addWidget(container)
    return container, cash_id


def _statements_table():
    """An empty TransactionTable for the entry-table tests."""
    return TransactionTable()


def _import_button(container):
    return next(
        button
        for button in container.findChildren(QPushButton)
        if button.text() == "Import..."
    )


def _patch_import_dialogs(monkeypatch, file_path):
    """Stub the file picker and message boxes; return the message log."""
    messages = []

    class FakeFileDialog:
        @staticmethod
        def getOpenFileName(*args, **kwargs):
            return (file_path, "")

    class FakeMessageBox:
        @staticmethod
        def information(parent, title, text, *args, **kwargs):
            messages.append(("information", text))

        @staticmethod
        def warning(parent, title, text, *args, **kwargs):
            messages.append(("warning", text))

        @staticmethod
        def critical(parent, title, text, *args, **kwargs):
            messages.append(("critical", text))

    monkeypatch.setattr(statements_mod, "QFileDialog", FakeFileDialog)
    monkeypatch.setattr(statements_mod, "QMessageBox", FakeMessageBox)
    return messages


def _fake_import_dialog(monkeypatch, account_id, opened=None):
    """Stub ImportDialog: it accepts, landing on *account_id*.

    When *opened* is given, each construction records its arguments, so
    a test can check which account the flow offered as the default.
    """

    class FakeDialog:
        def __init__(
            self, parent=None, *, file_path="", default_account_id=None
        ):
            if opened is not None:
                opened.append(
                    {
                        "file_path": file_path,
                        "default_account_id": default_account_id,
                    }
                )

        def exec(self):
            return QDialog.DialogCode.Accepted

        def account_id(self):
            return account_id

    monkeypatch.setattr(statements_mod, "ImportDialog", FakeDialog)


# --- The detail view ---


def test_statements_detail_populates_accounts(qtbot, seeded_db):
    container = StatementsSourceItem().detail()
    qtbot.addWidget(container)

    combo = container.findChild(QComboBox)
    table = container.findChild(TransactionTable)

    # One combo entry per account, in chart order; the first is the
    # "Assets" root, which holds no entries.
    assert combo.count() == len(fetch_accounts())
    assert combo.itemText(0) == "Assets"
    assert table.rowCount() == 0


def test_statements_request_account_preselects(qtbot, seeded_db):
    container, cash_id = _cash_detail(qtbot, seeded_db)

    combo = container.findChild(QComboBox)
    table = container.findChild(TransactionTable)
    assert combo.currentData() == cash_id
    # Cash carries the five sample entries; each occupies two rows.
    assert table.rowCount() == 10


def test_statements_restores_saved_settings(qtbot, seeded_db):
    cash_id = _account_id(seeded_db, "Cash")
    item = StatementsSourceItem()
    container = item.detail()
    qtbot.addWidget(container)

    # Switching accounts records the setting via the reload it triggers.
    combo = container.findChild(QComboBox)
    combo.setCurrentIndex(combo.findData(cash_id))
    assert container.findChild(TransactionTable).rowCount() == 10

    # A rebuilt view restores the Cash selection.
    second = item.detail()
    qtbot.addWidget(second)
    assert second.findChild(QComboBox).currentData() == cash_id


def test_statements_view_settings_persist_to_document(qtbot, seeded_db):
    """The selected account and date filters are saved for the next session."""
    container, cash_id = _cash_detail(qtbot, seeded_db)
    start_edit, end_edit = container.findChildren(QDateEdit)
    start_check, end_check = container.findChildren(QCheckBox)

    # Narrow to February 2026; each change records and persists.
    start_edit.setDate(QDate(2026, 2, 1))
    start_check.setChecked(True)
    end_edit.setDate(QDate(2026, 2, 28))
    end_check.setChecked(True)

    assert get_setting(statements_mod._KEY_VIEW) == {
        "account_id": cash_id,
        "start": "2026-02-01",
        "end": "2026-02-28",
        "start_active": True,
        "end_active": True,
    }

    # A fresh source item — as after a restart — restores them.
    fresh = StatementsSourceItem()
    second = fresh.detail()
    qtbot.addWidget(second)
    assert second.findChild(QComboBox).currentData() == cash_id
    restored_start, restored_end = second.findChildren(QDateEdit)
    restored_start_check, restored_end_check = second.findChildren(QCheckBox)
    assert restored_start.date() == QDate(2026, 2, 1)
    assert restored_end.date() == QDate(2026, 2, 28)
    assert restored_start_check.isChecked()
    assert restored_end_check.isChecked()


# --- Date filtering ---


def test_statements_date_filter(qtbot, seeded_db):
    container, _ = _cash_detail(qtbot, seeded_db)
    table = container.findChild(TransactionTable)
    start_edit, end_edit = container.findChildren(QDateEdit)
    start_check, end_check = container.findChildren(QCheckBox)

    assert table.rowCount() == 10

    # Filter from 2026-02-01 onward: the Feb 1, Feb 14, and Mar 1 entries.
    start_edit.setDate(QDate(2026, 2, 1))
    start_check.setChecked(True)
    assert table.rowCount() == 6
    # Balances span the full history, so the first visible row still
    # shows the running balance as of Feb 1 (5000 - 1200 + 3400.50).
    assert table.item(0, TransactionTable.COL_BALANCE).text() == "7,200.50"

    # Add an end filter through 2026-02-28: only Feb 1 and Feb 14 remain.
    end_edit.setDate(QDate(2026, 2, 28))
    end_check.setChecked(True)
    assert table.rowCount() == 4


def test_statements_date_change_while_active_reloads(qtbot, seeded_db):
    container, _ = _cash_detail(qtbot, seeded_db)
    table = container.findChild(TransactionTable)
    start_edit, end_edit = container.findChildren(QDateEdit)
    start_check, end_check = container.findChildren(QCheckBox)

    # Activate the start filter, then move its date: the table reloads.
    start_edit.setDate(QDate(2026, 2, 1))
    start_check.setChecked(True)
    assert table.rowCount() == 6
    start_edit.setDate(QDate(2026, 3, 1))
    assert table.rowCount() == 2

    # Same for the end filter.
    end_edit.setDate(QDate(2026, 3, 15))
    end_check.setChecked(True)
    assert table.rowCount() == 2
    end_edit.setDate(QDate(2026, 2, 1))
    assert table.rowCount() == 0


def test_statements_range_menu(qtbot, seeded_db):
    container, cash_id = _cash_detail(qtbot, seeded_db)
    table = container.findChild(TransactionTable)
    range_button = next(
        button
        for button in container.findChildren(QPushButton)
        if button.text() == "Range"
    )
    actions = {action.text(): action for action in range_button.menu().actions()}

    # "This Year" brackets the whole current year.
    actions["This Year"].trigger()
    today = QDate.currentDate()
    expected = fetch_entries(
        cash_id, date(today.year(), 1, 1), date(today.year(), 12, 31)
    )
    assert table.rowCount() == len(expected) * 2

    # "All Entries" clears the filters and shows everything again.
    actions["All Entries"].trigger()
    assert table.rowCount() == 10


# --- Counterparty ---


def test_statements_counterparty(counterparty_db):
    entries = fetch_entries(counterparty_db.cash_id)
    by_date = {entry.date: entry for entry in entries}

    # Two-leg transfer: the counterparty is the other account.
    transfer = by_date[date(2026, 1, 1)]
    assert transfer.counterparty_display == "Savings"
    assert transfer.counterparty_tooltip == "Savings"

    # Three-leg split: the counterparty is "(Split)".
    split = by_date[date(2026, 2, 1)]
    assert split.counterparty_display == "(Split)"
    assert split.counterparty_tooltip is None

    # Single-leg entry: the counterparty is "(None)".
    single_leg = by_date[date(2026, 3, 1)]
    assert single_leg.counterparty_display == "(None)"
    assert single_leg.counterparty_tooltip is None


def test_statements_sub_row_shows_counterparty(qtbot, counterparty_db):
    table = TransactionTable()
    qtbot.addWidget(table)
    table.load_entries(fetch_entries(counterparty_db.cash_id))
    # Two-row layout: the first entry (Jan 1, a balanced two-leg transfer)
    # occupies rows 0-1; its sub-row shows the counterparty account and
    # carries the full name as a tooltip.
    sub = table.item(1, TransactionTable.COL_NAME)
    assert sub.text() == "Savings"
    assert sub.toolTip() == "Savings"


def test_statements_balance_with_books_entry(qtbot, counterparty_db):
    db = counterparty_db.db
    item = StatementsSourceItem()
    item.request_account(counterparty_db.cash_id)
    container = item.detail()
    qtbot.addWidget(container)
    table = container.findChild(TransactionTable)

    # The March entry is the single-leg, unbalanced transaction.
    entry = fetch_entries(counterparty_db.cash_id)[-1]
    menu = table._context_menu_for(entry)
    balance_menu = next(
        action for action in menu.actions() if action.text() == "Balance With"
    )

    # Balancing with Expenses books a -100 leg that inherits the base
    # entry's name.
    expenses_id = _account_id(db, "Expenses")
    action = next(
        a
        for a in cast(QMenu, balance_menu.menu()).actions()
        if a.data() == expenses_id
    )
    action.trigger()

    with db.session_scope() as session:
        balancing = session.scalars(
            select(Entry)
            .join(Account, Entry.account_id == Account.id)
            .where(
                Entry.transaction_id == entry.transaction_id,
                Account.name == "Expenses",
            )
        ).one()
    assert balancing.amount == Decimal("-100.00")
    assert balancing.name == "Unbalanced"
    assert balancing.memo is None


# --- The entry table ---


def test_entry_table_balance_column_tracks_sort(qtbot, seeded_db):
    cash_id = _account_id(seeded_db, "Cash")
    table = _statements_table()
    qtbot.addWidget(table)
    table.load_entries(fetch_entries(cash_id))

    # Default date-ascending sort shows the running Balance column.
    assert not table.isColumnHidden(TransactionTable.COL_BALANCE)
    assert table.item(0, TransactionTable.COL_BALANCE).text() == "5,000.00"

    # Sorting by amount hides the Balance column and reorders rows.
    table.horizontalHeader().sectionClicked.emit(TransactionTable.COL_AMOUNT)
    assert table.isColumnHidden(TransactionTable.COL_BALANCE)
    assert table.item(0, TransactionTable.COL_AMOUNT).text() == "-1,200.00"

    # Clicking the Balance column itself is a no-op.
    table.horizontalHeader().sectionClicked.emit(TransactionTable.COL_BALANCE)
    assert table.isColumnHidden(TransactionTable.COL_BALANCE)


def test_entry_table_sort_keys(qtbot, seeded_db):
    cash_id = _account_id(seeded_db, "Cash")
    table = _statements_table()
    qtbot.addWidget(table)
    table.load_entries(fetch_entries(cash_id))
    header = table.horizontalHeader()

    # Name: "Customer payment" sorts before "Office supplies".
    header.sectionClicked.emit(TransactionTable.COL_NAME)
    assert table.item(0, TransactionTable.COL_NAME).text() == "Customer payment"

    # Ref: the entry without a reference sorts first.
    header.sectionClicked.emit(TransactionTable.COL_REF)
    assert table.item(0, TransactionTable.COL_REF).text() == ""

    # Status: all entries are unset, so the stable order is unchanged.
    header.sectionClicked.emit(TransactionTable.COL_STATUS)
    assert table.item(0, TransactionTable.COL_DATE).text() == "2026-01-02"

    # Memo: the empty memo sorts before the populated ones.
    header.sectionClicked.emit(TransactionTable.COL_MEMO)
    assert table.item(0, TransactionTable.COL_MEMO).text() == ""


def test_entry_table_sort_persists(qtbot, seeded_db):
    """A header sort survives into the next table built on the document."""
    cash_id = _account_id(seeded_db, "Cash")
    first = _statements_table()
    qtbot.addWidget(first)
    first.load_entries(fetch_entries(cash_id))

    # Sort by amount; the sort is saved under the table's class name.
    first.horizontalHeader().sectionClicked.emit(TransactionTable.COL_AMOUNT)
    assert get_setting("TransactionTable.sort") == {"column": 6, "order": 0}

    # A fresh table restores it: the first row is the lowest amount.
    second = _statements_table()
    qtbot.addWidget(second)
    second.load_entries(fetch_entries(cash_id))
    assert second.item(0, TransactionTable.COL_AMOUNT).text() == "-1,200.00"


def test_entry_table_column_widths_persist(qtbot, seeded_db):
    """A user-resizable column's width survives into the next table."""
    cash_id = _account_id(seeded_db, "Cash")
    first = _statements_table()
    qtbot.addWidget(first)
    first.load_entries(fetch_entries(cash_id))

    # Resizing the Name column is saved under the table's class name.
    first.setColumnWidth(TransactionTable.COL_NAME, 180)
    saved = get_setting("TransactionTable.column_widths")
    assert saved is not None
    assert saved["widths"][TransactionTable.COL_NAME] == 180

    # A fresh table restores it.
    second = _statements_table()
    qtbot.addWidget(second)
    second.load_entries(fetch_entries(cash_id))
    assert second.columnWidth(TransactionTable.COL_NAME) == 180


def test_statements_table_state_is_namespace_qualified(qtbot, seeded_db):
    """The Statements table qualifies its persisted state with its namespace.

    The sort and the column widths are saved under the view's
    identifier rather than the table class name, so other tables of the
    same class keep theirs separate.
    """
    statements = StatementsSourceItem().detail()
    qtbot.addWidget(statements)
    table = statements.findChild(TransactionTable)
    assert table is not None
    table.horizontalHeader().sectionClicked.emit(TransactionTable.COL_AMOUNT)
    table.setColumnWidth(TransactionTable.COL_NAME, 240)

    assert get_setting("statements.sort") == {"column": 6, "order": 0}
    widths = get_setting("statements.column_widths")
    assert widths is not None
    assert widths["widths"][TransactionTable.COL_NAME] == 240

    # Nothing was saved under the bare class name.
    assert get_setting("TransactionTable.sort") is None


def test_entry_table_money_item():
    item = money_item(Decimal("1234.5"))
    assert item.text() == "1,234.50"
    assert item.data(Qt.ItemDataRole.TextAlignmentRole) == int(
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
    )


def test_entry_table_paint_event(qtbot, seeded_db):
    cash_id = _account_id(seeded_db, "Cash")
    table = _statements_table()
    qtbot.addWidget(table)
    table.load_entries(fetch_entries(cash_id))
    table.resize(500, 200)
    # Drawing the separators must not raise.
    table.paintEvent(QPaintEvent(QRect(0, 0, 500, 200)))


def test_entry_table_sort_toggle(qtbot, seeded_db):
    cash_id = _account_id(seeded_db, "Cash")
    table = _statements_table()
    qtbot.addWidget(table)
    table.load_entries(fetch_entries(cash_id))
    header = table.horizontalHeader()

    header.sectionClicked.emit(TransactionTable.COL_AMOUNT)
    assert table.item(0, TransactionTable.COL_AMOUNT).text() == "-1,200.00"
    # Clicking the same column again flips the direction.
    header.sectionClicked.emit(TransactionTable.COL_AMOUNT)
    assert table.item(0, TransactionTable.COL_AMOUNT).text() == "5,000.00"


def test_entry_table_paint_event_skips_hidden_columns(qtbot, seeded_db):
    cash_id = _account_id(seeded_db, "Cash")
    table = _statements_table()
    qtbot.addWidget(table)
    table.load_entries(fetch_entries(cash_id))
    # Sorting by amount hides the Balance column.
    table.horizontalHeader().sectionClicked.emit(TransactionTable.COL_AMOUNT)
    assert table.isColumnHidden(TransactionTable.COL_BALANCE)
    table.resize(500, 200)
    # Painting must skip the hidden column without raising.
    table.paintEvent(QPaintEvent(QRect(0, 0, 500, 200)))


# --- Attachments ---


def test_entry_table_entry_at(qtbot, seeded_db):
    cash_id = _account_id(seeded_db, "Cash")
    table = _statements_table()
    qtbot.addWidget(table)
    entries = fetch_entries(cash_id)
    table.load_entries(entries)

    # Default date-ascending sort matches the fetch order.
    assert table._entry_at(QPoint(0, table.rowViewportPosition(0))) is entries[0]
    # Below the last row there is no entry.
    assert table._entry_at(QPoint(0, 99999)) is None


def test_entry_table_context_menu_offers_attachment(qtbot, seeded_db):
    cash_id = _account_id(seeded_db, "Cash")
    table = _statements_table()
    qtbot.addWidget(table)
    entries = fetch_entries(cash_id)
    table.load_entries(entries)

    menu = table._context_menu_for(entries[0])
    # The Balance With action is always present (though it may be
    # disabled — see the next test); the attachment action rides
    # alongside it.
    assert {
        action.text()
        for action in menu.actions()
        if not action.isSeparator()
    } == {"Balance With", "Add attachment..."}


def test_entry_table_balance_with_disabled_when_uncounterable(
    qtbot, counterparty_db
):
    table = TransactionTable()
    qtbot.addWidget(table)
    entries = fetch_entries(counterparty_db.cash_id)

    def balance_action_of(entry):
        menu = table._context_menu_for(entry)
        return next(
            action
            for action in menu.actions()
            if action.text() == "Balance With"
        )

    # The March entry is the single-leg, unbalanced transaction:
    # the submenu is offered.
    assert balance_action_of(entries[-1]).isEnabled()

    # The January entry belongs to a balanced two-leg transfer, which
    # can take no counterpart leg: the submenu is disabled.
    assert not balance_action_of(entries[0]).isEnabled()

    # The February entry belongs to a three-leg split: likewise.
    assert not balance_action_of(entries[1]).isEnabled()


def test_entry_table_attach_document(qtbot, seeded_db, monkeypatch, tmp_path):
    cash_id = _account_id(seeded_db, "Cash")
    table = _statements_table()
    qtbot.addWidget(table)
    entries = fetch_entries(cash_id)
    table.load_entries(entries)
    entry = entries[0]

    doc = tmp_path / "statement.pdf"
    doc.write_bytes(b"%PDF-1.4 fake")

    class FakeFileDialog:
        @staticmethod
        def getOpenFileName(*args, **kwargs):
            return (str(doc), "")

    monkeypatch.setattr("app.util.QFileDialog", FakeFileDialog)
    table._attach_document(entry.transaction_id)

    # The attachment landed on the entry's transaction.
    with seeded_db.session_scope() as session:
        attachment = session.scalars(
            select(Attachment).where(Attachment.owner_id == entry.transaction_id)
        ).one()
        assert attachment.title == "statement.pdf"
        assert attachment.mime_type == "application/pdf"
        assert attachment.owner_type == "Transaction"


def test_entry_table_attachment_indicator(qtbot, seeded_db):
    cash_id = _account_id(seeded_db, "Cash")
    entries = fetch_entries(cash_id)
    # Attach to the oldest entry's transaction (the Jan 2 entry, first row).
    first = entries[0]
    with seeded_db.session_scope() as session:
        session.add(
            Attachment(
                content=b"data",
                mime_type="text/plain",
                title="note",
                owner_id=first.transaction_id,
                owner_type="Transaction",
            )
        )
    table = _statements_table()
    qtbot.addWidget(table)
    table.load_entries(fetch_entries(cash_id))
    # The first entry's main row carries the attachment.
    assert table.item(0, TransactionTable.COL_ATTACHMENT).text() == "📎"
    # The second entry's main row (row 2 under the two-row layout) has
    # no attachment.
    assert table.item(2, TransactionTable.COL_ATTACHMENT).text() == ""


# --- Import flow ---


def test_statements_import_qfx(qtbot, seeded_db, monkeypatch):
    container, _ = _cash_detail(qtbot, seeded_db)
    table = container.findChild(TransactionTable)
    assert table.rowCount() == 10

    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    _fake_import_dialog(monkeypatch, _account_id(seeded_db, "Cash"))
    _import_button(container).click()

    # The 20 sample transactions land in Cash on top of the 5 samples.
    assert table.rowCount() == 50
    assert ("information", "Imported 20 transactions.") in messages


def test_statements_import_reports_skipped_duplicates(
    qtbot, seeded_db, monkeypatch
):
    container, _ = _cash_detail(qtbot, seeded_db)
    table = container.findChild(TransactionTable)

    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    _fake_import_dialog(monkeypatch, _account_id(seeded_db, "Cash"))
    _import_button(container).click()
    assert ("information", "Imported 20 transactions.") in messages

    # Importing the same file again skips every transaction as a duplicate.
    _import_button(container).click()
    assert (
        "information",
        "Imported 0 transactions, matched 20 duplicates.",
    ) in messages
    assert table.rowCount() == 50


def test_statements_import_unsupported_type(qtbot, seeded_db, monkeypatch):
    container, _ = _cash_detail(qtbot, seeded_db)
    table = container.findChild(TransactionTable)

    messages = _patch_import_dialogs(monkeypatch, "notes.txt")
    _import_button(container).click()

    assert any(
        level == "warning" and "Unsupported file type" in text
        for level, text in messages
    )
    assert table.rowCount() == 10


def test_statements_import_no_database(qtbot, seeded_db, monkeypatch):
    container, _ = _cash_detail(qtbot, seeded_db)

    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    monkeypatch.setattr(statements_mod, "default_database", lambda: None)
    _import_button(container).click()

    assert any(
        level == "warning" and "No database is open" in text
        for level, text in messages
    )


def test_statements_import_cancelled(qtbot, seeded_db, monkeypatch):
    container, _ = _cash_detail(qtbot, seeded_db)
    table = container.findChild(TransactionTable)
    # An empty path means the user cancelled the file picker.
    messages = _patch_import_dialogs(monkeypatch, "")
    _import_button(container).click()

    assert messages == []
    assert table.rowCount() == 10


def test_statements_import_qif(qtbot, seeded_db, monkeypatch):
    container, _ = _cash_detail(qtbot, seeded_db)
    table = container.findChild(TransactionTable)
    qif_path = str(
        Path(__file__).parent / "test_files" / "sample-bank-statement.qif"
    )
    messages = _patch_import_dialogs(monkeypatch, qif_path)
    _fake_import_dialog(monkeypatch, _account_id(seeded_db, "Cash"))
    _import_button(container).click()

    assert table.rowCount() == 50
    assert ("information", "Imported 20 transactions.") in messages


def test_statements_import_account_gone(qtbot, seeded_db, monkeypatch):
    container, cash_id = _cash_detail(qtbot, seeded_db)
    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    # Remove the account the dialog would book against.
    with seeded_db.session_scope() as session:
        session.delete(session.get(Account, cash_id))
    _fake_import_dialog(monkeypatch, cash_id)
    _import_button(container).click()

    assert any(
        level == "warning" and "no longer exists" in text
        for level, text in messages
    )


def test_statements_import_failure(qtbot, seeded_db, monkeypatch, tmp_path):
    container, _ = _cash_detail(qtbot, seeded_db)
    # A QFX record with an unparseable date makes the import raise.
    bad = tmp_path / "bad.qfx"
    bad.write_text(
        "<STMTTRN><DTPOSTED>XYZ</DTPOSTED><TRNAMT>10.00</TRNAMT></STMTTRN>",
        encoding="utf-8",
    )
    messages = _patch_import_dialogs(monkeypatch, str(bad))
    _fake_import_dialog(monkeypatch, _account_id(seeded_db, "Cash"))
    _import_button(container).click()

    assert any(
        level == "critical" and "Import failed" in text
        for level, text in messages
    )


# --- The import dialog's defaults ---


def test_statements_import_dialog_defaults_to_recorded_bank_ids(
    qtbot, seeded_db, monkeypatch
):
    """A QFX whose identifiers match an account preselects it."""
    container, _ = _cash_detail(qtbot, seeded_db)
    cash_id = _account_id(seeded_db, "Cash")
    # Record the identifiers the sample bank statement carries.
    with seeded_db.session_scope() as session:
        cash = session.get(Account, cash_id)
        cash.bank_id = "021000021"
        cash.acct_id = "******7890"

    opened: list[dict] = []
    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    _fake_import_dialog(monkeypatch, cash_id, opened)
    _import_button(container).click()

    assert opened[0]["default_account_id"] == cash_id
    assert ("information", "Imported 20 transactions.") in messages
    # The identifiers round-trip onto the account.
    with seeded_db.session_scope() as session:
        cash = session.get(Account, cash_id)
        assert cash.bank_id == "021000021"
        assert cash.acct_id == "******7890"


def test_statements_import_setting_is_remembered(
    qtbot, seeded_db, monkeypatch
):
    """The account the last import used defaults the next one."""
    container, _ = _cash_detail(qtbot, seeded_db)
    expenses_id = _account_id(seeded_db, "Expenses")
    qif_path = str(
        Path(__file__).parent / "test_files" / "sample-bank-statement.qif"
    )

    opened: list[dict] = []
    _patch_import_dialogs(monkeypatch, qif_path)
    _fake_import_dialog(monkeypatch, expenses_id, opened)
    _import_button(container).click()

    # The pick is persisted to the document...
    assert get_setting("statements.import") == {"account_id": expenses_id}

    # ...and the next import dialog defaults to it.
    opened.clear()
    _import_button(container).click()
    assert opened[0]["default_account_id"] == expenses_id


def test_statements_import_cancelling_keeps_setting(
    qtbot, seeded_db, monkeypatch
):
    """A cancelled dialog remembers nothing and books nothing."""
    container, _ = _cash_detail(qtbot, seeded_db)
    qif_path = str(
        Path(__file__).parent / "test_files" / "sample-bank-statement.qif"
    )
    messages = _patch_import_dialogs(monkeypatch, qif_path)

    class RejectedDialog:
        def __init__(
            self, parent=None, *, file_path="", default_account_id=None
        ):
            pass

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr(statements_mod, "ImportDialog", RejectedDialog)
    _import_button(container).click()

    assert messages == []
    assert get_setting("statements.import") is None


def test_statements_import_switches_view_to_imported_account(
    qtbot, seeded_db, monkeypatch
):
    """After importing, the statement shows the account the files landed in."""
    container, _ = _cash_detail(qtbot, seeded_db)
    revenue_id = _account_id(seeded_db, "Sales Revenue")
    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    _fake_import_dialog(monkeypatch, revenue_id)

    combo = container.findChild(QComboBox)
    _import_button(container).click()

    assert combo.currentData() == revenue_id
    assert ("information", "Imported 20 transactions.") in messages


def test_statements_import_reports_linked_entry(qtbot, seeded_db, monkeypatch):
    """A line matching a manual entry is reported as linked, not booked."""
    container, _ = _cash_detail(qtbot, seeded_db)
    cash_id = _account_id(seeded_db, "Cash")
    # A hand-entered entry the first sample line logically matches.
    with seeded_db.session_scope() as session:
        cash = session.get(Account, cash_id)
        entry = Entry(amount=Decimal("3850.00"), name="My deposit")
        entry.transaction = Transaction(date=date(2025, 1, 2))
        cash.entries.append(entry)

    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    _fake_import_dialog(monkeypatch, cash_id)
    _import_button(container).click()

    assert (
        "information",
        "Imported 19 transactions, linked 1 existing entry.",
    ) in messages


def test_statements_import_reports_review(qtbot, seeded_db, monkeypatch):
    """A line with several possible counterparts is reported as parked."""
    container, _ = _cash_detail(qtbot, seeded_db)
    cash_id = _account_id(seeded_db, "Cash")
    with seeded_db.session_scope() as session:
        cash = session.get(Account, cash_id)
        for name in ("First", "Second"):
            entry = Entry(amount=Decimal("3850.00"), name=name)
            entry.transaction = Transaction(date=date(2025, 1, 2))
            cash.entries.append(entry)

    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    _fake_import_dialog(monkeypatch, cash_id)
    _import_button(container).click()

    assert (
        "information",
        "Imported 19 transactions, 1 awaiting review.",
    ) in messages