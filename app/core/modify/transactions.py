"""Write operations on transactions and entries."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import NamedTuple

from PySide6.QtCore import QCoreApplication
from sqlalchemy import update as sql_update
from sqlalchemy.orm import Session

from app.core.database import session_scope
from app.core.modify.accounts import locked_message
from app.core.schema import Account, Attachment, Entry, Transaction
from app.core.types import (
    CONFIRMED_STATUSES,
    AccountSide,
    Amount,
    Debit,
    EntryStatus,
)
from app.i18n import format_placeholders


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
    status: EntryStatus = EntryStatus.UNSET


def can_counter(transaction_id: int) -> bool:
    """True when *transaction_id* can take exactly one counterpart entry.

    The precondition add_counterpart_entry checks: the transaction must
    exist, hold exactly one entry, and that entry must be non-zero — an
    empty, multi-entry, or already-balanced transaction has nothing for
    a new leg to cancel. The target account is deliberately not checked
    here: menu callers have no account picked yet (and list only
    existing ones), so add_counterpart_entry keeps the account lookup as
    a precondition of the specific call.
    """
    with session_scope() as session:
        txn = session.get(Transaction, transaction_id)
        if txn is None or len(txn.entries) != 1:
            return False
        # The single entry's signed amount on the debit-positive scale
        # is zero exactly when the entry's own amount is zero.
        return txn.entries[0].amount != 0


def add_counterpart_entry(transaction_id: int, account_id: int) -> Amount:
    """Book the counterpart entry that balances a one-entry transaction.

    *transaction_id* must hold exactly one entry, and exactly one new leg
    is booked against *account_id* to cancel it. The new leg copies the
    base entry's name and memo. The single entry's signed amount on the debit-positive scale
    used by Transaction.is_balanced is the whole imbalance; amounts on
    credit-side accounts run opposite to debits, so their sign flips.
    Returns the amount written. Raises ValueError if can_counter rejects
    *transaction_id*, if *account_id* is unknown, or if *account_id* is
    locked.
    """
    if not can_counter(transaction_id):
        raise ValueError(
            format_placeholders(
                QCoreApplication.translate(
                    "transactions",
                    "Transaction %1 cannot be countered: it must hold exactly "
                    "one non-zero entry",
                ),
                repr(transaction_id),
            )
        )
    with session_scope() as session:
        account = session.get(Account, account_id)
        if account is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "transactions", "Account %1 was not found"
                    ),
                    repr(account_id),
                )
            )
        if account.locked:
            raise ValueError(locked_message(account.name))
        txn = session.get(Transaction, transaction_id)
        if txn is None:
            # can_counter passed a moment ago in its own session; only a
            # concurrent deletion between the two could trip this.
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "transactions", "Transaction %1 was not found"
                    ),
                    repr(transaction_id),
                )
            )
        entry = txn.entries[0]
        # The single entry's signed amount on the debit-positive scale.
        imbalance: Debit = (
            entry.amount
            if entry.account.side == AccountSide.DEBIT
            else -entry.amount
        )
        # The new leg must contribute -imbalance; credit-side accounts
        # store the opposite sign, so the raw amount flips with the side.
        amount: Amount = (
            -imbalance if account.side == AccountSide.DEBIT else imbalance
        )
        session.add(
            Entry(
                amount=amount,
                name=entry.name,
                memo=entry.memo,
                account=account,
                transaction=txn,
            )
        )
    return amount


def add_legs(
    session: Session, txn: Transaction, legs: Sequence[SplitLeg]
) -> None:
    """Add *legs* as entries on *txn* within *session*.

    Each leg's amount is given on the debit-positive scale used by
    Transaction.is_balanced: amounts on credit-side accounts run opposite
    to debits, so their stored sign flips. Raises ValueError if any
    account is unknown or locked. Shared by the transaction creators so
    the sign conversion lives in one place.
    """
    for leg in legs:
        account = session.get(Account, leg.account_id)
        if account is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "transactions", "Account %1 was not found"
                    ),
                    repr(leg.account_id),
                )
            )
        if account.locked:
            raise ValueError(locked_message(account.name))
        # The stored amount must contribute leg.amount on the
        # debit-positive scale; credit-side accounts store the opposite
        # sign.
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
                status=leg.status,
                account=account,
                transaction=txn,
            )
        )


def add_split_entries(transaction_id: int, legs: Sequence[SplitLeg]) -> None:
    """Book *legs* as new entries on *transaction_id*.

    Each leg's amount is given on the debit-positive scale used by
    Transaction.is_balanced: amounts on credit-side accounts run opposite
    to debits, so their stored sign flips. Raises ValueError if the
    transaction or any account is unknown, or if any leg's account is
    locked.
    """
    with session_scope() as session:
        txn = session.get(Transaction, transaction_id)
        if txn is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "transactions", "Transaction %1 was not found"
                    ),
                    repr(transaction_id),
                )
            )
        add_legs(session, txn, legs)


def create_transaction(date: date, legs: Sequence[SplitLeg]) -> int:
    """Create a new transaction carrying *legs*; returns its id.

    Each leg's amount is given on the debit-positive scale used by
    Transaction.is_balanced: amounts on credit-side accounts run opposite
    to debits, so their stored sign flips. Raises ValueError if any
    account is unknown or locked; the whole creation rolls back in that
    case, so no partial transaction is left behind.
    """
    with session_scope() as session:
        txn = Transaction(date=date)
        session.add(txn)
        add_legs(session, txn, legs)
        # Assign the transaction's id so it can be returned.
        session.flush()
        return txn.id


class EntryUpdate(NamedTuple):
    """One entry's rewritten fields, as plain values.

    ``amount`` rides the stored natural-balance scale, like every other
    stored amount; the fields replace whatever the entry held, so a
    cleared field is written as None. ``status`` is optional: None
    leaves the entry's clearing flag unchanged.
    """

    entry_id: int
    account_id: int
    name: str | None
    memo: str | None
    reference: str | None
    amount: Amount
    status: EntryStatus | None = None


def update_transaction_entries(updates: Sequence[EntryUpdate]) -> None:
    """Rewrite the listed entries' fields in one session.

    A cleared or reconciled entry's account is immutable, and a
    reconciled entry's amount and status are immutable too; text fields
    may still be rewritten. Raises ValueError if any entry id or account
    id is unknown, if an update moves its entry onto a locked account,
    or if an update changes a locked field of a confirmed entry.
    """
    with session_scope() as session:
        for update in updates:
            entry = session.get(Entry, update.entry_id)
            if entry is None:
                raise ValueError(
                    format_placeholders(
                        QCoreApplication.translate(
                            "transactions", "Entry %1 was not found"
                        ),
                        repr(update.entry_id),
                    )
                )
            account = session.get(Account, update.account_id)
            if account is None:
                raise ValueError(
                    format_placeholders(
                        QCoreApplication.translate(
                            "transactions", "Account %1 was not found"
                        ),
                        repr(update.account_id),
                    )
                )
            # Moving an entry onto a locked account books it there; an
            # entry already on the locked account is merely rewritten.
            if entry.account_id != update.account_id and account.locked:
                raise ValueError(locked_message(account.name))
            # A reconciled entry's amount and status are immutable: the
            # reconciliation was balanced against them. A cleared or
            # reconciled entry's account is immutable too, unless the
            # update un-clears it in the same save. Other fields may
            # still be rewritten.
            if (
                entry.status == EntryStatus.RECONCILED
                and update.status is not None
                and update.status != entry.status
            ):
                raise ValueError(
                    format_placeholders(
                        QCoreApplication.translate(
                            "transactions",
                            "Entry %1 is reconciled and its status cannot be changed",
                        ),
                        repr(update.entry_id),
                    )
                )
            if (
                entry.status == EntryStatus.RECONCILED
                and update.amount != entry.amount
            ):
                raise ValueError(
                    format_placeholders(
                        QCoreApplication.translate(
                            "transactions",
                            "Entry %1 is reconciled; its amount cannot be changed",
                        ),
                        repr(update.entry_id),
                    )
                )
            if (
                entry.status in CONFIRMED_STATUSES
                and (
                    update.status is None
                    or update.status in CONFIRMED_STATUSES
                )
                and update.account_id != entry.account_id
            ):
                raise ValueError(
                    format_placeholders(
                        QCoreApplication.translate(
                            "transactions",
                            "Entry %1 is cleared or reconciled; its account cannot be changed",
                        ),
                        repr(update.entry_id),
                    )
                )
            entry.account = account
            entry.name = update.name
            entry.memo = update.memo
            entry.reference = update.reference
            entry.amount = update.amount
            if update.status is not None:
                entry.status = update.status


def _locked_entry_message(name: str) -> str:
    """The refusal raised when removing an entry on a locked account."""
    return format_placeholders(
        QCoreApplication.translate(
            "transactions",
            "Account %1 is locked; its entries cannot be removed",
        ),
        repr(name),
    )


def delete_entries(entry_ids: Sequence[int]) -> None:
    """Delete the listed entries in one session.

    Raises ValueError if any entry id is unknown, if any entry's
    account is locked, or if any entry is a confirmed bank record: the
    Entry mapper refuses to delete cleared or reconciled entries, and
    the whole session rolls back.
    """
    with session_scope() as session:
        for entry_id in entry_ids:
            entry = session.get(Entry, entry_id)
            if entry is None:
                raise ValueError(
                    format_placeholders(
                        QCoreApplication.translate(
                            "transactions", "Entry %1 was not found"
                        ),
                        repr(entry_id),
                    )
                )
            if entry.account.locked:
                raise ValueError(_locked_entry_message(entry.account.name))
            session.delete(entry)


def delete_transaction(transaction_id: int) -> None:
    """Delete the transaction, cascading its entries away with it.

    Raises ValueError if the transaction id is unknown, if any entry's
    account is locked, or if any entry is a confirmed bank record: the
    cascade deletes the entries with the transaction, and confirmed
    entries (cleared or reconciled) block it — the Entry mapper refuses
    to delete them — so a transaction still holding any also raises.
    Attachments owned by the transaction are unlinked rather than
    deleted: their owner columns are cleared and the rows remain.
    Receipts linked to the transaction's entries return to PENDING (see
    the Entry deletion listener), so they reappear in the receipt list.
    """
    with session_scope() as session:
        txn = session.get(Transaction, transaction_id)
        if txn is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "transactions", "Transaction %1 was not found"
                    ),
                    repr(transaction_id),
                )
            )
        for entry in txn.entries:
            if entry.account.locked:
                raise ValueError(_locked_entry_message(entry.account.name))
        session.execute(
            sql_update(Attachment)
            .where(
                Attachment.owner_type == "Transaction",
                Attachment.owner_id == transaction_id,
            )
            .values(owner_id=None, owner_type=None)
        )
        session.delete(txn)


def update_transaction_date(transaction_id: int, new_date: date) -> None:
    """Rewrite the transaction's own date.

    The date belongs to the transaction, not its entries, so moving it
    leaves every leg in place. A transaction holding a cleared or
    reconciled entry cannot be moved, since a confirmed entry's date is
    immutable. Raises ValueError if the transaction id is unknown or the
    date is locked by a confirmed entry.
    """
    with session_scope() as session:
        txn = session.get(Transaction, transaction_id)
        if txn is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "transactions", "Transaction %1 was not found"
                    ),
                    repr(transaction_id),
                )
            )
        if new_date != txn.date and any(
            entry.status in CONFIRMED_STATUSES for entry in txn.entries
        ):
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "transactions",
                        "Transaction %1 contains a cleared or reconciled entry; its date cannot be changed",
                    ),
                    repr(transaction_id),
                )
            )
        txn.date = new_date


def set_entry_status(entry_id: int, status: EntryStatus) -> None:
    """Set an entry's status flag.

    The status is an EntryStatus: UNSET, CLEARED, or RECONCILED. A
    reconciled entry's status is locked and cannot be changed. Raises
    ValueError if the entry id is unknown or the entry is reconciled.
    """
    with session_scope() as session:
        entry = session.get(Entry, entry_id)
        if entry is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "transactions", "Entry %1 was not found"
                    ),
                    repr(entry_id),
                )
            )
        if (
            entry.status == EntryStatus.RECONCILED
            and status != EntryStatus.RECONCILED
        ):
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "transactions",
                        "Entry %1 is reconciled and its status cannot be changed",
                    ),
                    repr(entry_id),
                )
            )
        entry.status = status
