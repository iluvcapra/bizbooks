"""Write operations on accounts."""

from __future__ import annotations

from typing import NamedTuple

from PySide6.QtCore import QCoreApplication
from sqlalchemy import func, select

from app.core.database import session_scope
from app.core.schema import Account, Entry, ImportRule, Reconciliation
from app.core.types import AccountClass, AccountSide
from app.i18n import format_placeholders


class AccountData(NamedTuple):
    """An account's fields as plain values, for creation or update.

    ``parent_id`` is None for a top-level account. The name doubles as a
    colon-delimited path segment in the tree's sort key, so it may hold
    no colon (the schema rejects one). ``locked`` marks the account as
    closed to new transactions. ``is_cash`` marks it usable for receipt
    purchases and refunds. ``account_class`` is the reporting
    classification of a top-level account; it is None for every other
    account (see ``_validate_account_class``).
    """

    name: str
    side: AccountSide
    parent_id: int | None = None
    locked: bool = False
    is_cash: bool = False
    account_class: AccountClass | None = None


def locked_message(name: str) -> str:
    """The refusal the booking paths raise for a locked account.

    New transactions are disallowed; existing ones are untouched.
    """
    return format_placeholders(
        QCoreApplication.translate(
            "accounts",
            "Account %1 is locked and cannot take new transactions",
        ),
        repr(name),
    )


def _clean_account_name(name: str) -> str:
    """Validate and normalize an account name; raises ValueError if unusable."""
    cleaned = name.strip()
    if not cleaned:
        raise ValueError(
            QCoreApplication.translate("accounts", "An account needs a name")
        )
    if ":" in cleaned:
        raise ValueError(
            QCoreApplication.translate(
                "accounts", "An account name cannot contain a colon"
            )
        )
    return cleaned


def _validate_account_class(
    parent_id: int | None, account_class: AccountClass | None
) -> None:
    """Reject an account_class that doesn't match the account's position.

    A top-level account (no parent) must carry a classification: it
    governs its whole branch, so reports route the branch by it. A
    non-root account must not carry one — the root's classification
    already governs it.
    """
    if parent_id is None:
        if account_class is None:
            raise ValueError(
                QCoreApplication.translate(
                    "accounts", "A top-level account must have an account class"
                )
            )
    elif account_class is not None:
        raise ValueError(
            QCoreApplication.translate(
                "accounts", "Only top-level accounts can have an account class"
            )
        )


def create_account(data: AccountData) -> int:
    """Persist a new account and return its id.

    Raises ValueError if the name is blank or holds a colon, or if
    *data.parent_id* names an unknown account.
    """
    name = _clean_account_name(data.name)
    _validate_account_class(data.parent_id, data.account_class)
    with session_scope() as session:
        parent = None
        if data.parent_id is not None:
            parent = session.get(Account, data.parent_id)
            if parent is None:
                raise ValueError(
                    format_placeholders(
                        QCoreApplication.translate(
                            "accounts", "Account %1 was not found"
                        ),
                        repr(data.parent_id),
                    )
                )
        account = Account(
            name=name,
            side=data.side,
            parent=parent,
            locked=data.locked,
            is_cash=data.is_cash,
            account_class=data.account_class,
        )
        session.add(account)
        # Assign the id before the scope commits, so it can be returned.
        session.flush()
        return account.id


def _walks_up_to(account: Account, candidate_id: int) -> bool:
    """True when *candidate_id* names *account* or one of its descendants.

    Walks down from the candidate; finding the account on the way means
    the candidate sits inside the account's own subtree.
    """
    stack = [account]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if current.id in seen:
            continue
        seen.add(current.id)
        if current.id == candidate_id:
            return True
        stack.extend(current.children)
    return False


def update_account(account_id: int, data: AccountData) -> None:
    """Rewrite an existing account's fields from *data*.

    Every field except the side is replaced; the side is fixed at
    creation because flipping it would reverse every balance already
    booked to the account. Raises ValueError if the account id is
    unknown, the name is unusable, the side differs from the stored one,
    the new parent is unknown, or the account would be moved under
    itself (directly or through its own subtree).
    """
    name = _clean_account_name(data.name)
    _validate_account_class(data.parent_id, data.account_class)
    with session_scope() as session:
        account = session.get(Account, account_id)
        if account is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "accounts", "Account %1 was not found"
                    ),
                    repr(account_id),
                )
            )
        parent = None
        if data.parent_id is not None:
            if data.parent_id == account_id:
                raise ValueError(
                    QCoreApplication.translate(
                        "accounts", "An account cannot be its own parent"
                    )
                )
            parent = session.get(Account, data.parent_id)
            if parent is None:
                raise ValueError(
                    format_placeholders(
                        QCoreApplication.translate(
                            "accounts", "Account %1 was not found"
                        ),
                        repr(data.parent_id),
                    )
                )
            if _walks_up_to(account, data.parent_id):
                raise ValueError(
                    QCoreApplication.translate(
                        "accounts",
                        "An account cannot be moved under one of its own sub-accounts",
                    )
                )
        if data.side != account.side:
            raise ValueError(
                QCoreApplication.translate(
                    "accounts",
                    "An account's side cannot be changed after creation",
                )
            )
        account.name = name
        account.parent = parent
        account.locked = data.locked
        account.is_cash = data.is_cash
        account.account_class = data.account_class


def delete_account(account_id: int) -> None:
    """Delete an unused account: one with no sub-accounts and no entries.

    Deleting a booked or branching account would lose history or orphan
    children, and an account carrying reconciliation records is kept for
    the same reason, so all are refused. Raises ValueError if the
    account id is unknown or the account is still in use.
    """
    with session_scope() as session:
        account = session.get(Account, account_id)
        if account is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "accounts", "Account %1 was not found"
                    ),
                    repr(account_id),
                )
            )
        child_count = session.scalar(
            select(func.count())
            .select_from(Account)
            .where(Account.parent_id == account_id)
        )
        if child_count:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "accounts",
                        "Account %1 still has sub-accounts; delete them first",
                    ),
                    repr(account.name),
                )
            )
        entry_count = session.scalar(
            select(func.count())
            .select_from(Entry)
            .where(Entry.account_id == account_id)
        )
        if entry_count:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "accounts",
                        "Account %1 still holds entries and cannot be deleted",
                    ),
                    repr(account.name),
                )
            )
        rule_count = session.scalar(
            select(func.count())
            .select_from(ImportRule)
            .where(
                (ImportRule.account_id == account_id)
                | (ImportRule.balancing_account_id == account_id)
            )
        )
        if rule_count:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "accounts",
                        "Account %1 is referenced by an import rule and "
                        "cannot be deleted",
                    ),
                    repr(account.name),
                )
            )
        reconciliation_count = session.scalar(
            select(func.count())
            .select_from(Reconciliation)
            .where(Reconciliation.account_id == account_id)
        )
        if reconciliation_count:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "accounts",
                        "Account %1 has reconciliation records and "
                        "cannot be deleted",
                    ),
                    repr(account.name),
                )
            )
        session.delete(account)


def set_account_bank_ids(
    account_id: int, bank_id: str | None, acct_id: str | None
) -> None:
    """Record the bank identifiers a QFX import carried on an account.

    A later import whose identifiers match the recorded pair preselects
    the account in the import dialog. Raises ValueError if the account
    id is unknown.
    """
    with session_scope() as session:
        account = session.get(Account, account_id)
        if account is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "accounts", "Account %1 was not found"
                    ),
                    repr(account_id),
                )
            )
        account.bank_id = bank_id
        account.acct_id = acct_id
