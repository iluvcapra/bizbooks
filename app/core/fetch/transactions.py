from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import NamedTuple

from sqlalchemy import func, select

from app.core.database import session_scope
from app.core.fetch.accounts import AccountRow, fetch_account_lookup
from app.core.fetch.imports import fetch_matched_entry_ids
from app.core.schema import Account, Attachment, Entry, Transaction
from app.core.types import AccountSide, Amount, EntryStatus


class TransactionEntryRow(NamedTuple):
    """One entry belonging to an unbalanced transaction, as plain display
    values."""

    transaction_id: int
    entry_id: int
    date: date
    account_id: int
    account_name: str
    account_full_name: str
    side: AccountSide
    name: str | None
    memo: str | None
    reference: str | None
    fitid: str | None
    status: EntryStatus
    matched: bool  # stands for an imported bank line (see fetch_matched_entry_ids)
    amount: Amount
    locked: bool  # the entry's account is locked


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
            Account.locked,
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
            bool,  # account locked
        ]
    ],
    matched_ids: set[int],
) -> list[TransactionEntryRow]:
    """Map fetched entry rows to TransactionEntryRow display values."""
    lookup = fetch_account_lookup()
    return [
        TransactionEntryRow(
            transaction_id=txn_id,
            entry_id=entry_id,
            date=d,
            account_id=acct_id,
            account_name=acct,
            account_full_name=(
                lookup[acct_id].full_name if acct_id in lookup else acct
            ),
            side=side,
            name=n,
            memo=m,
            reference=r,
            fitid=f,
            status=EntryStatus(s),
            matched=entry_id in matched_ids,
            amount=a,
            locked=locked,
        )
        for txn_id, entry_id, d, acct, acct_id, side, n, m, r, f, s, a, locked in rows
    ]


# def fetch_unbalanced_transactions() -> list[TransactionEntryRow]:
#     """All entries belonging to unbalanced transactions, oldest first.
#
#     Every entry belongs to a transaction; the ones whose transaction is
#     not yet balanced (per Transaction.is_balanced) are awaiting
#     counterpart entries. Each row carries the id of its transaction
#     plus its account's name and side, so a caller can act on the
#     transaction, show where the entry came from, and interpret its
#     amount's sign.
#     """
#     # The balance check rides on a transaction-id subquery: putting
#     # ~Transaction.is_balanced directly in the WHERE below would collide
#     # with auto-correlation, since this query also selects from entries.
#     unbalanced_ids = (
#         select(Transaction.id).where(~Transaction.is_balanced).scalar_subquery()
#     )
#     query = (
#         _entry_query()
#         .where(Entry.transaction_id.in_(unbalanced_ids))
#         .order_by(Transaction.date, Entry.id)
#     )
#     with session_scope() as session:
#         rows = session.execute(query).all()
#     return _entry_rows(rows)


def fetch_transaction_entries(transaction_id: int) -> list[TransactionEntryRow]:
    """One transaction's entries, oldest first, as plain display values.

    The split dialog's raw material: the legs of the transaction it was
    opened for. Each row carries the entry's account name and side, so
    the dialog can show where the leg landed and interpret its amount's
    sign.
    """
    query = (
        _entry_query().where(Entry.transaction_id == transaction_id).order_by(Entry.id)
    )
    with session_scope() as session:
        rows = session.execute(query).all()
    return _entry_rows(rows, fetch_matched_entry_ids())


def fetch_transaction_date(transaction_id: int) -> date | None:
    """The transaction's own date, or None if it doesn't exist.

    The date belongs to the transaction, not its entries; the split
    dialog reads it here for a transaction whose entries are gone, so
    the date can still be shown (and moved) on its own.
    """
    with session_scope() as session:
        return session.scalar(
            select(Transaction.date).where(Transaction.id == transaction_id)
        )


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
    matched: bool  # stands for an imported bank line (see fetch_matched_entry_ids)
    amount: Amount
    locked: bool  # the entry's account is locked


class LedgerTransaction(NamedTuple):
    """One transaction with its entries, as plain display values."""

    transaction_id: int
    date: date
    is_balanced: bool
    entries: list[LedgerEntry]


