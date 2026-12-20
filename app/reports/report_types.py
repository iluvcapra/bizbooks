"""Report type identifiers, labels, and template-name inference.

The reporting engine emits a different payload shape per report type.
Report types are registered in :mod:`app.reports.registry`; this module
exposes their identifiers, labels, name-based inference, and collection
dispatch. Importing the report modules here registers them.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any, Final, Literal, overload

from sqlalchemy.orm import Session

from app.reports import (
    balance_sheet,
    general_ledger,
    income_statement,
    trial_balance,
)
from app.reports.contract import (
    BalanceSheetReport,
    GeneralLedgerReport,
    IncomeStatementReport,
    TrialBalanceReport,
)
from app.reports.registry import registered_reports, report_class

TRIAL_BALANCE: Final = trial_balance.TRIAL_BALANCE
INCOME_STATEMENT: Final = income_statement.INCOME_STATEMENT
BALANCE_SHEET: Final = balance_sheet.BALANCE_SHEET
GENERAL_LEDGER: Final = general_ledger.GENERAL_LEDGER

REPORT_TYPE_LABELS: dict[str, str] = {
    report.report_type: report.name for report in registered_reports()
}

_BUILT_IN_NAMES: dict[str, str] = {
    report.name: report.report_type for report in registered_reports()
}


def report_type_for_template_name(name: str) -> str:
    """Infer the report type a template is for from its name.

    Built-in names map directly; user-created names are matched by
    keywords, falling back to the trial balance.
    """
    if name in _BUILT_IN_NAMES:
        return _BUILT_IN_NAMES[name]
    lowered = name.lower()
    for report in registered_reports():
        if any(keyword in lowered for keyword in report.template_name_keywords):
            return report.report_type
    return TRIAL_BALANCE


@overload
def collect_report(
    report_type: Literal["trial_balance"],
    session: Session,
    *,
    as_of: date | None = None,
    start: date | None = None,
    end: date | None = None,
    exclude_unbalanced: bool = False,
) -> TrialBalanceReport: ...


@overload
def collect_report(
    report_type: Literal["income_statement"],
    session: Session,
    *,
    as_of: date | None = None,
    start: date | None = None,
    end: date | None = None,
    exclude_unbalanced: bool = False,
) -> IncomeStatementReport: ...


@overload
def collect_report(
    report_type: Literal["balance_sheet"],
    session: Session,
    *,
    as_of: date | None = None,
    start: date | None = None,
    end: date | None = None,
    exclude_unbalanced: bool = False,
) -> BalanceSheetReport: ...


@overload
def collect_report(
    report_type: Literal["general_ledger"],
    session: Session,
    *,
    as_of: date | None = None,
    start: date | None = None,
    end: date | None = None,
    exclude_unbalanced: bool = False,
) -> GeneralLedgerReport: ...


@overload
def collect_report(
    report_type: str,
    session: Session,
    *,
    as_of: date | None = None,
    start: date | None = None,
    end: date | None = None,
    exclude_unbalanced: bool = False,
) -> Mapping[str, Any]: ...


def collect_report(
    report_type: str,
    session: Session,
    *,
    as_of: date | None = None,
    start: date | None = None,
    end: date | None = None,
    exclude_unbalanced: bool = False,
) -> Mapping[str, Any]:
    """Collect the payload for *report_type*.

    The registered report class generates the payload. A report missing a
    date it needs, or an unknown report type, raises ValueError.
    """
    return report_class(report_type).collect(
        session,
        as_of=as_of,
        start=start,
        end=end,
        exclude_unbalanced=exclude_unbalanced,
    )
