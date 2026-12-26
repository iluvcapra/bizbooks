"""Write operations on receipts."""

from __future__ import annotations

from datetime import date
from typing import NamedTuple

from PySide6.QtCore import QCoreApplication
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import session_scope
from app.core.modify.accounts import locked_message
from app.core.schema import Account, Entry, Receipt, Transaction
from app.core.types import Amount, ReceiptStatus
from app.i18n import format_placeholders


class ReceiptDetails(NamedTuple):
    """The receipt's own details, as entered in the booking dialog.

    ``account_id`` and ``amount`` may be unset so a draft can be saved
    before the user decides how to book the receipt; booking and matching
    require both. ``amount`` is the receipt total signed relative to the
    account's natural balance, like every other Amount. ``name`` and
    ``memo`` are the payee and note; either may be empty.
    """

    date: date
    account_id: int | None = None
    amount: Amount | None = None
    name: str | None = None
    memo: str | None = None


def _pending_receipt(session: Session, receipt_id: int) -> Receipt:
    """The pending receipt for *receipt_id*.

    Raises ValueError if the id is unknown or the receipt is already
    booked.
    """
    receipt = session.get(Receipt, receipt_id)
    if receipt is None:
        raise ValueError(
            format_placeholders(
                QCoreApplication.translate(
                    "receipts", "Receipt %1 was not found"
                ),
                repr(receipt_id),
            )
        )
    if receipt.status is not ReceiptStatus.PENDING:
        raise ValueError(
            format_placeholders(
                QCoreApplication.translate(
                    "receipts", "Receipt %1 is already booked"
                ),
                repr(receipt_id),
            )
        )
    return receipt


def _validate_amount(amount: Amount) -> None:
    """Reject a receipt total that is zero or not finite."""
    if not amount.is_finite() or amount == 0:
        raise ValueError(
            QCoreApplication.translate(
                "receipts", "A receipt needs a non-zero amount"
            )
        )


def _booking_details(details: ReceiptDetails) -> tuple[int, Amount]:
    """Validate and return the account id and amount required for booking.

    Raises ValueError if the account is unset or the amount is unset or
    not a positive finite value.
    """
    if details.account_id is None:
        raise ValueError(
            QCoreApplication.translate("receipts", "A receipt needs an account")
        )
    if details.amount is None:
        raise ValueError(
            QCoreApplication.translate(
                "receipts", "A receipt needs a non-zero amount"
            )
        )
    _validate_amount(details.amount)
    return details.account_id, details.amount


def _apply_details(receipt: Receipt, details: ReceiptDetails) -> None:
    """Write the entered details onto *receipt*."""
    receipt.date = details.date
    receipt.account_id = details.account_id
    receipt.amount = details.amount
    receipt.name = details.name
    receipt.memo = details.memo


def _link_entry(receipt: Receipt, entry: Entry) -> None:
    """Link *receipt* to *entry* and re-own its attachment to the entry."""
    receipt.entry = entry
    receipt.status = ReceiptStatus.BOOKED
    receipt.attachment.owner_type = "Entry"
    receipt.attachment.owner_id = entry.id


def book_receipt(receipt_id: int, details: ReceiptDetails) -> int:
    """Book a pending receipt as a new transaction; returns its id.

    The transaction carries one entry on the account that paid, dated
    *details.date*, with the receipt total already signed relative to
    the account's natural balance. The receipt is linked to that entry,
    its attachment is re-owned by the entry so the ledger's paperclip
    and attachment viewer pick it up, and the receipt is marked BOOKED
    with the entered details saved. Raises ValueError if the receipt id
    is unknown, the receipt is not pending, the account is unset or
    unknown or locked, or the amount is unset or zero or not finite; the
    whole booking rolls back in that case, so no partial transaction is
    left behind.
    """
    account_id, amount = _booking_details(details)
    with session_scope() as session:
        receipt = _pending_receipt(session, receipt_id)
        account = session.get(Account, account_id)
        if account is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "receipts", "Account %1 was not found"
                    ),
                    repr(account_id),
                )
            )
        if account.locked:
            raise ValueError(locked_message(account.name))
        txn = Transaction(date=details.date)
        entry = Entry(
            amount=amount,
            name=details.name,
            memo=details.memo,
            account=account,
            transaction=txn,
        )
        session.add(txn)
        session.flush()
        _apply_details(receipt, details)
        _link_entry(receipt, entry)
        return txn.id


