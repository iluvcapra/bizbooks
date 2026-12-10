from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.core.schema import Account, Entry
from app.core.types import AccountSide

# Placeholder chart of accounts; replace with real data when wiring up
# the app. Contra accounts (e.g., Accumulated Depreciation) intentionally
# carry a side different from their parent's. Accounts carry no entries
# yet, so their balances compute to zero.
SAMPLE_ACCOUNTS: list[Account] = [
    Account(name="Assets", side=AccountSide.DEBIT, children=[
        Account(name="Current Assets", side=AccountSide.DEBIT, children=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Accounts Receivable", side=AccountSide.DEBIT),
            Account(name="Inventory", side=AccountSide.DEBIT),
        ]),
        Account(name="Fixed Assets", side=AccountSide.DEBIT, children=[
            Account(name="Equipment", side=AccountSide.DEBIT),
            Account(name="Buildings", side=AccountSide.DEBIT),
            Account(name="Accumulated Depreciation", side=AccountSide.CREDIT),
        ]),
    ]),
    Account(name="Liabilities", side=AccountSide.CREDIT, children=[
        Account(name="Current Liabilities", side=AccountSide.CREDIT, children=[
            Account(name="Accounts Payable", side=AccountSide.CREDIT),
            Account(name="Wages Payable", side=AccountSide.CREDIT),
        ]),
        Account(name="Long-term Liabilities", side=AccountSide.CREDIT, children=[
            Account(name="Mortgage Payable", side=AccountSide.CREDIT),
        ]),
    ]),
    Account(name="Equity", side=AccountSide.CREDIT, children=[
        Account(name="Contributed Capital", side=AccountSide.CREDIT),
        Account(name="Retained Earnings", side=AccountSide.CREDIT),
        Account(name="Owner's Drawings", side=AccountSide.DEBIT),
    ]),
    Account(name="Revenue", side=AccountSide.CREDIT, children=[
        Account(name="Sales Revenue", side=AccountSide.CREDIT),
        Account(name="Service Revenue", side=AccountSide.CREDIT),
        Account(name="Sales Returns", side=AccountSide.DEBIT),
    ]),
    Account(name="Expenses", side=AccountSide.DEBIT, children=[
        Account(name="Salaries Expense", side=AccountSide.DEBIT),
        Account(name="Rent Expense", side=AccountSide.DEBIT),
        Account(name="Utilities Expense", side=AccountSide.DEBIT),
    ]),
]

# Placeholder transactions for a few accounts, so the Statements view has
# something to show on a fresh database. Positive amounts increase the
# account's balance; negative amounts decrease it.
SAMPLE_ENTRIES: dict[str, list[Entry]] = {
    "Cash": [
        Entry(date=date(2026, 1, 2), amount=Decimal("5000.00"), name="Owner investment"),
        Entry(
            date=date(2026, 1, 15),
            amount=Decimal("-1200.00"),
            name="Rent payment",
            memo="January rent, paid by check",
        ),
        Entry(date=date(2026, 2, 1), amount=Decimal("3400.50"), name="Customer payment"),
        Entry(
            date=date(2026, 2, 14),
            amount=Decimal("-89.99"),
            name="Office supplies",
            memo="Paper and toner",
        ),
        Entry(date=date(2026, 3, 1), amount=Decimal("2750.00"), name="Customer payment"),
    ],
    "Sales Revenue": [
        Entry(date=date(2026, 1, 20), amount=Decimal("4200.00"), name="Consulting invoice #101"),
        Entry(
            date=date(2026, 2, 10),
            amount=Decimal("1800.25"),
            name="Consulting invoice #102",
            memo="Half-day workshop",
        ),
        Entry(date=date(2026, 3, 5), amount=Decimal("950.00"), name="Retainer"),
    ],
    "Rent Expense": [
        Entry(date=date(2026, 1, 15), amount=Decimal("1200.00"), name="January rent"),
        Entry(date=date(2026, 2, 15), amount=Decimal("1200.00"), name="February rent"),
        Entry(
            date=date(2026, 3, 15),
            amount=Decimal("1200.00"),
            name="March rent",
            memo="Increased by lease amendment",
        ),
    ],
}