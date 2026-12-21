"""Read-only queries that back the import-rule UI."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import aliased

from app.core.database import session_scope
from app.core.schema import Account, ImportedTransaction, ImportRule
from app.core.types import LOCK_SYMBOL, Amount, ImportStatus
from app.ingest.rules import rule_label


class ImportRuleRow(NamedTuple):
    """One import rule as fetched for display or evaluation."""

    id: int
    enabled: bool
    priority: int
    name_pattern: str | None
    memo_pattern: str | None
    amount_min: Amount | None
    amount_max: Amount | None
    account_id: int | None
    account_name: str | None
    balancing_account_id: int
    balancing_account_name: str
    balancing_locked: bool

    @property
    def label(self) -> str:
        """The rule's generated display name."""
        balancing = self.balancing_account_name
        if self.balancing_locked:
            balancing = f"{balancing} {LOCK_SYMBOL}"
        return rule_label(
            name_pattern=self.name_pattern,
            memo_pattern=self.memo_pattern,
            amount_min=self.amount_min,
            amount_max=self.amount_max,
            account_name=self.account_name,
            balancing_account_name=balancing,
        )


class RuleCandidateRow(NamedTuple):
    """One UNMATCHED imported line a rule may apply to."""

    id: int
    date: date
    amount: Amount
    name: str | None
    memo: str | None
    reference: str | None
    account_id: int
    account_name: str
    account_locked: bool


def _rule_row(
    rule: ImportRule,
    account_name: str | None,
    balancing_account_name: str,
    balancing_locked: bool,
) -> ImportRuleRow:
    return ImportRuleRow(
        id=rule.id,
        enabled=rule.enabled,
        priority=rule.priority,
        name_pattern=rule.name_pattern,
        memo_pattern=rule.memo_pattern,
        amount_min=rule.amount_min,
        amount_max=rule.amount_max,
        account_id=rule.account_id,
        account_name=account_name,
        balancing_account_id=rule.balancing_account_id,
        balancing_account_name=balancing_account_name,
        balancing_locked=balancing_locked,
    )


def _rule_select():
    """The rule query with both account joins, in evaluation order."""
    source_account = aliased(Account)
    balancing_account = aliased(Account)
    return (
        select(
            ImportRule,
            source_account.name,
            balancing_account.name,
            balancing_account.locked,
        )
        .outerjoin(source_account, ImportRule.account_id == source_account.id)
        .join(
            balancing_account,
            ImportRule.balancing_account_id == balancing_account.id,
        )
        .order_by(ImportRule.priority, ImportRule.id)
    )


def fetch_import_rules() -> list[ImportRuleRow]:
    """All import rules in evaluation order (priority, then id)."""
    with session_scope() as session:
        rows = session.execute(_rule_select()).all()
    return [
        _rule_row(rule, account_name, balancing_name, balancing_locked)
        for rule, account_name, balancing_name, balancing_locked in rows
    ]


def fetch_import_rule(rule_id: int) -> ImportRuleRow | None:
    """One import rule, or None if the id is unknown."""
    with session_scope() as session:
        row = session.execute(
            _rule_select().where(ImportRule.id == rule_id)
        ).one_or_none()
    if row is None:
        return None
    rule, account_name, balancing_name, balancing_locked = row
    return _rule_row(rule, account_name, balancing_name, balancing_locked)


def fetch_rule_candidates(
    import_run_id: int | None = None,
    record_ids: Sequence[int] | None = None,
) -> list[RuleCandidateRow]:
    """UNMATCHED imported lines that rules may apply to.

    Only lines with no counterpart and not previously booked qualify:
    a tentative match already has a suggested entry, and a line booked
    then unmatched is left for the user rather than re-booked by a rule.
    *import_run_id* narrows to one import run; *record_ids* narrows to
    the listed records. Ordered by date, then id.
    """
    stmt = (
        select(
            ImportedTransaction.id,
            ImportedTransaction.date,
            ImportedTransaction.amount,
            ImportedTransaction.name,
            ImportedTransaction.memo,
            ImportedTransaction.reference,
            ImportedTransaction.account_id,
            Account.name,
            Account.locked,
        )
        .join(Account, ImportedTransaction.account_id == Account.id)
        .where(
            ImportedTransaction.status == ImportStatus.UNMATCHED,
            ImportedTransaction.booked_entry.is_(False),
        )
        .order_by(ImportedTransaction.date, ImportedTransaction.id)
    )
    if import_run_id is not None:
        stmt = stmt.where(ImportedTransaction.import_id == import_run_id)
    if record_ids is not None:
        stmt = stmt.where(ImportedTransaction.id.in_(list(record_ids)))
    with session_scope() as session:
        rows = session.execute(stmt).all()
    return [
        RuleCandidateRow(
            id=record_id,
            date=txn_date,
            amount=amount,
            name=name,
            memo=memo,
            reference=reference,
            account_id=account_id,
            account_name=account_name,
            account_locked=account_locked,
        )
        for (
            record_id,
            txn_date,
            amount,
            name,
            memo,
            reference,
            account_id,
            account_name,
            account_locked,
        ) in rows
    ]
