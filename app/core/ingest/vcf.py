from __future__ import annotations

from pathlib import Path
from typing import NamedTuple

from sqlalchemy import select

from app.core.database import Database
from app.core.ingest.result import ImportResult
from app.core.schema import Contact
from app.core.types import ContactKind


class VcfContact(NamedTuple):
    """One contact parsed from a vCard, before a kind is assigned.

    VCF carries no client/vendor notion, so ``kind`` is deliberately
    absent; the importer assigns it. ``name`` is resolved from FN, then
    the structured N, then ORG — a card with none of the three is
    dropped by the parser, since a contact needs a name.
    """

    name: str
    email: str | None
    website: str | None
    main_phone: str | None
    mobile_phone: str | None
    address_line_1: str | None
    address_line_2: str | None
    city: str | None
    region: str | None
    postal_code: str | None
    country: str | None
    notes: str | None


def _unfold(text: str) -> list[str]:
    """Join vCard's folded lines back together.

    A line too long for the format is split with a CRLF followed by a
    single space or tab; the break and that one marker character are
    removed here to recover the logical line.
    """
    lines: list[str] = []
    for line in text.splitlines():
        if line[:1] in (" ", "\t") and lines:
            lines[-1] += line[1:]
        else:
            lines.append(line)
    return lines


def _parse_line(line: str) -> tuple[str, list[str], str] | None:
    """Split one property line into (name, parameters, value).

    The name and parameters sit before the first colon, separated by
    semicolons; everything after the first colon is the value, which may
    itself contain colons and semicolons. Returns None for a line with
    no colon at all.
    """
    if ":" not in line:
        return None
    left, value = line.split(":", 1)
    parts = left.split(";")
    return parts[0].strip().upper(), parts[1:], value


def _unescape(value: str) -> str:
    """Resolve vCard's backslash escapes in a value.

    ``\\n`` and ``\\N`` become newlines; ``\\\\``, ``\\;``, ``\\,`` and
    any other ``\\x`` become the character itself.
    """
    result: list[str] = []
    i = 0
    while i < len(value):
        char = value[i]
        if char == "\\" and i + 1 < len(value):
            following = value[i + 1]
            result.append("\n" if following in ("n", "N") else following)
            i += 2
        else:
            result.append(char)
            i += 1
    return "".join(result)


def _is_cell(params: list[str]) -> bool:
    """True when a TEL's parameters mark it as a cell number."""
    return any(
        param.upper().startswith("TYPE=") and "CELL" in param.upper()
        for param in params
    )


def _name_from_n(value: str) -> str:
    """Build a display name from a structured N value.

    N is ``Last;First;Middle;Prefix;Suffix``; the parts are reassembled
    in reading order, skipping the empty ones.
    """
    parts = [part.strip() for part in value.split(";")]

    def at(index: int) -> str:
        return parts[index] if index < len(parts) else ""

    return " ".join(
        part
        for part in (at(3), at(1), at(2), at(0), at(4))  # prefix first first middle last suffix
        if part
    )


