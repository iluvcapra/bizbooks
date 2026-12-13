"""Write operations on accounts, entries, and transactions."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import NamedTuple

from app.core.database import session_scope
from app.core.schema import Account, Entry, Transaction
from app.core.types import (
    CONFIRMED_STATUSES,
    AccountSide,
    Amount,
    Debit,
    EntryStatus,
)


class SplitLeg(NamedTuple):
    """One manually-entered counterpart leg, as plain values.

    The amount rides the debit-positive scale used by
    Transaction.is_balanced; add_split_entries converts it to the
    per-account natural-balance sign before storing.
    """

    account_id: int
    amount: Debit
    name: str | None = None
    memo: str | None = None
    reference: str | None = None


def add_balancing_entry(
    transaction_id: int,
    account_id: int,
    keep_entry_id: int,
    name: str | None = None,
    source_account_name: str | None = None,
) -> Amount:
    """Book a new entry that makes *transaction_id* balanced.

    The entry is attached to *account_id* and optionally carries *name*,
    copied from the entry being balanced. Its amount is computed on the
    debit-positive scale used by Transaction.is_balanced: the new leg
    must cancel the transaction's current imbalance, and amounts on
    credit-side accounts run opposite to debits, so their sign flips.

    When the transaction is already balanced, the new leg *replaces* the
    existing counterpart instead of stacking a zero leg: every entry
    except *keep_entry_id* is removed and the new leg is booked against
    the kept one, moving the counterpart to *account_id*. *keep_entry_id*
    must belong to *transaction_id*. Removed legs that are cleared or
    reconciled are not deleted — that would desync the account from the
    bank — but moved to a new transaction of the same date instead.

    When *source_account_name* is given, the memo records the flow
    against that account — "From <account>" for a debit leg, "To
    <account>" for a credit leg; otherwise no memo is written. Returns
    the amount written. Raises ValueError if any id is unknown.
    """
    with session_scope() as session:
        txn = session.get(Transaction, transaction_id)
        if txn is None:
            raise ValueError(f"Transaction {transaction_id!r} was not found")
        account = session.get(Account, account_id)
        if account is None:
            raise ValueError(f"Account {account_id!r} was not found")
        keep = next((e for e in txn.entries if e.id == keep_entry_id), None)
        if keep is None:
            raise ValueError(
                f"Entry {keep_entry_id!r} is not part of "
                f"transaction {transaction_id!r}"
            )
        # Current imbalance on the debit-positive scale.
        imbalance: Debit = sum(
            (
                entry.amount
                if entry.account.side == AccountSide.DEBIT
                else -entry.amount
                for entry in txn.entries
            ),
            Decimal(0),
        )
        if imbalance == 0:
            # Already balanced: drop every leg except the kept one, so
            # the kept entry is the whole imbalance the new leg cancels.
            # A cleared or reconciled leg is preserved instead of
            # deleted — removing it would desync the account from the
            # bank — so each is moved to its own new transaction with
            # the same date.
            for entry in list(txn.entries):
                if entry.id == keep_entry_id:
                    continue
                if entry.status in CONFIRMED_STATUSES:
                    moved = Transaction(date=txn.date)
                    session.add(moved)
                    entry.transaction = moved
                else:
                    session.delete(entry)
            imbalance = (
                keep.amount
                if keep.account.side == AccountSide.DEBIT
                else -keep.amount
            )
        # The new leg must contribute -imbalance; credit-side accounts
        # store the opposite sign, so the raw amount flips with the side.
        amount: Amount = (
            -imbalance if account.side == AccountSide.DEBIT else imbalance
        )

        if imbalance != 0:      
            # A net-debit transaction (positive imbalance) needs a credit
            # leg, a net-credit one a debit leg; the memo names the account
            # being balanced against, not the one receiving the new leg.
            direction = "To" if imbalance < 0 else "From"
            memo = (
                f"{direction} {source_account_name}"
                if source_account_name is not None
                else None
            )
            session.add(
                Entry(
                    amount=amount,
                    name=name,
                    memo=memo,
                    account=account,
                    transaction=txn,
                )
            )
    return amount


def add_split_entries(transaction_id: int, legs: Sequence[SplitLeg]) -> None:
    """Book *legs* as new entries on *transaction_id*.

    Each leg's amount is given on the debit-positive scale used by
    Transaction.is_balanced: amounts on credit-side accounts run opposite
    to debits, so their stored sign flips. Raises ValueError if the
    transaction or any account is unknown.
    """
    with session_scope() as session:
        txn = session.get(Transaction, transaction_id)
        if txn is None:
            raise ValueError(f"Transaction {transaction_id!r} was not found")
        for leg in legs:
            account = session.get(Account, leg.account_id)
            if account is None:
                raise ValueError(f"Account {leg.account_id!r} was not found")
            # The stored amount must contribute leg.amount on the
            # debit-positive scale; credit-side accounts store the
            # opposite sign.
            amount: Amount = (
                leg.amount
                if account.side == AccountSide.DEBIT
                else -leg.amount
            )
            session.add(
                Entry(
                    amount=amount,
                    name=leg.name,
                    memo=leg.memo,
                    reference=leg.reference,
                    account=account,
                    transaction=txn,
                )
            )


class EntryUpdate(NamedTuple):
    """One entry's rewritten fields, as plain values.

    ``amount`` rides the stored natural-balance scale, like every other
    stored amount; the fields replace whatever the entry held, so a
    cleared field is written as None.
    """

    entry_id: int
    name: str | None
    memo: str | None
    reference: str | None
    amount: Amount


def update_transaction_entries(updates: Sequence[EntryUpdate]) -> None:
    """Rewrite the listed entries' fields in one session.

    Raises ValueError if any entry id is unknown.
    """
    with session_scope() as session:
        for update in updates:
            entry = session.get(Entry, update.entry_id)
            if entry is None:
                raise ValueError(f"Entry {update.entry_id!r} was not found")
            entry.name = update.name
            entry.memo = update.memo
            entry.reference = update.reference
            entry.amount = update.amount


def set_entry_status(entry_id: int, status: EntryStatus) -> None:
    """Set an entry's status flag.

    The status is an EntryStatus: UNSET, CLEARED, or RECONCILED. Raises
    ValueError if the entry id is unknown.
    """
    with session_scope() as session:
        entry = session.get(Entry, entry_id)
        if entry is None:
            raise ValueError(f"Entry {entry_id!r} was not found")
        entry.status = status