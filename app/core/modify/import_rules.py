"""Write operations for import rules and rule-based balancing."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from enum import Enum, auto
from typing import NamedTuple

from sqlalchemy import func, select

from app.core.database import session_scope
from app.core.errors import CoreError, ErrorCode
from app.core.fetch.import_rules import (
    ImportRuleRow,
    RuleCandidateRow,
    fetch_import_rules,
    fetch_rule_candidates,
)
from app.core.modify.matching import balance_import
from app.core.rules import (
    PatternProblem,
    PatternProblemKind,
    RuleSpec,
    RuleTarget,
    select_rule,
    validate_pattern,
)
from app.core.schema import Account, ImportRule
from app.core.types import Amount


class ImportRuleData(NamedTuple):
    """One rule's fields as plain values, for creation or update."""

    enabled: bool
    name_pattern: str | None
    memo_pattern: str | None
    amount_min: Amount | None
    amount_max: Amount | None
    account_id: int | None
    balancing_account_id: int


class RuleBlockReason(Enum):
    """Why a rule proposal cannot be applied as-is."""

    ZERO_LINE = auto()
    SOURCE_LOCKED = auto()
    BALANCING_LOCKED = auto()
    SAME_ACCOUNT = auto()


class RuleProposal(NamedTuple):
    """One imported line a rule proposes to book and balance."""

    import_id: int
    date: date
    amount: Amount
    name: str | None
    memo: str | None
    reference: str | None

    source_account_id: int
    source_account_name: str
    source_locked: bool

    rule_id: int

    balancing_account_id: int
    balancing_account_name: str
    balancing_locked: bool

    # None when the proposal can be applied as-is; otherwise why the row
    # is blocked.
    blocked_reason: RuleBlockReason | None
    # True when picking a different balancing account can clear the block.
    account_fixable: bool


class RuleDecision(NamedTuple):
    """The user's decision for one proposal; None rejects it."""

    import_id: int
    balancing_account_id: int | None


class RuleFailure(NamedTuple):
    """One decision that could not be applied."""

    import_id: int
    error: CoreError


class RuleApplicationResult(NamedTuple):
    """What applying a batch of rule decisions did."""

    applied: int
    left_unmatched: int
    failed: list[RuleFailure]


def _clean_pattern(pattern: str | None) -> str | None:
    """Strip a pattern; blank becomes None (no constraint)."""
    if pattern is None:
        return None
    cleaned = pattern.strip()
    return cleaned or None


def _pattern_error(problem: PatternProblem) -> CoreError:
    """The CoreError for a rejected rule pattern."""
    match problem.kind:
        case PatternProblemKind.NEGATION:
            return CoreError(ErrorCode.RULE_PATTERN_NEGATION)
        case PatternProblemKind.INVALID:
            return CoreError(ErrorCode.RULE_PATTERN_INVALID, problem.detail)
        case PatternProblemKind.CATCH_ALL:
            return CoreError(ErrorCode.RULE_PATTERN_CATCH_ALL)


