from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.database import Database, initialize
from app.core.fetch import fetch_unbalanced_transactions
from app.core.mutate import (
    SplitLeg,
    add_balancing_entry,
    add_split_entries,
)
from app.core.schema import Account, Entry, Transaction
from app.core.types import AccountSide, EntryStatus


def _make_db(tmp_path) -> Database:
    return Database.create(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Rent Expense", side=AccountSide.DEBIT),
        ],
    )


def test_transaction_with_entries_persists(tmp_path):
    db = _make_db(tmp_path)
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        expense = session.scalars(
            select(Account).where(Account.name == "Rent Expense")
        ).one()
        txn = Transaction(
            date=date(2026, 1, 15),
            entries=[
                Entry(amount=Decimal("-1200.00"), account=cash),
                Entry(amount=Decimal("1200.00"), account=expense),
            ],
        )
        session.add(txn)
        session.flush()
        txn_id = txn.id

    with db.session_scope() as session:
        txn = session.get(Transaction, txn_id)
        assert txn is not None
        assert txn.date == date(2026, 1, 15)
        assert len(txn.entries) == 2
        for entry in txn.entries:
            assert entry.transaction is txn


def test_deleting_transaction_deletes_its_entries(tmp_path):
    db = _make_db(tmp_path)
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        expense = session.scalars(
            select(Account).where(Account.name == "Rent Expense")
        ).one()
        txn = Transaction(
            date=date(2026, 1, 15),
            entries=[
                Entry(amount=Decimal("-50.00"), account=cash),
                Entry(amount=Decimal("50.00"), account=expense),
            ],
        )
        session.add(txn)
        session.flush()
        txn_id = txn.id
        session.delete(txn)

    with db.session_scope() as session:
        assert session.get(Transaction, txn_id) is None
        assert session.scalars(select(Entry)).all() == []


def test_entry_requires_a_transaction(tmp_path):
    # Every entry belongs to a transaction; the foreign key is NOT NULL.
    db = _make_db(tmp_path)
    with pytest.raises(IntegrityError), db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        session.add(Entry(amount=Decimal("10.00"), account=cash))
        session.flush()


def test_unbalanced_transaction_is_allowed(tmp_path):
    # Balance validation has been removed: a transaction whose entries
    # do not sum to zero persists, and becomes daybook material.
    db = _make_db(tmp_path)
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        session.add(Transaction(
            date=date(2026, 1, 15),
            entries=[
                Entry(amount=Decimal("-100.00"), account=cash),
            ],
        ))

    with db.session_scope() as session:
        txn = session.scalars(select(Transaction)).one()
        assert len(txn.entries) == 1


def test_is_balanced(tmp_path):
    db = _make_db(tmp_path)
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        expense = session.scalars(
            select(Account).where(Account.name == "Rent Expense")
        ).one()
        balanced = Transaction(
            date=date(2026, 1, 15),
            entries=[
                Entry(amount=Decimal("-1200.00"), account=cash),
                Entry(amount=Decimal("1200.00"), account=expense),
            ],
        )
        unbalanced = Transaction(
            date=date(2026, 2, 1),
            entries=[Entry(amount=Decimal("-89.99"), account=cash)],
        )
        session.add_all([balanced, unbalanced])
        session.flush()
        balanced_id, unbalanced_id = balanced.id, unbalanced.id

    with db.session_scope() as session:
        # Python side of the hybrid.
        txns = {txn.id: txn for txn in session.scalars(select(Transaction))}
        assert txns[balanced_id].is_balanced is True
        assert txns[unbalanced_id].is_balanced is False

        # SQL side of the hybrid, usable in queries.
        balanced_ids = set(
            session.scalars(
                select(Transaction.id).where(Transaction.is_balanced)
            )
        )
        assert balanced_ids == {balanced_id}


def test_is_balanced_spans_account_sides(tmp_path):
    # amount is signed relative to each account's natural balance, so a
    # debit on a debit-side account and a credit on a credit-side account
    # carry the same positive amount: Cash +100 balances Loan Payable
    # +100 even though the raw amounts do not cancel.
    db = Database.create(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Loan Payable", side=AccountSide.CREDIT),
        ],
    )
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        loan = session.scalars(
            select(Account).where(Account.name == "Loan Payable")
        ).one()
        balanced = Transaction(
            date=date(2026, 1, 15),
            entries=[
                Entry(amount=Decimal("100.00"), account=cash),
                Entry(amount=Decimal("100.00"), account=loan),
            ],
        )
        unbalanced = Transaction(
            date=date(2026, 2, 1),
            entries=[
                Entry(amount=Decimal("100.00"), account=cash),
                Entry(amount=Decimal("50.00"), account=loan),
            ],
        )
        session.add_all([balanced, unbalanced])
        session.flush()
        balanced_id, unbalanced_id = balanced.id, unbalanced.id

    with db.session_scope() as session:
        txns = {txn.id: txn for txn in session.scalars(select(Transaction))}
        assert txns[balanced_id].is_balanced is True
        assert txns[unbalanced_id].is_balanced is False

        balanced_ids = set(
            session.scalars(
                select(Transaction.id).where(Transaction.is_balanced)
            )
        )
        assert balanced_ids == {balanced_id}


