# pyright: reportOptionalMemberAccess=false
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from app.core.database import initialize
from app.core.fetch import (
    fetch_imported_record,
    fetch_imported_rows,
    fetch_last_import_run,
    fetch_match_candidates,
    fetch_pending_review_count,
)
from app.core.ingest.matching import source_key
from app.core.ingest.qfx import import_qfx
from app.core.ingest.qif import import_qif
from app.core.modify.accounts import delete_account
from app.core.modify.matching import (
    approve_tentative_match,
    balance_import,
    book_import,
    exclude_import,
    match_import,
    restore_import,
    undo_import,
    unmatch_import,
)
from app.core.modify.transactions import delete_entries
from app.core.schema import (
    Account,
    Entry,
    ImportedTransaction,
    Transaction,
)
from app.core.types import AccountSide, EntryStatus, ImportStatus

TEST_FILES = Path(__file__).parents[1] / "test_files"
BANK_QFX = TEST_FILES / "sample-bank-statement.qfx"

# The first line of the sample bank statement: a 3850.00 payroll deposit
# on 2025-01-02 carrying the FITID below.
FIRST_LINE_DATE = date(2025, 1, 2)
FIRST_LINE_AMOUNT = Decimal("3850.00")
FIRST_LINE_FITID = "3hdsutd88xk00"


def _cash_db(tmp_path):
    """A default database holding a single Cash account."""
    return initialize(
        tmp_path / "test.books",
        [Account(name="Cash", side=AccountSide.DEBIT)],
    )


def _account_id(db, name: str) -> int:
    with db.session_scope() as session:
        return session.scalars(
            select(Account).where(Account.name == name)
        ).one().id


def _add_account(
    db, name: str, side: AccountSide, locked: bool = False
) -> int:
    """Add a leaf account and return its id."""
    with db.session_scope() as session:
        account = Account(name=name, side=side, locked=locked)
        session.add(account)
        session.flush()
        return account.id


def _add_entry(
    db,
    account_id: int,
    txn_date: date,
    amount: Decimal,
    name: str | None = None,
    reference: str | None = None,
    fitid: str | None = None,
    status: EntryStatus = EntryStatus.UNSET,
) -> int:
    """Book one manual entry on the account; returns its id."""
    with db.session_scope() as session:
        account = session.get(Account, account_id)
        entry = Entry(
            amount=amount,
            name=name,
            reference=reference,
            fitid=fitid,
            status=status,
        )
        entry.transaction = Transaction(date=txn_date)
        account.entries.append(entry)
        session.flush()
        return entry.id


def _records(db) -> list[ImportedTransaction]:
    # The entries are eager-loaded so the records stay readable after
    # the session closes.
    with db.session_scope() as session:
        return list(
            session.scalars(
                select(ImportedTransaction).options(
                    joinedload(ImportedTransaction.entry)
                )
            )
        )


def _entry_count(db, account_id: int) -> int:
    with db.session_scope() as session:
        return len(
            session.scalars(
                select(Entry).where(Entry.account_id == account_id)
            ).all()
        )


def _write_qif(tmp_path, body: str) -> Path:
    path = tmp_path / "lines.qif"
    path.write_text(body, encoding="utf-8")
    return path


def _ambiguous_db(tmp_path) -> SimpleNamespace:
    """A database where the first sample line is parked.

    Two identical manual entries make the line ambiguous, so the import
    parks it; the rest park too, finding no counterpart. The handles
    identify the parked record and both candidate entries.
    """
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    first_id = _add_entry(
        db, cash_id, FIRST_LINE_DATE, FIRST_LINE_AMOUNT, name="First"
    )
    second_id = _add_entry(
        db, cash_id, FIRST_LINE_DATE, FIRST_LINE_AMOUNT, name="Second"
    )
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    record = next(
        record
        for record in _records(db)
        if record.status is ImportStatus.UNMATCHED
    )
    return SimpleNamespace(
        db=db,
        cash_id=cash_id,
        record_id=record.id,
        first_id=first_id,
        second_id=second_id,
    )


# --- Schema ---


