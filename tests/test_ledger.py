# pyright: reportOptionalMemberAccess=false

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import cast

import pytest
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDateEdit,
    QDialog,
    QMenu,
    QMessageBox,
    QPushButton,
    QWidget,
)
from sqlalchemy import select

from app.core.database import initialize
from app.core.fetch import fetch_ledger_transactions
from app.core.modify.accounts import (
    AccountData,
    create_account,
)
from app.core.modify.transactions import set_entry_status
from app.core.schema import (
    Account,
    Attachment,
    Entry,
    ImportedTransaction,
    Transaction,
)
from app.core.settings import get_setting
from app.core.types import (
    CLEARED_SYMBOL,
    MATCHED_MARK,
    PAPERCLIP_SYMBOL,
    AccountClass,
    AccountSide,
    EntryStatus,
    ImportStatus,
)
from app.sections import ledger as ledger_mod
from app.sections.ledger import LedgerItem
from app.util import STATUS_COLUMN_WIDTH
from app.views.ledger_table import BADGE_ROLE, LedgerTable


@pytest.fixture
def ledger_db(tmp_path):
    """A default database with two balanced and one unbalanced transaction.

    The ledger shows all three, oldest first: the Jan 15 rent payment
    (two legs), the Feb 10 split deposit (three legs), then the Mar 1
    lone debit (one leg) — unbalanced transactions appear here too.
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
        # Balanced: two legs.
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
        # Balanced: three legs (a split).
        session.add(Transaction(
            date=date(2026, 2, 10),
            entries=[
                Entry(
                    amount=Decimal("3000.00"),
                    account=cash,
                    name="Customer payment",
                ),
                Entry(
                    amount=Decimal("2500.00"),
                    account=revenue,
                    name="Consulting invoice",
                ),
                Entry(
                    amount=Decimal("500.00"),
                    account=revenue,
                    name="Retainer",
                    memo="Partial payment",
                ),
            ],
        ))
        # Unbalanced: hidden from the ledger.
        session.add(Transaction(
            date=date(2026, 3, 1),
            entries=[Entry(
                amount=Decimal("-89.99"),
                account=cash,
                name="Office supplies",
            )],
        ))
    return db


def test_fetch_ledger_transactions(ledger_db):
    """All transactions appear, balanced and unbalanced, oldest first."""
    transactions = fetch_ledger_transactions()
    assert [txn.date for txn in transactions] == [
        date(2026, 1, 15),
        date(2026, 2, 10),
        date(2026, 3, 1),
    ]
    assert [len(txn.entries) for txn in transactions] == [2, 3, 1]

    rent = transactions[0]
    assert [entry.account_name for entry in rent.entries] == [
        "Cash",
        "Rent Expense",
    ]
    assert [entry.amount for entry in rent.entries] == [
        Decimal("-1200.00"),
        Decimal("1200.00"),
    ]
    # The full name path is carried for the sub-row tooltip.
    assert rent.entries[0].account_full_name == "Cash"
    # The account side rides along so the view can put each amount on
    # the debit-positive ledger scale.
    assert [entry.side for entry in rent.entries] == [
        AccountSide.DEBIT,
        AccountSide.DEBIT,
    ]

    deposit = transactions[1]
    assert [entry.memo for entry in deposit.entries] == [None, None, "Partial payment"]
    assert [entry.side for entry in deposit.entries] == [
        AccountSide.DEBIT,
        AccountSide.CREDIT,
        AccountSide.CREDIT,
    ]

    # The unbalanced lone debit appears with its single leg.
    supplies = transactions[2]
    assert [entry.name for entry in supplies.entries] == ["Office supplies"]
    assert [entry.amount for entry in supplies.entries] == [Decimal("-89.99")]


def test_ledger_detail_rows(ledger_db, qtbot):
    """Each transaction is a main row by date, with one sub-row per entry."""
    container = LedgerItem().detail()
    qtbot.addWidget(container)

    table = container.findChild(LedgerTable)
    assert table is not None
    # Three transactions: (1 main + 2 sub) + (1 main + 3 sub) +
    # (1 main + 1 sub) rows.
    assert table.rowCount() == 9

    # The first transaction's main row carries the date; transactions
    # have no name, so the Name cell stays empty.
    assert table.item(0, LedgerTable.COL_DATE).text() == "2026-01-15"
    assert table.item(0, LedgerTable.COL_NAME).text() == ""

    # Its entries follow as sub-rows: name, account, and the amount as
    # a Debit/Credit pair. The Cash leg falls the account's balance, a
    # credit on the ledger scale, so it shows in Credit.
    assert table.item(1, LedgerTable.COL_NAME).text() == "Rent payment"
    assert table.item(1, LedgerTable.COL_ACCOUNT).text() == "Cash"
    assert table.item(1, LedgerTable.COL_DEBIT).text() == ""
    assert table.item(1, LedgerTable.COL_CREDIT).text() == "1,200.00"
    assert table.item(2, LedgerTable.COL_NAME).text() == "January rent"
    assert table.item(2, LedgerTable.COL_ACCOUNT).text() == "Rent Expense"
    assert table.item(2, LedgerTable.COL_DEBIT).text() == "1,200.00"
    assert table.item(2, LedgerTable.COL_CREDIT).text() == ""

    # The second transaction's block starts right after the first.
    assert table.item(3, LedgerTable.COL_DATE).text() == "2026-02-10"
    assert table.item(3, LedgerTable.COL_NAME).text() == ""
    assert table.item(6, LedgerTable.COL_MEMO).text() == "Partial payment"
    assert table.item(6, LedgerTable.COL_ACCOUNT).text() == "Sales Revenue"
    # A credit-side account's positive amount is a credit on the
    # ledger scale.
    assert table.item(6, LedgerTable.COL_DEBIT).text() == ""
    assert table.item(6, LedgerTable.COL_CREDIT).text() == "500.00"

    # The unbalanced transaction appears too, as a lone-leg block.
    assert table.item(7, LedgerTable.COL_DATE).text() == "2026-03-01"
    assert table.item(8, LedgerTable.COL_NAME).text() == "Office supplies"
    assert table.item(8, LedgerTable.COL_ACCOUNT).text() == "Cash"
    assert table.item(8, LedgerTable.COL_CREDIT).text() == "89.99"


def test_ledger_sub_rows_use_default_styling(ledger_db, qtbot):
    """Sub-row text is styled like any other cell: no italic, no tint.

    The cells stay enabled — NoItemFlags would clear ItemIsEnabled and
    Qt paints disabled items' text grayed out.
    """
    container = LedgerItem().detail()
    qtbot.addWidget(container)

    table = container.findChild(LedgerTable)
    assert table is not None
    item = table.item(1, LedgerTable.COL_NAME)
    assert item is not None
    assert item.flags() & Qt.ItemFlag.ItemIsEnabled
    assert not item.font().italic()
    assert item.foreground().style() == Qt.BrushStyle.NoBrush


# --- Date filtering ---


def test_ledger_date_filter(ledger_db, qtbot):
    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    start_edit, end_edit = container.findChildren(QDateEdit)
    start_check, end_check = _date_filter_checks(container)

    assert table.rowCount() == 9

    # Filter from 2026-02-01 onward: the Feb 10 and Mar 1 transactions.
    start_edit.setDate(QDate(2026, 2, 1))
    start_check.setChecked(True)
    assert table.rowCount() == 6

    # Add an end filter through 2026-02-28: only Feb 10 remains.
    end_edit.setDate(QDate(2026, 2, 28))
    end_check.setChecked(True)
    assert table.rowCount() == 4


def test_ledger_date_change_while_active_reloads(ledger_db, qtbot):
    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    start_edit, end_edit = container.findChildren(QDateEdit)
    start_check, end_check = _date_filter_checks(container)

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


def test_ledger_range_menu(ledger_db, qtbot):
    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    range_button = next(
        button
        for button in container.findChildren(QPushButton)
        if button.text() == "Range"
    )
    actions = {action.text(): action for action in range_button.menu().actions()}

    # "This Year" brackets the whole current year.
    actions["This Year"].trigger()
    today = QDate.currentDate()
    expected = fetch_ledger_transactions(
        date(today.year(), 1, 1), date(today.year(), 12, 31)
    )
    assert table.rowCount() == sum(1 + len(txn.entries) for txn in expected)

    # "All Entries" clears the filters and shows everything again.
    actions["All Entries"].trigger()
    assert table.rowCount() == 9


def test_ledger_view_settings_persist_to_document(ledger_db, qtbot):
    """The date filters are saved for the next session."""
    container = LedgerItem().detail()
    qtbot.addWidget(container)
    start_edit, end_edit = container.findChildren(QDateEdit)
    start_check, end_check = _date_filter_checks(container)

    # Narrow to February 2026; each change records and persists.
    start_edit.setDate(QDate(2026, 2, 1))
    start_check.setChecked(True)
    end_edit.setDate(QDate(2026, 2, 28))
    end_check.setChecked(True)

    assert get_setting(ledger_mod._KEY_VIEW) == {
        "start": "2026-02-01",
        "end": "2026-02-28",
        "start_active": True,
        "end_active": True,
        "unbalanced_only": False,
    }

    # A fresh source item — as after a restart — restores them.
    fresh = LedgerItem()
    second = fresh.detail()
    qtbot.addWidget(second)
    restored_start, restored_end = second.findChildren(QDateEdit)
    restored_start_check, restored_end_check = _date_filter_checks(second)
    assert restored_start.date() == QDate(2026, 2, 1)
    assert restored_end.date() == QDate(2026, 2, 28)
    assert restored_start_check.isChecked()
    assert restored_end_check.isChecked()


def _unbalanced_check(container: QWidget) -> QCheckBox:
    """The ledger's 'Show only unbalanced transactions' checkbox."""
    return next(
        check
        for check in container.findChildren(QCheckBox)
        if check.text() == "Show only unbalanced transactions"
    )


