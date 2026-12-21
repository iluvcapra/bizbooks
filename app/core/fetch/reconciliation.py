"""Read-only queries that back the reconciliation view."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import NamedTuple

from PySide6.QtCore import QCoreApplication
from sqlalchemy import func, select

from app.core.database import session_scope
from app.core.fetch.imports import fetch_matched_entry_ids
from app.core.schema import (
    Account,
    Attachment,
    Entry,
    Reconciliation,
    ReconciliationEntry,
    Transaction,
)
from app.core.types import (
    Amount,
    EntryStatus,
    ReconciliationStatus,
)
from app.i18n import format_placeholders


class ReconciliationRow(NamedTuple):
    """One reconciliation as fetched for display."""

    id: int
    account_id: int
    account_name: str
    statement_date: date
    statement_balance: Amount
    status: ReconciliationStatus
    beginning_balance: Amount | None
    cleared_balance: Amount | None
    created_at: datetime
    completed_at: datetime | None
    has_attachment: bool


class ReconciliationEntryRow(NamedTuple):
    """One un-reconciled entry as shown in the reconciliation view."""

    entry_id: int
    transaction_id: int
    date: date
    name: str | None
    memo: str | None
    reference: str | None
    fitid: str | None
    status: EntryStatus
    selected: bool
    included: bool  # dated on or before the statement date
    matched: bool  # stands for an imported bank line
    amount: Amount
    cleared_balance: Amount | None  # running cleared balance, when included


class ReconciliationView(NamedTuple):
    """Everything the reconciliation view needs for one account/date."""

    reconciliation: ReconciliationRow | None
    account_id: int
    account_name: str
    account_locked: bool
    statement_date: date
    statement_balance: Amount
    beginning_balance: Amount
    cleared_balance: Amount
    difference: Amount
    entries: list[ReconciliationEntryRow]


class ReconciliationAttachmentRow(NamedTuple):
    """One attachment owned by a reconciliation."""

    id: int
    title: str
    mime_type: str
    created_at: datetime


def _amount_from_cents(value: int | Decimal | None) -> Amount:
    """Convert a stored hundredths count to a Decimal amount.

    SQLAlchemy's Cents type already returns a Decimal for a plain column
    expression, while an aggregate over one can arrive as an integer.
    """
    if value is None:
        return Decimal(0)
    if isinstance(value, Decimal):
        return value
    return Decimal(value).scaleb(-2)


def _has_attachment(session, reconciliation_id: int) -> bool:
    """True when the reconciliation owns at least one attachment."""
    count = session.scalar(
        select(func.count())
        .select_from(Attachment)
        .where(
            Attachment.owner_type == "Reconciliation",
            Attachment.owner_id == reconciliation_id,
        )
    )
    return bool(count)


def _to_row(
    session, record: Reconciliation, account_name: str
) -> ReconciliationRow:
    """Build the display row for one reconciliation."""
    return ReconciliationRow(
        id=record.id,
        account_id=record.account_id,
        account_name=account_name,
        statement_date=record.statement_date,
        statement_balance=record.statement_balance,
        status=record.status,
        beginning_balance=record.beginning_balance,
        cleared_balance=record.cleared_balance,
        created_at=record.created_at,
        completed_at=record.completed_at,
        has_attachment=_has_attachment(session, record.id),
    )


def fetch_reconciliation(reconciliation_id: int) -> ReconciliationRow | None:
    """One reconciliation with its account's name, or None if unknown."""
    with session_scope() as session:
        row = session.execute(
            select(Reconciliation, Account.name)
            .join(Account, Reconciliation.account_id == Account.id)
            .where(Reconciliation.id == reconciliation_id)
        ).one_or_none()
        if row is None:
            return None
        record, account_name = row
        return _to_row(session, record, account_name)


def fetch_in_progress_reconciliation(
    account_id: int,
) -> ReconciliationRow | None:
    """The account's in-progress reconciliation, or None when there is none."""
    with session_scope() as session:
        row = session.execute(
            select(Reconciliation, Account.name)
            .join(Account, Reconciliation.account_id == Account.id)
            .where(
                Reconciliation.account_id == account_id,
                Reconciliation.status == ReconciliationStatus.IN_PROGRESS,
            )
            .order_by(Reconciliation.id.desc())
            .limit(1)
        ).one_or_none()
        if row is None:
            return None
        record, account_name = row
        return _to_row(session, record, account_name)


def fetch_reconciliations(
    account_id: int,
    status: ReconciliationStatus | None = None,
) -> list[ReconciliationRow]:
    """An account's reconciliations, newest statement date first.

    *status* narrows to one lifecycle stage; the history list asks for
    COMPLETED records.
    """
    with session_scope() as session:
        stmt = (
            select(Reconciliation, Account.name)
            .join(Account, Reconciliation.account_id == Account.id)
            .where(Reconciliation.account_id == account_id)
        )
        if status is not None:
            stmt = stmt.where(Reconciliation.status == status)
        rows = session.execute(
            stmt.order_by(
                Reconciliation.statement_date.desc(), Reconciliation.id.desc()
            )
        ).all()
        return [_to_row(session, record, account_name) for record, account_name in rows]


