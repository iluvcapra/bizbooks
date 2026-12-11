"""Read-only queries that back the detail views."""

from __future__ import annotations

from app.core.fetch.accounts import (
    AccountRow,
    fetch_account_full_names,
    fetch_account_rows,
    fetch_accounts,
)
from app.core.fetch.entries import (
    EntryRow,
    UnassignedEntryRow,
    fetch_entries,
    fetch_unassigned_entries,
)

__all__ = [
    "AccountRow",
    "EntryRow",
    "UnassignedEntryRow",
    "fetch_account_full_names",
    "fetch_account_rows",
    "fetch_accounts",
    "fetch_entries",
    "fetch_unassigned_entries",
]