from __future__ import annotations

import warnings
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple

from bs4 import BeautifulSoup, Tag, XMLParsedAsHTMLWarning
from bs4.element import NavigableString
from PySide6.QtCore import QCoreApplication
from sqlalchemy import select

from app.core.database import Database
from app.core.schema import Account, Entry, ImportRun
from app.core.types import Amount
from app.i18n import format_placeholders
from app.ingest.matching import (
    StatementLine,
    line_amount,
    resolve_line,
    source_key,
)
from app.ingest.result import ImportResult


class QfxTransaction(NamedTuple):
    """One transaction parsed from a QFX file.

    ``amount`` is the raw TRNAMT as the file carries it, signed from the
    customer's perspective (negative for money out, such as a credit-card
    purchase); import_qfx converts it to the account's Amount convention.
    """

    date: date
    amount: Amount
    name: str | None
    memo: str | None
    fitid: str | None
    reference: str | None


class QfxAccountIds(NamedTuple):
    """The bank identifiers a QFX file carries."""

    bank_id: str | None
    acct_id: str | None


def _field_text(tag: Tag | None) -> str | None:
    """Return a tag's own text, ignoring nested OFX SGML descendants.

    OFX SGML leaves value tags unclosed, so the HTML parser nests them
    inside one another; a tag's value is its leading text, before any
    nested element. Tag names are lowercased by the parser, so callers
    search for lowercase names.
    """
    if tag is None:
        return None
    parts = []
    for child in tag.children:
        if isinstance(child, NavigableString):
            parts.append(str(child))
        else:
            break
    text = "".join(parts).strip()
    return text or None


def _parse_ofx(text: str) -> BeautifulSoup:
    """Parse OFX markup with the lenient HTML parser.

    OFX is SGML-based and deliberately not well-formed XML — value tags
    are often left unclosed, relying on the next tag to close them — so
    the tolerant html.parser is the right tool and a real XML parser
    would reject the markup. BeautifulSoup nonetheless warns
    (XMLParsedAsHTMLWarning) when a document carrying an ``<?xml?>``
    declaration is parsed as HTML and its root isn't ``<html>`` — exactly
    the QFX situation, and harmless here. The warning is suppressed for
    this parse only, not globally, so a genuine XML-as-HTML mistake
    elsewhere still surfaces.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
        return BeautifulSoup(text, "html.parser")


def parse_qfx_account_ids(path: str | Path) -> QfxAccountIds:
    """Extract the BANKID and ACCTID from a QFX file.

    The identifiers sit in the statement's account block (BANKACCTFROM
    or CCACCTFROM); the first occurrence of each tag wins. Either may
    be absent from the file, and then comes back None.
    """
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    soup = _parse_ofx(text)
    return QfxAccountIds(
        bank_id=_field_text(soup.find("bankid")),
        acct_id=_field_text(soup.find("acctid")),
    )


def _parse_date(value: str) -> date:
    """Parse an OFX DTPOSTED value (YYYYMMDD or YYYYMMDDHHMMSS)."""
    if len(value) < 8 or not value[:8].isdigit():
        raise ValueError(
            format_placeholders(
                QCoreApplication.translate("ingest", "Unrecognized OFX date: %1"),
                repr(value),
            )
        )
    return date(int(value[0:4]), int(value[4:6]), int(value[6:8]))


def parse_qfx(path: str | Path) -> list[QfxTransaction]:
    """Extract each transaction from a QFX file.

    Every STMTTRN record is parsed regardless of which message set it
    appears in. Transactions missing a posted date or amount are skipped.
    A CHECKNUM, when present, is captured as the transaction's reference.
    Amounts come back as the file's raw TRNAMT values, signed from the
    customer's perspective; import_qfx converts them to the account's
    Amount convention.
    """
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    soup = _parse_ofx(text)
    transactions: list[QfxTransaction] = []
    for stmttrn in soup.find_all("stmttrn"):
        posted = _field_text(stmttrn.find("dtposted"))
        amount = _field_text(stmttrn.find("trnamt"))
        if posted is None or amount is None:
            continue
        transactions.append(
            QfxTransaction(
                date=_parse_date(posted),
                amount=Decimal(amount),
                name=_field_text(stmttrn.find("name")),
                memo=_field_text(stmttrn.find("memo")),
                fitid=_field_text(stmttrn.find("fitid")),
                reference=_field_text(stmttrn.find("checknum")),
            )
        )
    return transactions


def import_qfx(
    path: str | Path, account: Account, db: Database
) -> ImportResult:
    """Import the transactions in a QFX file into the database.

    Each parsed transaction is resolved as a statement line against
    *account* — see app.ingest.matching: recorded as a new line awaiting
    review (a tentative match or parked), or skipped. A line whose FITID
    is already recorded for the account, or carried by one of its entries
    (from an import made before the record table existed), is skipped, so
    re-importing a statement does not duplicate it; lines without a FITID
    are tracked by the hash of their fields instead. Each line's amount is
    converted from the file's customer-perspective sign to the account's
    Amount convention (see line_amount), so credit-side accounts book
    charges as credits. The account must already be persisted in *db* and
    must not be locked; everything is added in a single session. Returns
    an ImportResult counting what was imported and skipped.
    """
    transactions = parse_qfx(path)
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
        # Legacy guard: entries booked by imports made before the record
        # table existed still carry their FITID; honoring them keeps old
        # files from re-booking.
        known_fitids = set(
            session.scalars(
                select(Entry.fitid).where(
                    Entry.account_id == target.id,
                    Entry.fitid.is_not(None),
                )
            )
        )
        imported = matched = 0
        for txn in transactions:
            line = StatementLine(
                date=txn.date,
                amount=line_amount(txn.amount, target),
                name=txn.name,
                memo=txn.memo,
                reference=txn.reference,
                fitid=txn.fitid,
            )
            if line.fitid is not None and line.fitid in known_fitids:
                matched += 1
                continue
            key = (
                line.fitid
                if line.fitid is not None
                else source_key(
                    line.date, line.amount, line.reference, line.name
                )
            )
            outcome = resolve_line(session, target, key, line, "QFX", import_id)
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