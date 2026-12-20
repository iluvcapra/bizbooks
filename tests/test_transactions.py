from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.database import Database, initialize
from app.core.modify.transactions import (
    EntryUpdate,
    SplitLeg,
    add_counterpart_entry,
    add_split_entries,
    can_counter,
    create_transaction,
    delete_entries,
    delete_transaction,
    set_entry_status,
    update_transaction_entries,
)
from app.core.schema import Account, Attachment, Entry, Transaction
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


def test_add_counterpart_entry_across_sides(tmp_path):
    # A one-entry transaction in, exactly one new leg out.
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
    assert add_counterpart_entry(cash_txn_id, revenue_id) == Decimal(
        "5000.00"
    )
    # Balancing the loan credit with cash: the signed imbalance is -100,
    # so the debit-side account takes +100.
    assert add_counterpart_entry(loan_txn_id, cash_id) == Decimal("100.00")

    with db.session_scope() as session:
        cash_txn = session.get(Transaction, cash_txn_id)
        assert cash_txn is not None
        assert cash_txn.is_balanced is True
        legs = {e.account.name: e.amount for e in cash_txn.entries}
        assert legs == {
            "Cash": Decimal("5000.00"),
            "Sales Revenue": Decimal("5000.00"),
        }
        loan_txn = session.get(Transaction, loan_txn_id)
        assert loan_txn is not None
        assert loan_txn.is_balanced is True


def test_add_counterpart_entry_copies_name_and_memo(tmp_path):
    # The booked leg inherits the base entry's name and memo.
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
            date=date(2026, 1, 2),
            entries=[
                Entry(
                    amount=Decimal("500.00"),
                    account=cash,
                    name="Customer payment",
                    memo="Invoice 1042",
                )
            ],
        )
        session.add(txn)
        session.flush()
        txn_id, revenue_id = txn.id, revenue.id

    add_counterpart_entry(txn_id, revenue_id)

    with db.session_scope() as session:
        txn = session.get(Transaction, txn_id)
        assert txn is not None
        counterpart = next(
            e for e in txn.entries if e.account.name == "Sales Revenue"
        )
        assert counterpart.name == "Customer payment"
        assert counterpart.memo == "Invoice 1042"


def test_add_counterpart_entry_rejects_unknown_ids(tmp_path):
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
        add_counterpart_entry(999, cash_id)
    with pytest.raises(ValueError):
        add_counterpart_entry(txn_id, 999)


def test_add_counterpart_entry_requires_exactly_one_entry(tmp_path):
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
        # Two legs: a counterpart is already present.
        pair_txn = Transaction(
            date=date(2026, 1, 15),
            entries=[
                Entry(amount=Decimal("-50.00"), account=cash),
                Entry(amount=Decimal("50.00"), account=expense),
            ],
        )
        # No legs at all.
        empty_txn = Transaction(date=date(2026, 2, 1))
        session.add_all([pair_txn, empty_txn])
        session.flush()
        pair_id, empty_id = pair_txn.id, empty_txn.id
        cash_id = cash.id

    for txn_id in (pair_id, empty_id):
        with pytest.raises(ValueError):
            add_counterpart_entry(txn_id, cash_id)


def test_add_counterpart_entry_rejects_already_balanced(tmp_path):
    # A single zero entry is already balanced; there is nothing for a
    # new leg to cancel, so nothing is booked.
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[Account(name="Cash", side=AccountSide.DEBIT)],
    )
    with db.session_scope() as session:
        cash = session.scalars(select(Account)).one()
        txn = Transaction(
            date=date(2026, 1, 1),
            entries=[Entry(amount=Decimal("0.00"), account=cash)],
        )
        session.add(txn)
        session.flush()
        txn_id, cash_id = txn.id, cash.id

    with pytest.raises(ValueError):
        add_counterpart_entry(txn_id, cash_id)

    with db.session_scope() as session:
        txn = session.get(Transaction, txn_id)
        assert txn is not None
        assert len(txn.entries) == 1


