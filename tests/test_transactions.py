from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.database import Database, initialize
from app.core.fetch import fetch_unbalanced_transactions
from app.core.schema import Account, Entry, Transaction
from app.core.types import AccountSide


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