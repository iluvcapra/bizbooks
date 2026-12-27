"""Tests for the trial balance data collection."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import session_scope
from app.core.schema import Account, Entry, Transaction
from app.reports.profile import set_company_profile
from app.reports.trial_balance import TrialBalance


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


def _lines(data):
    """The payload's lines keyed by account name."""
    return {line["name"]: line for line in data["lines"]}


def test_trial_balance_split_and_totals(initialized_db):
    """A debit-side balance lands in the debit column, a credit-side in credit."""
    with session_scope() as session:
        _book(
            session,
            [("Cash", Decimal("500.00")), ("Sales Revenue", Decimal("500.00"))],
            date(2026, 1, 15),
        )

    with session_scope() as session:
        data = TrialBalance.collect(session, as_of=date(2026, 3, 31))

    lines = _lines(data)
    assert lines["Cash"]["debit"] == "500.00"
    assert lines["Cash"]["credit"] is None
    assert lines["Sales Revenue"]["credit"] == "500.00"
    assert lines["Sales Revenue"]["debit"] is None
    assert data["totals"]["debits"] == "500.00"
    assert data["totals"]["credits"] == "500.00"
    assert data["totals"]["balanced"] is True


def test_trial_balance_as_of_date(initialized_db):
    """Only transactions dated on or before the as-of date are included."""
    with session_scope() as session:
        _book(
            session,
            [("Cash", Decimal("500.00")), ("Sales Revenue", Decimal("500.00"))],
            date(2026, 1, 15),
        )
        _book(
            session,
            [("Cash", Decimal("999.00")), ("Sales Revenue", Decimal("999.00"))],
            date(2026, 6, 15),
        )

    with session_scope() as session:
        data = TrialBalance.collect(session, as_of=date(2026, 3, 31))

    lines = _lines(data)
    assert lines["Cash"]["debit"] == "500.00"
    assert lines["Sales Revenue"]["credit"] == "500.00"


def test_trial_balance_zero_balance(initialized_db):
    """Accounts with no entries leave both columns empty."""
    with session_scope() as session:
        data = TrialBalance.collect(session, as_of=date(2026, 3, 31))

    lines = _lines(data)
    assert lines["Equipment"]["debit"] is None
    assert lines["Equipment"]["credit"] is None
    assert data["totals"]["debits"] == "0.00"
    assert data["totals"]["credits"] == "0.00"
    assert data["totals"]["balanced"] is True


def test_trial_balance_negative_balance(initialized_db):
    """A negative balance on a debit-side account is a credit balance."""
    with session_scope() as session:
        _book(session, [("Cash", Decimal("-500.00"))], date(2026, 1, 15))

    with session_scope() as session:
        data = TrialBalance.collect(session, as_of=date(2026, 3, 31))

    lines = _lines(data)
    assert lines["Cash"]["credit"] == "500.00"
    assert lines["Cash"]["debit"] is None


def test_trial_balance_depth_and_order(initialized_db):
    """Lines are depth-first with siblings sorted by name."""
    with session_scope() as session:
        data = TrialBalance.collect(session, as_of=date(2026, 3, 31))

    names = [(line["name"], line["depth"]) for line in data["lines"]]
    assert names[0] == ("Current Assets", 0)
    assert names[1] == ("Accounts Receivable", 1)
    assert names[2] == ("Cash", 1)
    assert names[3] == ("Inventory", 1)
    assert names[4] == ("Current Liabilities", 0)


def test_trial_balance_company_envelope(initialized_db):
    """The stored company profile fills the payload's company envelope."""
    set_company_profile("Acme Co", date(2025, 12, 31))

    with session_scope() as session:
        data = TrialBalance.collect(session, as_of=date(2026, 3, 31))

    assert data["company"] == {
        "name": "Acme Co",
        "fiscal_year_end": "2025-12-31",
    }


def test_trial_balance_company_fallback(initialized_db):
    """A document with no stored profile falls back to an empty name."""
    with session_scope() as session:
        data = TrialBalance.collect(session, as_of=date(2026, 3, 31))

    assert data["company"]["name"] == ""


def test_trial_balance_exclude_unbalanced(initialized_db):
    """Unbalanced transactions can be left out of the as-of balances."""
    with session_scope() as session:
        _book(
            session,
            [("Cash", Decimal("500.00")), ("Sales Revenue", Decimal("500.00"))],
            date(2026, 1, 15),
        )
        _book(session, [("Cash", Decimal("100.00"))], date(2026, 2, 15))

    with session_scope() as session:
        included = TrialBalance.collect(session, as_of=date(2026, 3, 31))
        excluded = TrialBalance.collect(
            session, as_of=date(2026, 3, 31), exclude_unbalanced=True
        )

    assert _lines(included)["Cash"]["debit"] == "600.00"
    assert _lines(excluded)["Cash"]["debit"] == "500.00"
    assert excluded["totals"]["balanced"] is True