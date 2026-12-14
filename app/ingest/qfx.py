from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple

from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString
from sqlalchemy import select

from app.core.database import Database
from app.core.schema import Account, Entry, Transaction
from app.core.types import Amount, EntryStatus
from app.ingest.result import ImportResult


class QfxTransaction(NamedTuple):
    """One transaction parsed from a QFX file."""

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


def parse_qfx_account_ids(path: str | Path) -> QfxAccountIds:
    """Extract the BANKID and ACCTID from a QFX file.

    The identifiers sit in the statement's account block (BANKACCTFROM
    or CCACCTFROM); the first occurrence of each tag wins. Either may
    be absent from the file, and then comes back None.
    """
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    soup = BeautifulSoup(text, "html.parser")
    return QfxAccountIds(
        bank_id=_field_text(soup.find("bankid")),
        acct_id=_field_text(soup.find("acctid")),
    )


def _parse_date(value: str) -> date:
    """Parse an OFX DTPOSTED value (YYYYMMDD or YYYYMMDDHHMMSS)."""
    if len(value) < 8 or not value[:8].isdigit():
        raise ValueError(f"Unrecognized OFX date: {value!r}")
    return date(int(value[0:4]), int(value[4:6]), int(value[6:8]))


def parse_qfx(path: str | Path) -> list[QfxTransaction]:
    """Extract each transaction from a QFX file.

    Every STMTTRN record is parsed regardless of which message set it
    appears in. Transactions missing a posted date or amount are skipped.
    A CHECKNUM, when present, is captured as the transaction's reference.
    """
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    soup = BeautifulSoup(text, "html.parser")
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

    Each parsed transaction becomes a Transaction carrying the date, with
    a single Entry holding the remaining fields, attached to *account*.
    Transactions whose FITID is already present on the account — or that
    repeat a FITID earlier in the same file — match an existing transaction
    and are left out, so re-importing a statement does not duplicate it.
    Transactions without a FITID cannot be matched and are always imported.
    The account must already be persisted in *db* and must not be locked;
    everything is added in a single session. Returns an ImportResult
    counting what was imported and matched.
    """
    transactions = parse_qfx(path)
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
        known_fitids = set(
            session.scalars(
                select(Entry.fitid).where(
                    Entry.account_id == target.id,
                    Entry.fitid.is_not(None),
                )
            )
        )
        imported = 0
        matched = 0
        for txn in transactions:
            if txn.fitid is not None:
                if txn.fitid in known_fitids:
                    matched += 1
                    continue
                known_fitids.add(txn.fitid)
            entry = Entry(
                amount=txn.amount,
                name=txn.name,
                memo=txn.memo,
                fitid=txn.fitid,
                reference=txn.reference,
                status=EntryStatus.CLEARED,
            )
            entry.transaction = Transaction(date=txn.date)
            target.entries.append(entry)
            imported += 1
    return ImportResult(imported=imported, matched=matched)