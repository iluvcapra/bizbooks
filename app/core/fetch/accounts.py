from __future__ import annotations

from decimal import Decimal
from typing import NamedTuple

from sqlalchemy import String, column, select, table

from app.core.database import session_scope
from app.core.schema import Account
from app.core.types import AccountSide


class AccountRow(NamedTuple):
    """One account as fetched for display: name, full name path, and balance."""

    id: int
    name: str
    full_name: str
    side: AccountSide
    parent_id: int | None
    balance: Decimal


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


def fetch_account_rows() -> list[AccountRow]:
    """All accounts with their current balances, in depth-first order.

    The hierarchy traversal lives in a recursive CTE: every row carries a
    colon-delimited path of its ancestor names as its ``full_name``, and
    ordering by that path yields depth-first order with each parent ahead
    of its children and siblings in name order. The schema forbids colons
    in account names, so the paths are unambiguous. Balances come from
    the SQL-side Account.balance hybrid (the sum of each account's own
    entries).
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
    account_tree = base.union_all(recursive).cte("tree", recursive=True)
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