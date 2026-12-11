from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from app.core.database import session_scope
from app.core.schema import Account, Entry

# QIF transactions are records of "<field code><value>" lines terminated
# by "^". Field codes used here: D=date, T=amount, P=payee, M=memo.
_FIELD_RE = re.compile(r"^([A-Z])(.*)$")
_US_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")


def _parse_date(value: str) -> date:
    """Parse a QIF date field (ISO or US month/day/year)."""
    iso = _ISO_DATE_RE.match(value)
    if iso:
        return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
    us = _US_DATE_RE.match(value)
    if us:
        return date(int(us.group(3)), int(us.group(1)), int(us.group(2)))
    raise ValueError(f"Unrecognized QIF date: {value!r}")


def _parse_qif(
    path: str | Path,
) -> list[tuple[date, Decimal, str | None, str | None]]:
    """Extract (date, amount, payee, memo) from each transaction in a QIF file.

    Records lacking both a date (D) and an amount (T) are skipped, which
    also drops section headers such as "!Type:Bank". Every transaction
    record is imported regardless of its section type.
    """
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    transactions: list[tuple[date, Decimal, str | None, str | None]] = []
    for record in text.split("^"):
        fields: dict[str, str] = {}
        for line in record.splitlines():
            match = _FIELD_RE.match(line.strip())
            if match:
                fields[match.group(1)] = match.group(2).strip()
        if "D" not in fields or "T" not in fields:
            continue
        transactions.append(
            (
                _parse_date(fields["D"]),
                Decimal(fields["T"]),
                fields.get("P"),
                fields.get("M"),
            )
        )
    return transactions


def import_qif(path: str | Path, account: Account) -> int:
    """Import the transactions in a QIF file as entries for the account.

    The account must already be persisted; its entries are added in a
    single session. Returns the number of transactions imported.
    """
    transactions = _parse_qif(path)
    with session_scope() as session:
        target = (
            session.get(Account, account.id) if account.id is not None else None
        )
        if target is None:
            raise ValueError(
                f"Account {account.id!r} was not found in the database"
            )
        for entry_date, amount, name, memo in transactions:
            target.entries.append(
                Entry(date=entry_date, amount=amount, name=name, memo=memo)
            )
    return len(transactions)