"""The trial balance report.

Turns the database into the trial balance payload defined in the data
contract (REPORTS_PLAN.md, "Data contract"). The as-of balances are summed
in SQL; the debit/credit split, the formatting, and the column totals all
happen here, so the Typst template only lays out.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.schema import Account
from app.core.types import AccountSide
from app.reports.common import (
    account_children,
    as_of_balances,
    company_envelope,
    format_amount,
)
from app.reports.contract import (
    TrialBalanceLine,
    TrialBalanceReport,
    TrialBalanceTotals,
)
from app.reports.registry import Report, register_report

TRIAL_BALANCE: Final = "trial_balance"


@register_report
class TrialBalance(Report[TrialBalanceReport]):
    """The trial balance: every account's balance as of a date."""

    report_type = TRIAL_BALANCE
    name = "Trial Balance"
    template_name_keywords = ("trial",)

    @classmethod
    def collect(
        cls,
        session: Session,
        *,
        as_of: date | None = None,
        start: date | None = None,
        end: date | None = None,
        exclude_unbalanced: bool = False,
    ) -> TrialBalanceReport:
        """Collect the trial balance as of *as_of*.

        Every account appears as a line in depth-first chart order, carrying
        its own balance as of the date — balances are not rolled up into
        parents, so branch accounts usually show zero. Each balance is placed
        in the debit or credit column by its direction: a positive balance on
        a DEBIT-side account and a negative balance on a CREDIT-side account
        are both debit balances, and vice versa. A zero balance leaves both
        columns empty. The column totals are computed here so the template
        only lays out. When *exclude_unbalanced* is true, transactions that do
        not balance are left out of the balances.
        """
        if as_of is None:
            raise ValueError("The trial balance needs an as-of date")
        balances = as_of_balances(session, as_of, exclude_unbalanced)

        accounts = session.execute(select(Account)).scalars().all()
        children_by_parent = account_children(accounts)

        lines: list[TrialBalanceLine] = []
        total_debits = Decimal(0)
        total_credits = Decimal(0)

        def walk(parent_id: int | None, depth: int) -> None:
            nonlocal total_debits, total_credits
            for account in children_by_parent.get(parent_id, []):
                balance = balances.get(account.id, Decimal(0))
                debit: str | None = None
                credit: str | None = None
                if balance != 0:
                    if account.side == AccountSide.DEBIT:
                        if balance > 0:
                            debit = format_amount(balance)
                            total_debits += balance
                        else:
                            credit = format_amount(-balance)
                            total_credits += -balance
                    else:
                        if balance > 0:
                            credit = format_amount(balance)
                            total_credits += balance
                        else:
                            debit = format_amount(-balance)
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
            report=cls.report_type,
            company=company_envelope(),
            as_of=as_of.isoformat(),
            lines=lines,
            totals=TrialBalanceTotals(
                debits=format_amount(total_debits),
                credits=format_amount(total_credits),
                balanced=total_debits == total_credits,
            ),
        )
