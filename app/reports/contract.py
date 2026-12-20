"""The data contract: the JSON shape each report type emits.

Every report payload becomes the ``data`` binding in the Typst template (see
REPORTS_PLAN.md, "Data contract"). The payload has a common envelope — the
report type identifier and the company profile — plus a report-specific body.
Amounts are pre-formatted strings and every subtotal and total is computed in
the application layer, so templates format and lay out without calculating.

The trial balance, income statement, balance sheet, and general ledger
contracts are defined here.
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


class ReportLine(TypedDict):
    """One account's row in a statement section.

    ``amount`` is a pre-formatted string in the account's natural balance
    sign: positive on its natural side, negative on the opposite side.
    """

    name: str
    depth: int
    amount: str


class StatementSection(TypedDict):
    """A statement section: its lines and precomputed total.

    The total is computed in the section's accounting sign (assets
    debit-positive; liabilities, equity, and income credit-positive), so
    contra accounts reduce it.
    """

    lines: list[ReportLine]
    total: str


class IncomeStatementReport(TypedDict):
    """The income statement payload: operating and non-recurring sections."""

    report: str  # "income_statement"
    company: Company
    start: str  # ISO date
    end: str  # ISO date
    operating: StatementSection
    non_recurring: StatementSection
    net_income: str


class BalanceSheetAssets(TypedDict):
    """The balance sheet's asset sections and their total."""

    current: StatementSection
    non_current: StatementSection
    total: str


class BalanceSheetLiabilities(TypedDict):
    """The balance sheet's liability sections and their total."""

    current: StatementSection
    non_current: StatementSection
    total: str


class BalanceSheetEquity(TypedDict):
    """The balance sheet's equity section, including retained earnings and
    net income as separate line items."""

    lines: list[ReportLine]
    total: str


class BalanceSheetTotals(TypedDict):
    """The balance sheet's precomputed totals and balance check."""

    assets: str
    liabilities: str
    equity: str
    liabilities_and_equity: str
    balanced: bool


class BalanceSheetReport(TypedDict):
    """The balance sheet payload: assets, liabilities, and equity."""

    report: str  # "balance_sheet"
    company: Company
    as_of: str  # ISO date
    assets: BalanceSheetAssets
    liabilities: BalanceSheetLiabilities
    equity: BalanceSheetEquity
    totals: BalanceSheetTotals


class GeneralLedgerEntry(TypedDict):
    """One entry's line in the general ledger.

    ``account`` is the account the entry was booked to, ``name`` and
    ``memo`` are the entry's own description fields, and ``debit`` and
    ``credit`` hold the amount in the ledger's debit-positive scale as a
    formatted string, or None when the amount is not in that column.
    """

    account: str
    name: str
    memo: str
    debit: str | None
    credit: str | None


class GeneralLedgerTransaction(TypedDict):
    """One transaction's block in the general ledger."""

    date: str  # ISO date
    is_balanced: bool
    entries: list[GeneralLedgerEntry]


class GeneralLedgerTotals(TypedDict):
    """The general ledger's precomputed debit and credit totals."""

    debits: str
    credits: str
    balanced: bool


class GeneralLedgerReport(TypedDict):
    """The general ledger payload: every transaction in a date range."""

    report: str  # "general_ledger"
    company: Company
    start: str  # ISO date
    end: str  # ISO date
    transactions: list[GeneralLedgerTransaction]
    totals: GeneralLedgerTotals
