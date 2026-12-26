from __future__ import annotations

from typing import NamedTuple

from sqlalchemy import String, column, select, table

from app.core.database import session_scope
from app.core.modify.accounts import AccountData
from app.core.schema import Account, Entry, ImportRule, Reconciliation
from app.core.types import LOCK_SYMBOL, AccountSide, Amount


class AccountRow(NamedTuple):
    """One account as fetched for display or lookup.

    ``balance`` is populated by fetch_account_rows and left None by
    lighter lookups that do not compute the entry-sum aggregate.
    """

    id: int
    name: str
    full_name: str
    side: AccountSide
    parent_id: int | None
    balance: Amount | None = None
    locked: bool = False
    is_cash: bool = False


class AccountMenuItem(NamedTuple):
    """One account as a picker entry: display name, lock state, cash flag."""

    id: int
    indented_display_name: str
    locked: bool
    is_cash: bool = False

    @property
    def label(self) -> str:
        """The picker label, marked when the account refuses new transactions."""
        return (
            f"{self.indented_display_name} {LOCK_SYMBOL}"
            if self.locked
            else self.indented_display_name
        )


def fetch_accounts() -> list[AccountMenuItem]:
    """All accounts in chart order (depth-first), indented by depth.

    Rides the same recursive CTE as fetch_account_rows, so the combo and
    menu orderings match the chart tree. Indentation depth is the count
    of colons in the full name path: account names may hold no colon
    (the schema rejects one), so every colon is a path separator. Each
    option carries the account's lock state and cash flag, so the
    pickers that disable locked accounts or filter to cash accounts need
    no second query.
    """
    account_tree = _account_tree_cte()
    stmt = select(
        account_tree.c.id,
        account_tree.c.name,
        account_tree.c.full_name,
        account_tree.c.locked,
        account_tree.c.is_cash,
    ).order_by(account_tree.c.full_name)
    with session_scope() as session:
        rows = session.execute(stmt).all()
    return [
        AccountMenuItem(
            account_id, "  " * full_name.count(":") + name, locked, is_cash
        )
        for account_id, name, full_name, locked, is_cash in rows
    ]


def _account_tree_cte():
    """Recursive CTE over the account hierarchy, one row per account.

    Every row carries a colon-delimited path of its ancestor names as its
    ``full_name``. The schema forbids colons in account names, so the
    paths are unambiguous.
    """
    base = select(
        Account.id,
        Account.name,
        Account.name.label("full_name"),
        Account.side,
        Account.parent_id,
        Account.balance,
        Account.locked,
        Account.is_cash,
    ).where(Account.parent_id.is_(None))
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
        column("locked"),
        column("is_cash"),
    )
    recursive = select(
        Account.id,
        Account.name,
        (tree_ref.c.full_name + ":" + Account.name).label("full_name"),
        Account.side,
        Account.parent_id,
        Account.balance,
        Account.locked,
        Account.is_cash,
    ).join_from(Account, tree_ref, Account.parent_id == tree_ref.c.id)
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
            is_cash=account.is_cash,
            account_class=account.account_class,
        )


def fetch_deletable_account_ids() -> set[int]:
    """The ids of accounts that delete_account would accept.

    An account is deletable only when unused: no sub-accounts, no
    entries, no import rules, and no reconciliation records. The set
    mirrors delete_account's guards, so the UI can disable the delete
    action up front.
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
        # Accounts referenced by an import rule cannot be deleted either.
        rule_accounts = set(
            session.scalars(
                select(ImportRule.account_id).where(
                    ImportRule.account_id.is_not(None)
                )
            )
        ) | set(session.scalars(select(ImportRule.balancing_account_id)))
        reconciled_accounts = set(
            session.scalars(select(Reconciliation.account_id))
        )
        return all_ids - (
            branching | booked | rule_accounts | reconciled_accounts
        )


def fetch_account_subtree_ids(root_id: int) -> set[int]:
    """The ids of *root_id* and every account beneath it.

    Returns an empty set when *root_id* names no account. Used by the
    receipt dialog to offer the designated accounts payable account and
    its children.
    """
    with session_scope() as session:
        rows = session.execute(select(Account.id, Account.parent_id)).all()
    children: dict[int | None, list[int]] = {}
    for account_id, parent_id in rows:
        children.setdefault(parent_id, []).append(account_id)
    if root_id not in {account_id for account_id, _ in rows}:
        return set()
    result: set[int] = set()
    stack = [root_id]
    while stack:
        current = stack.pop()
        if current in result:
            continue
        result.add(current)
        stack.extend(children.get(current, []))
    return result


def fetch_account_by_bank_ids(bank_id: str | None, acct_id: str | None) -> int | None:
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


def fetch_account_lookup() -> dict[int, AccountRow]:
    """Map of each account's id to its row, with balance left None.

    One light query over the account tree serves the views that need an
    account's full name path (entry and transaction tooltips) together
    with its side (the split dialog's column choice), lock state, and
    cash flag, so they no longer each run their own traversal. The
    balance aggregate is deliberately not selected.
    """
    account_tree = _account_tree_cte()
    stmt = select(
        account_tree.c.id,
        account_tree.c.name,
        account_tree.c.full_name,
        account_tree.c.side,
        account_tree.c.parent_id,
        account_tree.c.locked,
        account_tree.c.is_cash,
    )
    with session_scope() as session:
        rows = session.execute(stmt).all()
    return {
        account_id: AccountRow(
            id=account_id,
            name=name,
            full_name=full_name,
            side=side,
            parent_id=parent_id,
            locked=locked,
            is_cash=is_cash,
        )
        for account_id, name, full_name, side, parent_id, locked, is_cash
        in rows
    }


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
        account_tree.c.locked,
        account_tree.c.is_cash,
    ).order_by(account_tree.c.full_name)
    with session_scope() as session:
        rows = session.execute(stmt).all()
    return [AccountRow(*row) for row in rows]