def _parse_card(lines: list[str]) -> VcfContact | None:
    """Turn one card's property lines into a VcfContact.

    Returns None when the card has no name to use: no FN, no structured
    N, and no ORG to fall back on.
    """
    fn: str | None = None
    n_value: str | None = None
    org: str | None = None
    email: str | None = None
    website: str | None = None
    notes: str | None = None
    main_phone: str | None = None
    mobile_phone: str | None = None
    adr: str | None = None

    for line in lines:
        parsed = _parse_line(line)
        if parsed is None:
            continue
        name, params, value = parsed
        match name:
            case "FN" if fn is None:
                fn = _unescape(value).strip()
            case "N" if n_value is None:
                n_value = value
            case "ORG" if org is None:
                # ORG may carry a unit after a semicolon; the name is the
                # organization part.
                org = _unescape(value.split(";")[0]).strip()
            case "EMAIL" if email is None:
                email = _unescape(value).strip()
            case "URL" if website is None:
                website = _unescape(value).strip()
            case "NOTE" if notes is None:
                notes = _unescape(value).strip()
            case "TEL":
                if _is_cell(params):
                    if mobile_phone is None:
                        mobile_phone = _unescape(value).strip()
                elif main_phone is None:
                    main_phone = _unescape(value).strip()
            case "ADR" if adr is None:
                adr = value

    # The name: FN first, then the structured N, then ORG as a last
    # resort. A card with none of these is dropped.
    name = fn or (_name_from_n(n_value) if n_value else "") or (org or "")
    if not name:
        return None

    # ADR is PO Box;Extended;Street;City;Region;Postal;Country.
    address_line_1: str | None = None
    address_line_2: str | None = None
    city: str | None = None
    region: str | None = None
    postal_code: str | None = None
    country: str | None = None
    if adr:
        components = [_unescape(part).strip() for part in adr.split(";")]

        def component(index: int) -> str | None:
            return (components[index] or None) if index < len(components) else None

        address_line_1 = component(2)  # street
        address_line_2 = component(1)  # extended
        city = component(3)
        region = component(4)
        postal_code = component(5)
        country = component(6)

    return VcfContact(
        name=name,
        email=email,
        website=website,
        main_phone=main_phone,
        mobile_phone=mobile_phone,
        address_line_1=address_line_1,
        address_line_2=address_line_2,
        city=city,
        region=region,
        postal_code=postal_code,
        country=country,
        notes=notes,
    )


def parse_vcf(path: str | Path) -> list[VcfContact]:
    """Extract each contact from a vCard file.

    A file may hold any number of BEGIN:VCARD ... END:VCARD blocks; each
    becomes one VcfContact. Folded lines are unfolded and escapes
    resolved. Cards with no name — no FN, no structured N, and no ORG to
    fall back on — are skipped, since a contact needs a name.
    """
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    contacts: list[VcfContact] = []
    card: list[str] | None = None
    for line in _unfold(text):
        stripped = line.strip()
        if not stripped:
            continue
        marker = stripped.upper()
        if marker == "BEGIN:VCARD":
            card = []
        elif marker == "END:VCARD":
            if card is not None:
                contact = _parse_card(card)
                if contact is not None:
                    contacts.append(contact)
                card = None
        elif card is not None:
            card.append(stripped)
    return contacts


def import_vcf(
    path: str | Path, db: Database, kind: ContactKind = ContactKind.CLIENT
) -> ImportResult:
    """Import the contacts in a vCard file into the database.

    Each parsed card becomes a Contact carrying *kind* — VCF has no
    client/vendor notion, so the caller decides (CLIENT by default).
    Duplicates are matched on email, case-insensitively: a card whose
    email is already on file — or repeats an earlier card in the same
    file — is left out. Cards with no email cannot be matched and are
    always imported. Everything is added in a single session. Returns an
    ImportResult counting what was imported and matched.
    """
    contacts = parse_vcf(path)
    with db.session_scope() as session:
        known_emails = {
            email.lower()
            for email in session.scalars(
                select(Contact.email).where(Contact.email.isnot(None))
            )
            # The WHERE already excludes NULLs; this filter narrows the
            # type for the checker and guards against a NULL slipping through.
            if email is not None
        }
        imported = 0
        matched = 0
        for contact in contacts:
            email_key = contact.email.lower() if contact.email else None
            if email_key is not None and email_key in known_emails:
                matched += 1
                continue
            if email_key is not None:
                known_emails.add(email_key)
            session.add(
                Contact(
                    name=contact.name,
                    kind=kind,
                    email=contact.email,
                    website=contact.website,
                    main_phone=contact.main_phone,
                    mobile_phone=contact.mobile_phone,
                    address_line_1=contact.address_line_1,
                    address_line_2=contact.address_line_2,
                    city=contact.city,
                    region=contact.region,
                    postal_code=contact.postal_code,
                    country=contact.country,
                    notes=contact.notes,
                )
            )
            imported += 1
    return ImportResult(imported=imported, matched=matched)