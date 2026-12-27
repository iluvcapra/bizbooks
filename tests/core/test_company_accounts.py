from __future__ import annotations

import pytest

from app.core.company_accounts import (
    DesignatedAccounts,
    get_designated_accounts,
    set_designated_accounts,
)
from app.core.fetch import fetch_account_rows
from app.core.settings import set_setting


def test_get_designated_accounts_returns_unset_when_absent(initialized_db):
    assert get_designated_accounts() == DesignatedAccounts()


def test_designated_accounts_round_trip(initialized_db):
    rows = {row.name: row.id for row in fetch_account_rows()}
    ap_id = rows["Accounts Payable"]
    ar_id = rows["Accounts Receivable"]

    set_designated_accounts(ap_id, ar_id)

    assert get_designated_accounts() == DesignatedAccounts(ap_id, ar_id)


def test_designated_accounts_ignores_malformed_value(initialized_db):
    set_setting(
        "company.accounts",
        {"accounts_payable_id": "nope", "accounts_receivable_id": True},
    )
    assert get_designated_accounts() == DesignatedAccounts()


def test_set_designated_accounts_rejects_unknown_account(initialized_db):
    with pytest.raises(ValueError):
        set_designated_accounts(999, None)
    assert get_designated_accounts() == DesignatedAccounts()
