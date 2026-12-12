from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import NamedTuple

from sqlalchemy import func, select

from app.core.database import session_scope
from app.core.schema import Entry, Transaction
from app.core.types import Cents


class EntryRow(NamedTuple):
    """One entry as plain display values, safe outside a session."""

    entry_id: int
    transaction_id: int
    date: date
    name: str | None
    memo: str | None
    reference: str | None
    fitid: str | None
    status: str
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
    its own date, including entries hidden by the filter. Dates and
    transaction ids come from each entry's transaction.
    """
    windowed = (
        select(
            Transaction.id.label("transaction_id"),
            Transaction.date,
            Entry.id,
            Entry.name,
            Entry.memo,
            Entry.reference,
            Entry.fitid,
            Entry.status,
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
        windowed.c.id,
        windowed.c.transaction_id,
        windowed.c.date,
        windowed.c.name,
        windowed.c.memo,
        windowed.c.reference,
        windowed.c.fitid,
        windowed.c.status,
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
        EntryRow(
            entry_id=eid,
            transaction_id=tid,
            date=d,
            name=n,
            memo=m,
            reference=r,
            fitid=f,
            status=s,
            amount=a,
            balance=b,
        )
        for eid, tid, d, n, m, r, f, s, a, b in rows
    ]