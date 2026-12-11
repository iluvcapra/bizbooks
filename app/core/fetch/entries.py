from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import NamedTuple

from sqlalchemy import func, select

from app.core.database import session_scope
from app.core.fetch.accounts import fetch_account_full_names
from app.core.schema import Account, Entry, Transaction
from app.core.types import Cents


class EntryRow(NamedTuple):
    """One entry as plain display values, safe outside a session."""

    date: date
    name: str | None
    memo: str | None
    reference: str | None
    amount: Decimal
    balance: Decimal  # running balance as of this entry, over full history


def fetch_entries(
    account_id: int,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[EntryRow]:
    """Entries for one account within the date range, oldest first.

    The running balance is computed in SQL with a window function over
    the account's full history; the date range then brackets which of
    those rows are visible. Each row therefore carries the balance as of
    its own date, including entries hidden by the filter. Dates come from
    each entry's transaction.
    """
    windowed = (
        select(
            Transaction.date,
            Entry.id,
            Entry.name,
            Entry.memo,
            Entry.reference,
            Entry.amount,
            func.sum(Entry.amount)
            .over(order_by=[Transaction.date, Entry.id])
            .cast(Cents())
            .label("running_balance"),
        )
        .join(Transaction, Entry.transaction_id == Transaction.id)
        .where(Entry.account_id == account_id)
        .subquery()
    )
    query = select(
        windowed.c.date,
        windowed.c.name,
        windowed.c.memo,
        windowed.c.reference,
        windowed.c.amount,
        windowed.c.running_balance,
    )
    if start_date is not None:
        query = query.where(windowed.c.date >= start_date)
    if end_date is not None:
        query = query.where(windowed.c.date <= end_date)
    with session_scope() as session:
        rows = session.execute(
            query.order_by(windowed.c.date, windowed.c.id)
        ).all()
    return [
        EntryRow(date=d, name=n, memo=m, reference=r, amount=a, balance=b)
        for d, n, m, r, a, b in rows
    ]


class DaybookRow(NamedTuple):
    """One entry belonging to an unbalanced transaction, as plain display
    values."""

    date: date
    account_name: str
    account_full_name: str
    name: str | None
    memo: str | None
    reference: str | None
    amount: Decimal


def fetch_unbalanced_transactions() -> list[DaybookRow]:
    """All entries belonging to unbalanced transactions, oldest first.

    Every entry belongs to a transaction; the ones whose transaction is
    not yet balanced (per Transaction.is_balanced) are the daybook's raw
    material, awaiting counterpart entries. Each row carries its
    account's name so the view can show where the entry came from.
    """
    # The balance check rides on a transaction-id subquery: putting
    # ~Transaction.is_balanced directly in the WHERE below would collide
    # with auto-correlation, since this query also selects from entries.
    unbalanced_ids = (
        select(Transaction.id).where(~Transaction.is_balanced).scalar_subquery()
    )
    query = (
        select(
            Transaction.date,
            Account.name,
            Entry.account_id,
            Entry.name,
            Entry.memo,
            Entry.reference,
            Entry.amount,
        )
        .join(Transaction, Entry.transaction_id == Transaction.id)
        .join(Account, Entry.account_id == Account.id)
        .where(Entry.transaction_id.in_(unbalanced_ids))
        .order_by(Transaction.date, Entry.id)
    )
    with session_scope() as session:
        rows = session.execute(query).all()
    full_names = fetch_account_full_names()
    return [
        DaybookRow(
            date=d,
            account_name=acct,
            account_full_name=full_names.get(acct_id, acct),
            name=n,
            memo=m,
            reference=r,
            amount=a,
        )
        for d, acct, acct_id, n, m, r, a in rows
    ]