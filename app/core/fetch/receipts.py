"""Read-only queries that back the receipts view."""

from __future__ import annotations

from datetime import date, datetime
from typing import NamedTuple

from sqlalchemy import func, select

from app.core.database import session_scope
from app.core.schema import Attachment, Receipt
from app.core.types import ReceiptStatus


class ReceiptRow(NamedTuple):
    """One receipt as fetched for display."""

    id: int
    file_name: str
    mime_type: str
    status: ReceiptStatus
    imported_at: datetime
    date: date
    memo: str | None
    transaction_id: int | None


class ReceiptContent(NamedTuple):
    """A receipt's file bytes and metadata, for previewing."""

    file_name: str
    mime_type: str
    content: bytes


def _to_row(receipt: Receipt, attachment: Attachment) -> ReceiptRow:
    """Build the display row for one receipt."""
    return ReceiptRow(
        id=receipt.id,
        file_name=attachment.title,
        mime_type=attachment.mime_type,
        status=receipt.status,
        imported_at=receipt.imported_at,
        date=receipt.date,
        memo=receipt.memo,
        transaction_id=receipt.transaction_id,
    )


def fetch_receipts(
    status: ReceiptStatus | None = None,
    search: str | None = None,
) -> list[ReceiptRow]:
    """Receipts matching *status* and *search*, newest first.

    *search* is a case-insensitive substring matched against the file
    name and the receipt's default memo.
    """
    stmt = select(Receipt, Attachment).join(
        Attachment, Receipt.attachment_id == Attachment.id
    )
    if status is not None:
        stmt = stmt.where(Receipt.status == status)
    if search:
        pattern = f"%{search}%"
        stmt = stmt.where(
            Attachment.title.ilike(pattern) | Receipt.memo.ilike(pattern)
        )
    with session_scope() as session:
        rows = session.execute(
            stmt.order_by(Receipt.imported_at.desc(), Receipt.id.desc())
        ).all()
    return [_to_row(receipt, attachment) for receipt, attachment in rows]


def fetch_receipt(receipt_id: int) -> ReceiptRow | None:
    """One receipt as a display row, or None if the id is unknown."""
    stmt = (
        select(Receipt, Attachment)
        .join(Attachment, Receipt.attachment_id == Attachment.id)
        .where(Receipt.id == receipt_id)
    )
    with session_scope() as session:
        row = session.execute(stmt).one_or_none()
    if row is None:
        return None
    receipt, attachment = row
    return _to_row(receipt, attachment)


def fetch_receipt_content(receipt_id: int) -> ReceiptContent | None:
    """A receipt's file bytes and metadata, or None if the id is unknown."""
    stmt = (
        select(Attachment.title, Attachment.mime_type, Attachment.content)
        .join(Receipt, Receipt.attachment_id == Attachment.id)
        .where(Receipt.id == receipt_id)
    )
    with session_scope() as session:
        row = session.execute(stmt).one_or_none()
    if row is None:
        return None
    file_name, mime_type, content = row
    return ReceiptContent(
        file_name=file_name, mime_type=mime_type, content=content
    )


def fetch_pending_receipt_count() -> int:
    """How many receipts are awaiting booking."""
    with session_scope() as session:
        return (
            session.scalar(
                select(func.count())
                .select_from(Receipt)
                .where(Receipt.status == ReceiptStatus.PENDING)
            )
            or 0
        )
