"""Localized text for import rules and their proposals.

The core layer returns symbolic rule data; this module renders the
user-facing labels, blocked reasons, and pattern problems.
"""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from app.core.fetch.import_rules import ImportRuleRow
from app.core.modify.import_rules import RuleBlockReason
from app.core.rules import PatternProblem, PatternProblemKind
from app.core.types import LOCK_SYMBOL, Amount
from app.i18n import format_placeholders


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


def rule_row_label(row: ImportRuleRow) -> str:
    """The generated display label for a fetched rule row."""
    balancing = row.balancing_account_name
    if row.balancing_locked:
        balancing = f"{balancing} {LOCK_SYMBOL}"
    return rule_label(
        name_pattern=row.name_pattern,
        memo_pattern=row.memo_pattern,
        amount_min=row.amount_min,
        amount_max=row.amount_max,
        account_name=row.account_name,
        balancing_account_name=balancing,
    )


def pattern_problem_text(problem: PatternProblem) -> str:
    """Localized text for a rejected rule pattern."""
    match problem.kind:
        case PatternProblemKind.NEGATION:
            return QCoreApplication.translate(
                "rules", "A rule cannot use negative lookahead or lookbehind"
            )
        case PatternProblemKind.INVALID:
            return format_placeholders(
                QCoreApplication.translate(
                    "rules", "Invalid regular expression: %1"
                ),
                problem.detail or "",
            )
        case PatternProblemKind.CATCH_ALL:
            return QCoreApplication.translate(
                "rules", "A rule pattern cannot match everything"
            )


def blocked_reason_text(
    reason: RuleBlockReason,
    *,
    source_account_name: str,
    balancing_account_name: str,
) -> str:
    """Localized text explaining why a rule proposal is blocked."""
    match reason:
        case RuleBlockReason.ZERO_LINE:
            return QCoreApplication.translate(
                "import_rules", "The line is zero and needs no counterpart"
            )
        case RuleBlockReason.SOURCE_LOCKED:
            return format_placeholders(
                QCoreApplication.translate(
                    "import_rules", "Source account %1 is locked"
                ),
                repr(source_account_name),
            )
        case RuleBlockReason.BALANCING_LOCKED:
            return format_placeholders(
                QCoreApplication.translate(
                    "import_rules", "Balancing account %1 is locked"
                ),
                repr(balancing_account_name),
            )
        case RuleBlockReason.SAME_ACCOUNT:
            return QCoreApplication.translate(
                "import_rules",
                "The balancing account is the source account",
            )
