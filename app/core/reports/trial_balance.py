"""Data collection for the trial balance report.

Turns the database into the trial balance payload defined in the data
contract (REPORTS_PLAN.md, "Data contract"). The as-of balances are summed
in SQL; the debit/credit split, the formatting, and the column totals all
happen here, so the Typst template only lays out.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.reports.contract import (
    Company,
    TrialBalanceLine,
    TrialBalanceReport,
    TrialBalanceTotals,
)
from app.core.reports.profile import CompanyProfile, get_company_profile
from app.core.schema import Account, Entry, Transaction
from app.core.types import AccountSide, Cents


def _format_amount(amount: Decimal) -> str:
    """Format an amount with thousands separators and two decimal places."""
    return f"{amount:,.2f}"


def _as_of_balances(
    session: Session, as_of: date, exclude_unbalanced: bool = False
) -> dict[int, Decimal]:
    """Each account's balance as of *as_of*.

    Sums, in SQL, the entries whose transaction is dated on or before
    *as_of*. When *exclude_unbalanced* is true, transactions whose debits
    and credits do not cancel are left out. Accounts with no qualifying
    entries are absent from the result; callers treat a missing balance
    as zero.
    """
    stmt = (
        select(Entry.account_id, func.sum(Entry.amount).cast(Cents()))
        .join(Transaction, Entry.transaction_id == Transaction.id)
        .where(Transaction.date <= as_of)
        .group_by(Entry.account_id)
    )
    if exclude_unbalanced:
        # The balance check rides on its own query: putting
        # Transaction.is_balanced in a query that also selects from
        # entries would collide with auto-correlation.
        unbalanced_ids = session.scalars(
            select(Transaction.id).where(~Transaction.is_balanced)
        ).all()
        if unbalanced_ids:
            stmt = stmt.where(Transaction.id.not_in(unbalanced_ids))
    return {
        account_id: balance
        for account_id, balance in session.execute(stmt).all()
    }


def _company_envelope() -> Company:
    """The company profile for the payload.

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


def collect_trial_balance(
    session: Session, as_of: date, exclude_unbalanced: bool = False
) -> TrialBalanceReport:
    """Collect the trial balance as of *as_of*.

    Every account appears as a line in depth-first chart order, carrying its
    own balance as of the date — balances are not rolled up into parents, so
    branch accounts usually show zero. Each balance is placed in the debit or
    credit column by its direction: a positive balance on a DEBIT-side account
    and a negative balance on a CREDIT-side account are both debit balances,
    and vice versa. A zero balance leaves both columns empty. The column
    totals are computed here so the template only lays out. When
    *exclude_unbalanced* is true, transactions that do not balance are left
    out of the balances.
    """
    balances = _as_of_balances(session, as_of, exclude_unbalanced)

    accounts = session.execute(select(Account)).scalars().all()
    children_by_parent: dict[int | None, list[Account]] = {}
    for account in accounts:
        children_by_parent.setdefault(account.parent_id, []).append(account)

    lines: list[TrialBalanceLine] = []
    total_debits = Decimal(0)
    total_credits = Decimal(0)

    def walk(parent_id: int | None, depth: int) -> None:
        nonlocal total_debits, total_credits
        for account in sorted(
            children_by_parent.get(parent_id, []), key=lambda a: a.name
        ):
            balance = balances.get(account.id, Decimal(0))
            debit: str | None = None
            credit: str | None = None
            if balance != 0:
                if account.side == AccountSide.DEBIT:
                    if balance > 0:
                        debit = _format_amount(balance)
                        total_debits += balance
                    else:
                        credit = _format_amount(-balance)
                        total_credits += -balance
                else:
                    if balance > 0:
                        credit = _format_amount(balance)
                        total_credits += balance
                    else:
                        debit = _format_amount(-balance)
                        total_debits += -balance
            lines.append(
                TrialBalanceLine(
                    name=account.name,
                    depth=depth,
                    side=account.side.name,
                    debit=debit,
                    credit=credit,
                )
            )
            walk(account.id, depth + 1)

    walk(None, 0)

    return TrialBalanceReport(
        report="trial_balance",
        company=_company_envelope(),
        as_of=as_of.isoformat(),
        lines=lines,
        totals=TrialBalanceTotals(
            debits=_format_amount(total_debits),
            credits=_format_amount(total_credits),
            balanced=total_debits == total_credits,
        ),
    )