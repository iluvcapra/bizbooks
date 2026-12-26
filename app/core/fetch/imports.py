"""Read-only queries that back the import review view."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import NamedTuple

from sqlalchemy import func, select

from app.core.database import session_scope
from app.core.schema import (
    Account,
    Entry,
    ImportedTransaction,
    ImportRun,
    Transaction,
)
from app.core.types import Amount, EntryStatus, ImportStatus


class ImportedRow(NamedTuple):
    """One imported statement line as fetched for display."""

    id: int
    date: date
    amount: Amount
    name: str | None
    memo: str | None
    reference: str | None
    fitid: str | None
    source: str
    status: ImportStatus
    account_id: int
    account_name: str
    entry_id: int | None
    # The transaction the counterpart entry belongs to, so the review
    # view can open it; None when the record has no entry (parked).
    transaction_id: int | None
    booked_entry: bool


class ImportRunRow(NamedTuple):
    """One import run as fetched for the undo confirmation.

    ``record_count`` is the number of records an undo would remove; an
    undo never touches entries, so there is no booked count.
    """

    id: int
    file_name: str
    account_id: int
    account_name: str
    imported_at: datetime
    record_count: int


class MatchCandidate(NamedTuple):
    """One entry the picker offers for a parked line.

    ``claimed`` marks an entry already linked to an import record: one
    entry stands for at most one bank line, so it cannot be another
    line's counterpart. Claimed entries are listed anyway — the picker
    shows them disabled, with the reason — rather than hidden, so a
    search for their name finds them. ``wrong_direction`` marks an entry
    whose sign disagrees with the receipt being matched; it is likewise
    shown disabled with the reason.
    """

    entry_id: int
    date: date
    amount: Amount
    name: str | None
    memo: str | None
    status: EntryStatus
    claimed: bool
    wrong_direction: bool = False


def _to_row(
    record: ImportedTransaction, account_name: str, transaction_id: int | None
) -> ImportedRow:
    """Build the display row for one record."""
    return ImportedRow(
        id=record.id,
        date=record.date,
        amount=record.amount,
        name=record.name,
        memo=record.memo,
        reference=record.reference,
        fitid=record.fitid,
        source=record.source,
        status=record.status,
        account_id=record.account_id,
        account_name=account_name,
        entry_id=record.entry_id,
        transaction_id=transaction_id,
        booked_entry=record.booked_entry,
    )


def fetch_imported_rows(
    status: ImportStatus | Sequence[ImportStatus] | None = None,
    search: str | None = None,
) -> list[ImportedRow]:
    """Imported statement lines, in date order, each with its account.

    *status* narrows to one lifecycle stage, or to a set of stages (the
    review view's "Awaiting review" filter spans UNMATCHED and
    TENTATIVE_MATCH); *search* is a case-insensitive substring matched
    against the line's name, memo, reference, and FITID.
    """
    stmt = (
        select(ImportedTransaction, Account.name, Entry.transaction_id)
        .join(Account, ImportedTransaction.account_id == Account.id)
        .outerjoin(Entry, ImportedTransaction.entry_id == Entry.id)
    )
    if status is not None:
        stages = (
            [status] if isinstance(status, ImportStatus) else list(status)
        )
        stmt = stmt.where(ImportedTransaction.status.in_(stages))
    if search:
        pattern = f"%{search}%"
        stmt = stmt.where(
            ImportedTransaction.name.ilike(pattern)
            | ImportedTransaction.memo.ilike(pattern)
            | ImportedTransaction.reference.ilike(pattern)
            | ImportedTransaction.fitid.ilike(pattern)
        )
    with session_scope() as session:
        rows = session.execute(
            stmt.order_by(ImportedTransaction.date, ImportedTransaction.id)
        ).all()
    return [
        _to_row(record, account_name, transaction_id)
        for record, account_name, transaction_id in rows
    ]


def fetch_imported_record(import_id: int) -> ImportedRow | None:
    """One imported line with its account's name, or None if unknown."""
    stmt = (
        select(ImportedTransaction, Account.name, Entry.transaction_id)
        .join(Account, ImportedTransaction.account_id == Account.id)
        .outerjoin(Entry, ImportedTransaction.entry_id == Entry.id)
        .where(ImportedTransaction.id == import_id)
    )
    with session_scope() as session:
        row = session.execute(stmt).one_or_none()
    if row is None:
        return None
    record, account_name, transaction_id = row
    return _to_row(record, account_name, transaction_id)


