from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import NamedTuple

from sqlalchemy import select

from app.core.database import session_scope
from app.core.fetch.accounts import fetch_account_full_names
from app.core.schema import Account, Attachment, Entry, Transaction
from app.core.types import AccountSide, EntryStatus


class DaybookRow(NamedTuple):
    """One entry belonging to an unbalanced transaction, as plain display
    values."""

    transaction_id: int
    entry_id: int
    date: date
    account_name: str
    account_full_name: str
    side: AccountSide
    name: str | None
    memo: str | None
    reference: str | None
    fitid: str | None
    status: EntryStatus
    amount: Decimal


def fetch_unbalanced_transactions() -> list[DaybookRow]:
    """All entries belonging to unbalanced transactions, oldest first.

    Every entry belongs to a transaction; the ones whose transaction is
    not yet balanced (per Transaction.is_balanced) are the daybook's raw
    material, awaiting counterpart entries. Each row carries the id of
    its transaction plus its account's name and side, so the view can
    act on the transaction, show where the entry came from, and
    interpret its amount's sign.
    """
    # The balance check rides on a transaction-id subquery: putting
    # ~Transaction.is_balanced directly in the WHERE below would collide
    # with auto-correlation, since this query also selects from entries.
    unbalanced_ids = (
        select(Transaction.id).where(~Transaction.is_balanced).scalar_subquery()
    )
    query = (
        select(
            Transaction.id,
            Entry.id,
            Transaction.date,
            Account.name,
            Entry.account_id,
            Account.side,
            Entry.name,
            Entry.memo,
            Entry.reference,
            Entry.fitid,
            Entry.status,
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
            transaction_id=txn_id,
            entry_id=entry_id,
            date=d,
            account_name=acct,
            account_full_name=full_names.get(acct_id, acct),
            side=side,
            name=n,
            memo=m,
            reference=r,
            fitid=f,
            status=EntryStatus(s),
            amount=a,
        )
        for txn_id, entry_id, d, acct, acct_id, side, n, m, r, f, s, a in rows
    ]


def fetch_transaction_ids_with_attachments() -> set[int]:
    """The ids of transactions that have at least one attachment.

    Attachments use a generic owner reference, so this selects the distinct
    owner ids among rows owned by a Transaction.
    """
    with session_scope() as session:
        rows = session.execute(
            select(Attachment.owner_id)
            .where(Attachment.owner_type == "Transaction")
            .distinct()
        ).all()
    return {owner_id for (owner_id,) in rows}