def _date_filter_checks(container: QWidget) -> tuple[QCheckBox, QCheckBox]:
    """The DateFilter's From/To activation checkboxes.

    They are the unlabeled ones; the ledger's own checkbox carries text.
    """
    start_check, end_check = [
        check for check in container.findChildren(QCheckBox) if not check.text()
    ]
    return start_check, end_check


def test_ledger_unbalanced_badge(ledger_db, qtbot):
    """Unbalanced transactions carry the lozenge badge in the Name cell."""
    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None

    # Balanced transactions carry no badge.
    assert table.item(0, LedgerTable.COL_NAME).data(BADGE_ROLE) is None
    assert table.item(3, LedgerTable.COL_NAME).data(BADGE_ROLE) is None
    # The unbalanced transaction's main row carries it.
    assert table.item(7, LedgerTable.COL_NAME).data(BADGE_ROLE) == "Unbalanced"


def test_ledger_unbalanced_only_filter(ledger_db, qtbot):
    """The checkbox restricts the view to unbalanced transactions."""
    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None
    assert table.rowCount() == 9

    _unbalanced_check(container).setChecked(True)
    # Only the Mar 1 lone debit remains: one main row plus one sub-row.
    assert table.rowCount() == 2
    assert table.item(0, LedgerTable.COL_DATE).text() == "2026-03-01"

    # The choice persists and a rebuilt view restores it.
    assert get_setting(ledger_mod._KEY_VIEW)["unbalanced_only"] is True  # pyright: ignore[reportOptionalSubscript]
    rebuilt = LedgerItem().detail()
    qtbot.addWidget(rebuilt)
    assert _unbalanced_check(rebuilt).isChecked()
    assert rebuilt.findChild(LedgerTable).rowCount() == 2


