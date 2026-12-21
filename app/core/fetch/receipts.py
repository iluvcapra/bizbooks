"""Read-only queries that back the receipts view."""

from __future__ import annotations

from datetime import date, datetime
from typing import NamedTuple

from sqlalchemy import func, select

from app.core.database import session_scope
from app.core.fetch.imports import MatchCandidate, fetch_entry_candidates
from app.core.schema import Account, Attachment, Entry, Receipt
from app.core.types import Amount, ReceiptStatus


class ReceiptRow(NamedTuple):
    """One receipt as fetched for display."""

    id: int
    file_name: str
    mime_type: str
    status: ReceiptStatus
    imported_at: datetime
    date: date
    account_id: int | None
    account_name: str | None
    amount: Amount | None
    name: str | None
    memo: str | None
    entry_id: int | None
    transaction_id: int | None


class ReceiptContent(NamedTuple):
    """A receipt's file bytes and metadata, for previewing."""

    file_name: str
    mime_type: str
    content: bytes


def _to_row(
    receipt: Receipt,
    attachment: Attachment,
    account_name: str | None,
    transaction_id: int | None,
) -> ReceiptRow:
    """Build the display row for one receipt."""
    return ReceiptRow(
        id=receipt.id,
        file_name=attachment.title,
        mime_type=attachment.mime_type,
        status=receipt.status,
        imported_at=receipt.imported_at,
        date=receipt.date,
        account_id=receipt.account_id,
        account_name=account_name,
        amount=receipt.amount,
        name=receipt.name,
        memo=receipt.memo,
        entry_id=receipt.entry_id,
        transaction_id=transaction_id,
    )


def _receipt_select():
    """The receipt-row select, joined to its file, account, and entry."""
    return (
        select(Receipt, Attachment, Account.name, Entry.transaction_id)
        .join(Attachment, Receipt.attachment_id == Attachment.id)
        .outerjoin(Account, Receipt.account_id == Account.id)
        .outerjoin(Entry, Receipt.entry_id == Entry.id)
    )


def fetch_receipts(
    status: ReceiptStatus | None = None,
    search: str | None = None,
) -> list[ReceiptRow]:
    """Receipts matching *status* and *search*, newest first.

    *search* is a case-insensitive substring matched against the file
    name, the receipt's name, memo, and account name.
    """
    stmt = _receipt_select()
    if status is not None:
        stmt = stmt.where(Receipt.status == status)
    if search:
        pattern = f"%{search}%"
        stmt = stmt.where(
            Attachment.title.ilike(pattern)
            | Receipt.name.ilike(pattern)
            | Receipt.memo.ilike(pattern)
            | Account.name.ilike(pattern)
        )
    with session_scope() as session:
        rows = session.execute(
            stmt.order_by(Receipt.imported_at.desc(), Receipt.id.desc())
        ).all()
    return [
        _to_row(receipt, attachment, account_name, transaction_id)
        for receipt, attachment, account_name, transaction_id in rows
    ]


def fetch_receipt(receipt_id: int) -> ReceiptRow | None:
    """One receipt as a display row, or None if the id is unknown."""
    stmt = _receipt_select().where(Receipt.id == receipt_id)
    with session_scope() as session:
        row = session.execute(stmt).one_or_none()
    if row is None:
        return None
    receipt, attachment, account_name, transaction_id = row
    return _to_row(receipt, attachment, account_name, transaction_id)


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


def fetch_receipt_match_candidates(account_id: int) -> list[MatchCandidate]:
    """Entries on the account a receipt could be matched to.

    Entries already linked to a receipt come back with ``claimed`` set:
    one entry carries at most one receipt, so they are shown disabled
    with the reason. Ordered by date, then id.
    """
    with session_scope() as session:
        claimed_entry_ids = {
            entry_id
            for entry_id in session.scalars(
                select(Receipt.entry_id).where(Receipt.entry_id.is_not(None))
            )
            if entry_id is not None
        }
    return fetch_entry_candidates(account_id, claimed_entry_ids)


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
