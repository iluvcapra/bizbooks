from __future__ import annotations

import gzip
import json
from decimal import ROUND_HALF_EVEN, Decimal
from enum import Enum, StrEnum, auto
from typing import Any

from sqlalchemy import Integer, Text
from sqlalchemy.engine import Dialect
from sqlalchemy.types import LargeBinary, TypeDecorator

# A `Debit` is a money quantity where the sign indicates wether it is a
# debit (positive) or credit (negative)
type Debit = Decimal

# An `Amount` is a money quantity where the sign indicates it's effect
# on the natural balance of the associated account
type Amount = Decimal

# Marker appended to a locked account's picker label.
LOCK_SYMBOL = "🔒"

# The mark shown beside an entry's status when it stands for an imported
# bank line — the Status column's "matched" indicator.
MATCHED_MARK = "✓"

# The mark shown in the attachment column when a transaction carries one.
PAPERCLIP_SYMBOL = "📎"

# Display characters for an entry's clearing flag.
CLEARED_SYMBOL = "C"
RECONCILED_SYMBOL = "R"

# Icons for the import review table's Status column.
IMPORT_UNMATCHED_SYMBOL = "❓"
IMPORT_TENTATIVE_MATCH_SYMBOL = "🔍"
IMPORT_MATCHED_SYMBOL = "✅"
IMPORT_EXCLUDED_SYMBOL = "🚫"


class AccountSide(Enum):
    """Which side of the ledger an account's natural balance sits on."""

    DEBIT = auto()
    CREDIT = auto()


class AccountClass(Enum):
    """The reporting classification of a root account.

    A single classification lives on each root account (one with no
    parent); the hierarchy beneath a root suggests subtotals and
    summations, so the root's classification governs its whole branch.
    Each value names exactly what the account is — there is no separate
    role plus sub-classification. The balance-sheet values carry the
    asset/liability/equity type and the current/non-current term;
    OPERATING and NON_RECURRING are the income-statement split. Which
    statement a root feeds, and its type and term, are derived from the
    class rather than stored alongside it.
    """

    CURRENT_ASSET = auto()
    FIXED_ASSET = auto()
    CURRENT_LIABILITY = auto()
    LONG_TERM_LIABILITY = auto()
    EQUITY = auto()
    OPERATING = auto()
    NON_RECURRING = auto()


class ContactKind(Enum):
    """The role a contact plays in the business.

    A contact may serve as a client, a vendor, or both; the kind records
    which roles apply so the address book can filter by role.
    """

    CLIENT = auto()
    VENDOR = auto()
    BOTH = auto()


class ImportStatus(Enum):
    """Lifecycle of an imported statement line.

    UNMATCHED: no counterpart entry linked — the line was parked at
    import because no entry or several could match it, or an earlier
    match was undone. TENTATIVE_MATCH: the import found exactly one
    entry the line could match and linked it, but the user has not
    approved the match yet — the entry is untouched until they do.
    MATCHED: linked to its counterpart entry through
    ImportedTransaction.entry_id and approved by the user. EXCLUDED:
    the user decided the line needs no counterpart at all.
    """

    UNMATCHED = auto()
    TENTATIVE_MATCH = auto()
    MATCHED = auto()
    EXCLUDED = auto()


class ReceiptStatus(Enum):
    """Lifecycle of an imported receipt.

    PENDING: the receipt has been imported and awaits booking against an
    entry. BOOKED: the receipt has been linked to an entry — either
    matched to an existing entry or booked as a new one; entry_id links
    it to the entry it evidences. Deleting that entry returns the
    receipt to PENDING.
    """

    PENDING = auto()
    BOOKED = auto()


class ReconciliationStatus(Enum):
    """Lifecycle of an account reconciliation.

    IN_PROGRESS: the user is selecting the entries that appear on the
    statement; the selection lives in ReconciliationEntry rows and the
    ledger's entry statuses are untouched. COMPLETED: the reconciliation
    balanced and its selected entries were marked RECONCILED.
    """

    IN_PROGRESS = auto()
    COMPLETED = auto()


class EntryStatus(StrEnum):
    """The single-character flag tracking an entry's clearing progress.

    Stored as one character on Entry.status: an entry starts UNSET, is
    marked CLEARED once the bank confirms it, and becomes RECONCILED
    when it matches the statement. RECONCILED entries are locked against
    further toggling.
    """

    UNSET = " "
    CLEARED = "C"
    RECONCILED = "R"


# Statuses marking a confirmed bank record: the Entry mapper refuses to
# delete them (see _block_deletion_of_confirmed_entries).
CONFIRMED_STATUSES = (EntryStatus.CLEARED, EntryStatus.RECONCILED)


class Cents(TypeDecorator):
    """Stores Amount values as integer hundredths of the base unit.

    Application code sees and sets Amount values (e.g., ``Decimal("12.50")``);
    the database stores the equivalent integer count of hundredths
    (e.g., ``1250``). Amounts are rounded to their nearest hundredth using 
    `ROUND_HALF_EVEN`.
    """

    impl = Integer
    cache_ok = True

    def process_bind_param(self, value: Amount | None, dialect: Dialect) -> int | None:
        if value is None:
            return None
        return int((value * 100).to_integral_value(rounding=ROUND_HALF_EVEN))

    def process_result_value(
        self, value: int | None, dialect: Dialect
    ) -> Amount | None:
        if value is None:
            return None
        return Decimal(value).scaleb(-2)


class GzipStorage(TypeDecorator):
    """Stores binary content gzipped in the database.

    Application code sees and sets plain bytes; the database stores the
    gzip-compressed form, so bulky attachments (PDFs, images) take less
    space on disk. Decompression happens transparently on read.
    """

    impl = LargeBinary
    cache_ok = True

    def process_bind_param(self, value: bytes | None, dialect: Dialect) -> bytes | None:
        if value is None:
            return None
        return gzip.compress(value)

    def process_result_value(
        self, value: bytes | None, dialect: Dialect
    ) -> bytes | None:
        if value is None:
            return None
        return gzip.decompress(value)


class Json(TypeDecorator):
    """Stores Python values as JSON text in the database.

    Application code sees and sets native Python values (dicts, lists,
    numbers, strings, booleans, None); the database stores the JSON-encoded
    text form. Encoding happens on write, decoding transparently on read.
    """

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> str | None:
        if value is None:
            return None
        return json.dumps(value)

    def process_result_value(self, value: str | None, dialect: Dialect) -> Any:
        if value is None:
            return None
        return json.loads(value)