def test_ledger_status_column(ledger_db, qtbot):
    """Each entry's sub-row carries its status flag; clicks toggle it."""
    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None

    # The first entry's sub-row starts unset...
    assert table.item(1, LedgerTable.COL_STATUS).text() == " "
    # ...and clicking flips it to cleared, persisted to the database.
    table._on_cell_clicked(1, LedgerTable.COL_STATUS)
    assert table.item(1, LedgerTable.COL_STATUS).text() == CLEARED_SYMBOL
    rows = fetch_ledger_transactions()
    assert rows[0].entries[0].status == EntryStatus.CLEARED

    # The transaction's main row carries no status of its own.
    assert table.item(0, LedgerTable.COL_STATUS).text() == ""


def test_ledger_matched_status(qtbot, ledger_db):
    """An entry standing for an imported bank line shows the matched mark."""
    first_txn = fetch_ledger_transactions()[0]
    entry_id = first_txn.entries[0].entry_id
    with ledger_db.session_scope() as session:
        entry = session.get(Entry, entry_id)
        session.add(
            ImportedTransaction(
                account_id=entry.account_id,
                source="QFX",
                source_key="matched",
                date=first_txn.date,
                amount=entry.amount,
                status=ImportStatus.MATCHED,
                entry_id=entry_id,
            )
        )

    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None
    # The first entry's sub-row is unset, so the mark stands alone; the
    # transaction's main row still carries no status of its own.
    assert table.item(1, LedgerTable.COL_STATUS).text() == MATCHED_MARK
    assert table.item(0, LedgerTable.COL_STATUS).text() == ""


