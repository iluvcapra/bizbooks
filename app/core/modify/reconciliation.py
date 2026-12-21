"""Write operations for account reconciliations."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from PySide6.QtCore import QCoreApplication
from sqlalchemy import delete, func, select
from sqlalchemy import update as sql_update
from sqlalchemy.orm import Session

from app.core.database import session_scope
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


def _reconciliation_or_raise(
    session: Session, reconciliation_id: int
) -> Reconciliation:
    """Fetch a reconciliation or raise a translated ValueError."""
    record = session.get(Reconciliation, reconciliation_id)
    if record is None:
        raise ValueError(
            format_placeholders(
                QCoreApplication.translate(
                    "reconciliation", "Reconciliation %1 was not found"
                ),
                repr(reconciliation_id),
            )
        )
    return record


def _account_or_raise(session: Session, account_id: int) -> Account:
    """Fetch an account or raise a translated ValueError."""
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
    return account


def _locked_account_message(name: str) -> str:
    """The refusal raised when reconciling a locked account."""
    return format_placeholders(
        QCoreApplication.translate(
            "reconciliation",
            "Account %1 is locked and cannot be reconciled",
        ),
        repr(name),
    )


def _entry_or_raise(session: Session, entry_id: int) -> Entry:
    """Fetch an entry or raise a translated ValueError."""
    entry = session.get(Entry, entry_id)
    if entry is None:
        raise ValueError(
            format_placeholders(
                QCoreApplication.translate(
                    "reconciliation", "Entry %1 was not found"
                ),
                repr(entry_id),
            )
        )
    return entry


def start_reconciliation(
    account_id: int, statement_date: date, statement_balance: Amount
) -> int:
    """Start an in-progress reconciliation for *account_id*.

    The account must exist, be unlocked, and have no reconciliation
    already in progress. Entries currently CLEARED on or before the
    statement date are pre-selected in the draft; their statuses are not
    changed until the reconciliation is finished. Returns the new
    reconciliation's id.
    """
    with session_scope() as session:
        account = _account_or_raise(session, account_id)
        if account.locked:
            raise ValueError(_locked_account_message(account.name))
        existing = session.scalars(
            select(Reconciliation).where(
                Reconciliation.account_id == account_id,
                Reconciliation.status == ReconciliationStatus.IN_PROGRESS,
            )
        ).first()
        if existing is not None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "reconciliation",
                        "Account %1 already has a reconciliation in progress",
                    ),
                    repr(account.name),
                )
            )
        record = Reconciliation(
            account_id=account_id,
            statement_date=statement_date,
            statement_balance=statement_balance,
            status=ReconciliationStatus.IN_PROGRESS,
        )
        session.add(record)
        session.flush()
        cleared_ids = session.scalars(
            select(Entry.id)
            .join(Transaction, Entry.transaction_id == Transaction.id)
            .where(
                Entry.account_id == account_id,
                Entry.status == EntryStatus.CLEARED,
                Transaction.date <= statement_date,
            )
        ).all()
        for entry_id in cleared_ids:
            session.add(
                ReconciliationEntry(
                    reconciliation_id=record.id,
                    entry_id=entry_id,
                )
            )
        return record.id


def update_reconciliation(
    reconciliation_id: int, statement_date: date, statement_balance: Amount
) -> None:
    """Rewrite an in-progress reconciliation's statement date and balance.

    Moving the statement date earlier deselects draft entries dated after
    the new date. Raises ValueError if the reconciliation is unknown, is
    not in progress, or its account is locked.
    """
    with session_scope() as session:
        record = _reconciliation_or_raise(session, reconciliation_id)
        if record.status != ReconciliationStatus.IN_PROGRESS:
            raise ValueError(
                QCoreApplication.translate(
                    "reconciliation",
                    "Completed reconciliations cannot be changed",
                )
            )
        account = _account_or_raise(session, record.account_id)
        if account.locked:
            raise ValueError(_locked_account_message(account.name))
        record.statement_date = statement_date
        record.statement_balance = statement_balance
        late_entry_ids = (
            select(Entry.id)
            .join(Transaction, Entry.transaction_id == Transaction.id)
            .where(Transaction.date > statement_date)
        )
        session.execute(
            delete(ReconciliationEntry).where(
                ReconciliationEntry.reconciliation_id == reconciliation_id,
                ReconciliationEntry.entry_id.in_(late_entry_ids),
            )
        )


def set_reconciliation_entry(
    reconciliation_id: int, entry_id: int, selected: bool
) -> None:
    """Add or remove an entry from an in-progress reconciliation's draft.

    The entry must belong to the reconciliation's account, not already be
    RECONCILED, and be dated on or before the statement date. Raises
    ValueError if the reconciliation is unknown or not in progress, the
    account is locked, or the entry is not eligible.
    """
    with session_scope() as session:
        record = _reconciliation_or_raise(session, reconciliation_id)
        if record.status != ReconciliationStatus.IN_PROGRESS:
            raise ValueError(
                QCoreApplication.translate(
                    "reconciliation",
                    "Completed reconciliations cannot be changed",
                )
            )
        account = _account_or_raise(session, record.account_id)
        if account.locked:
            raise ValueError(_locked_account_message(account.name))
        entry = _entry_or_raise(session, entry_id)
        if entry.account_id != record.account_id:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "reconciliation",
                        "Entry %1 does not belong to this account",
                    ),
                    repr(entry_id),
                )
            )
        if entry.status == EntryStatus.RECONCILED:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "reconciliation",
                        "Entry %1 is already reconciled",
                    ),
                    repr(entry_id),
                )
            )
        transaction = session.get(Transaction, entry.transaction_id)
        if transaction is not None and transaction.date > record.statement_date:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "reconciliation",
                        "Entry %1 is after the statement date",
                    ),
                    repr(entry_id),
                )
            )
        existing = session.get(
            ReconciliationEntry, (reconciliation_id, entry_id)
        )
        if selected and existing is None:
            session.add(
                ReconciliationEntry(
                    reconciliation_id=reconciliation_id,
                    entry_id=entry_id,
                )
            )
        elif not selected and existing is not None:
            session.delete(existing)


def finish_reconciliation(reconciliation_id: int) -> None:
    """Complete an in-progress reconciliation.

    The reconciliation must balance: the statement balance must equal the
    beginning balance plus the selected entries dated on or before the
    statement date. Selected entries become RECONCILED and each records
    its previous status for a later deletion to restore. Raises
    ValueError if the reconciliation is unknown or not in progress, the
    account is locked, or the reconciliation is out of balance.
    """
    with session_scope() as session:
        record = _reconciliation_or_raise(session, reconciliation_id)
        if record.status != ReconciliationStatus.IN_PROGRESS:
            raise ValueError(
                QCoreApplication.translate(
                    "reconciliation",
                    "Reconciliation is not in progress",
                )
            )
        account = _account_or_raise(session, record.account_id)
        if account.locked:
            raise ValueError(_locked_account_message(account.name))

        beginning_raw = session.scalar(
            select(func.coalesce(func.sum(Entry.amount), 0))
            .join(Transaction, Entry.transaction_id == Transaction.id)
            .where(
                Entry.account_id == record.account_id,
                Entry.status == EntryStatus.RECONCILED,
                Transaction.date <= record.statement_date,
            )
        )
        beginning_balance = _amount_from_cents(beginning_raw)

        rows = session.execute(
            select(ReconciliationEntry, Entry, Transaction.date)
            .join(Entry, ReconciliationEntry.entry_id == Entry.id)
            .join(Transaction, Entry.transaction_id == Transaction.id)
            .where(
                ReconciliationEntry.reconciliation_id == reconciliation_id
            )
        ).all()

        selected_balance = Decimal(0)
        for join_row, entry, entry_date in rows:
            if entry_date <= record.statement_date:
                selected_balance += entry.amount
        cleared_balance = beginning_balance + selected_balance
        difference = record.statement_balance - cleared_balance
        if difference != Decimal(0):
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "reconciliation",
                        "Reconciliation is out of balance by %1",
                    ),
                    f"{abs(difference):,.2f}",
                )
            )

        for join_row, entry, entry_date in rows:
            if entry_date > record.statement_date:
                session.delete(join_row)
                continue
            join_row.previous_status = entry.status
            entry.status = EntryStatus.RECONCILED

        record.status = ReconciliationStatus.COMPLETED
        record.completed_at = datetime.now(UTC)
        record.beginning_balance = beginning_balance
        record.cleared_balance = cleared_balance


def delete_reconciliation(reconciliation_id: int) -> None:
    """Delete a reconciliation, abandoning it or reverting its entries.

    An in-progress reconciliation is simply abandoned: its draft rows go
    and the ledger is untouched. A completed reconciliation restores
    every entry it reconciled to the status recorded before it was
    reconciled. Attachments owned by the reconciliation are unlinked but
    remain in the attachments table. Raises ValueError if the
    reconciliation is unknown.
    """
    with session_scope() as session:
        record = _reconciliation_or_raise(session, reconciliation_id)
        rows = session.execute(
            select(ReconciliationEntry, Entry)
            .join(Entry, ReconciliationEntry.entry_id == Entry.id)
            .where(
                ReconciliationEntry.reconciliation_id == reconciliation_id
            )
        ).all()
        if record.status == ReconciliationStatus.COMPLETED:
            for join_row, entry in rows:
                if entry.status != EntryStatus.RECONCILED:
                    continue
                if join_row.previous_status is not None:
                    entry.status = EntryStatus(join_row.previous_status)
                else:
                    entry.status = EntryStatus.CLEARED
        session.execute(
            sql_update(Attachment)
            .where(
                Attachment.owner_type == "Reconciliation",
                Attachment.owner_id == reconciliation_id,
            )
            .values(owner_id=None, owner_type=None)
        )
        session.delete(record)


def add_reconciliation_attachment(
    reconciliation_id: int,
    title: str,
    content: bytes,
    mime_type: str,
) -> int:
    """Attach a statement file to a reconciliation; returns the attachment id.

    Raises ValueError if the reconciliation is unknown.
    """
    with session_scope() as session:
        _reconciliation_or_raise(session, reconciliation_id)
        attachment = Attachment(
            title=title,
            content=content,
            mime_type=mime_type,
            owner_id=reconciliation_id,
            owner_type="Reconciliation",
        )
        session.add(attachment)
        session.flush()
        return attachment.id
