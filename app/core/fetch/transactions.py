from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import NamedTuple

from sqlalchemy import select

from app.core.database import session_scope
from app.core.fetch.accounts import fetch_account_full_names
from app.core.schema import Account, Attachment, Entry, Transaction
from app.core.types import AccountSide, Amount, EntryStatus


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
    amount: Amount


def _entry_query():
    """The entry-row select, joined to its transaction and account."""
    return (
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
    )


def _entry_rows(
    rows: Sequence[
        tuple[
            int,  # transaction id
            int,  # entry id
            date,
            str,  # account name
            int,  # account id
            AccountSide,
            str | None,  # entry name
            str | None,  # memo
            str | None,  # reference
            str | None,  # fitid
            str,  # status
            Amount,
        ]
    ],
) -> list[DaybookRow]:
    """Map fetched entry rows to DaybookRow display values."""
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


def fetch_unbalanced_transactions() -> list[DaybookRow]:
    """All entries belonging to unbalanced transactions, oldest first.

    Every entry belongs to a transaction; the ones whose transaction is
    not yet balanced (per Transaction.is_balanced) are awaiting
    counterpart entries. Each row carries the id of its transaction
    plus its account's name and side, so a caller can act on the
    transaction, show where the entry came from, and interpret its
    amount's sign.
    """
    # The balance check rides on a transaction-id subquery: putting
    # ~Transaction.is_balanced directly in the WHERE below would collide
    # with auto-correlation, since this query also selects from entries.
    unbalanced_ids = (
        select(Transaction.id).where(~Transaction.is_balanced).scalar_subquery()
    )
    query = (
        _entry_query()
        .where(Entry.transaction_id.in_(unbalanced_ids))
        .order_by(Transaction.date, Entry.id)
    )
    with session_scope() as session:
        rows = session.execute(query).all()
    return _entry_rows(rows)


def fetch_transaction_entries(transaction_id: int) -> list[DaybookRow]:
    """One transaction's entries, oldest first, as plain display values.

    The split dialog's raw material: the legs of the transaction it was
    opened for. Each row carries the entry's account name and side, so
    the dialog can show where the leg landed and interpret its amount's
    sign.
    """
    query = (
        _entry_query()
        .where(Entry.transaction_id == transaction_id)
        .order_by(Entry.id)
    )
    with session_scope() as session:
        rows = session.execute(query).all()
    return _entry_rows(rows)


class LedgerEntry(NamedTuple):
    """One leg of a transaction, as plain display values."""

    entry_id: int
    account_name: str
    account_full_name: str
    side: AccountSide
    name: str | None
    memo: str | None
    fitid: str | None
    status: EntryStatus
    amount: Amount


class LedgerTransaction(NamedTuple):
    """One transaction with its entries, as plain display values."""

    transaction_id: int
    date: date
    is_balanced: bool
    entries: list[LedgerEntry]


def fetch_ledger_transactions(
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[LedgerTransaction]:
    """All transactions with their entries, oldest first.

    The ledger's raw material: the complete history, balanced and
    unbalanced alike. Entries are grouped under their transaction in
    date order, each carrying its account's name and full name path so
    the view can show where every leg landed. The optional date range
    brackets which transactions are visible, by their own date.
    """
    query = (
        select(
            Transaction.id,
            Transaction.date,
            Entry.id,
            Account.name,
            Entry.account_id,
            Account.side,
            Entry.name,
            Entry.memo,
            Entry.fitid,
            Entry.status,
            Entry.amount,
        )
        .join(Transaction, Entry.transaction_id == Transaction.id)
        .join(Account, Entry.account_id == Account.id)
    )
    if start_date is not None:
        query = query.where(Transaction.date >= start_date)
    if end_date is not None:
        query = query.where(Transaction.date <= end_date)
    query = query.order_by(Transaction.date, Entry.id)
    with session_scope() as session:
        rows = session.execute(query).all()
        # The balance check rides on its own query: putting
        # Transaction.is_balanced in the main query's WHERE would
        # collide with auto-correlation, since that query also selects
        # from entries (see fetch_unbalanced_transactions).
        unbalanced_ids = set(
            session.execute(
                select(Transaction.id).where(~Transaction.is_balanced)
            ).scalars()
        )
    full_names = fetch_account_full_names()

    # Rows arrive in (date, entry id) order, so grouping by transaction
    # id in first-seen order preserves the date ordering.
    grouped: dict[int, tuple[date, list[LedgerEntry]]] = {}
    order: list[int] = []
    for txn_id, d, entry_id, acct, acct_id, side, n, m, f, s, a in rows:
        if txn_id not in grouped:
            grouped[txn_id] = (d, [])
            order.append(txn_id)
        grouped[txn_id][1].append(
            LedgerEntry(
                entry_id=entry_id,
                account_name=acct,
                account_full_name=full_names.get(acct_id, acct),
                side=side,
                name=n,
                memo=m,
                fitid=f,
                status=EntryStatus(s),
                amount=a,
            )
        )
    return [
        LedgerTransaction(
            transaction_id=txn_id,
            date=grouped[txn_id][0],
            is_balanced=txn_id not in unbalanced_ids,
            entries=grouped[txn_id][1],
        )
        for txn_id in order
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