def test_status_column_width_survives_a_stale_saved_width(qtbot, ledger_db):
    """The fixed Status column keeps its design width across rebuilds.

    The width is a design constant, not a user preference: a column
    width saved before the Status column changed would otherwise be
    restored over the new one, so the table re-asserts it.
    """
    first = LedgerTable()
    qtbot.addWidget(first)
    first.setColumnWidth(LedgerTable.COL_STATUS, 20)
    first._save_column_widths()

    second = LedgerTable()
    qtbot.addWidget(second)
    assert second.columnWidth(LedgerTable.COL_STATUS) == STATUS_COLUMN_WIDTH


def test_ledger_attachment_column(ledger_db, qtbot):
    """The transaction's main row shows a paperclip when it has one."""
    first_id = fetch_ledger_transactions()[0].transaction_id
    with ledger_db.session_scope() as session:
        session.add(
            Attachment(
                title="receipt.pdf",
                content=b"%PDF-1.4 fake",
                mime_type="application/pdf",
                owner_id=first_id,
                owner_type="Transaction",
            )
        )

    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None
    # The paperclip sits on the transaction's main row...
    assert table.item(0, LedgerTable.COL_ATTACHMENT).text() == PAPERCLIP_SYMBOL
    # ...not on its entry sub-rows.
    assert table.item(1, LedgerTable.COL_ATTACHMENT).text() == ""


def test_ledger_double_click_opens_split_dialog(ledger_db, qtbot, monkeypatch):
    """Double-clicking a transaction's block opens it in the dialog."""
    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None

    opened: list[int] = []

    class FakeDialog:
        def __init__(self, transaction_id, parent=None):
            opened.append(transaction_id)

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr("app.sections.ledger.SplitDialog", FakeDialog)

    first_id = fetch_ledger_transactions()[0].transaction_id
    # The main row opens its transaction...
    table.cellDoubleClicked.emit(0, 0)
    # ...and so does any sub-row of the same block.
    table.cellDoubleClicked.emit(1, 2)
    assert opened == [first_id, first_id]