def fetch_matched_entry_ids() -> set[int]:
    """Ids of entries that stand for an imported bank line.

    An entry is matched when an imported record links to it as its
    counterpart and the user has approved the match. Only MATCHED
    records count — a TENTATIVE_MATCH is a suggestion the user has not
    approved, so its suggested entry is not yet flagged as matched. This
    is the set of entries the ledger and statement tables flag.
    """
    with session_scope() as session:
        return {
            entry_id
            for entry_id in session.scalars(
                select(ImportedTransaction.entry_id).where(
                    ImportedTransaction.entry_id.is_not(None),
                    ImportedTransaction.status == ImportStatus.MATCHED,
                )
            )
            if entry_id is not None
        }


def fetch_entry_candidates(
    account_id: int, claimed_entry_ids: set[int]
) -> list[MatchCandidate]:
    """Entries on *account_id* as match candidates, with *claimed* marked.

    Shared by the imported-line and receipt pickers: each supplies the
    set of entry ids already claimed by its own kind of record. Ordered
    by date, then id.
    """
    with session_scope() as session:
        rows = session.execute(
            select(
                Entry.id,
                Transaction.date,
                Entry.amount,
                Entry.name,
                Entry.memo,
                Entry.status,
            )
            .join(Transaction, Entry.transaction_id == Transaction.id)
            .where(Entry.account_id == account_id)
            .order_by(Transaction.date, Entry.id)
        ).all()
    return [
        MatchCandidate(
            entry_id=entry_id,
            date=txn_date,
            amount=amount,
            name=name,
            memo=memo,
            status=EntryStatus(status),
            claimed=entry_id in claimed_entry_ids,
        )
        for entry_id, txn_date, amount, name, memo, status in rows
    ]


def fetch_match_candidates(account_id: int) -> list[MatchCandidate]:
    """Entries on the account a parked line could be matched to.

    Entries already linked to an import record come back with
    ``claimed`` set; they cannot be another line's counterpart, but they
    are listed so the picker can show them disabled rather than hiding
    them. Ordered by date, then id.
    """
    with session_scope() as session:
        # Only matched records claim an entry; a tentative match is a
        # suggestion the user has not approved, so it never blocks a pick.
        claimed_entry_ids = {
            entry_id
            for entry_id in session.scalars(
                select(ImportedTransaction.entry_id).where(
                    ImportedTransaction.entry_id.is_not(None),
                    ImportedTransaction.status == ImportStatus.MATCHED,
                )
            )
            if entry_id is not None
        }
    return fetch_entry_candidates(account_id, claimed_entry_ids)


def fetch_last_import_run() -> ImportRunRow | None:
    """The most recent import run, with its counts, or None if there are none.

    Runs are ordered by import time then id, so the newest wins. Empty
    runs — a re-import that skipped every line — never exist: the
    importers drop them, so this is always a run that recorded something.
    """
    with session_scope() as session:
        row = session.execute(
            select(ImportRun, Account.name)
            .join(Account, ImportRun.account_id == Account.id)
            .order_by(ImportRun.imported_at.desc(), ImportRun.id.desc())
            .limit(1)
        ).one_or_none()
        if row is None:
            return None
        run, account_name = row
        record_count = session.scalar(
            select(func.count())
            .select_from(ImportedTransaction)
            .where(ImportedTransaction.import_id == run.id)
        )
    return ImportRunRow(
        id=run.id,
        file_name=run.file_name,
        account_id=run.account_id,
        account_name=account_name,
        imported_at=run.imported_at,
        record_count=record_count or 0,
    )


def fetch_pending_review_count() -> int:
    """How many imported lines are awaiting review.

    Awaiting review means UNMATCHED (parked, no counterpart) or
    TENTATIVE_MATCH (a suggested counterpart the user has not approved
    yet). The Import source's badge counts these.
    """
    with session_scope() as session:
        return (
            session.scalar(
                select(func.count())
                .select_from(ImportedTransaction)
                .where(
                    ImportedTransaction.status.in_(
                        [ImportStatus.UNMATCHED, ImportStatus.TENTATIVE_MATCH]
                    )
                )
            )
            or 0
        )