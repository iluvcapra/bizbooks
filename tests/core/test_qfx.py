from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from bs4 import XMLParsedAsHTMLWarning
from sqlalchemy import select

from app.core.database import Database
from app.core.ingest.qfx import (
    import_qfx,
    parse_qfx,
    parse_qfx_account_ids,
)
from app.core.sample_data import SAMPLE_ACCOUNTS
from app.core.schema import Account, ImportedTransaction
from app.core.types import AccountSide, ImportStatus

TEST_FILES = Path(__file__).parents[1] / "test_files"
BANK_QFX = TEST_FILES / "sample-bank-statement.qfx"
CARD_QFX = TEST_FILES / "sample-credit-card.qfx"


# --- Unit tests: parse_qfx (pure, no database) ---


def test_bank_statement_parses_every_transaction():
    transactions = parse_qfx(BANK_QFX)
    assert len(transactions) == 20
    first = transactions[0]
    assert first.date == date(2025, 1, 2)
    assert first.amount == Decimal("3850.00")
    assert first.name == "Direct Deposit - Payroll"
    assert first.memo is None
    assert first.fitid == "3hdsutd88xk00"


def test_transaction_with_memo():
    transactions = parse_qfx(BANK_QFX)
    electric = next(t for t in transactions if t.name == "Electric Company")
    assert electric.date == date(2025, 1, 8)
    assert electric.amount == Decimal("-128.50")
    assert electric.memo == "Monthly electric bill"
    assert electric.fitid == "1uwatnrqmon40"


def test_missing_memo_is_none():
    transactions = parse_qfx(BANK_QFX)
    starbucks = next(t for t in transactions if t.name == "Starbucks")
    assert starbucks.memo is None
    assert starbucks.amount == Decimal("-6.45")


def test_checknum_captured_as_reference():
    transactions = parse_qfx(BANK_QFX)
    rent = next(t for t in transactions if t.fitid == "2ac07t1v4rfo0")
    assert rent.name == "Oakwood Property Management"
    assert rent.reference == "1042"
    others = [t for t in transactions if t.fitid != "2ac07t1v4rfo0"]
    assert all(t.reference is None for t in others)


def test_html_entity_is_decoded():
    transactions = parse_qfx(BANK_QFX)
    att = next(t for t in transactions if t.name and "T Wireless" in t.name)
    assert att.name == "AT&T Wireless"


def test_all_dates_parse_within_statement_period():
    # DTPOSTED values carry a "[0:GMT]" suffix; only the date matters.
    transactions = parse_qfx(BANK_QFX)
    assert len(transactions) == 20
    for t in transactions:
        assert date(2025, 1, 1) <= t.date <= date(2025, 1, 31)
    assert transactions[-1].date == date(2025, 1, 30)


def test_every_transaction_has_a_unique_fitid():
    transactions = parse_qfx(BANK_QFX)
    fitids = [t.fitid for t in transactions]
    assert all(fitids), "every transaction should carry a FITID"
    assert len(set(fitids)) == len(fitids), "FITIDs should be unique"


def test_bank_file_carries_bank_and_account_ids():
    ids = parse_qfx_account_ids(BANK_QFX)
    assert ids.bank_id == "021000021"
    assert ids.acct_id == "******7890"


def test_credit_card_file_carries_only_account_id():
    ids = parse_qfx_account_ids(CARD_QFX)
    assert ids.bank_id is None
    assert ids.acct_id == "******4444"


def test_file_without_identifiers_returns_none(tmp_path):
    bare = tmp_path / "bare.qfx"
    bare.write_text(
        "<STMTTRN><TRNAMT>10.00</TRNAMT></STMTTRN>", encoding="utf-8"
    )
    assert parse_qfx_account_ids(bare) == (None, None)


def test_credit_and_debit_signs():
    transactions = parse_qfx(BANK_QFX)
    deposit = next(t for t in transactions if t.name == "Direct Deposit - Payroll")
    assert deposit.amount > 0
    coffee = next(t for t in transactions if t.name == "Starbucks")
    assert coffee.amount < 0


def test_credit_card_file_parses_identically():
    # The credit-card file wraps the same transactions in a
    # CREDITCARDMSGSRSV1 message set; parsing is wrapper-agnostic.
    assert parse_qfx(CARD_QFX) == parse_qfx(BANK_QFX)


def test_parse_qfx_does_not_warn_on_an_xml_declaration(tmp_path, recwarn):
    """A QFX carrying an <?xml?> declaration parses without the bs4 warning.

    Bank-issued QFX files often begin with an XML declaration, and bs4
    warns (XMLParsedAsHTMLWarning) when HTML-parsed markup looks like
    XML — but OFX is deliberately SGML, so qfx.py suppresses that warning
    for the parse. This guards the suppression against being dropped.
    """
    path = tmp_path / "declared.qfx"
    path.write_text(
        '<?xml version="1.0"?>\n'
        "<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS>"
        "<STMTTRN><DTPOSTED>20250102<TRNAMT>10.00</TRNAMT></STMTTRN>"
        "</STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>",
        encoding="utf-8",
    )

    transactions = parse_qfx(path)

    # The line still parses, and the XML-declaration warning is silenced.
    assert len(transactions) == 1
    assert XMLParsedAsHTMLWarning not in [w.category for w in recwarn]


