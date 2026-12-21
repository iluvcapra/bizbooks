"""Write operations on receipts."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from PySide6.QtCore import QCoreApplication

from app.core.database import session_scope
from app.core.modify.transactions import SplitLeg, add_legs
from app.core.schema import Receipt, Transaction
from app.core.types import ReceiptStatus
from app.i18n import format_placeholders


def book_receipt(
    receipt_id: int, date: date, legs: Sequence[SplitLeg]
) -> int:
    """Book a pending receipt as a new transaction; returns its id.

    The transaction carries *legs* on *date*, with each leg's amount on
    the debit-positive scale used by SplitLeg. The receipt's attachment
    is re-owned by the new transaction, so the ledger's paperclip and
    attachment viewer pick it up, and the receipt is marked BOOKED with
    its transaction_id set. Raises ValueError if the receipt id is
    unknown, the receipt is not pending, no legs are given, or any leg's
    account is unknown or locked; the whole booking rolls back in that
    case, so no partial transaction is left behind.
    """
    if not legs:
        raise ValueError(
            QCoreApplication.translate(
                "receipts", "Add at least one leg before booking the receipt"
            )
        )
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
                        "receipts", "Receipt %1 is already booked"
                    ),
                    repr(receipt_id),
                )
            )
        txn = Transaction(date=date)
        session.add(txn)
        add_legs(session, txn, legs)
        # Assign the transaction's id so it can be linked and returned.
        session.flush()
        receipt.attachment.owner_type = "Transaction"
        receipt.attachment.owner_id = txn.id
        receipt.status = ReceiptStatus.BOOKED
        receipt.transaction_id = txn.id
        return txn.id


def discard_receipt(receipt_id: int) -> None:
    """Delete a pending receipt and its attachment.

    Raises ValueError if the receipt id is unknown or the receipt is
    already booked: a booked receipt is retained, and only returns to
    pending if its transaction is deleted.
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
