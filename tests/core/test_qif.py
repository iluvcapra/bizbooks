from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.database import Database
from app.core.ingest.qif import import_qif, parse_qif
from app.core.sample_data import SAMPLE_ACCOUNTS
from app.core.schema import Account, ImportedTransaction
from app.core.types import AccountSide, ImportStatus

TEST_FILES = Path(__file__).parents[1] / "test_files"
BANK_QIF = TEST_FILES / "sample-bank-statement.qif"
CARD_QIF = TEST_FILES / "sample-credit-card.qif"


def _write_qif(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "test.qif"
    path.write_text(content, encoding="utf-8")
    return path


# --- Unit tests: parse_qif (pure, no database) ---


def test_parses_us_dates_and_fields(tmp_path):
    path = _write_qif(
        tmp_path,
        "!Type:Bank\n"
        "D1/15/2026\n"
        "T-45.50\n"
        "P coffee shop\n"
        "M morning fuel\n"
        "^\n"
        "D2/20/2026\n"
        "T1200.00\n"
        "P client payment\n"
        "^\n",
    )
    transactions = parse_qif(path)
    assert len(transactions) == 2

    first = transactions[0]
    assert first.date == date(2026, 1, 15)
    assert first.amount == Decimal("-45.50")
    assert first.name == "coffee shop"
    assert first.memo == "morning fuel"

    second = transactions[1]
    assert second.date == date(2026, 2, 20)
    assert second.amount == Decimal("1200.00")
    assert second.name == "client payment"
    assert second.memo is None


def test_parses_iso_dates(tmp_path):
    path = _write_qif(
        tmp_path,
        "!Type:Bank\nD2026-03-05\nT-99.99\nP subscription\n^\n",
    )
    transactions = parse_qif(path)
    assert len(transactions) == 1
    assert transactions[0].date == date(2026, 3, 5)
    assert transactions[0].amount == Decimal("-99.99")


def test_skips_records_without_amount(tmp_path):
    # The first record has a date but no amount (and a !Type header);
    # only the complete second record is parsed.
    path = _write_qif(
        tmp_path,
        "!Type:Bank\nD1/1/2026\n^\nD2/1/2026\nT10.00\nP valid transaction\n^\n",
    )
    transactions = parse_qif(path)
    assert len(transactions) == 1
    assert transactions[0].name == "valid transaction"


def test_empty_file_yields_nothing(tmp_path):
    path = _write_qif(tmp_path, "!Type:Bank\n")
    assert parse_qif(path) == []


def test_checknum_captured_as_reference(tmp_path):
    path = _write_qif(
        tmp_path,
        "!Type:Bank\n"
        "D1/15/2026\n"
        "T-1750.00\n"
        "P Oakwood Property Management\n"
        "M January rent\n"
        "N1042\n"
        "^\n"
        "D2/1/2026\n"
        "T10.00\n"
        "P no check number\n"
        "^\n",
    )
    transactions = parse_qif(path)
    assert len(transactions) == 2
    rent = transactions[0]
    assert rent.name == "Oakwood Property Management"
    assert rent.reference == "1042"
    other = transactions[1]
    assert other.reference is None


# --- Unit tests against the provided sample files ---


def test_bank_statement_parses_every_transaction():
    transactions = parse_qif(BANK_QIF)
    assert len(transactions) == 20
    first = transactions[0]
    assert first.date == date(2025, 1, 2)
    assert first.amount == Decimal("3850.00")
    assert first.name == "Direct Deposit - Payroll"
    assert first.memo is None
    assert first.reference is None


def test_leading_zero_us_dates_parse_as_month_day():
    # The sample files use zero-padded MM/DD/YYYY (e.g. 01/02/2025).
    transactions = parse_qif(BANK_QIF)
    assert transactions[0].date == date(2025, 1, 2)
    assert transactions[-1].date == date(2025, 1, 30)
    for t in transactions:
        assert date(2025, 1, 1) <= t.date <= date(2025, 1, 31)


def test_rent_transaction_has_memo_and_reference():
    transactions = parse_qif(BANK_QIF)
    rent = next(t for t in transactions if t.name == "Oakwood Property Management")
    assert rent.date == date(2025, 1, 9)
    assert rent.amount == Decimal("-1750.00")
    assert rent.memo == "January rent"
    assert rent.reference == "1042"


def test_memo_without_reference():
    transactions = parse_qif(BANK_QIF)
    electric = next(t for t in transactions if t.name == "Electric Company")
    assert electric.memo == "Monthly electric bill"
    assert electric.reference is None


def test_ampersand_payee_is_literal():
    # QIF is plain text; unlike QFX there are no HTML entities to decode.
    transactions = parse_qif(BANK_QIF)
    att = next(t for t in transactions if "T Wireless" in (t.name or ""))
    assert att.name == "AT&T Wireless"


def test_credit_card_file_parses_identically():
    # The credit-card file differs only in its !Type header, which is ignored.
    assert parse_qif(CARD_QIF) == parse_qif(BANK_QIF)


# --- Integration test: import_qif (needs a database) ---


def test_import_qif_persists_records(tmp_path):
    path = _write_qif(
        tmp_path,
        "!Type:Bank\n"
        "D3/1/2026\n"
        "T-10.00\n"
        "P no fitid here\n"
        "^\n"
        "D3/2/2026\n"
        "T25.50\n"
        "P refund\n"
        "M came back\n"
        "N2048\n"
        "^\n",
    )
    db = Database.create(tmp_path / "test.books", SAMPLE_ACCOUNTS)
    with db.session_scope() as session:
        cash = session.scalars(select(Account).where(Account.name == "Cash")).one()

    result = import_qif(path, cash, db)
    assert (result.imported, result.matched) == (2, 0)

    with db.session_scope() as session:
        cash = session.scalars(select(Account).where(Account.name == "Cash")).one()
        # The import records every line but books no entries.
        assert len(cash.entries) == 0
        records = session.scalars(
            select(ImportedTransaction).where(
                ImportedTransaction.account_id == cash.id
            )
        ).all()
        assert len(records) == 2
        by_name = {r.name: r for r in records}
        assert by_name["no fitid here"].amount == Decimal("-10.00")
        assert by_name["no fitid here"].fitid is None  # QIF has no FITID
        assert by_name["no fitid here"].reference is None
        assert by_name["refund"].memo == "came back"
        assert by_name["refund"].reference == "2048"
        # Every line is parked awaiting review.
        assert all(r.status is ImportStatus.UNMATCHED for r in records)


def test_import_qif_real_file_persists_records(tmp_path):
    db = Database.create(tmp_path / "test.books", SAMPLE_ACCOUNTS)
    with db.session_scope() as session:
        cash = session.scalars(select(Account).where(Account.name == "Cash")).one()

    result = import_qif(BANK_QIF, cash, db)
    assert (result.imported, result.matched) == (20, 0)

    with db.session_scope() as session:
        cash = session.scalars(select(Account).where(Account.name == "Cash")).one()
        assert len(cash.entries) == 0
        records = session.scalars(
            select(ImportedTransaction).where(
                ImportedTransaction.account_id == cash.id
            )
        ).all()
        assert len(records) == 20
        rent = next(r for r in records if r.name == "Oakwood Property Management")
        assert rent.reference == "1042"
        assert rent.memo == "January rent"


def test_import_qif_skips_duplicates_already_in_database(tmp_path):
    db = Database.create(tmp_path / "test.books", SAMPLE_ACCOUNTS)
    with db.session_scope() as session:
        cash = session.scalars(select(Account).where(Account.name == "Cash")).one()

    first = import_qif(BANK_QIF, cash, db)
    assert (first.imported, first.matched) == (20, 0)
    # Re-importing the same statement adds nothing: every transaction
    # matches one already on the account.
    second = import_qif(BANK_QIF, cash, db)
    assert (second.imported, second.matched) == (0, 20)
    with db.session_scope() as session:
        cash = session.scalars(select(Account).where(Account.name == "Cash")).one()
        # The records survive the re-import; no entries were booked.
        assert len(cash.entries) == 0
        records = session.scalars(
            select(ImportedTransaction).where(
                ImportedTransaction.account_id == cash.id
            )
        ).all()
        assert len(records) == 20


def test_import_qif_skips_duplicate_transactions_within_the_file(tmp_path):
    record = (
        "D3/1/2026\n"
        "T-10.00\n"
        "P coffee shop\n"
        "N1234\n"
        "^\n"
    )
    path = _write_qif(tmp_path, "!Type:Bank\n" + record + record)
    db = Database.create(tmp_path / "test.books", SAMPLE_ACCOUNTS)
    with db.session_scope() as session:
        cash = session.scalars(select(Account).where(Account.name == "Cash")).one()

    result = import_qif(path, cash, db)
    assert (result.imported, result.matched) == (1, 1)


def test_import_qif_rejects_unpersisted_account(tmp_path):
    path = _write_qif(tmp_path, "!Type:Bank\nD1/1/2026\nT5.00\nP x\n^\n")
    db = Database.create(tmp_path / "test.books")
    transient = Account(name="Ghost", side=AccountSide.DEBIT)
    with pytest.raises(ValueError):
        import_qif(path, transient, db)


def test_import_qif_rejects_locked_account(tmp_path):
    path = _write_qif(tmp_path, "!Type:Bank\nD1/1/2026\nT5.00\nP x\n^\n")
    db = Database.create(
        tmp_path / "test.books",
        [Account(name="Cash", side=AccountSide.DEBIT, locked=True)],
    )
    with db.session_scope() as session:
        cash = session.scalars(select(Account)).one()

    with pytest.raises(ValueError):
        import_qif(path, cash, db)

    # Nothing landed on the locked account.
    with db.session_scope() as session:
        cash = session.scalars(select(Account)).one()
        assert cash.entries == []


def test_import_qif_flips_signs_for_credit_side_accounts(tmp_path):
    db = Database.create(
        tmp_path / "test.books",
        [Account(name="Credit Card", side=AccountSide.CREDIT)],
    )
    with db.session_scope() as session:
        card = session.scalars(select(Account)).one()

    import_qif(CARD_QIF, card, db)

    with db.session_scope() as session:
        records = session.scalars(select(ImportedTransaction)).all()
        by_name = {r.name: r for r in records}
        # QIF signs from the customer's perspective too: a card purchase
        # is negative in the file but a credit (positive Amount) here.
        assert by_name["Electric Company"].amount == Decimal("128.50")
        assert by_name["Direct Deposit - Payroll"].amount == Decimal("-3850.00")