def test_can_counter(tmp_path):
    # The precondition add_counterpart_entry checks, and the menu uses
    # to disable itself: one non-zero entry passes; everything else
    # fails.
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
        ok_txn = Transaction(
            date=date(2026, 1, 1),
            entries=[Entry(amount=Decimal("-50.00"), account=cash)],
        )
        zero_txn = Transaction(
            date=date(2026, 2, 1),
            entries=[Entry(amount=Decimal("0.00"), account=cash)],
        )
        pair_txn = Transaction(
            date=date(2026, 3, 1),
            entries=[
                Entry(amount=Decimal("-50.00"), account=cash),
                Entry(amount=Decimal("50.00"), account=expense),
            ],
        )
        empty_txn = Transaction(date=date(2026, 4, 1))
        session.add_all([ok_txn, zero_txn, pair_txn, empty_txn])
        session.flush()
        ids = {
            "ok": ok_txn.id,
            "zero": zero_txn.id,
            "pair": pair_txn.id,
            "empty": empty_txn.id,
        }

    assert can_counter(ids["ok"]) is True
    assert can_counter(ids["zero"]) is False
    assert can_counter(ids["pair"]) is False
    assert can_counter(ids["empty"]) is False
    assert can_counter(999) is False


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


def test_create_transaction_books_legs(tmp_path):
    # A brand-new transaction carrying both legs: the credit-side
    # revenue leg rides the debit-positive scale, so its stored sign
    # flips with the side.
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
        cash_id, revenue_id = cash.id, revenue.id

    txn_id = create_transaction(
        date(2026, 3, 1),
        [
            SplitLeg(account_id=cash_id, amount=Decimal("-89.99"), name="Coffee"),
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
        assert txn.date == date(2026, 3, 1)
        assert txn.is_balanced
        assert len(txn.entries) == 2
        cash_leg = session.scalars(
            select(Entry).where(Entry.account_id == cash_id)
        ).one()
        revenue_leg = session.scalars(
            select(Entry).where(Entry.account_id == revenue_id)
        ).one()
        # Debit-side account: the stored amount keeps its sign.
        assert cash_leg.amount == Decimal("-89.99")
        assert cash_leg.name == "Coffee"
        # Credit-side account: the ledger-scale +89.99 stores flipped.
        assert revenue_leg.amount == Decimal("-89.99")
        assert revenue_leg.name == "Office supplies"
        assert revenue_leg.reference == "RCP-0456"


def test_create_transaction_rejects_locked_account(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Rent Expense", side=AccountSide.DEBIT, locked=True),
        ],
    )
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        expense = session.scalars(
            select(Account).where(Account.name == "Rent Expense")
        ).one()
        cash_id, expense_id = cash.id, expense.id

    with pytest.raises(ValueError):
        create_transaction(
            date(2026, 3, 1),
            [
                SplitLeg(account_id=cash_id, amount=Decimal("10.00")),
                SplitLeg(account_id=expense_id, amount=Decimal("-10.00")),
            ],
        )

    # The whole creation rolls back: no transaction is left behind.
    with db.session_scope() as session:
        assert session.scalars(select(Transaction)).all() == []


def test_create_transaction_rejects_unknown_account(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[Account(name="Cash", side=AccountSide.DEBIT)],
    )
    with pytest.raises(ValueError):
        create_transaction(
            date(2026, 3, 1),
            [SplitLeg(account_id=999, amount=Decimal("10.00"))],
        )
    with db.session_scope() as session:
        assert session.scalars(select(Transaction)).all() == []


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
                account_id=cash.id,
                name="New name",
                memo=None,
                reference="RCP-2",
                amount=Decimal("25.50"),
            )
        ]
    )

    with db.session_scope() as session:
        entry = session.get(Entry, entry_id)
        assert entry
        assert entry.name == "New name"
        assert entry.memo is None
        assert entry.reference == "RCP-2"
        assert entry.amount == Decimal("25.50")


def test_update_transaction_entries_moves_account(tmp_path):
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
        revenue_id = session.scalars(
            select(Account).where(Account.name == "Sales Revenue")
        ).one().id
        txn = Transaction(
            date=date(2026, 1, 1),
            entries=[Entry(amount=Decimal("10.00"), account=cash)],
        )
        session.add(txn)
        session.flush()
        entry_id = txn.entries[0].id

    update_transaction_entries(
        [
            EntryUpdate(
                entry_id=entry_id,
                account_id=revenue_id,
                name="Old name",
                memo=None,
                reference=None,
                amount=Decimal("10.00"),
            )
        ]
    )

    with db.session_scope() as session:
        entry = session.get(Entry, entry_id)
        assert entry is not None
        assert entry.account.name == "Sales Revenue"
        assert entry.amount == Decimal("10.00")


def test_update_transaction_entries_rejects_unknown_account(tmp_path):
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
        entry_id = txn.entries[0].id

    with pytest.raises(ValueError):
        update_transaction_entries(
            [
                EntryUpdate(
                    entry_id=entry_id,
                    account_id=999,
                    name=None,
                    memo=None,
                    reference=None,
                    amount=Decimal("10.00"),
                )
            ]
        )

    # The rejected update left the entry on its original account.
    with db.session_scope() as session:
        entry = session.get(Entry, entry_id)
        assert entry is not None
        assert entry.account.name == "Cash"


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
                    account_id=1,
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