def test_ledger_double_click_reloads_after_accept(ledger_db, qtbot, monkeypatch):
    """Saving in the dialog reloads the table."""
    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None

    class AcceptedDialog:
        def __init__(self, transaction_id, parent=None):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr("app.sections.ledger.SplitDialog", AcceptedDialog)
    reloads: list[tuple] = []
    monkeypatch.setattr(
        "app.sections.ledger.fetch_ledger_transactions",
        lambda *args: reloads.append(args) or [],
    )

    table.cellDoubleClicked.emit(0, 0)

    # The post-save reload ran with the view's current filters.
    assert reloads == [(None, None)]


def _button(container: QWidget, text: str) -> QPushButton:
    return next(
        button
        for button in container.findChildren(QPushButton)
        if button.text() == text
    )


def test_ledger_new_transaction_button_opens_dialog(ledger_db, qtbot, monkeypatch):
    """The New Transaction... button opens the dialog in create mode."""
    container = LedgerItem().detail()
    qtbot.addWidget(container)

    opened: list = []

    class FakeDialog:
        def __init__(self, transaction_id, parent=None):
            opened.append(transaction_id)

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr("app.sections.ledger.SplitDialog", FakeDialog)

    _button(container, "New Transaction...").click()
    # A None transaction id puts the dialog in create mode.
    assert opened == [None]


def test_ledger_new_transaction_reloads_after_accept(ledger_db, qtbot, monkeypatch):
    """Accepting the new-transaction dialog reloads the table."""
    container = LedgerItem().detail()
    qtbot.addWidget(container)

    class AcceptedDialog:
        def __init__(self, transaction_id, parent=None):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr("app.sections.ledger.SplitDialog", AcceptedDialog)
    reloads: list[tuple] = []
    monkeypatch.setattr(
        "app.sections.ledger.fetch_ledger_transactions",
        lambda *args: reloads.append(args) or [],
    )

    _button(container, "New Transaction...").click()

    # The post-save reload ran with the view's current filters.
    assert reloads == [(None, None)]


def test_ledger_balance_with_books_entry(ledger_db, qtbot):
    """Balance With on the lone debit books the leg and balances it."""
    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None

    # The March transaction is the single-leg, unbalanced one.
    txn = fetch_ledger_transactions()[-1]
    menu = table._context_menu_for(txn)
    balance_menu = next(
        action for action in menu.actions() if action.text() == "Balance With"
    )
    assert balance_menu.isEnabled()

    # Balancing with Sales Revenue books a -89.99 leg: the cash debit
    # contributes -89.99 on the debit-positive scale, so the new leg
    # must contribute +89.99, and the credit side stores it flipped.
    with ledger_db.session_scope() as session:
        revenue_id = session.scalars(
            select(Account).where(Account.name == "Sales Revenue")
        ).one().id
    action = next(
        a
        for a in cast(QMenu, balance_menu.menu()).actions()
        if a.data() == revenue_id
    )
    action.trigger()

    with ledger_db.session_scope() as session:
        balanced = session.get(Transaction, txn.transaction_id)
        assert balanced is not None
        assert balanced.is_balanced is True
        legs = {e.account.name: e.amount for e in balanced.entries}
        assert legs == {
            "Cash": Decimal("-89.99"),
            "Sales Revenue": Decimal("-89.99"),
        }
        # The new leg inherited the base entry's name.
        revenue_leg = next(
            e for e in balanced.entries if e.account.name == "Sales Revenue"
        )
        assert revenue_leg.name == "Office supplies"

    # The table reloaded from the signal: the March block gained a
    # sub-row, and its Unbalanced badge is gone.
    assert table.rowCount() == 10