def test_account_balance_ignores_transaction_grouping(tmp_path):
    db = _make_db(tmp_path)
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        expense = session.scalars(
            select(Account).where(Account.name == "Rent Expense")
        ).one()
        session.add(Transaction(
            date=date(2026, 1, 15),
            entries=[
                Entry(amount=Decimal("-1200.00"), account=cash),
                Entry(amount=Decimal("1200.00"), account=expense),
            ],
        ))

    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        assert cash.balance == Decimal("-1200.00")


def test_fetch_unbalanced_entries_finds_only_unbalanced(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Rent Expense", side=AccountSide.DEBIT),
        ],
    )
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        expense = session.scalars(
            select(Account).where(Account.name == "Rent Expense")
        ).one()
        # Balanced: hidden from the daybook.
        session.add(Transaction(
            date=date(2026, 1, 15),
            entries=[
                Entry(amount=Decimal("-1200.00"), account=cash),
                Entry(amount=Decimal("1200.00"), account=expense),
            ],
        ))
        # Unbalanced: its entry appears in the daybook.
        session.add(Transaction(
            date=date(2026, 2, 1),
            entries=[
                Entry(amount=Decimal("-89.99"), account=cash),
            ],
        ))

    rows = fetch_unbalanced_transactions()
    assert [(row.date, row.amount) for row in rows] == [
        (date(2026, 2, 1), Decimal("-89.99"))
    ]
    assert rows[0].account_name == "Cash"


def test_add_balancing_entry_across_sides(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Sales Revenue", side=AccountSide.CREDIT),
            Account(name="Loan Payable", side=AccountSide.CREDIT),
        ],
    )
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        revenue = session.scalars(
            select(Account).where(Account.name == "Sales Revenue")
        ).one()
        loan = session.scalars(
            select(Account).where(Account.name == "Loan Payable")
        ).one()
        # A lone cash debit waiting for a credit leg...
        cash_txn = Transaction(
            date=date(2026, 1, 2),
            entries=[Entry(amount=Decimal("5000.00"), account=cash)],
        )
        # ...and a lone loan credit waiting for a debit leg.
        loan_txn = Transaction(
            date=date(2026, 2, 1),
            entries=[Entry(amount=Decimal("100.00"), account=loan)],
        )
        session.add_all([cash_txn, loan_txn])
        session.flush()
        cash_txn_id, loan_txn_id = cash_txn.id, loan_txn.id
        cash_id, revenue_id = cash.id, revenue.id

    # Balancing the cash debit with revenue: the credit-side account
    # takes the same positive amount (credits grow its balance).
    assert add_balancing_entry(cash_txn_id, revenue_id) == Decimal("5000.00")
    # Balancing the loan credit with cash: the signed imbalance is -100,
    # so the debit-side account takes +100.
    assert add_balancing_entry(loan_txn_id, cash_id) == Decimal("100.00")

    with db.session_scope() as session:
        cash_txn = session.get(Transaction, cash_txn_id)
        assert cash_txn is not None
        assert cash_txn.is_balanced is True
        legs = {e.account.name: e.amount for e in cash_txn.entries}
        assert legs == {
            "Cash": Decimal("5000.00"),
            "Sales Revenue": Decimal("5000.00"),
        }
        revenue_leg = next(
            e for e in cash_txn.entries if e.account.name == "Sales Revenue"
        )
        # Without a source account name, no memo is written.
        assert revenue_leg.memo is None
        loan_txn = session.get(Transaction, loan_txn_id)
        assert loan_txn is not None
        assert loan_txn.is_balanced is True

    # Balanced transactions leave the daybook entirely.
    assert fetch_unbalanced_transactions() == []


def test_add_balancing_entry_rejects_unknown_ids(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[Account(name="Cash", side=AccountSide.DEBIT)],
    )
    with db.session_scope() as session:
        cash = session.scalars(select(Account)).one()
        txn = Transaction(
            date=date(2026, 1, 1),
            entries=[Entry(amount=Decimal("10.00"), account=cash)],
        )
        session.add(txn)
        session.flush()
        txn_id, cash_id = txn.id, cash.id

    with pytest.raises(ValueError):
        add_balancing_entry(txn_id, 999)
    with pytest.raises(ValueError):
        add_balancing_entry(999, cash_id)


