from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.database import Database, initialize
from app.core.fetch import fetch_unbalanced_transactions
from app.core.mutate import (
    EntryUpdate,
    SplitLeg,
    add_balancing_entry,
    add_split_entries,
    update_transaction_entries,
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
        cash_entry_id = cash_txn.entries[0].id
        loan_entry_id = loan_txn.entries[0].id
        cash_id, revenue_id = cash.id, revenue.id

    # Balancing the cash debit with revenue: the credit-side account
    # takes the same positive amount (credits grow its balance).
    assert add_balancing_entry(cash_txn_id, revenue_id, cash_entry_id) == Decimal(
        "5000.00"
    )
    # Balancing the loan credit with cash: the signed imbalance is -100,
    # so the debit-side account takes +100.
    assert add_balancing_entry(loan_txn_id, cash_id, loan_entry_id) == Decimal(
        "100.00"
    )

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
        entry_id = txn.entries[0].id

    with pytest.raises(ValueError):
        add_balancing_entry(txn_id, 999, entry_id)
    with pytest.raises(ValueError):
        add_balancing_entry(999, cash_id, entry_id)
    # The keep entry must belong to the transaction.
    with pytest.raises(ValueError):
        add_balancing_entry(txn_id, cash_id, 999)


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
        cash_entry_id = cash_txn.entries[0].id
        loan_entry_id = loan_txn.entries[0].id
        cash_id, revenue_id = cash.id, revenue.id

    add_balancing_entry(
        cash_txn_id,
        revenue_id,
        cash_entry_id,
        name="Owner investment",
        source_account_name="Cash",
    )
    add_balancing_entry(
        loan_txn_id,
        cash_id,
        loan_entry_id,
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


def test_add_balancing_entry_replaces_leg_when_balanced(tmp_path):
    # Re-balancing an already-balanced transaction replaces the old
    # counterpart leg instead of stacking a zero leg: every entry except
    # the kept one is removed, and the new leg balances the kept entry.
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Sales Revenue", side=AccountSide.CREDIT),
            Account(name="Expenses", side=AccountSide.DEBIT),
        ],
    )
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        revenue = session.scalars(
            select(Account).where(Account.name == "Sales Revenue")
        ).one()
        expenses = session.scalars(
            select(Account).where(Account.name == "Expenses")
        ).one()
        # Balanced: a revenue credit of 500 against a cash debit of 500.
        revenue_entry = Entry(
            amount=Decimal("500.00"), account=revenue, name="Consulting"
        )
        txn = Transaction(
            date=date(2026, 1, 1),
            entries=[
                revenue_entry,
                Entry(amount=Decimal("500.00"), account=cash, name="Consulting"),
            ],
        )
        session.add(txn)
        session.flush()
        txn_id = txn.id
        expenses_id = expenses.id
        keep_id = revenue_entry.id

    # Re-balance against Expenses, keeping the revenue entry.
    amount = add_balancing_entry(
        txn_id,
        expenses_id,
        keep_id,
        name="Consulting",
        source_account_name="Sales Revenue",
    )
    # The kept revenue entry contributes -500, so the Expenses leg is +500.
    assert amount == Decimal("500.00")

    with db.session_scope() as session:
        txn = session.get(Transaction, txn_id)
        assert txn is not None
        assert txn.is_balanced is True
        # The cash leg is gone; the revenue entry and a new Expenses leg remain.
        assert len(txn.entries) == 2
        legs = {e.account.name: e.amount for e in txn.entries}
        assert legs == {
            "Sales Revenue": Decimal("500.00"),
            "Expenses": Decimal("500.00"),
        }


