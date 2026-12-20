"""Tests for the income statement data collection."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import session_scope
from app.core.modify.accounts import (
    AccountData,
    create_account,
)
from app.core.schema import Account, Entry, Transaction
from app.core.types import AccountClass, AccountSide
from app.reports.income_statement import IncomeStatement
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


def _add_non_recurring_root() -> None:
    """Add a non-recurring root with an Interest Expense child."""
    root_id = create_account(
        AccountData(
            name="Non-recurring",
            side=AccountSide.DEBIT,
            account_class=AccountClass.NON_RECURRING,
        )
    )
    create_account(
        AccountData(
            name="Interest Expense",
            side=AccountSide.DEBIT,
            parent_id=root_id,
        )
    )


def _lines(section) -> dict[str, dict]:
    return {line["name"]: line for line in section["lines"]}


def test_income_statement_sections_and_net_income(initialized_db):
    """Operating and non-recurring roots land in their own sections."""
    _add_non_recurring_root()
    with session_scope() as session:
        _book(
            session,
            [("Cash", Decimal("1000.00")), ("Sales Revenue", Decimal("1000.00"))],
            date(2026, 1, 15),
        )
        _book(
            session,
            [("Cash", Decimal("-200.00")), ("Rent Expense", Decimal("200.00"))],
            date(2026, 2, 15),
        )
        _book(
            session,
            [
                ("Cash", Decimal("-50.00")),
                ("Interest Expense", Decimal("50.00")),
            ],
            date(2026, 3, 15),
        )

    with session_scope() as session:
        data = IncomeStatement.collect(
            session, start=date(2026, 1, 1), end=date(2026, 3, 31)
        )

    assert data["report"] == "income_statement"
    assert data["start"] == "2026-01-01"
    assert data["end"] == "2026-03-31"

    operating = _lines(data["operating"])
    assert operating["Sales Revenue"]["amount"] == "1,000.00"
    assert operating["Rent Expense"]["amount"] == "200.00"
    assert data["operating"]["total"] == "800.00"

    non_recurring = _lines(data["non_recurring"])
    assert non_recurring["Interest Expense"]["amount"] == "50.00"
    assert data["non_recurring"]["total"] == "-50.00"
    assert data["net_income"] == "750.00"


def test_income_statement_date_range(initialized_db):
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
        data = IncomeStatement.collect(
            session, start=date(2026, 1, 1), end=date(2026, 3, 31)
        )

    operating = _lines(data["operating"])
    assert operating["Sales Revenue"]["amount"] == "200.00"
    assert data["net_income"] == "200.00"


def test_income_statement_exclude_unbalanced(initialized_db):
    """Unbalanced transactions can be left out of the period."""
    with session_scope() as session:
        _book(
            session,
            [("Cash", Decimal("100.00")), ("Sales Revenue", Decimal("100.00"))],
            date(2026, 1, 15),
        )
        _book(session, [("Sales Revenue", Decimal("50.00"))], date(2026, 2, 15))

    with session_scope() as session:
        included = IncomeStatement.collect(
            session, start=date(2026, 1, 1), end=date(2026, 3, 31)
        )
        excluded = IncomeStatement.collect(
            session,
            start=date(2026, 1, 1),
            end=date(2026, 3, 31),
            exclude_unbalanced=True,
        )

    assert included["net_income"] == "150.00"
    assert excluded["net_income"] == "100.00"


def test_income_statement_depth_and_order(initialized_db):
    """Roots are sorted by name and children follow at depth 1."""
    with session_scope() as session:
        data = IncomeStatement.collect(
            session, start=date(2026, 1, 1), end=date(2026, 3, 31)
        )

    names = [
        (line["name"], line["depth"])
        for line in data["operating"]["lines"]
    ]
    assert names[0] == ("Expenses", 0)
    assert names[1] == ("Office Expense", 1)
    assert names[5] == ("Revenue", 0)


def test_income_statement_company_envelope(initialized_db):
    set_company_profile("Acme Co", date(2025, 12, 31))

    with session_scope() as session:
        data = IncomeStatement.collect(
            session, start=date(2026, 1, 1), end=date(2026, 3, 31)
        )

    assert data["company"] == {
        "name": "Acme Co",
        "fiscal_year_end": "2025-12-31",
    }
