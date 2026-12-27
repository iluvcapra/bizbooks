"""Tests for the balance sheet data collection."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import session_scope
from app.core.schema import Account, Entry, Transaction
from app.reports.balance_sheet import BalanceSheet
from app.reports.profile import set_company_profile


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


def _lines(section) -> dict[str, dict]:
    return {line["name"]: line for line in section["lines"]}


def test_balance_sheet_groups_and_balances(initialized_db):
    """Assets, liabilities, and equity group by class and balance."""
    set_company_profile("Acme Co", date(2025, 12, 31))
    with session_scope() as session:
        # Prior-year income becomes retained earnings.
        _book(
            session,
            [("Cash", Decimal("1000.00")), ("Sales Revenue", Decimal("1000.00"))],
            date(2025, 12, 15),
        )
        # Current-year income and expense become net income.
        _book(
            session,
            [("Cash", Decimal("500.00")), ("Sales Revenue", Decimal("500.00"))],
            date(2026, 2, 1),
        )
        _book(
            session,
            [("Cash", Decimal("-100.00")), ("Rent Expense", Decimal("100.00"))],
            date(2026, 2, 15),
        )
        _book(
            session,
            [
                ("Cash", Decimal("2000.00")),
                ("Contributed Capital", Decimal("2000.00")),
            ],
            date(2025, 1, 1),
        )

    with session_scope() as session:
        data = BalanceSheet.collect(session, as_of=date(2026, 3, 31))

    assert data["report"] == "balance_sheet"
    assert data["as_of"] == "2026-03-31"

    current_assets = _lines(data["assets"]["current"])
    assert current_assets["Cash"]["amount"] == "3,400.00"
    assert data["assets"]["current"]["total"] == "3,400.00"
    assert data["assets"]["non_current"]["total"] == "0.00"
    assert data["assets"]["total"] == "3,400.00"

    assert data["liabilities"]["current"]["total"] == "0.00"
    assert data["liabilities"]["non_current"]["total"] == "0.00"
    assert data["liabilities"]["total"] == "0.00"

    equity = _lines(data["equity"])
    assert equity["Contributed Capital"]["amount"] == "2,000.00"
    assert equity["Retained Earnings"]["amount"] == "1,000.00"
    assert equity["Net Income"]["amount"] == "400.00"
    assert data["equity"]["total"] == "3,400.00"

    assert data["totals"] == {
        "assets": "3,400.00",
        "liabilities": "0.00",
        "equity": "3,400.00",
        "liabilities_and_equity": "3,400.00",
        "balanced": True,
    }


def test_balance_sheet_contra_accounts(initialized_db):
    """Contra accounts reduce their section's total."""
    set_company_profile("Acme Co", date(2025, 12, 31))
    with session_scope() as session:
        _book(
            session,
            [
                ("Cash", Decimal("1000.00")),
                ("Contributed Capital", Decimal("1000.00")),
            ],
            date(2026, 1, 1),
        )
        _book(
            session,
            [("Equipment", Decimal("1000.00")), ("Cash", Decimal("-1000.00"))],
            date(2026, 1, 10),
        )
        _book(
            session,
            [
                ("Accumulated Depreciation", Decimal("100.00")),
                ("Rent Expense", Decimal("100.00")),
            ],
            date(2026, 2, 10),
        )

    with session_scope() as session:
        data = BalanceSheet.collect(session, as_of=date(2026, 3, 31))

    fixed_assets = _lines(data["assets"]["non_current"])
    assert fixed_assets["Equipment"]["amount"] == "1,000.00"
    assert fixed_assets["Accumulated Depreciation"]["amount"] == "100.00"
    assert data["assets"]["non_current"]["total"] == "900.00"
    assert data["assets"]["total"] == "900.00"
    assert data["equity"]["total"] == "900.00"
    assert data["totals"]["balanced"] is True


def test_balance_sheet_fiscal_year_end_split(initialized_db):
    """Income through the last fiscal year-end is retained earnings."""
    set_company_profile("Acme Co", date(2025, 12, 31))
    with session_scope() as session:
        _book(
            session,
            [("Cash", Decimal("100.00")), ("Sales Revenue", Decimal("100.00"))],
            date(2025, 12, 31),
        )
        _book(
            session,
            [("Cash", Decimal("200.00")), ("Sales Revenue", Decimal("200.00"))],
            date(2026, 1, 1),
        )

    with session_scope() as session:
        data = BalanceSheet.collect(session, as_of=date(2026, 3, 31))

    equity = _lines(data["equity"])
    assert equity["Retained Earnings"]["amount"] == "100.00"
    assert equity["Net Income"]["amount"] == "200.00"
    assert data["equity"]["total"] == "300.00"


def test_balance_sheet_no_profile_puts_income_in_net_income(initialized_db):
    """Without a profile, all income is current-year net income."""
    with session_scope() as session:
        _book(
            session,
            [("Cash", Decimal("100.00")), ("Sales Revenue", Decimal("100.00"))],
            date(2026, 1, 15),
        )

    with session_scope() as session:
        data = BalanceSheet.collect(session, as_of=date(2026, 3, 31))

    equity = _lines(data["equity"])
    assert equity["Retained Earnings"]["amount"] == "0.00"
    assert equity["Net Income"]["amount"] == "100.00"


def test_balance_sheet_unbalanced_transactions(initialized_db):
    """Unbalanced transactions can make the sheet not balance."""
    with session_scope() as session:
        _book(session, [("Cash", Decimal("100.00"))], date(2026, 1, 15))

    with session_scope() as session:
        included = BalanceSheet.collect(session, as_of=date(2026, 3, 31))
        excluded = BalanceSheet.collect(
            session, as_of=date(2026, 3, 31), exclude_unbalanced=True
        )

    assert included["totals"]["balanced"] is False
    assert excluded["totals"]["balanced"] is True


def test_balance_sheet_company_envelope(initialized_db):
    set_company_profile("Acme Co", date(2025, 12, 31))

    with session_scope() as session:
        data = BalanceSheet.collect(session, as_of=date(2026, 3, 31))

    assert data["company"] == {
        "name": "Acme Co",
        "fiscal_year_end": "2025-12-31",
    }