@pytest.mark.parametrize(
    "status", [EntryStatus.CLEARED, EntryStatus.RECONCILED]
)
def test_add_balancing_entry_moves_cleared_leg_to_new_transaction(
    tmp_path, status
):
    # A cleared or reconciled leg is a confirmed bank record, so
    # re-balancing must not delete it. It is moved to its own new
    # transaction with the same date instead.
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Sales Revenue", side=AccountSide.CREDIT),
            Account(name="Expenses", side=AccountSide.DEBIT),
        ],
    )
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        revenue = session.scalars(
            select(Account).where(Account.name == "Sales Revenue")
        ).one()
        expenses = session.scalars(
            select(Account).where(Account.name == "Expenses")
        ).one()
        # Balanced: a cash debit of 500 (kept) against a revenue credit
        # of 500 (cleared/reconciled, so it must be preserved).
        cash_entry = Entry(
            amount=Decimal("500.00"), account=cash, name="Consulting"
        )
        revenue_entry = Entry(
            amount=Decimal("500.00"),
            account=revenue,
            name="Consulting",
            status=status,
        )
        txn = Transaction(
            date=date(2026, 1, 1),
            entries=[cash_entry, revenue_entry],
        )
        session.add(txn)
        session.flush()
        txn_id = txn.id
        expenses_id = expenses.id
        keep_id = cash_entry.id
        moved_id = revenue_entry.id

    amount = add_balancing_entry(txn_id, expenses_id, keep_id, name="Consulting")
    # The kept cash entry contributes +500, so the Expenses leg is -500.
    assert amount == Decimal("-500.00")

    with db.session_scope() as session:
        # The original transaction keeps the cash entry and a new
        # Expenses leg, and stays balanced.
        txn = session.get(Transaction, txn_id)
        assert txn is not None
        assert txn.is_balanced is True
        assert len(txn.entries) == 2
        assert {e.account.name for e in txn.entries} == {"Cash", "Expenses"}

        # The preserved leg still exists, now alone in a new transaction
        # with the same date.
        moved = session.get(Entry, moved_id)
        assert moved is not None
        assert moved.status == status
        new_txn = session.get(Transaction, moved.transaction_id)
        assert new_txn is not None
        assert new_txn.id != txn_id
        assert new_txn.date == date(2026, 1, 1)
        assert [e.id for e in new_txn.entries] == [moved_id]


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


def test_update_transaction_entries_rewrites_fields(tmp_path):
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
        txn = Transaction(
            date=date(2026, 1, 1),
            entries=[
                Entry(
                    amount=Decimal("10.00"),
                    account=cash,
                    name="Old name",
                    memo="Old memo",
                    reference="RCP-1",
                )
            ],
        )
        session.add(txn)
        session.flush()
        entry_id = txn.entries[0].id

    update_transaction_entries(
        [
            EntryUpdate(
                entry_id=entry_id,
                name="New name",
                memo=None,
                reference="RCP-2",
                amount=Decimal("25.50"),
            )
        ]
    )

    with db.session_scope() as session:
        entry = session.get(Entry, entry_id)
        assert entry.name == "New name"
        assert entry.memo is None
        assert entry.reference == "RCP-2"
        assert entry.amount == Decimal("25.50")


def test_update_transaction_entries_rejects_unknown_id(tmp_path):
    initialize(
        tmp_path / "test.books",
        seed_roots=[Account(name="Cash", side=AccountSide.DEBIT)],
    )
    with pytest.raises(ValueError):
        update_transaction_entries(
            [
                EntryUpdate(
                    entry_id=999,
                    name=None,
                    memo=None,
                    reference=None,
                    amount=Decimal(0),
                )
            ]
        )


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

def test_deleting_confirmed_entry_is_blocked(tmp_path):
    # Cleared and reconciled entries are confirmed bank records: the
    # mapper refuses to delete them, and the failed delete leaves the
    # entry in place.
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[Account(name="Cash", side=AccountSide.DEBIT)],
    )
    with db.session_scope() as session:
        cash = session.scalars(select(Account).where(Account.name == "Cash")).one()
        txn = Transaction(
            date=date(2026, 1, 1),
            entries=[
                Entry(
                    amount=Decimal("10.00"),
                    account=cash,
                    status=EntryStatus.CLEARED,
                ),
                Entry(amount=Decimal("-10.00"), account=cash),
            ],
        )
        session.add(txn)
        session.flush()
        cleared_id, unset_id = txn.entries[0].id, txn.entries[1].id

    with pytest.raises(ValueError), db.session_scope() as session:
        session.delete(session.get(Entry, cleared_id))

    with db.session_scope() as session:
        assert session.get(Entry, cleared_id) is not None

    # An unset entry deletes fine.
    with db.session_scope() as session:
        session.delete(session.get(Entry, unset_id))
    with db.session_scope() as session:
        assert session.get(Entry, unset_id) is None


def test_deleting_transaction_with_confirmed_entry_is_blocked(tmp_path):
    # The delete-orphan cascade is a deletion too: a transaction
    # carrying a confirmed entry cannot be removed.
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[Account(name="Cash", side=AccountSide.DEBIT)],
    )
    with db.session_scope() as session:
        cash = session.scalars(select(Account).where(Account.name == "Cash")).one()
        txn = Transaction(
            date=date(2026, 1, 1),
            entries=[
                Entry(
                    amount=Decimal("10.00"),
                    account=cash,
                    status=EntryStatus.RECONCILED,
                )
            ],
        )
        session.add(txn)
        session.flush()
        txn_id = txn.id

    with pytest.raises(ValueError), db.session_scope() as session:
        session.delete(session.get(Transaction, txn_id))

    with db.session_scope() as session:
        assert session.get(Transaction, txn_id) is not None
