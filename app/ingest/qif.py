from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple

from sqlalchemy import select

from app.core.database import Database
from app.core.schema import Account, Entry, Transaction
from app.core.types import Amount, EntryStatus
from app.ingest.result import ImportResult


class QifTransaction(NamedTuple):
    """One transaction parsed from a QIF file."""

    date: date
    amount: Amount
    name: str | None
    memo: str | None
    reference: str | None


# QIF transactions are records of "<field code><value>" lines terminated
# by "^". Field codes used here: D=date, T=amount, P=payee, M=memo,
# N=number (check number, captured as reference).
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


def parse_qif(path: str | Path) -> list[QifTransaction]:
    """Extract each transaction from a QIF file.

    Records lacking both a date (D) and an amount (T) are skipped, which
    also drops section headers such as "!Type:Bank". Every transaction
    record is parsed regardless of its section type. An N field (check
    number), when present, is captured as the transaction's reference.
    """
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    transactions: list[QifTransaction] = []
    for record in text.split("^"):
        fields: dict[str, str] = {}
        for line in record.splitlines():
            match = _FIELD_RE.match(line.strip())
            if match:
                fields[match.group(1)] = match.group(2).strip()
        if "D" not in fields or "T" not in fields:
            continue
        transactions.append(
            QifTransaction(
                date=_parse_date(fields["D"]),
                amount=Decimal(fields["T"]),
                name=fields.get("P"),
                memo=fields.get("M"),
                reference=fields.get("N"),
            )
        )
    return transactions


def import_qif(
    path: str | Path, account: Account, db: Database
) -> ImportResult:
    """Import the transactions in a QIF file into the database.

    Each parsed transaction becomes a Transaction carrying the date, with
    a single Entry holding the remaining fields, attached to *account*.
    QIF carries no FITID, so duplicates are matched on the combination of
    account, date, amount, reference, and name: a transaction matching one
    already on the account — or repeating an earlier one in the same file —
    is left out. The account must already be persisted in *db* and must
    not be locked; everything is added in a single session. Returns an
    ImportResult counting what was imported and matched.
    """
    transactions = parse_qif(path)
    with db.session_scope() as session:
        target = (
            session.get(Account, account.id) if account.id is not None else None
        )
        if target is None:
            raise ValueError(
                f"Account {account.id!r} was not found in the database"
            )
        if target.locked:
            raise ValueError(
                f"Account {target.name!r} is locked and cannot take "
                "new transactions"
            )
        # Duplicate key: (amount, date, reference, name); the account is
        # fixed by the query's filter.
        known = {
            (amount, txn_date, ref, name)
            for amount, txn_date, ref, name in session.execute(
                select(Entry.amount, Transaction.date, Entry.reference, Entry.name)
                .join(Transaction, Entry.transaction_id == Transaction.id)
                .where(Entry.account_id == target.id)
            )
        }
        imported = 0
        matched = 0
        for txn in transactions:
            key = (txn.amount, txn.date, txn.reference, txn.name)
            if key in known:
                matched += 1
                continue
            known.add(key)
            entry = Entry(
                amount=txn.amount,
                name=txn.name,
                memo=txn.memo,
                reference=txn.reference,
                status=EntryStatus.CLEARED,
            )
            entry.transaction = Transaction(date=txn.date)
            target.entries.append(entry)
            imported += 1
    return ImportResult(imported=imported, matched=matched)