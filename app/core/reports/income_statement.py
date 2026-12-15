"""Data collection for the income statement report.

Turns the database into the income statement payload defined in the data
contract (REPORTS_PLAN.md, "Report types"). Operating and non-recurring
roots are collected into their own sections; every amount is presented
credit-positive (revenue positive, expenses negative) and every section
total and net income is computed here so the Typst template only lays out.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.reports.common import (
    account_children,
    balances_between,
    collect_section,
    company_envelope,
    format_amount,
)
from app.core.reports.contract import (
    IncomeStatementReport,
    StatementSection,
)
from app.core.schema import Account
from app.core.types import AccountClass, AccountSide


def collect_income_statement(
    session: Session,
    start: date,
    end: date,
    exclude_unbalanced: bool = False,
) -> IncomeStatementReport:
    """Collect the income statement for the inclusive date range.

    Roots classified ``OPERATING`` form the operating section and roots
    classified ``NON_RECURRING`` form the non-recurring section. Each
    account appears in depth-first chart order with its own balance for
    the period; amounts are credit-positive, so revenue is positive and
    expenses are negative. Section totals and net income are computed
    here. When *exclude_unbalanced* is true, transactions that do not
    balance are left out.
    """
    balances = balances_between(session, start, end, exclude_unbalanced)
    accounts = session.execute(select(Account)).scalars().all()
    children_by_parent = account_children(accounts)

    operating_lines, operating_total = collect_section(
        accounts,
        children_by_parent,
        balances,
        {AccountClass.OPERATING},
        AccountSide.CREDIT,
    )
    non_recurring_lines, non_recurring_total = collect_section(
        accounts,
        children_by_parent,
        balances,
        {AccountClass.NON_RECURRING},
        AccountSide.CREDIT,
    )
    net_income = operating_total + non_recurring_total

    return IncomeStatementReport(
        report="income_statement",
        company=company_envelope(),
        start=start.isoformat(),
        end=end.isoformat(),
        operating=StatementSection(
            lines=operating_lines,
            total=format_amount(operating_total),
        ),
        non_recurring=StatementSection(
            lines=non_recurring_lines,
            total=format_amount(non_recurring_total),
        ),
        net_income=format_amount(net_income),
    )
