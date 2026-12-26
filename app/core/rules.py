"""Rule matching for imported statement lines.

Rules are evaluated in ascending priority order; the first enabled rule
whose conditions all hold wins. A rule must carry at least one positive
condition: catch-all rules (no conditions, or a pattern that matches
everything) and negation rules (negative lookahead/lookbehind) are
rejected when the rule is saved.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from enum import Enum, auto
from typing import NamedTuple

from app.core.types import Amount


class RuleSpec(NamedTuple):
    """One rule's conditions and action, as plain values."""

    id: int
    enabled: bool
    priority: int
    name_pattern: str | None
    memo_pattern: str | None
    amount_min: Amount | None
    amount_max: Amount | None
    account_id: int | None
    balancing_account_id: int


class RuleTarget(NamedTuple):
    """The imported line fields a rule matches against."""

    id: int
    account_id: int
    amount: Amount
    name: str | None
    memo: str | None


class PatternProblemKind(Enum):
    """Why a rule's regex pattern is unusable."""

    NEGATION = auto()
    INVALID = auto()
    CATCH_ALL = auto()


class PatternProblem(NamedTuple):
    """A rejected pattern: the kind of problem and, for an invalid
    regex, the compiler's detail."""

    kind: PatternProblemKind
    detail: str | None = None


# Sample strings used to detect a pattern that matches everything. A
# pattern matching every one of these is a catch-all in practice.
_CATCH_ALL_SAMPLES = (
    "a",
    "A1",
    "123.45",
    "some longer text with spaces",
    "!@#$%^&*()",
)

# Negative lookahead/lookbehind express "matches unless ..." — a rule by
# negation, which is not allowed.
_NEGATION_RE = re.compile(r"\(\?[!<]")


def validate_pattern(pattern: str) -> PatternProblem | None:
    """Validate a rule's regex pattern; returns the problem or None.

    Rejects patterns that fail to compile, patterns that match everything
    (catch-all), and patterns using negative lookaround (negation).
    """
    if _NEGATION_RE.search(pattern):
        return PatternProblem(PatternProblemKind.NEGATION)
    try:
        compiled = re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        return PatternProblem(PatternProblemKind.INVALID, str(exc))
    if all(compiled.search(sample) for sample in _CATCH_ALL_SAMPLES):
        return PatternProblem(PatternProblemKind.CATCH_ALL)
    return None


def rule_matches(rule: RuleSpec, target: RuleTarget) -> bool:
    """True when every condition *rule* sets holds for *target*."""
    if rule.account_id is not None and rule.account_id != target.account_id:
        return False
    if rule.name_pattern is not None and not re.search(
        rule.name_pattern, target.name or "", re.IGNORECASE
    ):
        return False
    if rule.memo_pattern is not None and not re.search(
        rule.memo_pattern, target.memo or "", re.IGNORECASE
    ):
        return False
    if rule.amount_min is not None and target.amount < rule.amount_min:
        return False
    return not (
        rule.amount_max is not None and target.amount > rule.amount_max
    )


def select_rule(
    rules: Sequence[RuleSpec], target: RuleTarget
) -> RuleSpec | None:
    """The first enabled rule matching *target*, in priority order."""
    for rule in sorted(rules, key=lambda item: (item.priority, item.id)):
        if rule.enabled and rule_matches(rule, target):
            return rule
    return None