def test_duplicate_source_key_is_rejected(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    with pytest.raises(IntegrityError), db.session_scope() as session:
        session.add_all(
            [
                ImportedTransaction(
                    account_id=cash_id,
                    source="QFX",
                    source_key="dup",
                    date=FIRST_LINE_DATE,
                    amount=FIRST_LINE_AMOUNT,
                    status=ImportStatus.MATCHED,
                ),
                ImportedTransaction(
                    account_id=cash_id,
                    source="QFX",
                    source_key="dup",
                    date=FIRST_LINE_DATE,
                    amount=FIRST_LINE_AMOUNT,
                    status=ImportStatus.MATCHED,
                ),
            ]
        )
        session.flush()


def test_same_key_under_different_accounts_is_allowed(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        [
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Savings", side=AccountSide.DEBIT),
        ],
    )
    with db.session_scope() as session:
        ids = {
            account.name: account.id
            for account in session.scalars(select(Account))
        }
        for name in ("Cash", "Savings"):
            session.add(
                ImportedTransaction(
                    account_id=ids[name],
                    source="QFX",
                    source_key="same",
                    date=FIRST_LINE_DATE,
                    amount=FIRST_LINE_AMOUNT,
                    status=ImportStatus.MATCHED,
                )
            )
        session.flush()


def test_account_deletion_deletes_its_records(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    # An account holding entries cannot be deleted, so clear them the
    # ordinary way — demote past CLEARED, then delete — which unlinks
    # every record on the way; the account then takes the records with
    # it.
    with db.session_scope() as session:
        entries = session.scalars(
            select(Entry).where(Entry.account_id == cash_id)
        ).all()
        entry_ids = [entry.id for entry in entries]
        for entry in entries:
            entry.status = EntryStatus.UNSET
    delete_entries(entry_ids)
    delete_account(cash_id)
    with db.session_scope() as session:
        assert session.scalars(select(ImportedTransaction)).all() == []


# --- QFX resolution ---


def test_import_parks_every_line_and_records_it(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")

    result = import_qfx(BANK_QFX, Account(id=cash_id), db)

    assert (result.imported, result.matched) == (20, 0)
    records = _records(db)
    assert len(records) == 20
    assert {record.source_key for record in records} >= {FIRST_LINE_FITID}
    # With no entries on the account, no line finds a counterpart: every
    # one is parked awaiting review, and the import booked nothing.
    assert all(record.status is ImportStatus.UNMATCHED for record in records)
    assert all(not record.booked_entry for record in records)
    assert all(record.entry_id is None for record in records)
    assert all(record.imported_at is not None for record in records)
    assert _entry_count(db, cash_id) == 0


def test_reimport_skips_recorded_lines(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")

    import_qfx(BANK_QFX, Account(id=cash_id), db)
    second = import_qfx(BANK_QFX, Account(id=cash_id), db)

    assert (second.imported, second.matched) == (0, 20)
    assert len(_records(db)) == 20
    assert _entry_count(db, cash_id) == 0


def test_manual_entry_becomes_a_tentative_match(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    # A hand-entered entry the first sample line logically matches.
    manual_id = _add_entry(
        db,
        cash_id,
        FIRST_LINE_DATE,
        FIRST_LINE_AMOUNT,
        name="My deposit",
    )

    result = import_qfx(BANK_QFX, Account(id=cash_id), db)

    assert (result.imported, result.matched) == (20, 0)
    with db.session_scope() as session:
        manual = session.get(Entry, manual_id)
        # The tentative match leaves the user's entry untouched until
        # they approve it.
        assert manual.fitid is None
        assert manual.status == EntryStatus.UNSET
        assert manual.name == "My deposit"
    # No duplicate was booked: only the manual entry exists.
    assert _entry_count(db, cash_id) == 1

    record = next(
        record for record in _records(db) if record.fitid == FIRST_LINE_FITID
    )
    # The line is a tentative match pointing at the manual entry...
    assert record.status is ImportStatus.TENTATIVE_MATCH
    assert record.booked_entry is False
    assert record.entry_id == manual_id
    # ...while the other lines, finding no counterpart, are parked.
    others = [r for r in _records(db) if r.fitid != FIRST_LINE_FITID]
    assert all(r.status is ImportStatus.UNMATCHED for r in others)


def test_manual_entry_with_other_amount_does_not_match(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    _add_entry(
        db,
        cash_id,
        FIRST_LINE_DATE,
        Decimal("3850.01"),
        name="My deposit",
    )

    result = import_qfx(BANK_QFX, Account(id=cash_id), db)

    assert (result.imported, result.matched) == (20, 0)
    record = next(
        record for record in _records(db) if record.fitid == FIRST_LINE_FITID
    )
    # The manual entry's amount differs, so it is not a counterpart: the
    # line is parked, and nothing was booked.
    assert record.status is ImportStatus.UNMATCHED
    assert record.entry_id is None
    assert _entry_count(db, cash_id) == 1


def test_ambiguous_line_is_parked(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    _add_entry(
        db, cash_id, FIRST_LINE_DATE, FIRST_LINE_AMOUNT, name="First"
    )
    _add_entry(
        db, cash_id, FIRST_LINE_DATE, FIRST_LINE_AMOUNT, name="Second"
    )

    result = import_qfx(BANK_QFX, Account(id=cash_id), db)

    assert (result.imported, result.matched) == (20, 0)
    # Neither candidate was touched, and nothing new was booked for the
    # ambiguous line.
    with db.session_scope() as session:
        for name in ("First", "Second"):
            entry = session.scalars(
                select(Entry).where(
                    Entry.account_id == cash_id, Entry.name == name
                )
            ).one()
            assert entry.status == EntryStatus.UNSET
            assert entry.fitid is None
    record = next(
        record
        for record in _records(db)
        if record.fitid == FIRST_LINE_FITID
    )
    assert record.status is ImportStatus.UNMATCHED
    assert record.booked_entry is False
    assert record.entry_id is None


def test_legacy_fitid_entry_blocks_rebooking(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    # An entry carrying the FITID, booked before the record table
    # existed: no record backs it, but the import still honors it.
    _add_entry(
        db,
        cash_id,
        FIRST_LINE_DATE,
        FIRST_LINE_AMOUNT,
        name="Old import",
        fitid=FIRST_LINE_FITID,
    )

    result = import_qfx(BANK_QFX, Account(id=cash_id), db)

    assert (result.imported, result.matched) == (19, 1)
    assert len(_records(db)) == 19


def test_credit_side_account_flips_signs_for_matching_and_booking(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        [Account(name="Credit Card", side=AccountSide.CREDIT)],
    )
    card_id = _account_id(db, "Credit Card")
    # The first line's TRNAMT is +3850.00; on a credit-side account that
    # is a payment — a negative Amount, which the manual entry mirrors.
    manual_id = _add_entry(
        db, card_id, FIRST_LINE_DATE, -FIRST_LINE_AMOUNT, name="Payment"
    )
    import_qfx(BANK_QFX, Account(id=card_id), db)

    record = next(
        record for record in _records(db) if record.fitid == FIRST_LINE_FITID
    )
    assert record.amount == -FIRST_LINE_AMOUNT
    assert record.status is ImportStatus.TENTATIVE_MATCH
    assert record.entry_id == manual_id

    # A card charge — negative TRNAMT in the file — normalizes to a
    # positive Amount and books as a credit increasing what the card owes.
    charge = next(
        record for record in _records(db) if record.fitid == "1uwatnrqmon40"
    )
    assert charge.amount == Decimal("128.50")
    book_import(charge.id)
    with db.session_scope() as session:
        live = session.get(ImportedTransaction, charge.id)
        assert live.entry is not None
        assert live.entry.amount == Decimal("128.50")


def test_qfx_line_without_fitid_is_tracked_by_hash(tmp_path):
    path = tmp_path / "bare.qfx"
    path.write_text(
        "<STMTTRN><DTPOSTED>20250301<TRNAMT>10.00</TRNAMT>"
        "<NAME>Coffee</NAME></STMTTRN>",
        encoding="utf-8",
    )
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")

    first = import_qfx(path, Account(id=cash_id), db)
    assert first.imported == 1
    record = _records(db)[0]
    assert record.fitid is None
    assert record.source_key == source_key(
        date(2025, 3, 1), Decimal("10.00"), None, "Coffee"
    )

    # Re-importing the same file skips the line, hash identity and all.
    second = import_qfx(path, Account(id=cash_id), db)
    assert (second.imported, second.matched) == (0, 1)


# --- QIF resolution ---


def test_qif_line_matching_edited_manual_entry_is_tentative(tmp_path):
    # The line is "x"; the manual entry kept the date and amount but was
    # renamed, so the field-key scan misses it and the amount-and-date
    # match makes it a tentative match instead.
    path = _write_qif(tmp_path, "!Type:Bank\nD1/1/2026\nT5.00\nP x\n^\n")
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    manual_id = _add_entry(
        db, cash_id, date(2026, 1, 1), Decimal("5.00"), name="Manual name"
    )

    result = import_qif(path, Account(id=cash_id), db)

    assert (result.imported, result.matched) == (1, 0)
    with db.session_scope() as session:
        manual = session.get(Entry, manual_id)
        # The tentative match leaves the entry untouched until approved.
        assert manual.status == EntryStatus.UNSET
        assert manual.name == "Manual name"
    record = _records(db)[0]
    assert record.source == "QIF"
    assert record.status is ImportStatus.TENTATIVE_MATCH
    assert record.booked_entry is False
    assert record.entry_id == manual_id


def test_qif_line_matching_manual_entry_fields_is_duplicate(tmp_path):
    path = _write_qif(tmp_path, "!Type:Bank\nD1/1/2026\nT5.00\nP x\n^\n")
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    _add_entry(db, cash_id, date(2026, 1, 1), Decimal("5.00"), name="x")

    result = import_qif(path, Account(id=cash_id), db)

    # The entry's fields already give the line's identity: a duplicate.
    assert (result.imported, result.matched) == (0, 1)


# --- Unmatching ---


def test_unmatch_booked_record_leaves_entry_alive(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    record = next(
        record
        for record in _records(db)
        if record.fitid == FIRST_LINE_FITID
    )
    # Book the line: it becomes a matched record with a booked entry.
    book_import(record.id)
    record = next(
        record
        for record in _records(db)
        if record.fitid == FIRST_LINE_FITID
    )
    record_id = record.id
    entry_id = record.entry_id

    unmatch_import(record_id)

    with db.session_scope() as session:
        # Unmatch only unlinks: the booked entry survives, untouched.
        entry = session.get(Entry, entry_id)
        assert entry is not None
        assert entry.status == EntryStatus.CLEARED
        assert entry.fitid == FIRST_LINE_FITID
        record = session.get(ImportedTransaction, record_id)
        assert record.status is ImportStatus.UNMATCHED
        assert record.entry_id is None

    # Re-importing skips the line, record and all; the review UI's
    # Book action is how it books again.
    result = import_qfx(BANK_QFX, Account(id=cash_id), db)
    assert (result.imported, result.matched) == (0, 20)
    with db.session_scope() as session:
        record = session.get(ImportedTransaction, record_id)
        assert record.status is ImportStatus.UNMATCHED
    assert _entry_count(db, cash_id) == 1


def test_unmatch_manual_match_keeps_entry_and_reverts_backfill(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    manual_id = _add_entry(
        db,
        cash_id,
        FIRST_LINE_DATE,
        FIRST_LINE_AMOUNT,
        name="My deposit",
    )
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    record = next(
        record
        for record in _records(db)
        if record.fitid == FIRST_LINE_FITID
    )
    # Approve the tentative match: it backfills the manual entry.
    approve_tentative_match(record.id)
    with db.session_scope() as session:
        manual = session.get(Entry, manual_id)
        assert manual.status == EntryStatus.CLEARED
        assert manual.fitid == FIRST_LINE_FITID

    unmatch_import(record.id)

    with db.session_scope() as session:
        manual = session.get(Entry, manual_id)
        # The manual entry survives; the match's backfill is reverted.
        assert manual.status == EntryStatus.UNSET
        assert manual.fitid is None
        assert manual.name == "My deposit"
        record = session.get(ImportedTransaction, record.id)
        assert record.status is ImportStatus.UNMATCHED
        assert record.entry_id is None

    # Re-importing does not re-match: the user unmatched it deliberately.
    result = import_qfx(BANK_QFX, Account(id=cash_id), db)
    assert (result.imported, result.matched) == (0, 20)


def test_match_backfills_empty_name_and_memo(tmp_path):
    """An entry with empty name/memo picks up the line's when matched."""
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    # A manual entry with no name or memo, matching the Electric Company
    # line (2025-01-08, -128.50, "Monthly electric bill").
    manual_id = _add_entry(db, cash_id, date(2025, 1, 8), Decimal("-128.50"))
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    record = next(
        record
        for record in _records(db)
        if record.fitid == "1uwatnrqmon40"
    )

    approve_tentative_match(record.id)

    with db.session_scope() as session:
        manual = session.get(Entry, manual_id)
        # The empty name and memo are backfilled from the line.
        assert manual.name == "Electric Company"
        assert manual.memo == "Monthly electric bill"

    unmatch_import(record.id)

    with db.session_scope() as session:
        manual = session.get(Entry, manual_id)
        # Unmatching reverts the backfill.
        assert manual.name is None
        assert manual.memo is None


def test_match_keeps_existing_name_and_memo(tmp_path):
    """The backfill fills gaps only: the user's own text stays theirs."""
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    manual_id = _add_entry(
        db,
        cash_id,
        date(2025, 1, 8),
        Decimal("-128.50"),
        name="My electric bill",
    )
    with db.session_scope() as session:
        session.get(Entry, manual_id).memo = "Paid online"
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    record = next(
        record
        for record in _records(db)
        if record.fitid == "1uwatnrqmon40"
    )

    approve_tentative_match(record.id)

    with db.session_scope() as session:
        manual = session.get(Entry, manual_id)
        # The user's name and memo are untouched by the backfill.
        assert manual.name == "My electric bill"
        assert manual.memo == "Paid online"


def test_unmatch_reconciled_entry_leaves_it_alive(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    record = next(
        record
        for record in _records(db)
        if record.fitid == FIRST_LINE_FITID
    )
    # Book the line, then reconcile its entry.
    book_import(record.id)
    with db.session_scope() as session:
        live = session.get(ImportedTransaction, record.id)
        entry_id = live.entry_id
        live.entry.status = EntryStatus.RECONCILED

    unmatch_import(record.id)

    # Unmatch is a pure unlink even against a finalized entry: the
    # booked entry survives, still reconciled and untouched.
    with db.session_scope() as session:
        entry = session.get(Entry, entry_id)
        assert entry is not None
        assert entry.status == EntryStatus.RECONCILED
        record = session.get(ImportedTransaction, record.id)
        assert record.status is ImportStatus.UNMATCHED
        assert record.entry_id is None


def test_unmatch_unknown_id_is_refused(tmp_path):
    # _cash_db activates the default database unmatch_import needs.
    _cash_db(tmp_path)
    with pytest.raises(ValueError):
        unmatch_import(999)


def test_unmatch_parked_record_is_refused(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    _add_entry(db, cash_id, FIRST_LINE_DATE, FIRST_LINE_AMOUNT, name="First")
    _add_entry(db, cash_id, FIRST_LINE_DATE, FIRST_LINE_AMOUNT, name="Second")
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    parked = next(
        record
        for record in _records(db)
        if record.status is ImportStatus.UNMATCHED
    )

    # A parked record has nothing to unmatch.
    with pytest.raises(ValueError):
        unmatch_import(parked.id)


# --- Entry deletion unlinks ---


def test_deleting_entry_unlinks_its_record(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    entry_id = _add_entry(
        db, cash_id, FIRST_LINE_DATE, FIRST_LINE_AMOUNT, name="Manual"
    )
    with db.session_scope() as session:
        account = session.get(Account, cash_id)
        entry = session.get(Entry, entry_id)
        session.add(
            ImportedTransaction(
                account_id=account.id,
                source="QFX",
                source_key="k",
                date=FIRST_LINE_DATE,
                amount=FIRST_LINE_AMOUNT,
                status=ImportStatus.MATCHED,
                entry=entry,
                booked_entry=False,
            )
        )

    delete_entries([entry_id])

    with db.session_scope() as session:
        record = session.scalars(select(ImportedTransaction)).one()
        # The record outlives the entry and goes back to UNMATCHED.
        assert record.status is ImportStatus.UNMATCHED
        assert record.entry_id is None


# --- Review actions: book, exclude, restore ---


def test_book_import_books_entry_from_record_fields(tmp_path):
    setup = _ambiguous_db(tmp_path)

    book_import(setup.record_id)

    with setup.db.session_scope() as session:
        record = session.get(ImportedTransaction, setup.record_id)
        assert record.status is ImportStatus.MATCHED
        assert record.booked_entry is True
        entry = record.entry
        assert entry is not None
        # The entry carries the line's own fields, cleared as an import
        # would book it.
        assert entry.amount == FIRST_LINE_AMOUNT
        assert entry.transaction.date == FIRST_LINE_DATE
        assert entry.fitid == FIRST_LINE_FITID
        assert entry.name == "Direct Deposit - Payroll"
        assert entry.status == EntryStatus.CLEARED

    # Every record is now handled, so re-importing skips the whole file.
    result = import_qfx(BANK_QFX, Account(id=setup.cash_id), setup.db)
    assert (result.imported, result.matched) == (0, 20)


def test_book_then_unmatch_leaves_entry_alive(tmp_path):
    setup = _ambiguous_db(tmp_path)
    book_import(setup.record_id)
    with setup.db.session_scope() as session:
        record = session.get(ImportedTransaction, setup.record_id)
        entry_id = record.entry_id

    unmatch_import(setup.record_id)

    with setup.db.session_scope() as session:
        # Unmatch only unlinks: the booked entry survives, untouched.
        entry = session.get(Entry, entry_id)
        assert entry is not None
        assert entry.status == EntryStatus.CLEARED
        record = session.get(ImportedTransaction, setup.record_id)
        # The line returns to review, ready to be matched or booked again.
        assert record.status is ImportStatus.UNMATCHED
        assert record.entry_id is None


def test_book_import_refuses_locked_account(tmp_path):
    setup = _ambiguous_db(tmp_path)
    with setup.db.session_scope() as session:
        session.get(Account, setup.cash_id).locked = True

    # Booking lands new transactions, so the locked guard applies.
    with pytest.raises(ValueError):
        book_import(setup.record_id)


def test_book_import_refuses_matched_record(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    record_id = _records(db)[0].id
    book_import(record_id)
    # The line is now matched; booking it again is refused.
    with pytest.raises(ValueError):
        book_import(record_id)


def test_balance_import_books_balanced_transaction(tmp_path):
    setup = _ambiguous_db(tmp_path)
    income_id = _add_account(setup.db, "Income", AccountSide.CREDIT)

    transaction_id = balance_import(setup.record_id, income_id)

    with setup.db.session_scope() as session:
        record = session.get(ImportedTransaction, setup.record_id)
        assert record.status is ImportStatus.MATCHED
        assert record.booked_entry is True
        entry = record.entry
        assert entry is not None
        # The booked leg carries the line's fields on its own account.
        assert entry.account_id == setup.cash_id
        assert entry.amount == FIRST_LINE_AMOUNT
        assert entry.name == "Direct Deposit - Payroll"
        assert entry.status == EntryStatus.CLEARED
        # The counterpart leg balances the new transaction on the
        # chosen account, copying the booked leg's name and memo.
        txn = session.get(Transaction, transaction_id)
        assert txn.date == FIRST_LINE_DATE
        assert txn.is_balanced
        assert {leg.account_id for leg in txn.entries} == {
            setup.cash_id,
            income_id,
        }
        counterpart = next(
            leg for leg in txn.entries if leg.account_id == income_id
        )
        assert counterpart.amount == FIRST_LINE_AMOUNT
        assert counterpart.name == entry.name
        assert counterpart.memo == entry.memo
        assert counterpart.reference is None


def test_balance_import_flips_sign_for_debit_side_account(tmp_path):
    setup = _ambiguous_db(tmp_path)
    expense_id = _add_account(setup.db, "Expense", AccountSide.DEBIT)

    transaction_id = balance_import(setup.record_id, expense_id)

    with setup.db.session_scope() as session:
        txn = session.get(Transaction, transaction_id)
        assert txn.is_balanced
        counterpart = next(
            leg for leg in txn.entries if leg.account_id == expense_id
        )
        assert counterpart.amount == -FIRST_LINE_AMOUNT


def test_balance_import_releases_tentative_match(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    manual_id = _add_entry(
        db, cash_id, FIRST_LINE_DATE, FIRST_LINE_AMOUNT, name="My deposit"
    )
    income_id = _add_account(db, "Income", AccountSide.CREDIT)
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    record = next(
        record for record in _records(db) if record.fitid == FIRST_LINE_FITID
    )
    assert record.status is ImportStatus.TENTATIVE_MATCH

    balance_import(record.id, income_id)

    with db.session_scope() as session:
        live = session.get(ImportedTransaction, record.id)
        assert live.status is ImportStatus.MATCHED
        assert live.booked_entry is True
        # The line got a fresh entry of its own instead of the suggested
        # one, which was released untouched.
        assert live.entry_id is not None
        assert live.entry_id != manual_id
        manual = session.get(Entry, manual_id)
        assert manual.status == EntryStatus.UNSET
        assert manual.fitid is None


def test_balance_import_refuses_locked_line_account(tmp_path):
    setup = _ambiguous_db(tmp_path)
    income_id = _add_account(setup.db, "Income", AccountSide.CREDIT)
    with setup.db.session_scope() as session:
        session.get(Account, setup.cash_id).locked = True

    with pytest.raises(ValueError):
        balance_import(setup.record_id, income_id)

    # Nothing was booked: the record stays parked and no leg landed.
    with setup.db.session_scope() as session:
        record = session.get(ImportedTransaction, setup.record_id)
        assert record.status is ImportStatus.UNMATCHED
        assert record.entry_id is None
    assert _entry_count(setup.db, setup.cash_id) == 2
    assert _entry_count(setup.db, income_id) == 0


def test_balance_import_refuses_locked_target_account(tmp_path):
    setup = _ambiguous_db(tmp_path)
    income_id = _add_account(
        setup.db, "Income", AccountSide.CREDIT, locked=True
    )

    with pytest.raises(ValueError):
        balance_import(setup.record_id, income_id)

    # The refusal rolls the whole booking back, leaving no orphan leg.
    with setup.db.session_scope() as session:
        record = session.get(ImportedTransaction, setup.record_id)
        assert record.status is ImportStatus.UNMATCHED
        assert record.entry_id is None
    assert _entry_count(setup.db, setup.cash_id) == 2
    assert _entry_count(setup.db, income_id) == 0


def test_balance_import_refuses_unknown_account(tmp_path):
    setup = _ambiguous_db(tmp_path)
    with pytest.raises(ValueError):
        balance_import(setup.record_id, 999999)
    with setup.db.session_scope() as session:
        record = session.get(ImportedTransaction, setup.record_id)
        assert record.status is ImportStatus.UNMATCHED


def test_balance_import_refuses_matched_record(tmp_path):
    setup = _ambiguous_db(tmp_path)
    income_id = _add_account(setup.db, "Income", AccountSide.CREDIT)
    book_import(setup.record_id)
    with pytest.raises(ValueError):
        balance_import(setup.record_id, income_id)


def test_balance_import_refuses_zero_line(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    expense_id = _add_account(db, "Expense", AccountSide.DEBIT)
    with db.session_scope() as session:
        record = ImportedTransaction(
            account_id=cash_id,
            source="QIF",
            source_key="zero",
            date=FIRST_LINE_DATE,
            amount=Decimal("0.00"),
            name="Zero",
            status=ImportStatus.UNMATCHED,
        )
        session.add(record)
        session.flush()
        record_id = record.id

    with pytest.raises(ValueError):
        balance_import(record_id, expense_id)

    with db.session_scope() as session:
        live = session.get(ImportedTransaction, record_id)
        assert live.status is ImportStatus.UNMATCHED
        assert live.entry_id is None


def test_exclude_and_restore_round_trip(tmp_path):
    setup = _ambiguous_db(tmp_path)

    exclude_import(setup.record_id)
    with setup.db.session_scope() as session:
        record = session.get(ImportedTransaction, setup.record_id)
        assert record.status is ImportStatus.EXCLUDED

    restore_import(setup.record_id)
    with setup.db.session_scope() as session:
        record = session.get(ImportedTransaction, setup.record_id)
        assert record.status is ImportStatus.UNMATCHED


def test_exclude_refuses_matched_record(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    record_id = _records(db)[0].id
    book_import(record_id)
    with pytest.raises(ValueError):
        exclude_import(record_id)


def test_restore_refuses_unmatched_record(tmp_path):
    setup = _ambiguous_db(tmp_path)
    with pytest.raises(ValueError):
        restore_import(setup.record_id)


# --- Review action: match ---


def test_match_import_links_and_backfills(tmp_path):
    setup = _ambiguous_db(tmp_path)

    match_import(setup.record_id, setup.first_id)

    with setup.db.session_scope() as session:
        record = session.get(ImportedTransaction, setup.record_id)
        assert record.status is ImportStatus.MATCHED
        # A matched line never booked anything of its own.
        assert record.booked_entry is False
        assert record.entry_id == setup.first_id
        first = session.get(Entry, setup.first_id)
        # The entry is backfilled as the line's confirmation, keeping
        # the user's own text.
        assert first.status == EntryStatus.CLEARED
        assert first.fitid == FIRST_LINE_FITID
        assert first.name == "First"

    # The line is handled, so re-importing skips it.
    result = import_qfx(BANK_QFX, Account(id=setup.cash_id), setup.db)
    assert (result.imported, result.matched) == (0, 20)


def test_match_import_allows_reconciled_entry(tmp_path):
    setup = _ambiguous_db(tmp_path)
    with setup.db.session_scope() as session:
        entry = session.get(Entry, setup.first_id)
        entry.status = EntryStatus.RECONCILED

    match_import(setup.record_id, setup.first_id)

    with setup.db.session_scope() as session:
        record = session.get(ImportedTransaction, setup.record_id)
        assert record.status is ImportStatus.MATCHED
        entry = session.get(Entry, setup.first_id)
        # Matching backfills the line's fields but never demotes a
        # reconciled entry.
        assert entry.status == EntryStatus.RECONCILED
        assert entry.fitid == FIRST_LINE_FITID


def test_match_import_refuses_entry_on_another_account(tmp_path):
    setup = _ambiguous_db(tmp_path)
    with setup.db.session_scope() as session:
        savings = Account(name="Savings", side=AccountSide.DEBIT)
        session.add(savings)
        session.flush()
        entry = Entry(amount=FIRST_LINE_AMOUNT, name="Elsewhere")
        entry.transaction = Transaction(date=FIRST_LINE_DATE)
        savings.entries.append(entry)
        session.flush()
        savings_entry_id = entry.id

    with pytest.raises(ValueError):
        match_import(setup.record_id, savings_entry_id)


def test_match_import_refuses_claimed_entry(tmp_path):
    # The parked line cannot claim an entry another matched record
    # already stands for.
    setup = _ambiguous_db(tmp_path)
    # Book a different line so a matched record claims an entry.
    other = next(
        record for record in _records(setup.db) if record.id != setup.record_id
    )
    book_import(other.id)
    claimed_entry_id = next(
        record.entry_id
        for record in _records(setup.db)
        if record.status is ImportStatus.MATCHED
    )
    # The booked record stands for an entry, so it has one to claim.
    assert claimed_entry_id is not None
    with pytest.raises(ValueError):
        match_import(setup.record_id, claimed_entry_id)


def test_match_import_refuses_unknown_entry(tmp_path):
    setup = _ambiguous_db(tmp_path)
    with pytest.raises(ValueError):
        match_import(setup.record_id, 999)


def test_match_import_refuses_matched_record(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    record_id = _records(db)[0].id
    book_import(record_id)
    matched = next(
        record
        for record in _records(db)
        if record.status is ImportStatus.MATCHED
    )
    matched_entry_id = matched.entry_id
    assert matched_entry_id is not None
    with pytest.raises(ValueError):
        match_import(matched.id, matched_entry_id)


# --- Fetching for the review view ---


def test_fetch_imported_rows_filters_and_orders(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    import_qfx(BANK_QFX, Account(id=cash_id), db)

    rows = fetch_imported_rows()
    assert len(rows) == 20
    assert all(row.account_name == "Cash" for row in rows)
    assert rows == sorted(rows, key=lambda row: (row.date, row.id))

    assert len(fetch_imported_rows(status=ImportStatus.UNMATCHED)) == 20
    assert fetch_imported_rows(status=ImportStatus.MATCHED) == []

    # The search matches the line's name and FITID, case-insensitively.
    assert len(fetch_imported_rows(search="starbucks")) == 1
    assert len(fetch_imported_rows(search=FIRST_LINE_FITID)) == 1
    assert fetch_imported_rows(search="nothing here") == []


def test_fetch_imported_record(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    record = next(
        record
        for record in _records(db)
        if record.fitid == FIRST_LINE_FITID
    )

    row = fetch_imported_record(record.id)
    assert row is not None
    assert row.account_name == "Cash"
    assert row.fitid == FIRST_LINE_FITID
    assert row.amount == FIRST_LINE_AMOUNT
    # With no entries on the account, the line is parked.
    assert row.status is ImportStatus.UNMATCHED

    assert fetch_imported_record(999) is None


def test_fetch_match_candidates(tmp_path):
    db = initialize(
        tmp_path / "test.books",
        [
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Savings", side=AccountSide.DEBIT),
        ],
    )
    with db.session_scope() as session:
        ids = {
            account.name: account.id
            for account in session.scalars(select(Account))
        }
        # The accounts stay referenced for the scope: an Account whose
        # only references die mid-session cannot emit collection changes.
        cash_account = session.get(Account, ids["Cash"])
        savings_account = session.get(Account, ids["Savings"])
        cash_entry = Entry(amount=FIRST_LINE_AMOUNT, name="Cash entry")
        cash_entry.transaction = Transaction(date=FIRST_LINE_DATE)
        cash_account.entries.append(cash_entry)
        savings_entry = Entry(amount=FIRST_LINE_AMOUNT, name="Savings entry")
        savings_entry.transaction = Transaction(date=FIRST_LINE_DATE)
        savings_account.entries.append(savings_entry)
        session.flush()
        cash_entry_id = cash_entry.id
        # Another record already stands for the Cash entry.
        session.add(
            ImportedTransaction(
                account_id=ids["Cash"],
                source="QFX",
                source_key="k",
                date=FIRST_LINE_DATE,
                amount=FIRST_LINE_AMOUNT,
                status=ImportStatus.MATCHED,
                entry=cash_entry,
                booked_entry=False,
            )
        )

    # The claimed entry is still listed — marked claimed — so the picker
    # can show it disabled; the account is scoped to Cash.
    candidates = fetch_match_candidates(ids["Cash"])
    assert [(c.entry_id, c.claimed) for c in candidates] == [
        (cash_entry_id, True)
    ]
    savings_candidates = fetch_match_candidates(ids["Savings"])
    assert [(c.entry_id, c.claimed) for c in savings_candidates] != []
    assert all(not c.claimed for c in savings_candidates)
    assert savings_candidates[0].name == "Savings entry"


# --- Undoing an import run ---


def test_undo_import_removes_records_and_run(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    import_qfx(BANK_QFX, Account(id=cash_id), db)

    run = fetch_last_import_run()
    assert run is not None
    assert run.file_name == BANK_QFX.name
    assert run.record_count == 20

    removed = undo_import(run.id)

    assert removed == 20
    # The records and the run itself are gone; the import booked no
    # entries, so there are none to remove.
    assert fetch_imported_rows() == []
    assert fetch_last_import_run() is None
    with db.session_scope() as session:
        assert session.scalars(select(Entry)).all() == []


def test_undo_import_leaves_entries_untouched(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    manual_id = _add_entry(
        db, cash_id, FIRST_LINE_DATE, FIRST_LINE_AMOUNT, name="My deposit"
    )
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    # The first line is a tentative match on the manual entry; approving
    # it backfills the entry.
    linked = next(
        row for row in fetch_imported_rows() if row.fitid == FIRST_LINE_FITID
    )
    assert linked.status is ImportStatus.TENTATIVE_MATCH
    approve_tentative_match(linked.id)

    run = fetch_last_import_run()
    assert run is not None
    removed = undo_import(run.id)

    # 20 records undone. The manual entry survives with its backfill in
    # place — an undo never touches entries.
    assert removed == 20
    with db.session_scope() as session:
        manual = session.get(Entry, manual_id)
        assert manual is not None
        assert manual.status == EntryStatus.CLEARED
        assert manual.fitid == FIRST_LINE_FITID
        assert manual.name == "My deposit"
    assert fetch_imported_rows() == []


def test_undo_import_leaves_a_reconciled_entry_alone(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    # Book a line and reconcile its entry.
    record_id = _records(db)[0].id
    book_import(record_id)
    with db.session_scope() as session:
        live = session.get(ImportedTransaction, record_id)
        assert live.entry is not None
        entry_id = live.entry.id
        live.entry.status = EntryStatus.RECONCILED

    run = fetch_last_import_run()
    assert run is not None
    # The undo removes the records but leaves the reconciled entry.
    removed = undo_import(run.id)

    assert removed == 20
    assert fetch_imported_rows() == []
    with db.session_scope() as session:
        entry = session.get(Entry, entry_id)
        assert entry is not None
        assert entry.status == EntryStatus.RECONCILED


def test_undo_import_unknown_id_is_refused(tmp_path):
    _cash_db(tmp_path)
    with pytest.raises(ValueError):
        undo_import(999)


def test_a_reimport_that_skips_every_line_records_no_run(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    first_run = fetch_last_import_run()
    assert first_run is not None

    # Re-importing the same file skips every line; its run is dropped
    # again, so the most recent run is still the original one.
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    latest = fetch_last_import_run()
    assert latest is not None
    assert latest.id == first_run.id
    assert latest.record_count == 20


# --- The auto-match date window ---


def test_auto_match_brackets_the_date_with_a_window(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    # A manual entry two days after the first line, same amount: inside
    # the window, so the line becomes a tentative match on it.
    manual_id = _add_entry(
        db,
        cash_id,
        FIRST_LINE_DATE + timedelta(days=2),
        FIRST_LINE_AMOUNT,
        name="My deposit",
    )

    result = import_qfx(BANK_QFX, Account(id=cash_id), db)

    assert (result.imported, result.matched) == (20, 0)
    record = next(
        r for r in _records(db) if r.fitid == FIRST_LINE_FITID
    )
    assert record.status is ImportStatus.TENTATIVE_MATCH
    assert record.entry_id == manual_id
    with db.session_scope() as session:
        manual = session.get(Entry, manual_id)
        # The tentative match leaves the entry untouched.
        assert manual.status == EntryStatus.UNSET


def test_auto_match_outside_the_window_parks_the_line(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    # Five days out is beyond the ±3-day window, so there is no match
    # and the line is parked.
    _add_entry(
        db,
        cash_id,
        FIRST_LINE_DATE + timedelta(days=5),
        FIRST_LINE_AMOUNT,
        name="Far away",
    )

    result = import_qfx(BANK_QFX, Account(id=cash_id), db)

    assert (result.imported, result.matched) == (20, 0)
    record = next(
        r for r in _records(db) if r.fitid == FIRST_LINE_FITID
    )
    assert record.status is ImportStatus.UNMATCHED
    assert record.entry_id is None


# --- Review-view fetches ---


def test_imported_rows_carry_the_transaction_id(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    # Book a line so its record carries an entry id.
    book_import(_records(db)[0].id)

    rows = fetch_imported_rows()
    matched = next(row for row in rows if row.entry_id is not None)
    assert matched.transaction_id is not None
    # The id is the one the counterpart entry belongs to.
    with db.session_scope() as session:
        entry = session.get(Entry, matched.entry_id)
        assert entry.transaction_id == matched.transaction_id


def test_fetch_pending_review_count(tmp_path):
    db = _cash_db(tmp_path)
    cash_id = _account_id(db, "Cash")
    assert fetch_pending_review_count() == 0
    # One manual entry makes the first imported line a tentative match;
    # the rest park. Both await review.
    _add_entry(
        db, cash_id, FIRST_LINE_DATE, FIRST_LINE_AMOUNT, name="My deposit"
    )
    import_qfx(BANK_QFX, Account(id=cash_id), db)
    assert fetch_pending_review_count() == 20
    # Approving the tentative match takes it out of the pending count.
    record = next(
        r for r in _records(db) if r.fitid == FIRST_LINE_FITID
    )
    approve_tentative_match(record.id)
    assert fetch_pending_review_count() == 19