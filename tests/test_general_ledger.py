"""Tests for the general ledger data collection."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import session_scope
from app.core.schema import Account, Entry, Transaction
from app.reports.general_ledger import GeneralLedger
from app.reports.profile import set_company_profile
from app.reports.render import render_report
from app.reports.templates import BUILT_IN_TEMPLATES


def _book(
    session: Session, legs: list[tuple[str, Decimal]], txn_date: date
) -> None:
    """Book a transaction with one leg per (account name, amount) pair."""
    txn = Transaction(date=txn_date)
    session.add(txn)
    for name, amount in legs:
        account = session.scalars(
            select(Account).where(Account.name == name)
        ).one()
        session.add(Entry(amount=amount, account=account, transaction=txn))


def _entries(transaction) -> list[dict]:
    return transaction["entries"]


def test_general_ledger_transactions_and_debit_credit_split(initialized_db):
    """Every transaction in range appears with its entries in debit/credit."""
    with session_scope() as session:
        _book(
            session,
            [("Cash", Decimal("500.00")), ("Sales Revenue", Decimal("500.00"))],
            date(2026, 1, 15),
        )

    with session_scope() as session:
        data = GeneralLedger.collect(
            session, start=date(2026, 1, 1), end=date(2026, 3, 31)
        )

    assert data["report"] == "general_ledger"
    assert data["start"] == "2026-01-01"
    assert data["end"] == "2026-03-31"
    assert len(data["transactions"]) == 1
    txn = data["transactions"][0]
    assert txn["date"] == "2026-01-15"
    assert txn["is_balanced"] is True
    entries = _entries(txn)
    assert entries[0]["account"] == "Cash"
    assert entries[0]["debit"] == "500.00"
    assert entries[0]["credit"] is None
    assert entries[1]["account"] == "Sales Revenue"
    assert entries[1]["debit"] is None
    assert entries[1]["credit"] == "500.00"
    assert data["totals"] == {
        "debits": "500.00",
        "credits": "500.00",
        "balanced": True,
    }


def test_general_ledger_date_range(initialized_db):
    """Only transactions inside the inclusive range are included."""
    with session_scope() as session:
        _book(
            session,
            [("Cash", Decimal("100.00")), ("Sales Revenue", Decimal("100.00"))],
            date(2025, 12, 31),
        )
        _book(
            session,
            [("Cash", Decimal("200.00")), ("Sales Revenue", Decimal("200.00"))],
            date(2026, 1, 15),
        )
        _book(
            session,
            [("Cash", Decimal("300.00")), ("Sales Revenue", Decimal("300.00"))],
            date(2026, 4, 1),
        )

    with session_scope() as session:
        data = GeneralLedger.collect(
            session, start=date(2026, 1, 1), end=date(2026, 3, 31)
        )

    assert [txn["date"] for txn in data["transactions"]] == ["2026-01-15"]
    assert data["totals"]["debits"] == "200.00"


def test_general_ledger_requires_date_range(initialized_db):
    with session_scope() as session:
        try:
            GeneralLedger.collect(session, start=date(2026, 1, 1))
        except ValueError:
            pass
        else:
            raise AssertionError("missing end date must raise ValueError")


def test_general_ledger_exclude_unbalanced(initialized_db):
    """Unbalanced transactions can be left out of the ledger."""
    with session_scope() as session:
        _book(
            session,
            [("Cash", Decimal("100.00")), ("Sales Revenue", Decimal("100.00"))],
            date(2026, 1, 15),
        )
        _book(session, [("Cash", Decimal("50.00"))], date(2026, 2, 15))

    with session_scope() as session:
        included = GeneralLedger.collect(
            session, start=date(2026, 1, 1), end=date(2026, 3, 31)
        )
        excluded = GeneralLedger.collect(
            session,
            start=date(2026, 1, 1),
            end=date(2026, 3, 31),
            exclude_unbalanced=True,
        )

    assert len(included["transactions"]) == 2
    assert included["transactions"][1]["is_balanced"] is False
    assert len(excluded["transactions"]) == 1
    assert excluded["totals"]["balanced"] is True


def test_general_ledger_company_envelope(initialized_db):
    set_company_profile("Acme Co", date(2025, 12, 31))

    with session_scope() as session:
        data = GeneralLedger.collect(
            session, start=date(2026, 1, 1), end=date(2026, 3, 31)
        )

    assert data["company"] == {
        "name": "Acme Co",
        "fiscal_year_end": "2025-12-31",
    }


def test_built_in_general_ledger_template_renders(initialized_db, qtbot):
    """The factory general ledger template compiles with collected data."""
    with session_scope() as session:
        _book(
            session,
            [("Cash", Decimal("500.00")), ("Sales Revenue", Decimal("500.00"))],
            date(2026, 1, 15),
        )

    with session_scope() as session:
        data = GeneralLedger.collect(
            session, start=date(2026, 1, 1), end=date(2026, 3, 31)
        )

    source = next(
        t.source for t in BUILT_IN_TEMPLATES if t.name == "General Ledger"
    )
    pdf = render_report(source, data)
    assert pdf.startswith(b"%PDF-")