def _validate_rule_data(
    session, data: ImportRuleData
) -> tuple[str | None, str | None]:
    """Validate *data*; returns the cleaned (name, memo) patterns.

    Raises CoreError if a pattern is invalid, the rule has no positive
    condition, the amount bounds are reversed, or an account is missing,
    locked, or the same as the source account.
    """
    name_pattern = _clean_pattern(data.name_pattern)
    memo_pattern = _clean_pattern(data.memo_pattern)
    if name_pattern is not None:
        problem = validate_pattern(name_pattern)
        if problem is not None:
            raise _pattern_error(problem)
    if memo_pattern is not None:
        problem = validate_pattern(memo_pattern)
        if problem is not None:
            raise _pattern_error(problem)
    if (
        name_pattern is None
        and memo_pattern is None
        and data.amount_min is None
        and data.amount_max is None
        and data.account_id is None
    ):
        raise CoreError(ErrorCode.RULE_NEEDS_CONDITION)
    if (
        data.amount_min is not None
        and data.amount_max is not None
        and data.amount_min > data.amount_max
    ):
        raise CoreError(ErrorCode.RULE_AMOUNT_BOUNDS_REVERSED)
    balancing = session.get(Account, data.balancing_account_id)
    if balancing is None:
        raise CoreError(
            ErrorCode.ACCOUNT_NOT_FOUND, data.balancing_account_id
        )
    if balancing.locked:
        raise CoreError(
            ErrorCode.ACCOUNT_LOCKED_FOR_NEW_ENTRIES, balancing.name
        )
    if data.account_id is not None:
        source = session.get(Account, data.account_id)
        if source is None:
            raise CoreError(ErrorCode.ACCOUNT_NOT_FOUND, data.account_id)
        if data.account_id == data.balancing_account_id:
            raise CoreError(ErrorCode.RULE_BALANCING_IS_SOURCE)
    return name_pattern, memo_pattern


def create_import_rule(data: ImportRuleData) -> int:
    """Persist a new rule at the end of the priority order; returns its id.

    Raises ValueError if the rule is invalid (see _validate_rule_data).
    """
    with session_scope() as session:
        name_pattern, memo_pattern = _validate_rule_data(session, data)
        max_priority = session.scalar(select(func.max(ImportRule.priority)))
        rule = ImportRule(
            enabled=data.enabled,
            priority=(max_priority + 1) if max_priority is not None else 0,
            name_pattern=name_pattern,
            memo_pattern=memo_pattern,
            amount_min=data.amount_min,
            amount_max=data.amount_max,
            account_id=data.account_id,
            balancing_account_id=data.balancing_account_id,
        )
        session.add(rule)
        session.flush()
        return rule.id


def update_import_rule(rule_id: int, data: ImportRuleData) -> None:
    """Rewrite an existing rule's fields, preserving its priority.

    Raises ValueError if the rule id is unknown or the data is invalid.
    """
    with session_scope() as session:
        rule = session.get(ImportRule, rule_id)
        if rule is None:
            raise CoreError(ErrorCode.IMPORT_RULE_NOT_FOUND, rule_id)
        name_pattern, memo_pattern = _validate_rule_data(session, data)
        rule.enabled = data.enabled
        rule.name_pattern = name_pattern
        rule.memo_pattern = memo_pattern
        rule.amount_min = data.amount_min
        rule.amount_max = data.amount_max
        rule.account_id = data.account_id
        rule.balancing_account_id = data.balancing_account_id


def delete_import_rule(rule_id: int) -> None:
    """Delete a rule. Raises ValueError if the id is unknown."""
    with session_scope() as session:
        rule = session.get(ImportRule, rule_id)
        if rule is None:
            raise CoreError(ErrorCode.IMPORT_RULE_NOT_FOUND, rule_id)
        session.delete(rule)


def reorder_import_rules(rule_ids: Sequence[int]) -> None:
    """Assign priorities 0..n-1 in the given order.

    *rule_ids* must list every rule exactly once. Raises ValueError
    otherwise.
    """
    with session_scope() as session:
        rules = {rule.id: rule for rule in session.scalars(select(ImportRule))}
        if set(rule_ids) != set(rules) or len(rule_ids) != len(rules):
            raise CoreError(ErrorCode.RULE_ORDER_INCOMPLETE)
        for priority, rule_id in enumerate(rule_ids):
            rules[rule_id].priority = priority


def _blocked_reason(
    candidate: RuleCandidateRow, rule: ImportRuleRow
) -> tuple[RuleBlockReason | None, bool]:
    """Why *candidate* cannot be booked against *rule*'s account, if at all.

    Returns (reason, account_fixable): a reason of None means the
    proposal is ready; account_fixable is True when choosing another
    balancing account can clear the block.
    """
    if candidate.amount == 0:
        return RuleBlockReason.ZERO_LINE, False
    if candidate.account_locked:
        return RuleBlockReason.SOURCE_LOCKED, False
    if rule.balancing_locked:
        return RuleBlockReason.BALANCING_LOCKED, True
    if rule.balancing_account_id == candidate.account_id:
        return RuleBlockReason.SAME_ACCOUNT, True
    return None, False


