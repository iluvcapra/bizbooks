from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.database import session_scope
from app.core.schema import Account
from app.core.types import AccountSide
from app.ingest.qif import import_qif, parse_qif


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
        "!Type:Bank\n"
        "D2026-03-05\n"
        "T-99.99\n"
        "P subscription\n"
        "^\n",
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
        "!Type:Bank\n"
        "D1/1/2026\n"
        "^\n"
        "D2/1/2026\n"
        "T10.00\n"
        "P valid transaction\n"
        "^\n",
    )
    transactions = parse_qif(path)
    assert len(transactions) == 1
    assert transactions[0].name == "valid transaction"


def test_empty_file_yields_nothing(tmp_path):
    path = _write_qif(tmp_path, "!Type:Bank\n")
    assert parse_qif(path) == []


# --- Integration test: import_qif (needs a database) ---


def test_import_qif_persists_entries(initialized_db, tmp_path):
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
        "^\n",
    )
    with session_scope() as session:
        cash = session.scalars(select(Account).where(Account.name == "Cash")).one()

    count = import_qif(path, cash)
    assert count == 2

    with session_scope() as session:
        cash = session.scalars(select(Account).where(Account.name == "Cash")).one()
        assert len(cash.entries) == 2
        by_name = {e.name: e for e in cash.entries}
        assert by_name["no fitid here"].amount == Decimal("-10.00")
        assert by_name["no fitid here"].fitid is None  # QIF has no FITID
        assert by_name["refund"].memo == "came back"


def test_import_qif_rejects_unpersisted_account(initialized_db, tmp_path):
    path = _write_qif(tmp_path, "!Type:Bank\nD1/1/2026\nT5.00\nP x\n^\n")
    transient = Account(name="Ghost", side=AccountSide.DEBIT)
    with pytest.raises(ValueError):
        import_qif(path, transient)