def test_delete_entries(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[Account(name="Cash", side=AccountSide.DEBIT)],
    )
    with db.session_scope() as session:
        cash = session.scalars(select(Account)).one()
        txn = Transaction(
            date=date(2026, 1, 15),
            entries=[
                Entry(amount=Decimal("10.00"), account=cash),
                Entry(amount=Decimal("-10.00"), account=cash),
            ],
        )
        session.add(txn)
        session.flush()
        txn_id = txn.id
        removed_id, kept_id = txn.entries[0].id, txn.entries[1].id

    delete_entries([removed_id])

    with db.session_scope() as session:
        txn = session.get(Transaction, txn_id)
        assert txn is not None
        assert [entry.id for entry in txn.entries] == [kept_id]

    with pytest.raises(ValueError):
        delete_entries([999])


def test_delete_entries_refuses_confirmed_and_rolls_back(tmp_path):
    # A confirmed entry blocks the whole delete: the mapper's guard
    # raises at flush, and the session rolls back — even an unset
    # entry in the same batch survives.
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[Account(name="Cash", side=AccountSide.DEBIT)],
    )
    with db.session_scope() as session:
        cash = session.scalars(select(Account)).one()
        txn = Transaction(
            date=date(2026, 1, 15),
            entries=[
                Entry(amount=Decimal("10.00"), account=cash),
                Entry(amount=Decimal("-10.00"), account=cash),
            ],
        )
        session.add(txn)
        session.flush()
        txn_id = txn.id
        unset_id, cleared_id = txn.entries[0].id, txn.entries[1].id

    set_entry_status(cleared_id, EntryStatus.CLEARED)

    with pytest.raises(ValueError):
        delete_entries([unset_id, cleared_id])

    with db.session_scope() as session:
        txn = session.get(Transaction, txn_id)
        assert txn is not None
        assert {entry.id for entry in txn.entries} == {unset_id, cleared_id}


def test_delete_transaction(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[Account(name="Cash", side=AccountSide.DEBIT)],
    )
    with db.session_scope() as session:
        cash = session.scalars(select(Account)).one()
        txn = Transaction(
            date=date(2026, 1, 15),
            entries=[
                Entry(amount=Decimal("10.00"), account=cash),
                Entry(amount=Decimal("-10.00"), account=cash),
            ],
        )
        session.add(txn)
        session.flush()
        txn_id = txn.id

    delete_transaction(txn_id)

    with db.session_scope() as session:
        assert session.get(Transaction, txn_id) is None
        # The entries cascade away with the transaction.
        assert session.scalars(select(Entry)).all() == []

    with pytest.raises(ValueError):
        delete_transaction(999)


def test_delete_entries_refuses_locked_account(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[Account(name="Cash", side=AccountSide.DEBIT, locked=True)],
    )
    with db.session_scope() as session:
        cash = session.scalars(select(Account)).one()
        txn = Transaction(
            date=date(2026, 1, 15),
            entries=[Entry(amount=Decimal("10.00"), account=cash)],
        )
        session.add(txn)
        session.flush()
        entry_id = txn.entries[0].id

    with pytest.raises(ValueError, match="locked"):
        delete_entries([entry_id])

    with db.session_scope() as session:
        assert session.get(Entry, entry_id) is not None


def test_delete_transaction_refuses_locked_account(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[Account(name="Cash", side=AccountSide.DEBIT, locked=True)],
    )
    with db.session_scope() as session:
        cash = session.scalars(select(Account)).one()
        txn = Transaction(
            date=date(2026, 1, 15),
            entries=[Entry(amount=Decimal("10.00"), account=cash)],
        )
        session.add(txn)
        session.flush()
        txn_id = txn.id

    with pytest.raises(ValueError, match="locked"):
        delete_transaction(txn_id)

    with db.session_scope() as session:
        assert session.get(Transaction, txn_id) is not None
        assert len(session.scalars(select(Entry)).all()) == 1


def test_delete_transaction_unlinks_attachments(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[Account(name="Cash", side=AccountSide.DEBIT)],
    )
    with db.session_scope() as session:
        cash = session.scalars(select(Account)).one()
        txn = Transaction(
            date=date(2026, 1, 15),
            entries=[Entry(amount=Decimal("10.00"), account=cash)],
        )
        session.add(txn)
        session.flush()
        txn_id = txn.id
        session.add(
            Attachment(
                title="receipt.pdf",
                content=b"%PDF-1.4 fake",
                mime_type="application/pdf",
                owner_id=txn_id,
                owner_type="Transaction",
            )
        )

    delete_transaction(txn_id)

    with db.session_scope() as session:
        attachment = session.scalars(select(Attachment)).one()
        assert attachment.title == "receipt.pdf"
        assert attachment.content == b"%PDF-1.4 fake"
        assert attachment.owner_id is None
        assert attachment.owner_type is None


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