def match_receipt(
    receipt_id: int, entry_id: int, details: ReceiptDetails
) -> None:
    """Link a pending receipt to an existing entry.

    The entry must sit on the account named by *details* and must not
    already carry a receipt: one entry holds at most one receipt, and
    extra evidence goes through the Attachment workflow. The receipt
    saves the entered details, links to that entry, and its attachment
    is re-owned by the entry. The entry itself is left untouched — a
    receipt is evidence, not a bank confirmation. Raises ValueError if
    the receipt id is unknown, the receipt is not pending, the account
    is unset, the entry is unknown, sits on another account, is in the
    wrong direction for the receipt, or already has a receipt, or the
    amount is unset or zero or not finite.
    """
    account_id, amount = _booking_details(details)
    with session_scope() as session:
        receipt = _pending_receipt(session, receipt_id)
        entry = session.get(Entry, entry_id)
        if entry is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "receipts", "Entry %1 was not found"
                    ),
                    repr(entry_id),
                )
            )
        if entry.account_id != account_id:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "receipts", "Entry %1 must sit on the receipt's account"
                    ),
                    repr(entry_id),
                )
            )
        if entry.amount * amount <= 0:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "receipts",
                        "Entry %1 is in the wrong direction for this receipt",
                    ),
                    repr(entry_id),
                )
            )
        existing = session.scalar(
            select(Receipt).where(Receipt.entry_id == entry_id)
        )
        if existing is not None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "receipts", "Entry %1 already has a receipt"
                    ),
                    repr(entry_id),
                )
            )
        _apply_details(receipt, details)
        _link_entry(receipt, entry)


def save_receipt_details(receipt_id: int, details: ReceiptDetails) -> None:
    """Save the receipt's entered details without booking it.

    The receipt stays PENDING; the account and amount may be unset, so a
    draft can be saved before the user decides how to book the receipt.
    Raises ValueError if the receipt id is unknown, the receipt is not
    pending, the account is unknown, or a provided amount is zero or not
    finite.
    """
    if details.amount is not None:
        _validate_amount(details.amount)
    with session_scope() as session:
        receipt = _pending_receipt(session, receipt_id)
        if details.account_id is not None:
            account = session.get(Account, details.account_id)
            if account is None:
                raise ValueError(
                    format_placeholders(
                        QCoreApplication.translate(
                            "receipts", "Account %1 was not found"
                        ),
                        repr(details.account_id),
                    )
                )
        _apply_details(receipt, details)


def unmatch_receipt(receipt_id: int) -> None:
    """Unlink a booked receipt from its entry, returning it to pending.

    The entry survives untouched; the receipt's attachment is unlinked
    so it is no longer shown on the ledger, and the receipt returns to
    PENDING with its entered details kept. Raises ValueError if the
    receipt id is unknown or the receipt is not booked.
    """
    with session_scope() as session:
        receipt = session.get(Receipt, receipt_id)
        if receipt is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "receipts", "Receipt %1 was not found"
                    ),
                    repr(receipt_id),
                )
            )
        if receipt.status is not ReceiptStatus.BOOKED:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "receipts", "Receipt %1 is not booked"
                    ),
                    repr(receipt_id),
                )
            )
        receipt.entry = None
        receipt.status = ReceiptStatus.PENDING
        receipt.attachment.owner_type = None
        receipt.attachment.owner_id = None


def discard_receipt(receipt_id: int) -> None:
    """Delete a pending receipt and its attachment.

    Raises ValueError if the receipt id is unknown or the receipt is
    already booked: a booked receipt is retained, and only returns to
    pending if its entry is deleted or it is unmatched.
    """
    with session_scope() as session:
        receipt = session.get(Receipt, receipt_id)
        if receipt is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "receipts", "Receipt %1 was not found"
                    ),
                    repr(receipt_id),
                )
            )
        if receipt.status is not ReceiptStatus.PENDING:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "receipts",
                        "Receipt %1 is already booked and cannot be discarded",
                    ),
                    repr(receipt_id),
                )
            )
        attachment = receipt.attachment
        session.delete(receipt)
        session.delete(attachment)
