"""Match-or-park logic shared by the QFX and QIF importers.

Each parsed statement line is resolved against the database as either a
new record awaiting the user's review or a skip because the line was
already imported. A new line never books an entry of its own: when
exactly one unclaimed entry matches it, the line becomes a tentative
match pointing at that entry for the user to approve; otherwise it is
parked for a decision. The permanent record written for every line is
what makes the skipping stable: it outlives the entries it relates to,
so editing or deleting an entry never makes an already-imported line
importable again.
"""

from __future__ import annotations

import hashlib
from datetime import date, timedelta
from typing import Literal, NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.schema import Account, Entry, ImportedTransaction, Transaction
from app.core.types import AccountSide, Amount, ImportStatus

# What resolve_line decided about one line: a record was written
# awaiting review ("imported"), or the line was already recorded
# ("skipped").
type Outcome = Literal["imported", "skipped"]

# How far apart a statement line's date and an entry's date may be and
# still count as the same transaction. Bank posted dates often lag a
# hand-entered date by a day or two, so the auto-match brackets the line's
# date by this window rather than requiring an exact day.
DATE_MATCH_WINDOW = timedelta(days=3)


class StatementLine(NamedTuple):
    """One statement line as the file carried it, ready to resolve.

    ``amount`` is already expressed as an Amount — signed relative to the
    account's natural balance (see line_amount) — so matching and booking
    compare it directly against entries.
    """

    date: date
    amount: Amount
    name: str | None
    memo: str | None
    reference: str | None
    # A QFX line carries the bank's FITID; a QIF line has none.
    fitid: str | None


def line_amount(amount: Amount, account: Account) -> Amount:
    """Convert a statement amount to the account's Amount convention.

    Statement files sign a line from the customer's perspective — money
    leaving the account is negative and money entering it positive (an
    OFX credit-card purchase is negative, a payment positive; QIF follows
    the same convention). An Amount is signed relative to the account's
    natural balance, which coincides on a debit-side account and is
    inverted on a credit-side one. Flip the sign for credit-side accounts
    so matching and booking compare like with like.
    """
    return amount if account.side == AccountSide.DEBIT else -amount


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
    which stays unmatched — the review UI's actions are how it is
    settled. A new line never books an entry of its own: when exactly
    one unclaimed entry on the account matches it — same amount, date
    within DATE_MATCH_WINDOW — the line becomes a tentative match
    pointing at that entry for the user to approve, leaving the entry
    untouched; otherwise it is parked for review rather than guessed.
    Either way the record starts life awaiting the user's decision.
    """
    record = session.scalars(
        select(ImportedTransaction).where(
            ImportedTransaction.account_id == account.id,
            ImportedTransaction.source_key == key,
        )
    ).one_or_none()
    if record is not None:
        # Already handled — matched, excluded, parked, or unmatched on
        # purpose — so re-importing leaves it alone.
        return "skipped"

    candidates = _unclaimed_matches(session, account, line)
    if len(candidates) == 1:
        # The line logically matches one pre-existing entry — typically
        # one entered by hand. Link it as a tentative match for the user
        # to approve; the entry is left untouched until they do.
        _add_record(
            session,
            account,
            key,
            line,
            source,
            candidates[0],
            status=ImportStatus.TENTATIVE_MATCH,
            import_id=import_id,
        )
        return "imported"
    # No candidate, or several: park the line for the review UI to
    # settle rather than guess.
    _add_record(
        session,
        account,
        key,
        line,
        source,
        None,
        status=ImportStatus.UNMATCHED,
        import_id=import_id,
    )
    return "imported"


def _unclaimed_matches(
    session: Session, account: Account, line: StatementLine
) -> list[Entry]:
    """Entries the line could logically match.

    Same account, an amount equal to the line's, a date within
    DATE_MATCH_WINDOW of the line's, and not already claimed by a
    matched imported record: one entry stands for at most one bank line,
    so a line may never claim a counterpart another line already owns.
    Tentative matches do not claim an entry — they are suggestions the
    user has not approved — so they never block a match.
    """
    claimed_entry_ids = (
        select(ImportedTransaction.entry_id)
        .where(
            ImportedTransaction.entry_id.is_not(None),
            ImportedTransaction.status == ImportStatus.MATCHED,
        )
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
                ~Entry.id.in_(claimed_entry_ids),
            )
        )
    )


def _add_record(
    session: Session,
    account: Account,
    key: str,
    line: StatementLine,
    source: str,
    entry: Entry | None,
    *,
    status: ImportStatus,
    import_id: int,
) -> ImportedTransaction:
    """Write the permanent record of the line.

    *status* is the record's place in its lifecycle; *import_id* ties the
    record to the import run it came from, so the run can be undone as a
    whole. An import never books an entry, so the record's booked_entry
    flag starts False; the review UI's Book action sets it later. The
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
        booked_entry=False,
        import_id=import_id,
    )
    session.add(record)
    return record