def test_ledger_balance_with_new_account_creates_and_books(
    ledger_db, qtbot, monkeypatch
):
    """New Account in Balance With creates the account and books it."""
    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None

    # The March transaction is the single-leg, unbalanced one.
    txn = fetch_ledger_transactions()[-1]

    def fake_create(parent):
        return create_account(
            AccountData(
                name="Misc Expense",
                side=AccountSide.DEBIT,
                account_class=AccountClass.OPERATING,
            )
        )

    monkeypatch.setattr(
        "app.views.ledger_table.create_account_via_dialog", fake_create
    )

    menu = table._context_menu_for(txn)
    balance_menu = next(
        action for action in menu.actions() if action.text() == "Balance With"
    )
    new_action = next(
        action
        for action in cast(QMenu, balance_menu.menu()).actions()
        if action.text() == "New Account..."
    )
    new_action.trigger()

    with ledger_db.session_scope() as session:
        balanced = session.get(Transaction, txn.transaction_id)
        assert balanced is not None
        assert balanced.is_balanced is True
        assert {e.account.name for e in balanced.entries} == {
            "Cash",
            "Misc Expense",
        }
    assert table.item(7, LedgerTable.COL_NAME).data(BADGE_ROLE) is None


def test_ledger_balance_with_disabled_when_uncounterable(ledger_db, qtbot):
    """The submenu disables on transactions that can take no leg."""
    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None
    txns = fetch_ledger_transactions()

    def balance_action(txn):
        menu = table._context_menu_for(txn)
        return next(
            action
            for action in menu.actions()
            if action.text() == "Balance With"
        )

    # The two-leg rent payment and the three-leg split can take no
    # counterpart leg; the lone debit can.
    assert not balance_action(txns[0]).isEnabled()
    assert not balance_action(txns[1]).isEnabled()
    assert balance_action(txns[2]).isEnabled()


def test_ledger_sort_and_widths_persist(ledger_db, qtbot):
    """The active sort and the Name column's width survive a rebuild."""
    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None

    # Clicking the Date header flips the sort to descending; the
    # indicator change is saved.
    table._on_section_clicked(LedgerTable.COL_DATE)
    assert get_setting("LedgerTable.sort") == {"column": 0, "order": 1}

    # Resizing the user-resizable Name column saves the widths.
    table.setColumnWidth(LedgerTable.COL_NAME, 137)
    widths = get_setting("LedgerTable.column_widths")
    assert widths is not None
    assert widths["widths"][LedgerTable.COL_NAME] == 137

    # A rebuilt view restores both: newest date first, Name at 137.
    rebuilt = LedgerItem().detail()
    qtbot.addWidget(rebuilt)
    second = rebuilt.findChild(LedgerTable)
    assert second is not None
    assert second.item(0, LedgerTable.COL_DATE).text() == "2026-03-01"
    assert second.columnWidth(LedgerTable.COL_NAME) == 137


def test_ledger_sub_rows_are_not_selectable(ledger_db, qtbot):
    """Clicks never select a sub-row; only the transaction's main row."""
    container = LedgerItem().detail()
    qtbot.addWidget(container)

    table = container.findChild(LedgerTable)
    assert table is not None

    # Walk the blocks: each transaction is a main row followed by one
    # sub-row per entry.
    row = 0
    for txn in fetch_ledger_transactions():
        # The main row's cells carry the transaction for selection.
        main_item = table.item(row, LedgerTable.COL_DATE)
        assert main_item is not None
        tagged = main_item.data(Qt.ItemDataRole.UserRole)
        assert tagged is not None
        assert tagged.transaction_id == txn.transaction_id
        row += 1
        for entry in txn.entries:
            # Every sub-row cell is unselectable.
            for column in range(table.columnCount()):
                item = table.item(row, column)
                assert item is not None
                assert item.flags() & Qt.ItemFlag.ItemIsSelectable == (
                    Qt.ItemFlag.NoItemFlags
                )
            row += 1
    assert row == table.rowCount()


def _delete_action(table: LedgerTable, txn):
    menu = table._context_menu_for(txn)
    return next(
        action
        for action in menu.actions()
        if action.text() == "Delete transaction..."
    )


def test_ledger_delete_action_enabled_for_deletable(ledger_db, qtbot):
    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None

    txn = fetch_ledger_transactions()[0]
    assert _delete_action(table, txn).isEnabled()


