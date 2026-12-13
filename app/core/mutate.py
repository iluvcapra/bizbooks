"""Write operations on accounts, entries, and transactions."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import NamedTuple

from app.core.database import session_scope
from app.core.schema import Account, Entry, Transaction
from app.core.types import AccountSide, Amount, Debit, EntryStatus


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
    name: str | None = None,
    source_account_name: str | None = None,
) -> Amount:
    """Book a new entry that makes *transaction_id* balanced.

    The entry is attached to *account_id* and optionally carries *name*,
    copied from the entry being balanced. Its amount is computed on the
    debit-positive scale used by Transaction.is_balanced: the new leg
    must cancel the transaction's current imbalance, and amounts on
    credit-side accounts run opposite to debits, so their sign flips.
    When *source_account_name* is given, the memo records the flow
    against that account — "From <account>" for a debit leg, "To
    <account>" for a credit leg; otherwise no memo is written. Returns
    the amount written. Raises ValueError if either id is unknown.
    """
    with session_scope() as session:
        txn = session.get(Transaction, transaction_id)
        if txn is None:
            raise ValueError(f"Transaction {transaction_id!r} was not found")
        account = session.get(Account, account_id)
        if account is None:
            raise ValueError(f"Account {account_id!r} was not found")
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
        # The new leg must contribute -imbalance; credit-side accounts
        # store the opposite sign, so the raw amount flips with the side.
        amount: Amount = (
            -imbalance if account.side == AccountSide.DEBIT else imbalance
        )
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