# --- Locked accounts refuse new transactions ---


def test_add_counterpart_entry_rejects_locked_account(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(
                name="Sales Revenue",
                side=AccountSide.CREDIT,
                locked=True,
            ),
        ],
    )
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        revenue_id = session.scalars(
            select(Account).where(Account.name == "Sales Revenue")
        ).one().id
        txn = Transaction(
            date=date(2026, 1, 1),
            entries=[Entry(amount=Decimal("10.00"), account=cash)],
        )
        session.add(txn)
        session.flush()
        txn_id = txn.id

    with pytest.raises(ValueError):
        add_counterpart_entry(txn_id, revenue_id)

    # Nothing was booked on either account.
    with db.session_scope() as session:
        txn = session.get(Transaction, txn_id)
        assert len(txn.entries) == 1  # pyright: ignore[reportOptionalMemberAccess]


def test_add_split_entries_rejects_locked_account(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Rent Expense", side=AccountSide.DEBIT, locked=True),
        ],
    )
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        rent_id = session.scalars(
            select(Account).where(Account.name == "Rent Expense")
        ).one().id
        txn = Transaction(
            date=date(2026, 1, 1),
            entries=[Entry(amount=Decimal("10.00"), account=cash)],
        )
        session.add(txn)
        session.flush()
        txn_id = txn.id

    with pytest.raises(ValueError):
        add_split_entries(
            txn_id, [SplitLeg(account_id=rent_id, amount=Decimal("10.00"))]
        )

    # The whole batch rolls back: nothing landed on the unlocked account
    # either.
    with db.session_scope() as session:
        txn = session.get(Transaction, txn_id)
        assert len(txn.entries) == 1  # pyright: ignore[reportOptionalMemberAccess]


def test_update_transaction_entries_rejects_moving_onto_locked_account(
    tmp_path,
):
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(
                name="Sales Revenue",
                side=AccountSide.CREDIT,
                locked=True,
            ),
        ],
    )
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        revenue_id = session.scalars(
            select(Account).where(Account.name == "Sales Revenue")
        ).one().id
        txn = Transaction(
            date=date(2026, 1, 1),
            entries=[Entry(amount=Decimal("10.00"), account=cash, name="Old")],
        )
        session.add(txn)
        session.flush()
        entry_id = txn.entries[0].id

    with pytest.raises(ValueError):
        update_transaction_entries(
            [
                EntryUpdate(
                    entry_id=entry_id,
                    account_id=revenue_id,
                    name="New",
                    memo=None,
                    reference=None,
                    amount=Decimal("10.00"),
                )
            ]
        )

    # The entry stays on Cash, unwritten.
    with db.session_scope() as session:
        entry = session.get(Entry, entry_id)
        assert entry.account.name == "Cash"  # pyright: ignore[reportOptionalMemberAccess]
        assert entry.name == "Old"  # pyright: ignore[reportOptionalMemberAccess]


def test_update_transaction_entries_rewrites_entry_already_on_locked_account(
    tmp_path,
):
    # The lock only refuses new arrivals: an entry that already lives on
    # a locked account may still be edited in place.
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(
                name="Sales Revenue",
                side=AccountSide.CREDIT,
                locked=True,
            ),
        ],
    )
    with db.session_scope() as session:
        revenue = session.scalars(
            select(Account).where(Account.name == "Sales Revenue")
        ).one()
        txn = Transaction(
            date=date(2026, 1, 1),
            entries=[
                Entry(amount=Decimal("10.00"), account=revenue, name="Old")
            ],
        )
        session.add(txn)
        session.flush()
        entry_id = txn.entries[0].id

    update_transaction_entries(
        [
            EntryUpdate(
                entry_id=entry_id,
                account_id=revenue.id,
                name="New",
                memo=None,
                reference=None,
                amount=Decimal("10.00"),
            )
        ]
    )

    with db.session_scope() as session:
        entry = session.get(Entry, entry_id)
        assert entry.name == "New"  # pyright: ignore[reportOptionalMemberAccess]
        assert entry.account.name == "Sales Revenue"  # pyright: ignore[reportOptionalMemberAccess]
