"""Designated accounts payable and accounts receivable accounts.

The company settings name the account whose branch stands for accounts
payable and the one for accounts receivable. The receipt dialog offers
the designated accounts payable account and its children for a Bill.
"""

from __future__ import annotations

from typing import NamedTuple

from PySide6.QtCore import QCoreApplication

from app.core.database import session_scope
from app.core.schema import Account
from app.core.settings import get_setting, set_setting
from app.i18n import format_placeholders

# Settings key under which the designated account ids are stored.
_KEY = "company.accounts"


class DesignatedAccounts(NamedTuple):
    """The account ids designated in the company settings."""

    accounts_payable_id: int | None = None
    accounts_receivable_id: int | None = None


def _stored_id(value: object) -> int | None:
    """Read a stored account id, treating anything malformed as unset."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def get_designated_accounts() -> DesignatedAccounts:
    """Return the designated account ids, or both unset when absent.

    A stored value that is missing or malformed is treated as absent, so
    a corrupt setting degrades to "no designated account" rather than
    raising.
    """
    value = get_setting(_KEY)
    if not isinstance(value, dict):
        return DesignatedAccounts()
    return DesignatedAccounts(
        accounts_payable_id=_stored_id(value.get("accounts_payable_id")),
        accounts_receivable_id=_stored_id(value.get("accounts_receivable_id")),
    )


def set_designated_accounts(
    accounts_payable_id: int | None,
    accounts_receivable_id: int | None,
) -> None:
    """Store the designated account ids.

    Raises ValueError if either id names an unknown account.
    """
    with session_scope() as session:
        for account_id in (accounts_payable_id, accounts_receivable_id):
            if account_id is None:
                continue
            if session.get(Account, account_id) is None:
                raise ValueError(
                    format_placeholders(
                        QCoreApplication.translate(
                            "company_accounts", "Account %1 was not found"
                        ),
                        repr(account_id),
                    )
                )
    set_setting(
        _KEY,
        {
            "accounts_payable_id": accounts_payable_id,
            "accounts_receivable_id": accounts_receivable_id,
        },
    )
