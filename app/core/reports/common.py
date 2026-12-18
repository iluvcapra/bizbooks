"""Shared helpers for report data collection.

Every report sums entries over a date window, formats amounts the same
way, and walks the account tree in depth-first order. These helpers keep
that logic in one place so the individual report modules only decide
which accounts belong to which section and how their signs are presented.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.reports.contract import Company, ReportLine
from app.core.reports.profile import CompanyProfile, get_company_profile
from app.core.schema import Account, Entry, Transaction
from app.core.types import AccountClass, AccountSide, Cents


def format_amount(amount: Decimal) -> str:
    """Format an amount with thousands separators and two decimal places."""
    return f"{amount:,.2f}"


def balances_between(
    session: Session,
    start: date | None,
    end: date | None,
    exclude_unbalanced: bool = False,
) -> dict[int, Decimal]:
    """Each account's balance for transactions in the date window.

    The window is inclusive of both bounds; a None bound is unbounded on
    that side. When *exclude_unbalanced* is true, transactions whose
    debits and credits do not cancel are left out. Accounts with no
    qualifying entries are absent from the result; callers treat a
    missing balance as zero.
    """
    stmt = (
        select(Entry.account_id, func.sum(Entry.amount).cast(Cents()))
        .join(Transaction, Entry.transaction_id == Transaction.id)
        .group_by(Entry.account_id)
    )
    if start is not None:
        stmt = stmt.where(Transaction.date >= start)
    if end is not None:
        stmt = stmt.where(Transaction.date <= end)
    if exclude_unbalanced:
        # The balance check rides on its own query: putting
        # Transaction.is_balanced in a query that also selects from
        # entries would collide with auto-correlation.
        unbalanced_ids = session.scalars(
            select(Transaction.id).where(~Transaction.is_balanced)
        ).all()
        if unbalanced_ids:
            stmt = stmt.where(Transaction.id.not_in(unbalanced_ids))
    return {account_id: balance for account_id, balance in session.execute(stmt).all()}


def as_of_balances(
    session: Session, as_of: date, exclude_unbalanced: bool = False
) -> dict[int, Decimal]:
    """Each account's balance as of *as_of* (inclusive)."""
    return balances_between(session, None, as_of, exclude_unbalanced)


def company_envelope() -> Company:
    """The company profile for a report payload.

    A document with no stored profile (e.g. one not created through the
    wizard) falls back to an empty name so the report still renders.
    """
    profile = get_company_profile()
    if profile is None:
        profile = CompanyProfile(name="", fiscal_year_end=date.min)
    return Company(
        name=profile.name,
        fiscal_year_end=profile.fiscal_year_end.isoformat(),
    )


def signed_amount(
    balance: Decimal, side: AccountSide, positive_side: AccountSide
) -> Decimal:
    """Convert a natural-side balance to a positive-side convention.

    A balance is signed relative to the account's natural side. Section
    totals present assets debit-positive and liabilities, equity, and
    income credit-positive, so a contra account (whose side differs from
    its section's positive side) comes out negative.
    """
    return balance if side == positive_side else -balance


# The account classes whose section totals are debit-positive; every other
# class (liabilities, equity, and income) is credit-positive.
_DEBIT_POSITIVE_CLASSES = {
    AccountClass.CURRENT_ASSET,
    AccountClass.FIXED_ASSET,
}


def _positive_side_for(classes: set[AccountClass]) -> AccountSide:
    """The accounting sign a section's total is presented in."""
    if classes and classes <= _DEBIT_POSITIVE_CLASSES:
        return AccountSide.DEBIT
    return AccountSide.CREDIT


def account_children(
    accounts: Sequence[Account],
) -> dict[int | None, list[Account]]:
    """Group accounts by parent id, with siblings sorted by name."""
    children: dict[int | None, list[Account]] = {}
    for account in accounts:
        children.setdefault(account.parent_id, []).append(account)
    for siblings in children.values():
        siblings.sort(key=lambda account: account.name)
    return children


def roots(accounts: Sequence[Account]) -> list[Account]:
    """The root accounts, sorted by name."""
    return sorted(
        (account for account in accounts if account.parent_id is None),
        key=lambda account: account.name,
    )


def walk_account(
    account: Account,
    children_by_parent: dict[int | None, list[Account]],
    depth: int = 0,
) -> Iterator[tuple[Account, int]]:
    """Yield *account* and its descendants depth-first with their depths."""
    yield account, depth
    for child in children_by_parent.get(account.id, []):
        yield from walk_account(child, children_by_parent, depth + 1)


def collect_section(
    accounts: Sequence[Account],
    children_by_parent: dict[int | None, list[Account]],
    balances: dict[int, Decimal],
    classes: set[AccountClass],
) -> tuple[list[ReportLine], Decimal]:
    """Collect the lines and total for roots carrying one of *classes*.

    Each root's branch is walked depth-first, with the root at depth 0.
    Line amounts are each account's balance in its natural balance sign
    (positive on its natural side); the section total is computed in the
    section's accounting sign (assets debit-positive, liabilities, equity,
    and income credit-positive). Roots with no account class are skipped.
    """
    positive_side = _positive_side_for(classes)
    lines: list[ReportLine] = []
    total = Decimal(0)
    for root in roots(accounts):
        if root.account_class not in classes:
            continue
        for account, depth in walk_account(root, children_by_parent):
            balance = balances.get(account.id, Decimal(0))
            total += signed_amount(balance, account.side, positive_side)
            lines.append(
                ReportLine(
                    name=account.name,
                    depth=depth,
                    amount=format_amount(balance),
                )
            )
    return lines, total


def total_for_classes(
    accounts: Sequence[Account],
    children_by_parent: dict[int | None, list[Account]],
    balances: dict[int, Decimal],
    classes: set[AccountClass],
) -> Decimal:
    """The signed total of every account under roots carrying *classes*."""
    positive_side = _positive_side_for(classes)
    total = Decimal(0)
    for root in roots(accounts):
        if root.account_class not in classes:
            continue
        for account, _depth in walk_account(root, children_by_parent):
            balance = balances.get(account.id, Decimal(0))
            total += signed_amount(balance, account.side, positive_side)
    return total
