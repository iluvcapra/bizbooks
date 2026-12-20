"""The general ledger report.

Turns the database into the general ledger payload defined in the data
contract. Every transaction in the inclusive date range appears as a block
of entry lines, oldest first, in the same debit/credit presentation as the
Ledger view: each entry's amount is put on the ledger scale (debits
positive, credits negative) and split into the Debit or Credit column.
The formatting and column totals happen here so the Typst template only
lays out.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.schema import Account, Entry, Transaction
from app.core.types import AccountSide
from app.reports.common import company_envelope, format_amount
from app.reports.contract import (
    GeneralLedgerEntry,
    GeneralLedgerReport,
    GeneralLedgerTotals,
    GeneralLedgerTransaction,
)
from app.reports.registry import Report, register_report

GENERAL_LEDGER: Final = "general_ledger"


@dataclass
class _TransactionGroup:
    """A transaction's entries as they are collected from the query."""

    date: date
    entries: list[GeneralLedgerEntry] = field(default_factory=list)
    ledger_total: Decimal = Decimal(0)
    debits: Decimal = Decimal(0)
    credits: Decimal = Decimal(0)


def _split_amount(amount: Decimal) -> tuple[str | None, str | None]:
    """Split a ledger-scale amount into (debit, credit) display strings.

    Debits show positive, credits their magnitude; a zero amount shows in
    neither column.
    """
    if amount > 0:
        return format_amount(amount), None
    if amount < 0:
        return None, format_amount(-amount)
    return None, None


@register_report
class GeneralLedger(Report[GeneralLedgerReport]):
    """The general ledger: every transaction in a date range."""

    report_type = GENERAL_LEDGER
    name = "General Ledger"
    template_name_keywords = ("general", "ledger")
    uses_date_range = True

    @classmethod
    def collect(
        cls,
        session: Session,
        *,
        as_of: date | None = None,
        start: date | None = None,
        end: date | None = None,
        exclude_unbalanced: bool = False,
    ) -> GeneralLedgerReport:
        """Collect every transaction in the inclusive date range.

        Transactions are listed oldest first, each with its entries in
        entry order. An entry's amount is signed relative to its account's
        natural balance, so credit-side amounts are flipped to the ledger
        scale before the debit/credit split. Unbalanced transactions are
        included unless *exclude_unbalanced* is true. The debit and credit
        totals are computed here so the template only lays out.
        """
        if start is None or end is None:
            raise ValueError("The general ledger needs a date range")

        rows = session.execute(
            select(
                Transaction.id,
                Transaction.date,
                Account.name,
                Account.side,
                Entry.name,
                Entry.memo,
                Entry.amount,
            )
            .join(Transaction, Entry.transaction_id == Transaction.id)
            .join(Account, Entry.account_id == Account.id)
            .where(Transaction.date >= start, Transaction.date <= end)
            .order_by(Transaction.date, Transaction.id, Entry.id)
        ).all()

        grouped: dict[int, _TransactionGroup] = {}
        for (
            transaction_id,
            transaction_date,
            account_name,
            side,
            entry_name,
            memo,
            amount,
        ) in rows:
            group = grouped.get(transaction_id)
            if group is None:
                group = _TransactionGroup(date=transaction_date)
                grouped[transaction_id] = group
            ledger_amount = amount if side == AccountSide.DEBIT else -amount
            debit, credit = _split_amount(ledger_amount)
            group.entries.append(
                GeneralLedgerEntry(
                    account=account_name,
                    name=entry_name or "",
                    memo=memo or "",
                    debit=debit,
                    credit=credit,
                )
            )
            group.ledger_total += ledger_amount
            if ledger_amount > 0:
                group.debits += ledger_amount
            elif ledger_amount < 0:
                group.credits += -ledger_amount

        transactions: list[GeneralLedgerTransaction] = []
        total_debits = Decimal(0)
        total_credits = Decimal(0)
        for group in grouped.values():
            is_balanced = group.ledger_total == Decimal(0)
            if exclude_unbalanced and not is_balanced:
                continue
            transactions.append(
                GeneralLedgerTransaction(
                    date=group.date.isoformat(),
                    is_balanced=is_balanced,
                    entries=group.entries,
                )
            )
            total_debits += group.debits
            total_credits += group.credits

        return GeneralLedgerReport(
            report=cls.report_type,
            company=company_envelope(),
            start=start.isoformat(),
            end=end.isoformat(),
            transactions=transactions,
            totals=GeneralLedgerTotals(
                debits=format_amount(total_debits),
                credits=format_amount(total_credits),
                balanced=total_debits == total_credits,
            ),
        )
