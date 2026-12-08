from __future__ import annotations

from decimal import Decimal

from app.core import Account, AccountSide

# Placeholder chart of accounts; replace with real data when wiring up
# the app. Contra accounts (e.g., Accumulated Depreciation) intentionally
# carry a side different from their parent's.
SAMPLE_ACCOUNTS: list[Account] = [
    Account("Assets", AccountSide.DEBIT, children=[
        Account("Current Assets", AccountSide.DEBIT, children=[
            Account("Cash", AccountSide.DEBIT, balance=Decimal("12500.00")),
            Account(
                "Accounts Receivable",
                AccountSide.DEBIT,
                balance=Decimal("8200.50"),
            ),
            Account("Inventory", AccountSide.DEBIT, balance=Decimal("15400.00")),
        ]),
        Account("Fixed Assets", AccountSide.DEBIT, children=[
            Account("Equipment", AccountSide.DEBIT, balance=Decimal("42000.00")),
            Account("Buildings", AccountSide.DEBIT, balance=Decimal("120000.00")),
            Account(
                "Accumulated Depreciation",
                AccountSide.CREDIT,
                balance=Decimal("38000.00"),
            ),
        ]),
    ]),
    Account("Liabilities", AccountSide.CREDIT, children=[
        Account("Current Liabilities", AccountSide.CREDIT, children=[
            Account(
                "Accounts Payable",
                AccountSide.CREDIT,
                balance=Decimal("6300.25"),
            ),
            Account("Wages Payable", AccountSide.CREDIT, balance=Decimal("2100.00")),
        ]),
        Account("Long-term Liabilities", AccountSide.CREDIT, children=[
            Account(
                "Mortgage Payable",
                AccountSide.CREDIT,
                balance=Decimal("95000.00"),
            ),
        ]),
    ]),
    Account("Equity", AccountSide.CREDIT, children=[
        Account(
            "Contributed Capital", AccountSide.CREDIT, balance=Decimal("50000.00")
        ),
        Account(
            "Retained Earnings", AccountSide.CREDIT, balance=Decimal("31700.25")
        ),
        Account("Owner's Drawings", AccountSide.DEBIT, balance=Decimal("12000.00")),
    ]),
    Account("Revenue", AccountSide.CREDIT, children=[
        Account("Sales Revenue", AccountSide.CREDIT, balance=Decimal("74250.00")),
        Account("Service Revenue", AccountSide.CREDIT, balance=Decimal("18900.00")),
        Account("Sales Returns", AccountSide.DEBIT, balance=Decimal("2400.00")),
    ]),
    Account("Expenses", AccountSide.DEBIT, children=[
        Account("Salaries Expense", AccountSide.DEBIT, balance=Decimal("41000.00")),
        Account("Rent Expense", AccountSide.DEBIT, balance=Decimal("14400.00")),
        Account("Utilities Expense", AccountSide.DEBIT, balance=Decimal("3650.75")),
    ]),
]