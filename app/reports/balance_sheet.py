"""The balance sheet report.

Turns the database into the balance sheet payload defined in the data
contract (REPORTS_PLAN.md, "Report types"). Assets and liabilities are
grouped into current and non-current sections, equity is collected
separately, and retained earnings and net income are added to equity so
the statement balances. Every amount and total is computed here so the
Typst template only lays out.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.schema import Account
from app.core.types import AccountClass
from app.reports.common import (
    account_children,
    as_of_balances,
    collect_section,
    company_envelope,
    format_amount,
    total_for_classes,
)
from app.reports.contract import (
    BalanceSheetAssets,
    BalanceSheetEquity,
    BalanceSheetLiabilities,
    BalanceSheetReport,
    BalanceSheetTotals,
    ReportLine,
    StatementSection,
)
from app.reports.profile import get_company_profile
from app.reports.registry import Report, register_report

BALANCE_SHEET: Final = "balance_sheet"

_INCOME_CLASSES = {AccountClass.OPERATING, AccountClass.NON_RECURRING}


def _last_fiscal_year_end(
    as_of: date, fiscal_year_end: date | None
) -> date | None:
    """The most recent fiscal year-end on or before *as_of*.

    The profile stores a full date whose month and day are the company's
    fiscal year-end. A missing profile (or the ``date.min`` fallback)
    returns None, meaning all income is current-year net income.
    """
    if fiscal_year_end is None or fiscal_year_end == date.min:
        return None
    month, day = fiscal_year_end.month, fiscal_year_end.day
    year = as_of.year
    try:
        candidate = date(year, month, day)
    except ValueError:
        # Feb 29 in a non-leap year: use Feb 28.
        candidate = date(year, month, 28)
    if candidate > as_of:
        year -= 1
        try:
            candidate = date(year, month, day)
        except ValueError:
            candidate = date(year, month, 28)
    return candidate


@register_report
class BalanceSheet(Report[BalanceSheetReport]):
    """The balance sheet: assets, liabilities, and equity as of a date."""

    report_type = BALANCE_SHEET
    name = "Balance Sheet"
    template_name_keywords = ("balance",)

    @classmethod
    def collect(
        cls,
        session: Session,
        *,
        as_of: date | None = None,
        start: date | None = None,
        end: date | None = None,
        exclude_unbalanced: bool = False,
    ) -> BalanceSheetReport:
        """Collect the balance sheet as of *as_of*.

        Assets are debit-positive and liabilities and equity credit-positive,
        so contra accounts come out negative. Equity carries the equity
        accounts plus separate Retained Earnings and Net Income lines: income
        through the last fiscal year-end is retained earnings, and income
        after it through *as_of* is net income. The totals and balance check
        are computed here. When *exclude_unbalanced* is true, transactions
        that do not balance are left out.
        """
        if as_of is None:
            raise ValueError("The balance sheet needs an as-of date")
        balances = as_of_balances(session, as_of, exclude_unbalanced)
        accounts = session.execute(select(Account)).scalars().all()
        children_by_parent = account_children(accounts)

        current_assets_lines, current_assets_total = collect_section(
            accounts,
            children_by_parent,
            balances,
            {AccountClass.CURRENT_ASSET},
        )
        non_current_assets_lines, non_current_assets_total = collect_section(
            accounts,
            children_by_parent,
            balances,
            {AccountClass.FIXED_ASSET},
        )
        current_liabilities_lines, current_liabilities_total = collect_section(
            accounts,
            children_by_parent,
            balances,
            {AccountClass.CURRENT_LIABILITY},
        )
        non_current_liabilities_lines, non_current_liabilities_total = collect_section(
            accounts,
            children_by_parent,
            balances,
            {AccountClass.LONG_TERM_LIABILITY},
        )
        equity_lines, equity_accounts_total = collect_section(
            accounts,
            children_by_parent,
            balances,
            {AccountClass.EQUITY},
        )

        profile = get_company_profile()
        last_fy_end = _last_fiscal_year_end(
            as_of, profile.fiscal_year_end if profile is not None else None
        )
        if last_fy_end is None:
            retained_balances: dict[int, Decimal] = {}
            net_income_balances = balances
        else:
            retained_balances = as_of_balances(
                session, last_fy_end, exclude_unbalanced
            )
            net_income_balances = {
                account_id: balances.get(account_id, Decimal(0))
                - retained_balances.get(account_id, Decimal(0))
                for account_id in set(balances) | set(retained_balances)
            }

        retained_earnings = total_for_classes(
            accounts,
            children_by_parent,
            retained_balances,
            _INCOME_CLASSES,
        )
        net_income = total_for_classes(
            accounts,
            children_by_parent,
            net_income_balances,
            _INCOME_CLASSES,
        )

        equity_lines.append(
            ReportLine(
                name="Retained Earnings",
                depth=0,
                amount=format_amount(retained_earnings),
            )
        )
        equity_lines.append(
            ReportLine(
                name="Net Income",
                depth=0,
                amount=format_amount(net_income),
            )
        )
        equity_total = equity_accounts_total + retained_earnings + net_income

        total_assets = current_assets_total + non_current_assets_total
        total_liabilities = current_liabilities_total + non_current_liabilities_total
        liabilities_and_equity = total_liabilities + equity_total

        return BalanceSheetReport(
            report=cls.report_type,
            company=company_envelope(),
            as_of=as_of.isoformat(),
            assets=BalanceSheetAssets(
                current=StatementSection(
                    lines=current_assets_lines,
                    total=format_amount(current_assets_total),
                ),
                non_current=StatementSection(
                    lines=non_current_assets_lines,
                    total=format_amount(non_current_assets_total),
                ),
                total=format_amount(total_assets),
            ),
            liabilities=BalanceSheetLiabilities(
                current=StatementSection(
                    lines=current_liabilities_lines,
                    total=format_amount(current_liabilities_total),
                ),
                non_current=StatementSection(
                    lines=non_current_liabilities_lines,
                    total=format_amount(non_current_liabilities_total),
                ),
                total=format_amount(total_liabilities),
            ),
            equity=BalanceSheetEquity(
                lines=equity_lines,
                total=format_amount(equity_total),
            ),
            totals=BalanceSheetTotals(
                assets=format_amount(total_assets),
                liabilities=format_amount(total_liabilities),
                equity=format_amount(equity_total),
                liabilities_and_equity=format_amount(liabilities_and_equity),
                balanced=total_assets == liabilities_and_equity,
            ),
        )
