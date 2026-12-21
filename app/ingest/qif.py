from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple

from PySide6.QtCore import QCoreApplication
from sqlalchemy import select

from app.core.database import Database
from app.core.schema import Account, Entry, ImportRun, Transaction
from app.core.types import Amount
from app.i18n import format_placeholders
from app.ingest.matching import (
    StatementLine,
    line_amount,
    resolve_line,
    source_key,
)
from app.ingest.result import ImportResult


class QifTransaction(NamedTuple):
    """One transaction parsed from a QIF file.

    ``amount`` is the raw T field as the file carries it, signed from the
    customer's perspective (negative for money out, such as a credit-card
    purchase); import_qif converts it to the account's Amount convention.
    """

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
    raise ValueError(
        format_placeholders(
            QCoreApplication.translate("ingest", "Unrecognized QIF date: %1"),
            repr(value),
        )
    )


def parse_qif(path: str | Path) -> list[QifTransaction]:
    """Extract each transaction from a QIF file.

    Records lacking both a date (D) and an amount (T) are skipped, which
    also drops section headers such as "!Type:Bank". Every transaction
    record is parsed regardless of its section type. An N field (check
    number), when present, is captured as the transaction's reference.
    Amounts come back as the file's raw T values, signed from the
    customer's perspective; import_qif converts them to the account's
    Amount convention.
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

    Each parsed transaction is resolved as a statement line against
    *account* — see app.ingest.matching: recorded as a new line awaiting
    review (a tentative match or parked), or skipped. QIF carries no
    FITID, so a line's identity is the hash of its date, amount,
    reference, and name; a line whose key is already recorded for the
    account — or matching one of its entries (from an import or manual
    entry made before the record table existed) — is skipped, so
    re-importing a statement does not duplicate it. Each line's amount is
    converted from the file's customer-perspective sign to the account's
    Amount convention (see line_amount), so credit-side accounts book
    charges as credits. The account must already be persisted in *db* and
    must not be locked; everything is added in a single session. Returns
    an ImportResult counting what was imported and skipped.
    """
    transactions = parse_qif(path)
    with db.session_scope() as session:
        target = (
            session.get(Account, account.id) if account.id is not None else None
        )
        if target is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "ingest", "Account %1 was not found in the database"
                    ),
                    repr(account.id),
                )
            )
        if target.locked:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "ingest",
                        "Account %1 is locked and cannot take new transactions",
                    ),
                    repr(target.name),
                )
            )
        # One import run groups every record this call writes, so the
        # whole import can be undone; it is dropped again if nothing was
        # recorded (a re-import that skips every line).
        run = ImportRun(file_name=Path(path).name, account_id=target.id)
        session.add(run)
        session.flush()
        import_id = run.id
        # Legacy guard: entries on the account — imported or entered by
        # hand — whose fields match a line's identity are honored, so old
        # files don't re-book what the account already holds.
        known = {
            source_key(txn_date, amount, ref, name)
            for amount, txn_date, ref, name in session.execute(
                select(Entry.amount, Transaction.date, Entry.reference, Entry.name)
                .join(Transaction, Entry.transaction_id == Transaction.id)
                .where(Entry.account_id == target.id)
            )
        }
        imported = matched = 0
        for txn in transactions:
            line = StatementLine(
                date=txn.date,
                amount=line_amount(txn.amount, target),
                name=txn.name,
                memo=txn.memo,
                reference=txn.reference,
                fitid=None,
            )
            key = source_key(line.date, line.amount, line.reference, line.name)
            if key in known:
                matched += 1
                continue
            outcome = resolve_line(session, target, key, line, "QIF", import_id)
            if outcome == "imported":
                imported += 1
            else:
                matched += 1
        if imported == 0:
            # Nothing was recorded — every line was already known — so
            # the run leaves no trace for "undo last import" to hit.
            session.delete(run)
    return ImportResult(
        imported=imported,
        matched=matched,
        run_id=import_id if imported else None,
    )