"""Match-or-book logic shared by the QFX and QIF importers.

Each parsed statement line is resolved against the database in one of
four ways: booked as a new entry, linked to a pre-existing entry the
line logically matches, parked for review because several entries could
match it, or skipped because the line was already imported. The
permanent record written for every line is what makes the skipping
stable: it outlives the entries it relates to, so editing or deleting
an entry never makes an already-imported line importable again.
"""

from __future__ import annotations

import hashlib
from datetime import date, timedelta
from typing import Literal, NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.mutate import _backfill_confirmed_entry
from app.core.schema import Account, Entry, ImportedTransaction, Transaction
from app.core.types import Amount, EntryStatus, ImportStatus

# What resolve_line decided about one line: booked fresh, linked to an
# existing entry, parked for review, or skipped as already imported.
type Outcome = Literal["imported", "linked", "parked", "skipped"]

# How far apart a statement line's date and an entry's date may be and
# still count as the same transaction. Bank posted dates often lag a
# hand-entered date by a day or two, so the auto-match brackets the line's
# date by this window rather than requiring an exact day.
DATE_MATCH_WINDOW = timedelta(days=3)


class StatementLine(NamedTuple):
    """One statement line as the file carried it, ready to resolve."""

    date: date
    amount: Amount
    name: str | None
    memo: str | None
    reference: str | None
    # A QFX line carries the bank's FITID; a QIF line has none.
    fitid: str | None


def source_key(
    txn_date: date, amount: Amount, reference: str | None, name: str | None
) -> str:
    """The identity a line without a bank-supplied FITID is tracked by.

    A hash of the fields duplicate matching has always used (date,
    amount, reference, name) — stable across re-imports of the same
    file, and independent of later edits to any entry it matched.
    """
    payload = (
        f"{txn_date.isoformat()}|{int(amount * 100)}"
        f"|{reference or ''}|{name or ''}"
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def resolve_line(
    session: Session,
    account: Account,
    key: str,
    line: StatementLine,
    source: str,
    import_id: int,
) -> Outcome:
    """Resolve one statement line against *account*; returns the outcome.

    The caller supplies the identity *key* — the line's FITID when it
    carries one, the heuristic source_key otherwise — the file kind
    *source*, and the *import_id* of the import run this line belongs to.
    A line whose key is already recorded is skipped, so re-importing a
    file never duplicates it; that includes a line the user unmatched,
    which stays unmatched — the review UI's Book action is how it books
    again. A new line matches the unclaimed entries on the account whose
    date falls within DATE_MATCH_WINDOW of the line's and whose amount
    is equal: exactly one becomes its counterpart (linked, no entry
    booked), none books a fresh entry, and several leave it parked for
    review rather than guessed.
    """
    record = session.scalars(
        select(ImportedTransaction).where(
            ImportedTransaction.account_id == account.id,
            ImportedTransaction.source_key == key,
        )
    ).one_or_none()
    if record is not None:
        # Already handled — matched, ignored, parked, or unmatched on
        # purpose — so re-importing leaves it alone.
        return "skipped"

    candidates = _unclaimed_matches(session, account, line)
    if len(candidates) == 1:
        # The line logically matches a pre-existing entry — typically one
        # entered by hand — so it links instead of booking a duplicate.
        entry = candidates[0]
        _backfill_confirmed_entry(entry, line.fitid, line.reference)
        _add_record(
            session,
            account,
            key,
            line,
            source,
            entry,
            booked=False,
            status=ImportStatus.MATCHED,
            import_id=import_id,
        )
        return "linked"
    if candidates:
        # Ambiguous: several entries could be the counterpart. Park it
        # rather than guess, for the review UI to settle.
        _add_record(
            session,
            account,
            key,
            line,
            source,
            None,
            booked=False,
            status=ImportStatus.UNMATCHED,
            import_id=import_id,
        )
        return "parked"
    entry = _create_entry(session, account, line)
    _add_record(
        session,
        account,
        key,
        line,
        source,
        entry,
        booked=True,
        status=ImportStatus.MATCHED,
        import_id=import_id,
    )
    return "imported"


def _unclaimed_matches(
    session: Session, account: Account, line: StatementLine
) -> list[Entry]:
    """Entries the line could logically match.

    Same account, an amount equal to the line's, a date within
    DATE_MATCH_WINDOW of the line's, and not already linked to an
    imported record: one entry stands for at most one bank line, so a
    line may never claim a counterpart another line already owns.
    """
    linked_entry_ids = (
        select(ImportedTransaction.entry_id)
        .where(ImportedTransaction.entry_id.is_not(None))
    )
    return list(
        session.scalars(
            select(Entry)
            .join(Transaction, Entry.transaction_id == Transaction.id)
            .where(
                Entry.account_id == account.id,
                Transaction.date >= line.date - DATE_MATCH_WINDOW,
                Transaction.date <= line.date + DATE_MATCH_WINDOW,
                Entry.amount == line.amount,
                ~Entry.id.in_(linked_entry_ids),
            )
        )
    )


def _create_entry(
    session: Session, account: Account, line: StatementLine
) -> Entry:
    """Book a fresh entry for the line, cleared as every import books."""
    entry = Entry(
        amount=line.amount,
        name=line.name,
        memo=line.memo,
        fitid=line.fitid,
        reference=line.reference,
        status=EntryStatus.CLEARED,
    )
    entry.transaction = Transaction(date=line.date)
    account.entries.append(entry)
    return entry


def _add_record(
    session: Session,
    account: Account,
    key: str,
    line: StatementLine,
    source: str,
    entry: Entry | None,
    *,
    booked: bool,
    status: ImportStatus,
    import_id: int,
) -> ImportedTransaction:
    """Write the permanent record of the line.

    *booked* marks whether the counterpart entry was created by this
    import (as opposed to linked to a pre-existing one); *status* is the
    record's place in its lifecycle; *import_id* ties the record to the
    import run it came from, so the run can be undone as a whole. The
    entry is attached by identity so the record links even before the
    surrounding flush assigns ids.
    """
    record = ImportedTransaction(
        account_id=account.id,
        source=source,
        source_key=key,
        fitid=line.fitid,
        date=line.date,
        amount=line.amount,
        name=line.name,
        memo=line.memo,
        reference=line.reference,
        status=status,
        entry=entry,
        booked_entry=booked,
        import_id=import_id,
    )
    session.add(record)
    return record