def preview_import_rules(
    import_run_id: int | None = None,
    record_ids: Sequence[int] | None = None,
) -> list[RuleProposal]:
    """The proposals rules make for eligible imported lines.

    Read-only: nothing is booked. Each eligible line (UNMATCHED and not
    previously booked) is matched against the enabled rules in priority
    order; the first match yields a proposal, with a blocked reason when
    it cannot be applied as-is.
    """
    rule_rows = [row for row in fetch_import_rules() if row.enabled]
    specs = [
        RuleSpec(
            id=row.id,
            enabled=row.enabled,
            priority=row.priority,
            name_pattern=row.name_pattern,
            memo_pattern=row.memo_pattern,
            amount_min=row.amount_min,
            amount_max=row.amount_max,
            account_id=row.account_id,
            balancing_account_id=row.balancing_account_id,
        )
        for row in rule_rows
    ]
    rules_by_id = {row.id: row for row in rule_rows}
    candidates = fetch_rule_candidates(
        import_run_id=import_run_id, record_ids=record_ids
    )
    proposals: list[RuleProposal] = []
    for candidate in candidates:
        target = RuleTarget(
            id=candidate.id,
            account_id=candidate.account_id,
            amount=candidate.amount,
            name=candidate.name,
            memo=candidate.memo,
        )
        rule = select_rule(specs, target)
        if rule is None:
            continue
        row = rules_by_id[rule.id]
        blocked_reason, account_fixable = _blocked_reason(candidate, row)
        proposals.append(
            RuleProposal(
                import_id=candidate.id,
                date=candidate.date,
                amount=candidate.amount,
                name=candidate.name,
                memo=candidate.memo,
                reference=candidate.reference,
                source_account_id=candidate.account_id,
                source_account_name=candidate.account_name,
                source_locked=candidate.account_locked,
                rule_id=row.id,
                balancing_account_id=row.balancing_account_id,
                balancing_account_name=row.balancing_account_name,
                balancing_locked=row.balancing_locked,
                blocked_reason=blocked_reason,
                account_fixable=account_fixable,
            )
        )
    return proposals


def apply_rule_decisions(
    decisions: Sequence[RuleDecision],
) -> RuleApplicationResult:
    """Apply the user's decisions, one line at a time.

    A decision with a balancing account books and balances that line;
    a None account rejects it and leaves the record UNMATCHED. Each
    line is applied independently, so one failure does not roll back
    the others.
    """
    applied = 0
    left_unmatched = 0
    failed: list[RuleFailure] = []
    for decision in decisions:
        if decision.balancing_account_id is None:
            left_unmatched += 1
            continue
        try:
            balance_import(decision.import_id, decision.balancing_account_id)
        except CoreError as exc:
            failed.append(RuleFailure(decision.import_id, exc))
        else:
            applied += 1
    return RuleApplicationResult(
        applied=applied,
        left_unmatched=left_unmatched,
        failed=failed,
    )


def apply_import_rules(
    import_run_id: int | None = None,
    record_ids: Sequence[int] | None = None,
) -> RuleApplicationResult:
    """Accept every non-blocked proposal; a headless convenience wrapper."""
    proposals = preview_import_rules(import_run_id, record_ids)
    decisions = [
        RuleDecision(proposal.import_id, proposal.balancing_account_id)
        for proposal in proposals
        if proposal.blocked_reason is None
    ]
    blocked = sum(
        1 for proposal in proposals if proposal.blocked_reason is not None
    )
    result = apply_rule_decisions(decisions)
    return RuleApplicationResult(
        applied=result.applied,
        left_unmatched=result.left_unmatched + blocked,
        failed=result.failed,
    )
