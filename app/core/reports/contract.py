"""The data contract: the JSON shape each report type emits.

Every report payload becomes the ``data`` binding in the Typst template (see
REPORTS_PLAN.md, "Data contract"). The payload has a common envelope — the
report type identifier and the company profile — plus a report-specific body.
Amounts are pre-formatted strings and every subtotal and total is computed in
the application layer, so templates format and lay out without calculating.

Only the trial balance is defined so far; the income statement, balance sheet,
and general ledger contracts join as those report types are built.
"""

from __future__ import annotations

from typing import TypedDict


class Company(TypedDict):
    """The company profile every report header draws on."""

    name: str
    fiscal_year_end: str  # ISO date


class TrialBalanceLine(TypedDict):
    """One account's row in the trial balance.

    ``debit`` and ``credit`` hold the balance placed in that column as a
    formatted string, or None when the balance is not in that column. Exactly
    one is non-null for a non-zero balance; both are None for a zero balance.
    """

    name: str
    depth: int
    side: str  # "DEBIT" or "CREDIT" — the account's natural side
    debit: str | None
    credit: str | None


class TrialBalanceTotals(TypedDict):
    """The trial balance's precomputed column totals."""

    debits: str
    credits: str
    balanced: bool


class TrialBalanceReport(TypedDict):
    """The trial balance payload: the first report type's data contract."""

    report: str  # "trial_balance"
    company: Company
    as_of: str  # ISO date
    lines: list[TrialBalanceLine]
    totals: TrialBalanceTotals