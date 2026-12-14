"""Read-only queries that back the detail views."""

from __future__ import annotations

from app.core.fetch.accounts import (
    AccountRow,
    fetch_account,
    fetch_account_by_bank_ids,
    fetch_account_full_names,
    fetch_account_rows,
    fetch_account_sides,
    fetch_accounts,
    fetch_deletable_account_ids,
    fetch_locked_account_ids,
)
from app.core.fetch.contacts import (
    ContactRow,
    fetch_contact,
    fetch_contacts,
)
from app.core.fetch.entries import (
    EntryRow,
    fetch_entries,
)
from app.core.fetch.transactions import (
    LedgerEntry,
    LedgerTransaction,
    TransactionEntryRow,
    fetch_ledger_transactions,
    fetch_transaction_entries,
    fetch_transaction_ids_with_attachments,
)

__all__ = [
    "AccountRow",
    "ContactRow",
    "EntryRow",
    "LedgerEntry",
    "LedgerTransaction",
    "TransactionEntryRow",
    "fetch_account",
    "fetch_account_by_bank_ids",
    "fetch_account_full_names",
    "fetch_account_rows",
    "fetch_account_sides",
    "fetch_accounts",
    "fetch_contact",
    "fetch_contacts",
    "fetch_deletable_account_ids",
    "fetch_entries",
    "fetch_ledger_transactions",
    "fetch_locked_account_ids",
    "fetch_transaction_entries",
    "fetch_transaction_ids_with_attachments",
]
