"""Core error codes and the exception that carries them.

Core code raises :class:`CoreError` with a symbolic :class:`ErrorCode`
and the raw values needed to describe the refusal. ``str(exc)`` is an
English developer diagnostic only; the presentation layer maps the code
to localized text (see ``app.errors``).
"""

from __future__ import annotations

from enum import Enum, auto


class ErrorCode(Enum):
    """Why a core operation was refused."""

    # Accounts
    ACCOUNT_NOT_FOUND = auto()
    ACCOUNT_LOCKED_FOR_NEW_ENTRIES = auto()
    ACCOUNT_NAME_REQUIRED = auto()
    ACCOUNT_NAME_HAS_COLON = auto()
    ACCOUNT_CLASS_REQUIRED = auto()
    ACCOUNT_CLASS_ONLY_TOP_LEVEL = auto()
    ACCOUNT_OWN_PARENT = auto()
    ACCOUNT_MOVE_UNDER_DESCENDANT = auto()
    ACCOUNT_SIDE_IMMUTABLE = auto()
    ACCOUNT_HAS_SUBACCOUNTS = auto()
    ACCOUNT_HAS_ENTRIES = auto()
    ACCOUNT_REFERENCED_BY_RULE = auto()
    ACCOUNT_HAS_RECONCILIATIONS = auto()
    ACCOUNT_LOCKED_FOR_RECONCILIATION = auto()
    ACCOUNT_LOCKED_FOR_ENTRY_REMOVAL = auto()

    # Contacts
    CONTACT_NAME_REQUIRED = auto()
    CONTACT_NOT_FOUND = auto()

    # Import rules
    RULE_PATTERN_NEGATION = auto()
    RULE_PATTERN_INVALID = auto()
    RULE_PATTERN_CATCH_ALL = auto()
    RULE_NEEDS_CONDITION = auto()
    RULE_AMOUNT_BOUNDS_REVERSED = auto()
    RULE_BALANCING_IS_SOURCE = auto()
    IMPORT_RULE_NOT_FOUND = auto()
    RULE_ORDER_INCOMPLETE = auto()

    # Imported transactions and matching
    IMPORTED_TRANSACTION_NOT_FOUND = auto()
    IMPORTED_TRANSACTION_NOT_MATCHED = auto()
    IMPORTED_TRANSACTION_NOT_TENTATIVE = auto()
    IMPORTED_TRANSACTION_NO_SUGGESTION = auto()
    IMPORTED_TRANSACTION_NOT_AWAITING_REVIEW = auto()
    IMPORTED_TRANSACTION_ZERO = auto()
    IMPORTED_TRANSACTION_NOT_EXCLUDED = auto()
    IMPORT_RUN_NOT_FOUND = auto()
    ENTRY_ALREADY_CLAIMED = auto()
    ENTRY_WRONG_ACCOUNT_FOR_LINE = auto()

    # Entries and transactions
    ENTRY_NOT_FOUND = auto()
    ENTRY_RECONCILED_STATUS_IMMUTABLE = auto()
    ENTRY_RECONCILED_AMOUNT_IMMUTABLE = auto()
    ENTRY_CONFIRMED_ACCOUNT_IMMUTABLE = auto()
    ENTRY_CONFIRMED_CANNOT_DELETE = auto()
    TRANSACTION_NOT_FOUND = auto()
    TRANSACTION_CANNOT_COUNTER = auto()
    TRANSACTION_CONFIRMED_DATE_IMMUTABLE = auto()

    # Receipts
    RECEIPT_NOT_FOUND = auto()
    RECEIPT_ALREADY_BOOKED = auto()
    RECEIPT_AMOUNT_REQUIRED = auto()
    RECEIPT_ACCOUNT_REQUIRED = auto()
    RECEIPT_NOT_BOOKED = auto()
    RECEIPT_BOOKED_CANNOT_DISCARD = auto()
    ENTRY_WRONG_ACCOUNT_FOR_RECEIPT = auto()
    ENTRY_WRONG_DIRECTION_FOR_RECEIPT = auto()
    ENTRY_ALREADY_HAS_RECEIPT = auto()

    # Reconciliation
    RECONCILIATION_NOT_FOUND = auto()
    RECONCILIATION_WRONG_ACCOUNT = auto()
    RECONCILIATION_ALREADY_IN_PROGRESS = auto()
    RECONCILIATION_COMPLETED_IMMUTABLE = auto()
    RECONCILIATION_NOT_IN_PROGRESS = auto()
    RECONCILIATION_OUT_OF_BALANCE = auto()
    STATEMENT_DATE_BALANCE_REQUIRED = auto()
    ENTRY_WRONG_ACCOUNT_FOR_RECONCILIATION = auto()
    ENTRY_ALREADY_RECONCILED = auto()
    ENTRY_AFTER_STATEMENT_DATE = auto()

    # Report templates
    REPORT_TEMPLATE_NAME_REQUIRED = auto()
    REPORT_TEMPLATE_NAME_TAKEN = auto()
    REPORT_TEMPLATE_NOT_FOUND = auto()
    REPORT_TEMPLATE_BUILTIN_CANNOT_DELETE = auto()
    REPORT_TEMPLATE_NOT_BUILTIN = auto()
    REPORT_TEMPLATE_NO_FACTORY = auto()

    # Ingest
    INGEST_UNRECOGNIZED_OFX_DATE = auto()
    INGEST_UNRECOGNIZED_QIF_DATE = auto()
    INGEST_ACCOUNT_NOT_FOUND = auto()
    INGEST_UNSUPPORTED_RECEIPT_TYPE = auto()
    INGEST_EMPTY_RECEIPT_FILE = auto()


class CoreError(ValueError):
    """A core operation was refused.

    ``code`` says why and ``params`` carries the raw values the refusal
    refers to (ids, names, amounts). ``str()`` is an English developer
    diagnostic, not user-facing text.
    """

    def __init__(self, code: ErrorCode, *params: object) -> None:
        self.code = code
        self.params = params
        if params:
            rendered = ", ".join(repr(param) for param in params)
            message = f"{code.name}({rendered})"
        else:
            message = code.name
        super().__init__(message)