def _ledger_query(
    start_date: date | None,
    end_date: date | None,
):
    """The ledger select: every entry with its transaction and account,
    optionally bracketed by transaction date, oldest first."""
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
            Account.locked,
        )
        .join(Transaction, Entry.transaction_id == Transaction.id)
        .join(Account, Entry.account_id == Account.id)
    )
    if start_date is not None:
        query = query.where(Transaction.date >= start_date)
    if end_date is not None:
        query = query.where(Transaction.date <= end_date)
    return query.order_by(Transaction.date, Entry.id)


def _unbalanced_transaction_ids() -> set[int]:
    """Ids of transactions that are not yet balanced.

    The balance check rides on its own query: putting
    Transaction.is_balanced in a query that also selects from entries
    would collide with auto-correlation (see fetch_unbalanced_transactions).
    """
    with session_scope() as session:
        return set(
            session.execute(
                select(Transaction.id).where(~Transaction.is_balanced)
            ).scalars()
        )


def fetch_unbalanced_transaction_count() -> int:
    """How many transactions on the books are not balanced.

    The Ledger source's badge counts these. The balance check is the
    same one the ledger rows carry (Transaction.is_balanced), run as a
    COUNT over the transactions alone — the same shape
    _unbalanced_transaction_ids uses, so the auto-correlation it needs
    stays clear of any entries join.
    """
    with session_scope() as session:
        return (
            session.scalar(
                select(func.count())
                .select_from(Transaction)
                .where(~Transaction.is_balanced)
            )
            or 0
        )


def _group_ledger_rows(
    rows: Sequence[
        tuple[
            int,  # transaction id
            date,
            int,  # entry id
            str,  # account name
            int,  # account id
            AccountSide,
            str | None,  # entry name
            str | None,  # memo
            str | None,  # fitid
            str,  # status
            Amount,
            bool,  # account locked
        ]
    ],
    lookup: dict[int, AccountRow],
    matched_ids: set[int],
) -> dict[int, tuple[date, list[LedgerEntry]]]:
    """Group fetched entry rows under their transaction.

    Rows arrive in (date, entry id) order, so first-seen insertion order
    preserves the date ordering. ``matched_ids`` marks the entries that
    stand for an imported bank line.
    """
    grouped: dict[int, tuple[date, list[LedgerEntry]]] = {}
    for txn_id, d, entry_id, acct, acct_id, side, n, m, f, s, a, locked in rows:
        if txn_id not in grouped:
            grouped[txn_id] = (d, [])
        grouped[txn_id][1].append(
            LedgerEntry(
                entry_id=entry_id,
                account_name=acct,
                account_full_name=(
                    lookup[acct_id].full_name if acct_id in lookup else acct
                ),
                side=side,
                name=n,
                memo=m,
                fitid=f,
                status=EntryStatus(s),
                matched=entry_id in matched_ids,
                amount=a,
                locked=locked,
            )
        )
    return grouped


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
    query = _ledger_query(start_date, end_date)
    with session_scope() as session:
        rows = session.execute(query).all()
    unbalanced_ids = _unbalanced_transaction_ids()
    lookup = fetch_account_lookup()
    matched_ids = fetch_matched_entry_ids()
    grouped = _group_ledger_rows(rows, lookup, matched_ids)
    return [
        LedgerTransaction(
            transaction_id=txn_id,
            date=d,
            is_balanced=txn_id not in unbalanced_ids,
            entries=entries,
        )
        for txn_id, (d, entries) in grouped.items()
    ]


def fetch_transaction_ids_with_attachments() -> set[int]:
    """The ids of transactions that have at least one attachment.

    Attachments use a generic owner reference: a transaction's own
    attachments are owned by "Transaction", and a receipt's attachment
    is owned by the entry it evidences ("Entry"). Both count.
    """
    with session_scope() as session:
        txn_owned = set(
            session.scalars(
                select(Attachment.owner_id).where(
                    Attachment.owner_type == "Transaction"
                )
            )
        )
        entry_owned = set(
            session.scalars(
                select(Entry.transaction_id).join(
                    Attachment,
                    (Attachment.owner_type == "Entry")
                    & (Attachment.owner_id == Entry.id),
                )
            )
        )
    return {
        txn_id
        for txn_id in txn_owned | entry_owned
        if txn_id is not None
    }
