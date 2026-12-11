"""Read-only queries that back the detail views."""

from __future__ import annotations

from app.core.fetch.accounts import (
    AccountRow,
    fetch_account_rows,
    fetch_accounts,
)
from app.core.fetch.entries import EntryRow, fetch_entries

__all__ = [
    "AccountRow",
    "EntryRow",
    "fetch_account_rows",
    "fetch_accounts",
    "fetch_entries",
]