from __future__ import annotations

import gzip
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum, StrEnum, auto

from sqlalchemy import Integer
from sqlalchemy.engine import Dialect
from sqlalchemy.types import LargeBinary, TypeDecorator


class AccountSide(Enum):
    """Which side of the ledger an account's natural balance sits on."""

    DEBIT = auto()
    CREDIT = auto()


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


class Cents(TypeDecorator):
    """Stores Decimal amounts as integer hundredths of the base unit.

    Application code sees and sets Decimal values (e.g., ``Decimal("12.50")``);
    the database stores the equivalent integer count of hundredths
    (e.g., ``1250``), avoiding floating-point storage entirely.
    """

    impl = Integer
    cache_ok = True

    def process_bind_param(
        self, value: Decimal | None, dialect: Dialect
    ) -> int | None:
        if value is None:
            return None
        return int((value * 100).to_integral_value(rounding=ROUND_HALF_UP))

    def process_result_value(
        self, value: int | None, dialect: Dialect
    ) -> Decimal | None:
        if value is None:
            return None
        return Decimal(value).scaleb(-2)


class Gzip(TypeDecorator):
    """Stores binary content gzipped in the database.

    Application code sees and sets plain bytes; the database stores the
    gzip-compressed form, so bulky attachments (PDFs, images) take less
    space on disk. Decompression happens transparently on read.
    """

    impl = LargeBinary
    cache_ok = True

    def process_bind_param(
        self, value: bytes | None, dialect: Dialect
    ) -> bytes | None:
        if value is None:
            return None
        return gzip.compress(value)

    def process_result_value(
        self, value: bytes | None, dialect: Dialect
    ) -> bytes | None:
        if value is None:
            return None
        return gzip.decompress(value)