from __future__ import annotations

from typing import NamedTuple

from sqlalchemy import String, column, select, table

from app.core.database import session_scope
from app.core.mutate import AccountData
from app.core.schema import Account, Entry
from app.core.types import AccountSide, Amount


class AccountRow(NamedTuple):
    """One account as fetched for display: name, full name path, and balance."""

    id: int
    name: str
    full_name: str
    side: AccountSide
    parent_id: int | None
    balance: Amount


def fetch_accounts() -> list[tuple[int, str]]:
    """All accounts in chart order (depth-first), indented by depth."""
    with session_scope() as session:
        rows = session.execute(
            select(Account.id, Account.name, Account.parent_id)
        ).all()

    by_parent: dict[int | None, list[tuple[int, str, int | None]]] = {}
    for account_id, name, parent_id in rows:
        by_parent.setdefault(parent_id, []).append((account_id, name, parent_id))

    ordered: list[tuple[int, str]] = []

    def walk(parent_id: int | None, depth: int) -> None:
        siblings = sorted(by_parent.get(parent_id, []), key=lambda item: item[1])
        for account_id, name, _ in siblings:
            ordered.append((account_id, "  " * depth + name))
            walk(account_id, depth + 1)

    walk(None, 0)
    return ordered


def _account_tree_cte():
    """Recursive CTE over the account hierarchy, one row per account.

    Every row carries a colon-delimited path of its ancestor names as its
    ``full_name``. The schema forbids colons in account names, so the
    paths are unambiguous.
    """
    base = (
        select(
            Account.id,
            Account.name,
            Account.name.label("full_name"),
            Account.side,
            Account.parent_id,
            Account.balance,
        )
        .where(Account.parent_id.is_(None))
    )
    # The recursive branch references the CTE through a plain table — a
    # bare name in the SQL text. A second CTE object with the same name
    # would collide at compile time.
    tree_ref = table(
        "tree",
        column("id"),
        column("name"),
        column("full_name", String),
        column("side"),
        column("parent_id"),
        column("balance"),
    )
    recursive = (
        select(
            Account.id,
            Account.name,
            (tree_ref.c.full_name + ":" + Account.name).label("full_name"),
            Account.side,
            Account.parent_id,
            Account.balance,
        )
        .join_from(Account, tree_ref, Account.parent_id == tree_ref.c.id)
    )
    return base.union_all(recursive).cte("tree", recursive=True)


def fetch_account(account_id: int) -> AccountData | None:
    """One account's fields as plain values, or None if the id is unknown.

    Unlike AccountRow, which carries only the fields the tree shows,
    this returns exactly what the account editor needs to prefill from.
    """
    with session_scope() as session:
        account = session.get(Account, account_id)
        if account is None:
            return None
        return AccountData(
            name=account.name,
            side=account.side,
            parent_id=account.parent_id,
            locked=account.locked,
            account_class=account.account_class,
        )


def fetch_deletable_account_ids() -> set[int]:
    """The ids of accounts that delete_account would accept.

    An account is deletable only when unused: no sub-accounts and no
    entries. The set mirrors delete_account's guards, so the UI can
    disable the delete action up front.
    """
    with session_scope() as session:
        all_ids = set(session.scalars(select(Account.id)))
        # Every non-null parent_id names an account that still branches.
        branching = set(
            session.scalars(
                select(Account.parent_id).where(Account.parent_id.is_not(None))
            )
        )
        booked = set(session.scalars(select(Entry.account_id).distinct()))
    return all_ids - branching - booked


def fetch_account_by_bank_ids(
    bank_id: str | None, acct_id: str | None
) -> int | None:
    """The id of the account carrying these bank identifiers, if any.

    Only the identifiers the file actually carries are matched; an
    account must hold both bank_id and acct_id to be a candidate. A
    file carrying neither identifier matches nothing. The lowest id wins
    when several accounts match.
    """
    if bank_id is None and acct_id is None:
        return None
    stmt = select(Account.id).where(
        Account.bank_id.is_not(None), Account.acct_id.is_not(None)
    )
    if bank_id is not None:
        stmt = stmt.where(Account.bank_id == bank_id)
    if acct_id is not None:
        stmt = stmt.where(Account.acct_id == acct_id)
    with session_scope() as session:
        return session.scalars(stmt.order_by(Account.id).limit(1)).first()


def fetch_locked_account_ids() -> set[int]:
    """The ids of the locked accounts.

    Locked accounts refuse new transactions, so the pickers that book
    against an account disable them; the set mirrors the guards the
    booking paths enforce.
    """
    with session_scope() as session:
        return set(
            session.scalars(select(Account.id).where(Account.locked.is_(True)))
        )


def fetch_account_full_names() -> dict[int, str]:
    """Map of each account's id to its colon-delimited full name path."""
    account_tree = _account_tree_cte()
    stmt = select(account_tree.c.id, account_tree.c.full_name)
    with session_scope() as session:
        rows = session.execute(stmt).all()
    return {account_id: full_name for account_id, full_name in rows}


def fetch_account_sides() -> dict[int, AccountSide]:
    """Map of each account's id to its natural-balance side."""
    with session_scope() as session:
        rows = session.execute(select(Account.id, Account.side)).all()
    return {account_id: side for account_id, side in rows}


def fetch_account_rows() -> list[AccountRow]:
    """All accounts with their current balances, in depth-first order.

    Ordering by the CTE's ``full_name`` path yields depth-first order
    with each parent ahead of its children and siblings in name order.
    Balances come from the SQL-side Account.balance hybrid (the sum of
    each account's own entries).
    """
    account_tree = _account_tree_cte()
    stmt = select(
        account_tree.c.id,
        account_tree.c.name,
        account_tree.c.full_name,
        account_tree.c.side,
        account_tree.c.parent_id,
        account_tree.c.balance,
    ).order_by(account_tree.c.full_name)
    with session_scope() as session:
        rows = session.execute(stmt).all()
    return [AccountRow(*row) for row in rows]