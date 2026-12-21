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
from typing import NamedTuple

from PySide6.QtCore import QCoreApplication

from app.core.types import Amount
from app.i18n import format_placeholders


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


def validate_pattern(pattern: str) -> str | None:
    """Validate a rule's regex pattern; returns an error message or None.

    Rejects patterns that fail to compile, patterns that match everything
    (catch-all), and patterns using negative lookaround (negation).
    """
    if _NEGATION_RE.search(pattern):
        return QCoreApplication.translate(
            "rules",
            "A rule cannot use negative lookahead or lookbehind",
        )
    try:
        compiled = re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        return format_placeholders(
            QCoreApplication.translate(
                "rules", "Invalid regular expression: %1"
            ),
            str(exc),
        )
    if all(compiled.search(sample) for sample in _CATCH_ALL_SAMPLES):
        return QCoreApplication.translate(
            "rules", "A rule pattern cannot match everything"
        )
    return None


def rule_label(
    *,
    name_pattern: str | None,
    memo_pattern: str | None,
    amount_min: Amount | None,
    amount_max: Amount | None,
    account_name: str | None,
    balancing_account_name: str,
) -> str:
    """A generated display name for a rule.

    Built from the rule's conditions and balancing account, e.g.
    ``Name matches 'Rent' -> Rent Expense``. No user-authored name is
    stored, so the label follows the conditions and account names as
    they change.
    """
    parts: list[str] = []
    if name_pattern is not None:
        parts.append(
            format_placeholders(
                QCoreApplication.translate("rules", "Name matches %1"),
                repr(name_pattern),
            )
        )
    if memo_pattern is not None:
        parts.append(
            format_placeholders(
                QCoreApplication.translate("rules", "Memo matches %1"),
                repr(memo_pattern),
            )
        )
    if amount_min is not None and amount_max is not None:
        if amount_min == amount_max:
            parts.append(
                format_placeholders(
                    QCoreApplication.translate("rules", "Amount is %1"),
                    f"{amount_min:,.2f}",
                )
            )
        else:
            parts.append(
                format_placeholders(
                    QCoreApplication.translate(
                        "rules", "Amount between %1 and %2"
                    ),
                    f"{amount_min:,.2f}",
                    f"{amount_max:,.2f}",
                )
            )
    elif amount_min is not None:
        parts.append(
            format_placeholders(
                QCoreApplication.translate("rules", "Amount at least %1"),
                f"{amount_min:,.2f}",
            )
        )
    elif amount_max is not None:
        parts.append(
            format_placeholders(
                QCoreApplication.translate("rules", "Amount at most %1"),
                f"{amount_max:,.2f}",
            )
        )
    if account_name is not None:
        parts.append(
            format_placeholders(
                QCoreApplication.translate("rules", "Source account %1"),
                account_name,
            )
        )
    conditions = ", ".join(parts)
    if not conditions:
        conditions = QCoreApplication.translate("rules", "Any line")
    return format_placeholders(
        QCoreApplication.translate("rules", "%1 → %2"),
        conditions,
        balancing_account_name,
    )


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