# --- Integration test: import_qfx (needs a database) ---


def test_import_qfx_persists_records(tmp_path):
    db = Database.create(tmp_path / "test.books", SAMPLE_ACCOUNTS)
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()

    result = import_qfx(BANK_QFX, cash, db)
    assert result.imported == 20
    assert result.matched == 0

    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        # The import records every line but books no entries; they await
        # the user's review.
        assert len(cash.entries) == 0
        records = session.scalars(
            select(ImportedTransaction).where(
                ImportedTransaction.account_id == cash.id
            )
        ).all()
        assert len(records) == 20
        assert {r.fitid for r in records} >= {
            "3hdsutd88xk00",
            "35lhct0j8so00",
        }
        coffee = next(r for r in records if r.name == "Electric Company")
        assert coffee.amount == Decimal("-128.50")
        assert coffee.memo == "Monthly electric bill"
        rent = next(
            r for r in records if r.name == "Oakwood Property Management"
        )
        assert rent.reference == "1042"
        # Every line is parked awaiting review; none booked an entry.
        assert all(r.status is ImportStatus.UNMATCHED for r in records)


def test_import_qfx_skips_fitids_already_in_database(tmp_path):
    db = Database.create(tmp_path / "test.books", SAMPLE_ACCOUNTS)
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()

    first = import_qfx(BANK_QFX, cash, db)
    assert (first.imported, first.matched) == (20, 0)
    # Re-importing the same statement adds nothing: every FITID is known.
    second = import_qfx(BANK_QFX, cash, db)
    assert (second.imported, second.matched) == (0, 20)
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        # The records survive the re-import; no entries were booked.
        assert len(cash.entries) == 0
        records = session.scalars(
            select(ImportedTransaction).where(
                ImportedTransaction.account_id == cash.id
            )
        ).all()
        assert len(records) == 20


def test_import_qfx_skips_duplicate_fitids_within_the_file(tmp_path):
    # A file whose second record repeats the first record's FITID.
    duplicated = Path(tmp_path / "dup.qfx")
    duplicated.write_text(
        BANK_QFX.read_text(encoding="utf-8").replace(
            "35lhct0j8so00", "3hdsutd88xk00"
        ),
        encoding="utf-8",
    )
    db = Database.create(tmp_path / "test.books", SAMPLE_ACCOUNTS)
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()

    result = import_qfx(duplicated, cash, db)
    assert (result.imported, result.matched) == (19, 1)
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        # The duplicate FITID is skipped; the other 19 lines are
        # recorded, and no entries were booked.
        assert len(cash.entries) == 0
        records = session.scalars(
            select(ImportedTransaction).where(
                ImportedTransaction.account_id == cash.id
            )
        ).all()
        assert len(records) == 19


def test_import_qfx_rejects_unpersisted_account(tmp_path):
    db = Database.create(tmp_path / "test.books")
    transient = Account(name="Ghost", side=AccountSide.DEBIT)
    with pytest.raises(ValueError):
        import_qfx(BANK_QFX, transient, db)


def test_import_qfx_rejects_locked_account(tmp_path):
    db = Database.create(
        tmp_path / "test.books",
        [Account(name="Cash", side=AccountSide.DEBIT, locked=True)],
    )
    with db.session_scope() as session:
        cash = session.scalars(select(Account)).one()

    with pytest.raises(ValueError):
        import_qfx(BANK_QFX, cash, db)

    # Nothing landed on the locked account.
    with db.session_scope() as session:
        cash = session.scalars(select(Account)).one()
        assert cash.entries == []


def test_import_qfx_flips_signs_for_credit_side_accounts(tmp_path):
    db = Database.create(
        tmp_path / "test.books",
        [Account(name="Credit Card", side=AccountSide.CREDIT)],
    )
    with db.session_scope() as session:
        card = session.scalars(select(Account)).one()

    import_qfx(CARD_QFX, card, db)

    with db.session_scope() as session:
        records = session.scalars(select(ImportedTransaction)).all()
        by_name = {r.name: r for r in records}
        # TRNAMT is signed from the customer's perspective: a card
        # purchase is negative in the file but a credit (positive Amount,
        # increasing the card's natural balance) here.
        assert by_name["Electric Company"].amount == Decimal("128.50")
        # A payment is positive in the file, and a debit here.
        assert by_name["Direct Deposit - Payroll"].amount == Decimal("-3850.00")