def fetch_reconciliation_view(
    account_id: int,
    reconciliation_id: int | None = None,
    statement_date: date | None = None,
    statement_balance: Amount | None = None,
) -> ReconciliationView:
    """The reconciliation view for an account.

    With *reconciliation_id*, the statement date and balance come from
    the stored reconciliation and its draft selection marks the entries.
    Without it, the view is a preview for *statement_date* and
    *statement_balance* with nothing selected. Reconciled entries are
    hidden; every other entry on the account is listed, including those
    dated after the statement date (marked not included).
    """
    with session_scope() as session:
        account = session.get(Account, account_id)
        if account is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "reconciliation", "Account %1 was not found"
                    ),
                    repr(account_id),
                )
            )

        record: Reconciliation | None = None
        selected_ids: set[int] = set()
        if reconciliation_id is not None:
            record = session.get(Reconciliation, reconciliation_id)
            if record is None:
                raise ValueError(
                    format_placeholders(
                        QCoreApplication.translate(
                            "reconciliation",
                            "Reconciliation %1 was not found",
                        ),
                        repr(reconciliation_id),
                    )
                )
            if record.account_id != account_id:
                raise ValueError(
                    format_placeholders(
                        QCoreApplication.translate(
                            "reconciliation",
                            "Reconciliation %1 does not belong to account %2",
                        ),
                        repr(reconciliation_id),
                        repr(account_id),
                    )
                )
            statement_date = record.statement_date
            statement_balance = record.statement_balance
            selected_ids = set(
                session.scalars(
                    select(ReconciliationEntry.entry_id).where(
                        ReconciliationEntry.reconciliation_id
                        == reconciliation_id
                    )
                )
            )

        if statement_date is None or statement_balance is None:
            raise ValueError(
                QCoreApplication.translate(
                    "reconciliation",
                    "A statement date and balance are required",
                )
            )

        beginning_raw = session.scalar(
            select(func.coalesce(func.sum(Entry.amount), 0))
            .join(Transaction, Entry.transaction_id == Transaction.id)
            .where(
                Entry.account_id == account_id,
                Entry.status == EntryStatus.RECONCILED,
                Transaction.date <= statement_date,
            )
        )
        beginning_balance = _amount_from_cents(beginning_raw)

        rows = session.execute(
            select(
                Entry.id,
                Entry.transaction_id,
                Transaction.date,
                Entry.name,
                Entry.memo,
                Entry.reference,
                Entry.fitid,
                Entry.status,
                Entry.amount,
            )
            .join(Transaction, Entry.transaction_id == Transaction.id)
            .where(
                Entry.account_id == account_id,
                Entry.status != EntryStatus.RECONCILED,
            )
            .order_by(Transaction.date, Entry.id)
        ).all()

        reconciliation_row = (
            _to_row(session, record, account.name)
            if record is not None
            else None
        )
        account_name = account.name
        account_locked = account.locked

    matched_ids = fetch_matched_entry_ids()

    selected_balance = Decimal(0)
    for row in rows:
        if row.date <= statement_date and row.id in selected_ids:
            selected_balance += row.amount
    cleared_balance = beginning_balance + selected_balance
    difference = statement_balance - cleared_balance

    running = beginning_balance
    entries: list[ReconciliationEntryRow] = []
    for row in rows:
        included = row.date <= statement_date
        selected = row.id in selected_ids
        if included:
            if selected:
                running += row.amount
            cleared_for_entry: Amount | None = running
        else:
            cleared_for_entry = None
        entries.append(
            ReconciliationEntryRow(
                entry_id=row.id,
                transaction_id=row.transaction_id,
                date=row.date,
                name=row.name,
                memo=row.memo,
                reference=row.reference,
                fitid=row.fitid,
                status=EntryStatus(row.status),
                selected=selected,
                included=included,
                matched=row.id in matched_ids,
                amount=row.amount,
                cleared_balance=cleared_for_entry,
            )
        )

    return ReconciliationView(
        reconciliation=reconciliation_row,
        account_id=account_id,
        account_name=account_name,
        account_locked=account_locked,
        statement_date=statement_date,
        statement_balance=statement_balance,
        beginning_balance=beginning_balance,
        cleared_balance=cleared_balance,
        difference=difference,
        entries=entries,
    )


def fetch_reconciliation_attachments(
    reconciliation_id: int,
) -> list[ReconciliationAttachmentRow]:
    """Attachments owned by a reconciliation, oldest first."""
    with session_scope() as session:
        rows = session.execute(
            select(
                Attachment.id,
                Attachment.title,
                Attachment.mime_type,
                Attachment.created_at,
            )
            .where(
                Attachment.owner_type == "Reconciliation",
                Attachment.owner_id == reconciliation_id,
            )
            .order_by(Attachment.id)
        ).all()
    return [
        ReconciliationAttachmentRow(
            id=attachment_id,
            title=title,
            mime_type=mime_type,
            created_at=created_at,
        )
        for attachment_id, title, mime_type, created_at in rows
    ]


def fetch_attachment_content(attachment_id: int) -> tuple[str, bytes] | None:
    """An attachment's title and decompressed content, or None if unknown."""
    with session_scope() as session:
        attachment = session.get(Attachment, attachment_id)
        if attachment is None:
            return None
        return attachment.title, attachment.content
