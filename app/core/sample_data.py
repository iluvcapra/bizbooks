from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.core.schema import Account, Entry
from app.core.types import AccountClass, AccountSide

# Placeholder chart of accounts; replace with real data when wiring up
# the app. Each root carries the reporting classification (AccountClass)
# that governs its whole branch, so the roots are the specific classes
# reports route by — there is no broad "Assets"/"Liabilities" wrapper
# above them. Contra accounts (e.g., Accumulated Depreciation)
# intentionally carry a side different from their parent's. Accounts carry
# no entries yet, so their balances compute to zero.
SAMPLE_ACCOUNTS: list[Account] = [
    Account(name="Current Assets", side=AccountSide.DEBIT, account_class=AccountClass.CURRENT_ASSET, children=[
        Account(name="Cash", side=AccountSide.DEBIT, is_cash=True),
        Account(name="Accounts Receivable", side=AccountSide.DEBIT),
        Account(name="Inventory", side=AccountSide.DEBIT),
    ]),
    Account(name="Fixed Assets", side=AccountSide.DEBIT, account_class=AccountClass.FIXED_ASSET, children=[
        Account(name="Equipment", side=AccountSide.DEBIT),
        Account(name="Buildings", side=AccountSide.DEBIT),
        Account(name="Accumulated Depreciation", side=AccountSide.CREDIT),
    ]),
    Account(name="Current Liabilities", side=AccountSide.CREDIT, account_class=AccountClass.CURRENT_LIABILITY, children=[
        Account(name="Accounts Payable", side=AccountSide.CREDIT),
        Account(name="Wages Payable", side=AccountSide.CREDIT),
    ]),
    Account(name="Long-term Liabilities", side=AccountSide.CREDIT, account_class=AccountClass.LONG_TERM_LIABILITY, children=[
        Account(name="Mortgage Payable", side=AccountSide.CREDIT),
    ]),
    Account(name="Equity", side=AccountSide.CREDIT, account_class=AccountClass.EQUITY, children=[
        Account(name="Contributed Capital", side=AccountSide.CREDIT),
        Account(name="Owner's Drawings", side=AccountSide.DEBIT),
    ]),
    Account(name="Revenue", side=AccountSide.CREDIT, account_class=AccountClass.OPERATING, children=[
        Account(name="Sales Revenue", side=AccountSide.CREDIT),
        Account(name="Service Revenue", side=AccountSide.CREDIT),
        Account(name="Sales Returns", side=AccountSide.DEBIT),
    ]),
    Account(name="Expenses", side=AccountSide.DEBIT, account_class=AccountClass.OPERATING, children=[
        Account(name="Salaries Expense", side=AccountSide.DEBIT),
        Account(name="Rent Expense", side=AccountSide.DEBIT),
        Account(name="Utilities Expense", side=AccountSide.DEBIT),
        Account(name="Office Expense", side=AccountSide.DEBIT),
    ]),
]

# Placeholder transactions for a few accounts, so the Statements view has
# something to show on a fresh database. Each entry is paired with its
# date; seeding wraps it in a transaction of its own, mirroring how
# imports create one transaction per imported item. A lone entry never
# sums to zero, so every placeholder shows as unbalanced in the Ledger
# until a counterpart entry balances it. Positive amounts increase the
# account's balance; negative amounts decrease it. Some entries carry a
# reference — check number, invoice number, payment confirmation — so the
# Ledger and Statements Ref columns have something to show; the January
# rent shares one check number across both accounts, as a real payment
# would.
SAMPLE_ENTRIES: dict[str, list[tuple[date, Entry]]] = {
    "Cash": [
        (
            date(2026, 1, 2),
            Entry(
                amount=Decimal("5000.00"),
                name="Owner investment",
                reference="WIRE-2601",
            ),
        ),
        (
            date(2026, 1, 15),
            Entry(
                amount=Decimal("-1200.00"),
                name="Rent payment",
                memo="January rent, paid by check",
                reference="CHK-1042",
            ),
        ),
        (
            date(2026, 2, 1),
            Entry(
                amount=Decimal("3400.50"),
                name="Customer payment",
                reference="DEP-7788",
            ),
        ),
        (
            date(2026, 2, 14),
            Entry(
                amount=Decimal("-89.99"),
                name="Office supplies",
                memo="Paper and toner",
                reference="RCP-0456",
            ),
        ),
        (
            date(2026, 3, 1),
            Entry(amount=Decimal("2750.00"), name="Customer payment"),
        ),
    ],
    "Sales Revenue": [
        (
            date(2026, 1, 20),
            Entry(
                amount=Decimal("4200.00"),
                name="Consulting invoice #101",
                reference="INV-101",
            ),
        ),
        (
            date(2026, 2, 10),
            Entry(
                amount=Decimal("1800.25"),
                name="Consulting invoice #102",
                memo="Half-day workshop",
                reference="INV-102",
            ),
        ),
        (
            date(2026, 3, 5),
            Entry(
                amount=Decimal("950.00"),
                name="Retainer",
                reference="RET-0305",
            ),
        ),
    ],
    "Rent Expense": [
        (
            date(2026, 1, 15),
            Entry(
                amount=Decimal("1200.00"),
                name="January rent",
                reference="CHK-1042",
            ),
        ),
        (
            date(2026, 2, 15),
            Entry(
                amount=Decimal("1200.00"),
                name="February rent",
                reference="CHK-1077",
            ),
        ),
        (
            date(2026, 3, 15),
            Entry(
                amount=Decimal("1200.00"),
                name="March rent",
                memo="Increased by lease amendment",
            ),
        ),
    ],
}