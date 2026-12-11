from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString

from app.core.database import session_scope
from app.core.schema import Account, Entry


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


def _parse_date(value: str) -> date:
    """Parse an OFX DTPOSTED value (YYYYMMDD or YYYYMMDDHHMMSS)."""
    if len(value) < 8 or not value[:8].isdigit():
        raise ValueError(f"Unrecognized OFX date: {value!r}")
    return date(int(value[0:4]), int(value[4:6]), int(value[6:8]))


def _parse_qfx(
    path: str | Path,
) -> list[tuple[date, Decimal, str | None, str | None, str | None]]:
    """Extract (date, amount, payee, memo, fitid) from each QFX transaction.

    Every STMTTRN record is imported regardless of which message set it
    appears in. Transactions missing a posted date or amount are skipped.
    """
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    soup = BeautifulSoup(text, "html.parser")
    transactions: list[
        tuple[date, Decimal, str | None, str | None, str | None]
    ] = []
    for stmttrn in soup.find_all("stmttrn"):
        posted = _field_text(stmttrn.find("dtposted"))
        amount = _field_text(stmttrn.find("trnamt"))
        if posted is None or amount is None:
            continue
        transactions.append(
            (
                _parse_date(posted),
                Decimal(amount),
                _field_text(stmttrn.find("name")),
                _field_text(stmttrn.find("memo")),
                _field_text(stmttrn.find("fitid")),
            )
        )
    return transactions


def import_qfx(path: str | Path, account: Account) -> int:
    """Import the transactions in a QFX file as entries for the account.

    The account must already be persisted; its entries are added in a
    single session. Returns the number of transactions imported.
    """
    transactions = _parse_qfx(path)
    with session_scope() as session:
        target = (
            session.get(Account, account.id) if account.id is not None else None
        )
        if target is None:
            raise ValueError(
                f"Account {account.id!r} was not found in the database"
            )
        for entry_date, amount, name, memo, fitid in transactions:
            target.entries.append(
                Entry(
                    date=entry_date,
                    amount=amount,
                    name=name,
                    memo=memo,
                    fitid=fitid,
                )
            )
    return len(transactions)