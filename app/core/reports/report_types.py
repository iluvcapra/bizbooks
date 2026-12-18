"""Report type identifiers, labels, and template-name inference.

The reporting engine emits a different payload shape per report type.
Templates are identified by name; built-in templates carry the default
names, and user-created templates are matched by keywords in their name
when no explicit type is chosen.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from app.core.reports.balance_sheet import collect_balance_sheet
from app.core.reports.contract import (
    BalanceSheetReport,
    IncomeStatementReport,
    TrialBalanceReport,
)
from app.core.reports.income_statement import collect_income_statement
from app.core.reports.trial_balance import collect_trial_balance

TRIAL_BALANCE = "trial_balance"
INCOME_STATEMENT = "income_statement"
BALANCE_SHEET = "balance_sheet"

REPORT_TYPE_LABELS: dict[str, str] = {
    TRIAL_BALANCE: "Trial Balance",
    INCOME_STATEMENT: "Income Statement",
    BALANCE_SHEET: "Balance Sheet",
}

_BUILT_IN_NAMES: dict[str, str] = {
    "Trial Balance": TRIAL_BALANCE,
    "Income Statement": INCOME_STATEMENT,
    "Balance Sheet": BALANCE_SHEET,
}


def report_type_for_template_name(name: str) -> str:
    """Infer the report type a template is for from its name.

    Built-in names map directly; user-created names are matched by
    keywords, falling back to the trial balance.
    """
    if name in _BUILT_IN_NAMES:
        return _BUILT_IN_NAMES[name]
    lowered = name.lower()
    if (
        "income" in lowered
        or "profit" in lowered
        or "p&l" in lowered
        or "p and l" in lowered
    ):
        return INCOME_STATEMENT
    if "balance" in lowered:
        return BALANCE_SHEET
    if "trial" in lowered:
        return TRIAL_BALANCE
    return TRIAL_BALANCE


def collect_report(
    report_type: str,
    session: Session,
    *,
    as_of: date | None = None,
    start: date | None = None,
    end: date | None = None,
    exclude_unbalanced: bool = False,
) -> TrialBalanceReport | IncomeStatementReport | BalanceSheetReport:
    """Collect the payload for *report_type*.

    Trial balance and balance sheet use *as_of*; the income statement uses
    the inclusive *start*..*end* range.
    """
    if report_type == TRIAL_BALANCE:
        if as_of is None:
            raise ValueError("The trial balance needs an as-of date")
        return collect_trial_balance(
            session, as_of, exclude_unbalanced=exclude_unbalanced
        )
    if report_type == INCOME_STATEMENT:
        if start is None or end is None:
            raise ValueError("The income statement needs a date range")
        return collect_income_statement(
            session, start, end, exclude_unbalanced=exclude_unbalanced
        )
    if report_type == BALANCE_SHEET:
        if as_of is None:
            raise ValueError("The balance sheet needs an as-of date")
        return collect_balance_sheet(
            session, as_of, exclude_unbalanced=exclude_unbalanced
        )
    raise ValueError(f"Unknown report type {report_type!r}")
