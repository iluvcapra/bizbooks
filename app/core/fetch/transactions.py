from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import NamedTuple

from sqlalchemy import select

from app.core.database import session_scope
from app.core.fetch.accounts import fetch_account_full_names
from app.core.schema import Account, Entry, Transaction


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