"""Write operations for matching imported bank lines to entries."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import session_scope
from app.core.modify.accounts import locked_message
from app.core.schema import (
    Account,
    Entry,
    ImportedTransaction,
    ImportRun,
    Transaction,
)
from app.core.types import AccountSide, EntryStatus, ImportStatus
from app.i18n import format_placeholders


def unmatch_import(import_id: int) -> None:
    """Unlink an imported record from its counterpart entry.

    Unmatching only unlinks: both the record and the entry survive. The
    record returns to UNMATCHED, so the review UI can match it again,
    book it again, or exclude it; re-importing the file skips the line,
    record and all. A match's backfill is reverted on the entry it wrote
    — status demoted past CLEARED, and the FITID/reference/name/memo
    filled only where the entry held none — leaving the user's own edits
    alone; an entry booked from the record is left entirely alone, as it
    carries the line's fields of its own. Raises ValueError if the id is
    unknown or the record is not MATCHED.
    """
    with session_scope() as session:
        record = session.get(ImportedTransaction, import_id)
        if record is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching", "Imported transaction %1 was not found"
                    ),
                    repr(import_id),
                )
            )
        if record.status is not ImportStatus.MATCHED or record.entry_id is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching",
                        "Imported transaction %1 is not matched to an entry",
                    ),
                    repr(import_id),
                )
            )
        if not record.booked_entry and record.entry is not None:
            # Revert what the match wrote, leaving user changes alone.
            # A booked entry carries the line's fields of its own and is
            # left alone.
            entry = record.entry
            # Entry.status holds the enum's character, not the member;
            # compare by equality, as the deletion guard does.
            if entry.status == EntryStatus.CLEARED:
                entry.status = EntryStatus.UNSET
            if record.fitid is not None and entry.fitid == record.fitid:
                entry.fitid = None
            if (
                record.reference is not None
                and entry.reference == record.reference
            ):
                entry.reference = None
            if record.name is not None and entry.name == record.name:
                entry.name = None
            if record.memo is not None and entry.memo == record.memo:
                entry.memo = None
        record.entry = None
        record.status = ImportStatus.UNMATCHED


def _backfill_confirmed_entry(
    entry: Entry,
    fitid: str | None,
    reference: str | None,
    name: str | None,
    memo: str | None,
) -> None:
    """Mark an entry as confirmed by the bank line it matches.

    The entry becomes CLEARED — unless reconciled, which is locked — and
    picks up the line's FITID, reference, name, and memo where it holds
    none. The user's own text stays theirs; unmatching reverts what this
    writes. Entry.status holds the enum's character, not the member, so
    the comparison uses equality, as the deletion guard does.
    """
    if entry.status != EntryStatus.RECONCILED:
        entry.status = EntryStatus.CLEARED
    if fitid is not None and entry.fitid is None:
        entry.fitid = fitid
    if reference is not None and entry.reference is None:
        entry.reference = reference
    if name is not None and entry.name is None:
        entry.name = name
    if memo is not None and entry.memo is None:
        entry.memo = memo


def approve_tentative_match(import_id: int) -> None:
    """Approve a tentative match, confirming the entry the import found.

    The suggested entry is backfilled as the line's confirmation —
    cleared unless reconciled, taking the line's FITID and reference
    where empty — and the record becomes MATCHED. The approval is refused
    if the entry has since been claimed by another matched line: one
    entry stands for at most one bank line. Raises ValueError if the id
    is unknown, the record is not a tentative match, or its suggested
    entry is gone or already claimed.
    """
    with session_scope() as session:
        record = session.get(ImportedTransaction, import_id)
        if record is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching", "Imported transaction %1 was not found"
                    ),
                    repr(import_id),
                )
            )
        if record.status is not ImportStatus.TENTATIVE_MATCH:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching",
                        "Imported transaction %1 is not a tentative match",
                    ),
                    repr(import_id),
                )
            )
        entry = record.entry
        if entry is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching",
                        "Imported transaction %1 has no suggested entry",
                    ),
                    repr(import_id),
                )
            )
        # One entry stands for at most one bank line: refuse if another
        # matched line already claims it.
        claimed = session.scalar(
            select(func.count())
            .select_from(ImportedTransaction)
            .where(
                ImportedTransaction.entry_id == entry.id,
                ImportedTransaction.status == ImportStatus.MATCHED,
            )
        )
        if claimed:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching",
                        "Entry %1 already stands for another imported line",
                    ),
                    repr(entry.id),
                )
            )
        _backfill_confirmed_entry(
            entry, record.fitid, record.reference, record.name, record.memo
        )
        record.status = ImportStatus.MATCHED


def _awaiting_record(session: Session, import_id: int) -> ImportedTransaction:
    """The record for *import_id*, if it is awaiting review.

    Raises ValueError if the id is unknown or the record is not
    UNMATCHED or TENTATIVE_MATCH.
    """
    record = session.get(ImportedTransaction, import_id)
    if record is None:
        raise ValueError(
            format_placeholders(
                QCoreApplication.translate(
                    "matching", "Imported transaction %1 was not found"
                ),
                repr(import_id),
            )
        )
    if record.status not in (
        ImportStatus.UNMATCHED,
        ImportStatus.TENTATIVE_MATCH,
    ):
        raise ValueError(
            format_placeholders(
                QCoreApplication.translate(
                    "matching",
                    "Imported transaction %1 is not awaiting review",
                ),
                repr(import_id),
            )
        )
    return record


def _book_record(
    record: ImportedTransaction,
) -> tuple[Transaction, Entry]:
    """Book an awaiting-review record as a fresh entry and link it.

    The entry carries the record's own fields — date, amount, name,
    memo, reference, and FITID — cleared as an import would book it,
    and the account's locked guard applies here as everywhere new
    transactions land. A tentative match is released first: booking
    decides the line needs a fresh entry, so the suggested counterpart
    is let go — it was never modified, so there is nothing to revert.
    Returns the new transaction and the linked entry.
    """
    account = record.account
    if account.locked:
        raise ValueError(locked_message(account.name))
    # Release a tentative match: booking decides the line needs a
    # fresh entry, so the suggested counterpart is let go.
    record.entry = None
    txn = Transaction(date=record.date)
    entry = Entry(
        amount=record.amount,
        name=record.name,
        memo=record.memo,
        fitid=record.fitid,
        reference=record.reference,
        status=EntryStatus.CLEARED,
    )
    entry.transaction = txn
    account.entries.append(entry)
    record.entry = entry
    record.status = ImportStatus.MATCHED
    record.booked_entry = True
    return txn, entry


def book_import(import_id: int) -> int:
    """Book an awaiting-review line as a fresh entry and link it.

    The entry carries the line's own fields — date, amount, name, memo,
    reference, and FITID — cleared as an import would book it, and the
    account's locked guard applies here as everywhere new transactions
    land. A tentative match is released first: booking decides the line
    needs a fresh entry, so the suggested counterpart is let go — it was
    never modified, so there is nothing to revert. Returns the id of the
    new transaction, so a caller can open it (e.g. in the split dialog)
    to add counterpart legs. Raises ValueError if the id is unknown or
    the record is not awaiting review.
    """
    with session_scope() as session:
        record = _awaiting_record(session, import_id)
        txn, _ = _book_record(record)
        # Assign the transaction's id so it can be returned.
        session.flush()
        return txn.id


def balance_import(import_id: int, account_id: int) -> int:
    """Book an awaiting-review line and balance it against an account.

    The line is booked as a fresh entry exactly as book_import does —
    releasing a tentative match and linking the record — and a
    counterpart entry is then booked against *account_id* to cancel it,
    so the new transaction balances on the spot. The counterpart leg
    copies the line's name and memo, mirroring add_counterpart_entry.
    Both accounts' locked guards apply: the line's own account takes a
    new entry as much as the chosen one does. Returns the id of the new
    transaction. Raises ValueError if the id is unknown, the record is
    not awaiting review, the line is zero (there is nothing to cancel),
    the account is unknown, or either account is locked.
    """
    with session_scope() as session:
        record = _awaiting_record(session, import_id)
        account = session.get(Account, account_id)
        if account is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching", "Account %1 was not found"
                    ),
                    repr(account_id),
                )
            )
        if record.amount == 0:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching",
                        "Imported transaction %1 is zero and needs no "
                        "counterpart",
                    ),
                    repr(import_id),
                )
            )
        if account.locked:
            raise ValueError(locked_message(account.name))
        txn, entry = _book_record(record)
        # The booked entry's signed amount on the debit-positive scale
        # is the whole imbalance; the counterpart leg contributes the
        # negation, its stored sign flipped again for a credit-side
        # account (see add_counterpart_entry).
        imbalance = (
            entry.amount
            if record.account.side == AccountSide.DEBIT
            else -entry.amount
        )
        amount = (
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
        # Assign the transaction's id so it can be returned.
        session.flush()
        return txn.id


def exclude_import(import_id: int) -> None:
    """Mark an awaiting-review line as excluded; no counterpart entry.

    A tentative match is released first: excluding decides the line needs
    no counterpart, so the suggested entry is let go — it was never
    modified. Raises ValueError if the id is unknown or the record is
    not awaiting review — a matched line must be unmatched first.
    """
    with session_scope() as session:
        record = session.get(ImportedTransaction, import_id)
        if record is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching", "Imported transaction %1 was not found"
                    ),
                    repr(import_id),
                )
            )
        if record.status not in (
            ImportStatus.UNMATCHED,
            ImportStatus.TENTATIVE_MATCH,
        ):
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching",
                        "Imported transaction %1 is not awaiting review",
                    ),
                    repr(import_id),
                )
            )
        record.entry = None
        record.status = ImportStatus.EXCLUDED


def restore_import(import_id: int) -> None:
    """Return an excluded line to awaiting review.

    Raises ValueError if the id is unknown or the record is not excluded.
    """
    with session_scope() as session:
        record = session.get(ImportedTransaction, import_id)
        if record is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching", "Imported transaction %1 was not found"
                    ),
                    repr(import_id),
                )
            )
        if record.status is not ImportStatus.EXCLUDED:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching",
                        "Imported transaction %1 is not excluded",
                    ),
                    repr(import_id),
                )
            )
        record.status = ImportStatus.UNMATCHED


def match_import(import_id: int, entry_id: int) -> None:
    """Link an awaiting-review line to an existing entry.

    The entry must sit on the line's account and not already stand for
    another matched imported line: one entry is at most one bank line.
    A tentative match is replaced — the suggested entry is let go, it was
    never modified, and the newly picked one takes its place. The entry
    is backfilled as the line's confirmation — cleared unless reconciled,
    taking the line's FITID and reference where empty — and the record
    becomes MATCHED without booking anything new. Raises ValueError if
    the record is not awaiting review, the entry is unknown or sits on
    another account, or it is already claimed by another matched line.
    """
    with session_scope() as session:
        record = session.get(ImportedTransaction, import_id)
        if record is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching", "Imported transaction %1 was not found"
                    ),
                    repr(import_id),
                )
            )
        if record.status not in (
            ImportStatus.UNMATCHED,
            ImportStatus.TENTATIVE_MATCH,
        ):
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching",
                        "Imported transaction %1 is not awaiting review",
                    ),
                    repr(import_id),
                )
            )
        entry = session.get(Entry, entry_id)
        if entry is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching", "Entry %1 was not found"
                    ),
                    repr(entry_id),
                )
            )
        if entry.account_id != record.account_id:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching", "Entry %1 must sit on the line's account"
                    ),
                    repr(entry_id),
                )
            )
        # One entry stands for at most one bank line: refuse if another
        # matched line already claims it. Tentative matches do not claim
        # an entry, so they never block a match.
        claimed = session.scalar(
            select(func.count())
            .select_from(ImportedTransaction)
            .where(
                ImportedTransaction.entry_id == entry_id,
                ImportedTransaction.status == ImportStatus.MATCHED,
            )
        )
        if claimed:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching",
                        "Entry %1 already stands for another imported line",
                    ),
                    repr(entry_id),
                )
            )
        _backfill_confirmed_entry(
            entry, record.fitid, record.reference, record.name, record.memo
        )
        record.entry = entry
        record.status = ImportStatus.MATCHED


def undo_import(import_id: int) -> int:
    """Undo a whole import run: remove the records it created.

    This is the deliberate reversal of an import — distinct from Unmatch,
    which is a per-line review action that keeps both sides alive. Every
    record the run created is removed, whatever its state, and the run
    itself goes too, so re-importing the file can recreate them. Entries
    are never touched: an import books nothing, and a tentative match
    leaves its suggested entry unmodified, so there is nothing to undo on
    the ledger side. Returns the number of records undone.

    Raises ValueError if the id is unknown.
    """
    with session_scope() as session:
        run = session.get(ImportRun, import_id)
        if run is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "matching", "Import run %1 was not found"
                    ),
                    repr(import_id),
                )
            )
        records = session.scalars(
            select(ImportedTransaction).where(
                ImportedTransaction.import_id == import_id
            )
        ).all()
        removed = 0
        for record in records:
            session.delete(record)
            removed += 1
        session.delete(run)
        return removed
