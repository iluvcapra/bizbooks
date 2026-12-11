from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core.database import Database, cleanup_unbalanced_transactions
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
            entries=[
                Entry(date=date(2026, 1, 15), amount=Decimal("-1200.00"),
                      account=cash),
                Entry(date=date(2026, 1, 15), amount=Decimal("1200.00"),
                      account=expense),
            ]
        )
        session.add(txn)
        session.flush()
        txn_id = txn.id

    with db.session_scope() as session:
        txn = session.get(Transaction, txn_id)
        assert txn is not None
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
            entries=[
                Entry(date=date(2026, 1, 15), amount=Decimal("-50.00"),
                      account=cash),
                Entry(date=date(2026, 1, 15), amount=Decimal("50.00"),
                      account=expense),
            ]
        )
        session.add(txn)
        session.flush()
        txn_id = txn.id
        session.delete(txn)

    with db.session_scope() as session:
        assert session.get(Transaction, txn_id) is None
        assert session.scalars(select(Entry)).all() == []


def test_entry_without_transaction_is_allowed(tmp_path):
    db = _make_db(tmp_path)
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        entry = Entry(date=date(2026, 1, 2), amount=Decimal("10.00"),
                      account=cash)
        session.add(entry)
        session.flush()
        entry_id = entry.id

    with db.session_scope() as session:
        entry = session.get(Entry, entry_id)
        assert entry is not None
        assert entry.transaction is None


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
            entries=[
                Entry(date=date(2026, 1, 15), amount=Decimal("-1200.00"),
                      account=cash),
                Entry(date=date(2026, 1, 15), amount=Decimal("1200.00"),
                      account=expense),
            ]
        ))

    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        assert cash.balance == Decimal("-1200.00")


def test_unbalanced_transaction_is_rejected(tmp_path):
    db = _make_db(tmp_path)
    with pytest.raises(IntegrityError), db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        session.add(Transaction(
            entries=[
                Entry(date=date(2026, 1, 15), amount=Decimal("-100.00"),
                      account=cash),
            ]
        ))
        session.flush()


def test_multi_entry_unbalanced_transaction_is_rejected(tmp_path):
    db = _make_db(tmp_path)
    with pytest.raises(IntegrityError), db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        expense = session.scalars(
            select(Account).where(Account.name == "Rent Expense")
        ).one()
        # -100 + 50 + 10 = -40, not zero.
        session.add(Transaction(
            entries=[
                Entry(date=date(2026, 1, 15), amount=Decimal("-100.00"),
                      account=cash),
                Entry(date=date(2026, 1, 15), amount=Decimal("50.00"),
                      account=expense),
                Entry(date=date(2026, 1, 15), amount=Decimal("10.00"),
                      account=cash),
            ]
        ))
        session.flush()


def test_making_existing_transaction_unbalanced_is_rejected(tmp_path):
    db = _make_db(tmp_path)
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        expense = session.scalars(
            select(Account).where(Account.name == "Rent Expense")
        ).one()
        session.add(Transaction(
            entries=[
                Entry(date=date(2026, 1, 15), amount=Decimal("-100.00"),
                      account=cash),
                Entry(date=date(2026, 1, 15), amount=Decimal("100.00"),
                      account=expense),
            ]
        ))

    with pytest.raises(IntegrityError), db.session_scope() as session:
        txn = session.scalars(select(Transaction)).one()
        txn.entries[0].amount = Decimal("-999.00")
        session.flush()


def test_cleanup_deletes_only_unbalanced_transactions(tmp_path):
    db = _make_db(tmp_path)
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        expense = session.scalars(
            select(Account).where(Account.name == "Rent Expense")
        ).one()
        # A balanced transaction that must survive the cleanup.
        session.add(Transaction(
            entries=[
                Entry(date=date(2026, 1, 15), amount=Decimal("-25.00"),
                      account=cash),
                Entry(date=date(2026, 1, 15), amount=Decimal("25.00"),
                      account=expense),
            ]
        ))
        # A transaction we will corrupt into an unbalanced state below.
        txn = Transaction(
            entries=[
                Entry(date=date(2026, 1, 15), amount=Decimal("-100.00"),
                      account=cash),
                Entry(date=date(2026, 1, 15), amount=Decimal("100.00"),
                      account=expense),
            ]
        )
        session.add(txn)
        session.flush()
        txn_id = txn.id
        entry_id = txn.entries[0].id

    # Corrupt the second transaction with raw SQL so it becomes
    # unbalanced, bypassing the ORM's balance check.
    with db.session_scope() as session:
        session.execute(
            text("UPDATE entries SET amount = :amount WHERE id = :id"),
            {"amount": 99900, "id": entry_id},
        )

    deleted = cleanup_unbalanced_transactions(db)
    assert deleted == 1

    with db.session_scope() as session:
        # The unbalanced transaction and its entries are gone.
        assert session.get(Transaction, txn_id) is None
        # The balanced transaction survives, with both entries intact.
        remaining = session.scalars(select(Transaction)).all()
        assert len(remaining) == 1
        assert remaining[0].id != txn_id
        assert len(remaining[0].entries) == 2


def test_cleanup_returns_zero_when_nothing_to_delete(tmp_path):
    db = _make_db(tmp_path)
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        expense = session.scalars(
            select(Account).where(Account.name == "Rent Expense")
        ).one()
        session.add(Transaction(
            entries=[
                Entry(date=date(2026, 1, 15), amount=Decimal("-25.00"),
                      account=cash),
                Entry(date=date(2026, 1, 15), amount=Decimal("25.00"),
                      account=expense),
            ]
        ))

    # Nothing unbalanced, so the count is zero and no dialog would show.
    assert cleanup_unbalanced_transactions(db) == 0

    with db.session_scope() as session:
        # The balanced transaction survives untouched.
        assert len(session.scalars(select(Transaction)).all()) == 1