def test_ledger_delete_action_disabled_for_confirmed_entry(ledger_db, qtbot):
    txn = fetch_ledger_transactions()[0]
    set_entry_status(txn.entries[0].entry_id, EntryStatus.CLEARED)

    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None

    txn = fetch_ledger_transactions()[0]
    assert not _delete_action(table, txn).isEnabled()


def test_ledger_delete_action_disabled_for_locked_account(ledger_db, qtbot):
    with ledger_db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        cash.locked = True

    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None

    txn = fetch_ledger_transactions()[0]
    assert not _delete_action(table, txn).isEnabled()


def test_ledger_delete_transaction_removes_and_reloads(
    ledger_db, qtbot, monkeypatch
):
    class _FakeMessageBox:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(*args):
            return QMessageBox.StandardButton.Yes

        @staticmethod
        def warning(*args):
            raise AssertionError("no warning expected on a successful delete")

    monkeypatch.setattr("app.util.QMessageBox", _FakeMessageBox)
    monkeypatch.setattr("app.views.ledger_table.QMessageBox", _FakeMessageBox)

    item = LedgerItem()
    counts: list[int] = []
    item.on_counts_changed = lambda: counts.append(1)
    container = item.detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None

    txn = fetch_ledger_transactions()[0]
    txn_id = txn.transaction_id
    assert table.rowCount() == 9

    _delete_action(table, txn).trigger()

    with ledger_db.session_scope() as session:
        assert session.get(Transaction, txn_id) is None
    # The Jan block (main row + two sub-rows) is gone.
    assert table.rowCount() == 6
    assert counts, "the unbalanced badge should refresh"


def test_ledger_delete_cancel_keeps_transaction(ledger_db, qtbot, monkeypatch):
    class _FakeMessageBox:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(*args):
            return QMessageBox.StandardButton.No

        @staticmethod
        def warning(*args):
            raise AssertionError("no warning expected on cancel")

    monkeypatch.setattr("app.util.QMessageBox", _FakeMessageBox)
    monkeypatch.setattr("app.views.ledger_table.QMessageBox", _FakeMessageBox)

    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None

    txn = fetch_ledger_transactions()[0]
    txn_id = txn.transaction_id
    _delete_action(table, txn).trigger()

    with ledger_db.session_scope() as session:
        assert session.get(Transaction, txn_id) is not None
    assert table.rowCount() == 9


def test_ledger_delete_warns_on_failure(ledger_db, qtbot, monkeypatch):
    shown: list[str] = []

    class _FakeMessageBox:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(*args):
            return QMessageBox.StandardButton.Yes

        @staticmethod
        def warning(parent, title, text):
            shown.append(text)

    monkeypatch.setattr("app.util.QMessageBox", _FakeMessageBox)
    monkeypatch.setattr("app.views.ledger_table.QMessageBox", _FakeMessageBox)

    def fail(transaction_id):
        raise ValueError("refused")

    monkeypatch.setattr("app.views.ledger_table.delete_transaction", fail)

    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None

    table._delete_transaction(123)
    assert shown == ["refused"]


def test_ledger_table_is_single_selection(ledger_db, qtbot):
    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None
    assert (
        table.selectionMode()
        == QAbstractItemView.SelectionMode.SingleSelection
    )


def test_ledger_right_click_selects_transaction_main_row(
    ledger_db, qtbot, monkeypatch
):
    container = LedgerItem().detail()
    qtbot.addWidget(container)
    table = container.findChild(LedgerTable)
    assert table is not None

    class _FakeMenu:
        def exec(self, *args):
            pass

    monkeypatch.setattr(table, "_context_menu_for", lambda txn: _FakeMenu())

    # Row 1 is the first entry sub-row of the Jan transaction (main row 0).
    item = table.item(1, 0)
    assert item is not None
    rect = table.visualItemRect(item)
    table._show_context_menu(rect.center())

    selected = {index.row() for index in table.selectionModel().selectedRows()}
    assert selected == {0}