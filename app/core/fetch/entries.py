from __future__ import annotations

from datetime import date
from enum import Enum, auto
from typing import NamedTuple

from sqlalchemy import func, select

from app.core.database import session_scope
from app.core.fetch.accounts import AccountRow, fetch_account_lookup
from app.core.fetch.imports import fetch_matched_entry_ids
from app.core.schema import Account, Entry, Transaction
from app.core.types import Amount, Cents, EntryStatus


class CounterpartyKind(Enum):
    """How an entry's transaction counterparty is shown."""

    ACCOUNT = auto()  # the other account of a two-leg transaction
    SPLIT = auto()  # a transaction with more than two legs
    NONE = auto()  # a single-leg transaction with no counterpart


class EntryRow(NamedTuple):
    """One entry as plain display values, safe outside a session."""

    entry_id: int
    transaction_id: int
    date: date
    name: str | None
    memo: str | None
    reference: str | None
    fitid: str | None
    status: EntryStatus
    matched: bool  # stands for an imported bank line (see fetch_matched_entry_ids)
    amount: Amount
    balance: Amount  # running balance as of this entry, over full history
    counterparty_kind: CounterpartyKind
    counterparty_name: str | None  # account name when kind is ACCOUNT
    counterparty_tooltip: str | None  # counterparty's full name path, when known


class _TransactionLeg(NamedTuple):
    """One leg of a transaction, as fetched for counterparty computation."""

    entry_id: int
    account_id: int
    account_name: str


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

    Each row also carries the transaction's counterparty for the
    statements sub-row: the other account for a two-leg transaction,
    SPLIT for one with more legs, or NONE for a single-leg transaction.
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
        rows = session.execute(query.order_by(windowed.c.date, windowed.c.id)).all()
    counterparties = _counterparties({row.transaction_id for row in rows})
    matched_ids = fetch_matched_entry_ids()
    return [
        EntryRow(
            entry_id=row.id,
            transaction_id=row.transaction_id,
            date=row.date,
            name=row.name,
            memo=row.memo,
            reference=row.reference,
            fitid=row.fitid,
            status=EntryStatus(row.status),
            matched=row.id in matched_ids,
            amount=row.amount,
            balance=row.running_balance,
            counterparty_kind=counterparties[(row.transaction_id, row.id)].kind,
            counterparty_name=counterparties[(row.transaction_id, row.id)].name,
            counterparty_tooltip=counterparties[(row.transaction_id, row.id)].tooltip,
        )
        for row in rows
    ]


class _Counterparty(NamedTuple):
    """One leg's counterparty: its kind, account name, and tooltip."""

    kind: CounterpartyKind
    name: str | None
    tooltip: str | None


def _counterparties(
    transaction_ids: set[int],
) -> dict[tuple[int, int], _Counterparty]:
    """Map each entry to its transaction's counterparty.

    The counterparty depends only on how many legs the transaction has:
    a single leg has no counterpart (NONE), two legs name the other
    account (ACCOUNT), and more than two legs are SPLIT. The tooltip is
    the counterparty account's full name path when there is one.
    """
    if not transaction_ids:
        return {}
    legs_by_transaction = _fetch_transaction_legs(transaction_ids)
    lookup = fetch_account_lookup()
    counterparties: dict[tuple[int, int], _Counterparty] = {}
    for transaction_id, legs in legs_by_transaction.items():
        for leg in legs:
            counterparties[(transaction_id, leg.entry_id)] = _counterparty_for_leg(
                leg, legs, lookup
            )
    return counterparties


def _fetch_transaction_legs(
    transaction_ids: set[int],
) -> dict[int, list[_TransactionLeg]]:
    """All legs of the given transactions, grouped by transaction id."""
    stmt = (
        select(
            Entry.transaction_id,
            Entry.id,
            Entry.account_id,
            Account.name,
        )
        .join(Account, Entry.account_id == Account.id)
        .where(Entry.transaction_id.in_(transaction_ids))
    )
    with session_scope() as session:
        rows = session.execute(stmt).all()
    legs_by_transaction: dict[int, list[_TransactionLeg]] = {}
    for row in rows:
        legs_by_transaction.setdefault(row.transaction_id, []).append(
            _TransactionLeg(
                entry_id=row.id,
                account_id=row.account_id,
                account_name=row.name,
            )
        )
    return legs_by_transaction


def _counterparty_for_leg(
    leg: _TransactionLeg,
    legs: list[_TransactionLeg],
    lookup: dict[int, AccountRow],
) -> _Counterparty:
    """The counterparty (kind, name, tooltip) for one leg of a transaction."""
    if len(legs) == 1:
        return _Counterparty(CounterpartyKind.NONE, None, None)
    if len(legs) == 2:
        other = next(o for o in legs if o.entry_id != leg.entry_id)
        info = lookup.get(other.account_id)
        return _Counterparty(
            CounterpartyKind.ACCOUNT,
            other.account_name,
            info.full_name if info is not None else None,
        )
    return _Counterparty(CounterpartyKind.SPLIT, None, None)