def test_add_balancing_entry_copies_name_and_writes_memo(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Sales Revenue", side=AccountSide.CREDIT),
            Account(name="Loan Payable", side=AccountSide.CREDIT),
        ],
    )
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        revenue = session.scalars(
            select(Account).where(Account.name == "Sales Revenue")
        ).one()
        loan = session.scalars(
            select(Account).where(Account.name == "Loan Payable")
        ).one()
        # Net-debit transaction: its balancing leg will be a credit.
        cash_txn = Transaction(
            date=date(2026, 1, 2),
            entries=[
                Entry(
                    amount=Decimal("5000.00"),
                    name="Owner investment",
                    account=cash,
                )
            ],
        )
        # Net-credit transaction: its balancing leg will be a debit.
        loan_txn = Transaction(
            date=date(2026, 2, 1),
            entries=[
                Entry(
                    amount=Decimal("100.00"),
                    name="Loan draw",
                    account=loan,
                )
            ],
        )
        session.add_all([cash_txn, loan_txn])
        session.flush()
        cash_txn_id, loan_txn_id = cash_txn.id, loan_txn.id
        cash_id, revenue_id = cash.id, revenue.id

    add_balancing_entry(
        cash_txn_id,
        revenue_id,
        name="Owner investment",
        source_account_name="Cash",
    )
    add_balancing_entry(
        loan_txn_id,
        cash_id,
        name="Loan draw",
        source_account_name="Loan Payable",
    )

    with db.session_scope() as session:
        cash_txn = session.get(Transaction, cash_txn_id)
        assert cash_txn is not None
        legs = {e.account.name: e for e in cash_txn.entries}
        assert legs["Sales Revenue"].name == "Owner investment"
        # Credit leg -> "To" the account being balanced against (Cash),
        # not the account receiving the new leg (Sales Revenue).
        assert legs["Sales Revenue"].memo == "From Cash"

        loan_txn = session.get(Transaction, loan_txn_id)
        assert loan_txn is not None
        legs = {e.account.name: e for e in loan_txn.entries}
        assert legs["Cash"].name == "Loan draw"
        # Debit leg -> "From" the account being balanced against.
        assert legs["Cash"].memo == "To Loan Payable"


def test_add_split_entries_books_legs_with_side_signs(tmp_path):
    # A cash debit awaiting a credit leg; the posted revenue leg rides
    # the debit-positive scale, so its stored sign flips with the side.
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Sales Revenue", side=AccountSide.CREDIT),
        ],
    )
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        revenue = session.scalars(
            select(Account).where(Account.name == "Sales Revenue")
        ).one()
        txn = Transaction(
            date=date(2026, 2, 1),
            entries=[Entry(amount=Decimal("-89.99"), account=cash)],
        )
        session.add(txn)
        session.flush()
        revenue_id, txn_id = revenue.id, txn.id

    add_split_entries(
        txn_id,
        [
            SplitLeg(
                account_id=revenue_id,
                amount=Decimal("89.99"),
                name="Office supplies",
                reference="RCP-0456",
            ),
        ],
    )

    with db.session_scope() as session:
        txn = session.get(Transaction, txn_id)
        assert txn is not None
        assert txn.is_balanced
        leg = session.scalars(
            select(Entry).where(Entry.account_id == revenue_id)
        ).one()
        # Credit-side account: the ledger-scale +89.99 stores flipped.
        assert leg.amount == Decimal("-89.99")
        assert leg.name == "Office supplies"
        assert leg.reference == "RCP-0456"
        assert leg.status == EntryStatus.UNSET
        # The balanced transaction leaves the daybook.
        remaining = fetch_unbalanced_transactions()
        assert [row.entry_id for row in remaining] == []


def test_add_split_entries_keeps_debit_side_signs(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Rent Expense", side=AccountSide.DEBIT),
        ],
    )
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        expense = session.scalars(
            select(Account).where(Account.name == "Rent Expense")
        ).one()
        txn = Transaction(
            date=date(2026, 1, 15),
            entries=[Entry(amount=Decimal("-1200.00"), account=cash)],
        )
        session.add(txn)
        session.flush()
        expense_id, txn_id = expense.id, txn.id

    add_split_entries(
        txn_id,
        [SplitLeg(account_id=expense_id, amount=Decimal("1200.00"))],
    )

    with db.session_scope() as session:
        leg = session.scalars(
            select(Entry).where(Entry.account_id == expense_id)
        ).one()
        # Debit-side account: the stored amount keeps its sign.
        assert leg.amount == Decimal("1200.00")
        txn = session.get(Transaction, txn_id)
        assert txn is not None
        assert txn.is_balanced


def test_add_split_entries_rejects_unknown_ids(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[Account(name="Cash", side=AccountSide.DEBIT)],
    )
    with db.session_scope() as session:
        cash = session.scalars(select(Account)).one()
        txn = Transaction(
            date=date(2026, 1, 1),
            entries=[Entry(amount=Decimal("10.00"), account=cash)],
        )
        session.add(txn)
        session.flush()
        cash_id, txn_id = cash.id, txn.id

    with pytest.raises(ValueError):
        add_split_entries(txn_id, [SplitLeg(account_id=999, amount=Decimal(1))])
    with pytest.raises(ValueError):
        add_split_entries(999, [SplitLeg(account_id=cash_id, amount=Decimal(1))])

    # Nothing was booked.
    with db.session_scope() as session:
        assert len(session.scalars(select(Entry)).all()) == 1