from __future__ import annotations

from app.core.schema import Account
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