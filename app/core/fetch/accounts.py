from __future__ import annotations

from decimal import Decimal
from typing import NamedTuple

from sqlalchemy import String, cast, column, func, literal, select, table

from app.core.database import session_scope
from app.core.schema import Account
from app.core.types import AccountSide


class AccountRow(NamedTuple):
    """One account plus its entry-derived balance, as fetched for display."""

    id: int
    name: str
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
    zero-padded path of its ancestor ids, and ordering by that path
    yields depth-first order with each parent ahead of its children.
    Balances come from the SQL-side Account.balance hybrid (the sum of
    each account's own entries).
    """
    padded_id = func.substr(literal("0000000000") + cast(Account.id, String), -10)
    base = (
        select(
            Account.id,
            Account.name,
            Account.side,
            Account.parent_id,
            Account.balance,
            padded_id.label("sort_path"),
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
        column("side"),
        column("parent_id"),
        column("balance"),
        column("sort_path", String),
    )
    recursive = (
        select(
            Account.id,
            Account.name,
            Account.side,
            Account.parent_id,
            Account.balance,
            (tree_ref.c.sort_path + "." + padded_id).label("sort_path"),
        )
        .join_from(Account, tree_ref, Account.parent_id == tree_ref.c.id)
    )
    account_tree = base.union_all(recursive).cte("tree", recursive=True)
    stmt = select(
        account_tree.c.id,
        account_tree.c.name,
        account_tree.c.side,
        account_tree.c.parent_id,
        account_tree.c.balance,
    ).order_by(account_tree.c.sort_path)
    with session_scope() as session:
        rows = session.execute(stmt).all()
    return [AccountRow(*row) for row in rows]