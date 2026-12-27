"""Localized presentation of core errors.

Core code raises :class:`app.core.errors.CoreError` with a symbolic code
and raw parameters; this module turns that into user-facing text in the
active Qt translation catalog. Non-core errors fall back to their own
message.
"""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from app.core.errors import CoreError, ErrorCode
from app.i18n import format_placeholders


def describe_error(exc: BaseException) -> str:
    """Localized text for a core error; ``str(exc)`` for anything else."""
    if not isinstance(exc, CoreError):
        return str(exc)
    match exc.code:
        case ErrorCode.ACCOUNT_NOT_FOUND:
            return format_placeholders(
                QCoreApplication.translate(
                    "accounts", "Account %1 was not found"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ACCOUNT_LOCKED_FOR_NEW_ENTRIES:
            return format_placeholders(
                QCoreApplication.translate(
                    "accounts",
                    "Account %1 is locked and cannot take new transactions",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ACCOUNT_NAME_REQUIRED:
            return QCoreApplication.translate(
                "accounts", "An account needs a name"
            )
        case ErrorCode.ACCOUNT_NAME_HAS_COLON:
            return QCoreApplication.translate(
                "accounts", "An account name cannot contain a colon"
            )
        case ErrorCode.ACCOUNT_CLASS_REQUIRED:
            return QCoreApplication.translate(
                "accounts", "A top-level account must have an account class"
            )
        case ErrorCode.ACCOUNT_CLASS_ONLY_TOP_LEVEL:
            return QCoreApplication.translate(
                "accounts", "Only top-level accounts can have an account class"
            )
        case ErrorCode.ACCOUNT_OWN_PARENT:
            return QCoreApplication.translate(
                "accounts", "An account cannot be its own parent"
            )
        case ErrorCode.ACCOUNT_MOVE_UNDER_DESCENDANT:
            return QCoreApplication.translate(
                "accounts",
                "An account cannot be moved under one of its own sub-accounts",
            )
        case ErrorCode.ACCOUNT_SIDE_IMMUTABLE:
            return QCoreApplication.translate(
                "accounts",
                "An account's side cannot be changed after creation",
            )
        case ErrorCode.ACCOUNT_HAS_SUBACCOUNTS:
            return format_placeholders(
                QCoreApplication.translate(
                    "accounts",
                    "Account %1 still has sub-accounts; delete them first",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ACCOUNT_HAS_ENTRIES:
            return format_placeholders(
                QCoreApplication.translate(
                    "accounts",
                    "Account %1 still holds entries and cannot be deleted",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ACCOUNT_REFERENCED_BY_RULE:
            return format_placeholders(
                QCoreApplication.translate(
                    "accounts",
                    "Account %1 is referenced by an import rule and "
                    "cannot be deleted",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ACCOUNT_HAS_RECONCILIATIONS:
            return format_placeholders(
                QCoreApplication.translate(
                    "accounts",
                    "Account %1 has reconciliation records and "
                    "cannot be deleted",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ACCOUNT_LOCKED_FOR_RECONCILIATION:
            return format_placeholders(
                QCoreApplication.translate(
                    "reconciliation",
                    "Account %1 is locked and cannot be reconciled",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ACCOUNT_LOCKED_FOR_ENTRY_REMOVAL:
            return format_placeholders(
                QCoreApplication.translate(
                    "transactions",
                    "Account %1 is locked; its entries cannot be removed",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.CONTACT_NAME_REQUIRED:
            return QCoreApplication.translate(
                "contacts", "A contact needs a name"
            )
        case ErrorCode.CONTACT_NOT_FOUND:
            return format_placeholders(
                QCoreApplication.translate(
                    "contacts", "Contact %1 was not found"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.RULE_PATTERN_NEGATION:
            return QCoreApplication.translate(
                "rules", "A rule cannot use negative lookahead or lookbehind"
            )
        case ErrorCode.RULE_PATTERN_INVALID:
            return format_placeholders(
                QCoreApplication.translate(
                    "rules", "Invalid regular expression: %1"
                ),
                str(exc.params[0]),
            )
        case ErrorCode.RULE_PATTERN_CATCH_ALL:
            return QCoreApplication.translate(
                "rules", "A rule pattern cannot match everything"
            )
        case ErrorCode.RULE_NEEDS_CONDITION:
            return QCoreApplication.translate(
                "import_rules",
                "A rule needs at least one condition: a name or memo pattern, "
                "an amount bound, or a source account",
            )
        case ErrorCode.RULE_AMOUNT_BOUNDS_REVERSED:
            return QCoreApplication.translate(
                "import_rules",
                "The minimum amount cannot exceed the maximum amount",
            )
        case ErrorCode.RULE_BALANCING_IS_SOURCE:
            return QCoreApplication.translate(
                "import_rules",
                "The balancing account cannot be the source account",
            )
        case ErrorCode.IMPORT_RULE_NOT_FOUND:
            return format_placeholders(
                QCoreApplication.translate(
                    "import_rules", "Import rule %1 was not found"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.RULE_ORDER_INCOMPLETE:
            return QCoreApplication.translate(
                "import_rules",
                "The rule order must list every rule exactly once",
            )
        case ErrorCode.IMPORTED_TRANSACTION_NOT_FOUND:
            return format_placeholders(
                QCoreApplication.translate(
                    "matching", "Imported transaction %1 was not found"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.IMPORTED_TRANSACTION_NOT_MATCHED:
            return format_placeholders(
                QCoreApplication.translate(
                    "matching",
                    "Imported transaction %1 is not matched to an entry",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.IMPORTED_TRANSACTION_NOT_TENTATIVE:
            return format_placeholders(
                QCoreApplication.translate(
                    "matching",
                    "Imported transaction %1 is not a tentative match",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.IMPORTED_TRANSACTION_NO_SUGGESTION:
            return format_placeholders(
                QCoreApplication.translate(
                    "matching",
                    "Imported transaction %1 has no suggested entry",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.IMPORTED_TRANSACTION_NOT_AWAITING_REVIEW:
            return format_placeholders(
                QCoreApplication.translate(
                    "matching",
                    "Imported transaction %1 is not awaiting review",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.IMPORTED_TRANSACTION_ZERO:
            return format_placeholders(
                QCoreApplication.translate(
                    "matching",
                    "Imported transaction %1 is zero and needs no counterpart",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.IMPORTED_TRANSACTION_NOT_EXCLUDED:
            return format_placeholders(
                QCoreApplication.translate(
                    "matching",
                    "Imported transaction %1 is not excluded",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.IMPORT_RUN_NOT_FOUND:
            return format_placeholders(
                QCoreApplication.translate(
                    "matching", "Import run %1 was not found"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ENTRY_ALREADY_CLAIMED:
            return format_placeholders(
                QCoreApplication.translate(
                    "matching",
                    "Entry %1 already stands for another imported line",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ENTRY_WRONG_ACCOUNT_FOR_LINE:
            return format_placeholders(
                QCoreApplication.translate(
                    "matching", "Entry %1 must sit on the line's account"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ENTRY_NOT_FOUND:
            return format_placeholders(
                QCoreApplication.translate(
                    "transactions", "Entry %1 was not found"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ENTRY_RECONCILED_STATUS_IMMUTABLE:
            return format_placeholders(
                QCoreApplication.translate(
                    "transactions",
                    "Entry %1 is reconciled and its status cannot be changed",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ENTRY_RECONCILED_AMOUNT_IMMUTABLE:
            return format_placeholders(
                QCoreApplication.translate(
                    "transactions",
                    "Entry %1 is reconciled; its amount cannot be changed",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ENTRY_CONFIRMED_ACCOUNT_IMMUTABLE:
            return format_placeholders(
                QCoreApplication.translate(
                    "transactions",
                    "Entry %1 is cleared or reconciled; its account cannot be changed",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ENTRY_CONFIRMED_CANNOT_DELETE:
            return format_placeholders(
                QCoreApplication.translate(
                    "entries", "Entry %1 is %2 and may not be deleted"
                ),
                repr(exc.params[0]),
                exc.params[1],
            )
        case ErrorCode.TRANSACTION_NOT_FOUND:
            return format_placeholders(
                QCoreApplication.translate(
                    "transactions", "Transaction %1 was not found"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.TRANSACTION_CANNOT_COUNTER:
            return format_placeholders(
                QCoreApplication.translate(
                    "transactions",
                    "Transaction %1 cannot be countered: it must hold exactly "
                    "one non-zero entry",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.TRANSACTION_CONFIRMED_DATE_IMMUTABLE:
            return format_placeholders(
                QCoreApplication.translate(
                    "transactions",
                    "Transaction %1 contains a cleared or reconciled entry; its date cannot be changed",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.RECEIPT_NOT_FOUND:
            return format_placeholders(
                QCoreApplication.translate(
                    "receipts", "Receipt %1 was not found"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.RECEIPT_ALREADY_BOOKED:
            return format_placeholders(
                QCoreApplication.translate(
                    "receipts", "Receipt %1 is already booked"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.RECEIPT_AMOUNT_REQUIRED:
            return QCoreApplication.translate(
                "receipts", "A receipt needs a non-zero amount"
            )
        case ErrorCode.RECEIPT_ACCOUNT_REQUIRED:
            return QCoreApplication.translate(
                "receipts", "A receipt needs an account"
            )
        case ErrorCode.RECEIPT_NOT_BOOKED:
            return format_placeholders(
                QCoreApplication.translate(
                    "receipts", "Receipt %1 is not booked"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.RECEIPT_BOOKED_CANNOT_DISCARD:
            return format_placeholders(
                QCoreApplication.translate(
                    "receipts",
                    "Receipt %1 is already booked and cannot be discarded",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ENTRY_WRONG_ACCOUNT_FOR_RECEIPT:
            return format_placeholders(
                QCoreApplication.translate(
                    "receipts", "Entry %1 must sit on the receipt's account"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ENTRY_WRONG_DIRECTION_FOR_RECEIPT:
            return format_placeholders(
                QCoreApplication.translate(
                    "receipts",
                    "Entry %1 is in the wrong direction for this receipt",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ENTRY_ALREADY_HAS_RECEIPT:
            return format_placeholders(
                QCoreApplication.translate(
                    "receipts", "Entry %1 already has a receipt"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.RECONCILIATION_NOT_FOUND:
            return format_placeholders(
                QCoreApplication.translate(
                    "reconciliation", "Reconciliation %1 was not found"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.RECONCILIATION_WRONG_ACCOUNT:
            return format_placeholders(
                QCoreApplication.translate(
                    "reconciliation",
                    "Reconciliation %1 does not belong to account %2",
                ),
                repr(exc.params[0]),
                repr(exc.params[1]),
            )
        case ErrorCode.RECONCILIATION_ALREADY_IN_PROGRESS:
            return format_placeholders(
                QCoreApplication.translate(
                    "reconciliation",
                    "Account %1 already has a reconciliation in progress",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.RECONCILIATION_COMPLETED_IMMUTABLE:
            return QCoreApplication.translate(
                "reconciliation",
                "Completed reconciliations cannot be changed",
            )
        case ErrorCode.RECONCILIATION_NOT_IN_PROGRESS:
            return QCoreApplication.translate(
                "reconciliation",
                "Reconciliation is not in progress",
            )
        case ErrorCode.RECONCILIATION_OUT_OF_BALANCE:
            return format_placeholders(
                QCoreApplication.translate(
                    "reconciliation",
                    "Reconciliation is out of balance by %1",
                ),
                f"{exc.params[0]:,.2f}",
            )
        case ErrorCode.STATEMENT_DATE_BALANCE_REQUIRED:
            return QCoreApplication.translate(
                "reconciliation",
                "A statement date and balance are required",
            )
        case ErrorCode.ENTRY_WRONG_ACCOUNT_FOR_RECONCILIATION:
            return format_placeholders(
                QCoreApplication.translate(
                    "reconciliation",
                    "Entry %1 does not belong to this account",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ENTRY_ALREADY_RECONCILED:
            return format_placeholders(
                QCoreApplication.translate(
                    "reconciliation",
                    "Entry %1 is already reconciled",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.ENTRY_AFTER_STATEMENT_DATE:
            return format_placeholders(
                QCoreApplication.translate(
                    "reconciliation",
                    "Entry %1 is after the statement date",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.REPORT_TEMPLATE_NAME_REQUIRED:
            return QCoreApplication.translate(
                "report_templates", "A report template needs a name"
            )
        case ErrorCode.REPORT_TEMPLATE_NAME_TAKEN:
            return format_placeholders(
                QCoreApplication.translate(
                    "report_templates",
                    "A report template named %1 already exists",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.REPORT_TEMPLATE_NOT_FOUND:
            return format_placeholders(
                QCoreApplication.translate(
                    "report_templates",
                    "Report template %1 was not found",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.REPORT_TEMPLATE_BUILTIN_CANNOT_DELETE:
            return QCoreApplication.translate(
                "report_templates",
                "Built-in report templates cannot be deleted",
            )
        case ErrorCode.REPORT_TEMPLATE_NOT_BUILTIN:
            return QCoreApplication.translate(
                "report_templates",
                "Only built-in report templates can be reset",
            )
        case ErrorCode.REPORT_TEMPLATE_NO_FACTORY:
            return format_placeholders(
                QCoreApplication.translate(
                    "report_templates",
                    "No factory template named %1",
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.INGEST_UNRECOGNIZED_OFX_DATE:
            return format_placeholders(
                QCoreApplication.translate(
                    "ingest", "Unrecognized OFX date: %1"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.INGEST_UNRECOGNIZED_QIF_DATE:
            return format_placeholders(
                QCoreApplication.translate(
                    "ingest", "Unrecognized QIF date: %1"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.INGEST_ACCOUNT_NOT_FOUND:
            return format_placeholders(
                QCoreApplication.translate(
                    "ingest", "Account %1 was not found in the database"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.INGEST_UNSUPPORTED_RECEIPT_TYPE:
            return format_placeholders(
                QCoreApplication.translate(
                    "ingest", "Unsupported receipt file type: %1"
                ),
                repr(exc.params[0]),
            )
        case ErrorCode.INGEST_EMPTY_RECEIPT_FILE:
            return format_placeholders(
                QCoreApplication.translate(
                    "ingest", "Receipt file is empty: %1"
                ),
                repr(exc.params[0]),
            )
        case _:
            return str(exc)
