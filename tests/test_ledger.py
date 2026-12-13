# pyright: reportOptionalMemberAccess=false

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtCore import Qt
from sqlalchemy import select

from app.core.database import initialize
from app.core.fetch import fetch_balanced_transactions
from app.core.schema import Account, Entry, Transaction
from app.core.types import AccountSide
from app.sections.ledger import LedgerItem
from app.views.ledger_table import LedgerTable


@pytest.fixture
def ledger_db(tmp_path):
    """A default database with two balanced and one unbalanced transaction.

    The ledger shows the two balanced transactions, oldest first: the
    Jan 15 rent payment (two legs), then the Feb 10 split deposit
    (three legs). The Mar 1 lone debit stays in the daybook.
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


def test_fetch_balanced_transactions(ledger_db):
    """Only balanced transactions appear, oldest first, grouped by legs."""
    transactions = fetch_balanced_transactions()
    assert [txn.date for txn in transactions] == [
        date(2026, 1, 15),
        date(2026, 2, 10),
    ]
    assert [len(txn.entries) for txn in transactions] == [2, 3]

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


def test_ledger_detail_rows(ledger_db, qtbot):
    """Each transaction is a main row by date, with one sub-row per entry."""
    container = LedgerItem().detail()
    qtbot.addWidget(container)

    table = container.findChild(LedgerTable)
    assert table is not None
    # Two transactions: (1 main + 2 sub) + (1 main + 3 sub) rows.
    assert table.rowCount() == 7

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


def test_ledger_sub_rows_are_not_selectable(ledger_db, qtbot):
    """Clicks never select a sub-row; only the transaction's main row."""
    container = LedgerItem().detail()
    qtbot.addWidget(container)

    table = container.findChild(LedgerTable)
    assert table is not None

    # Walk the blocks: each transaction is a main row followed by one
    # sub-row per entry.
    row = 0
    for txn in fetch_balanced_transactions():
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