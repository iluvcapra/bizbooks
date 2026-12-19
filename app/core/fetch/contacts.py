from __future__ import annotations

from typing import NamedTuple

from sqlalchemy import select

from app.core.database import session_scope
from app.core.modify.contacts import ContactData
from app.core.schema import Contact
from app.core.types import ContactKind


class ContactRow(NamedTuple):
    """One contact as fetched for display: the fields the table shows."""

    id: int
    name: str
    kind: ContactKind
    email: str | None
    main_phone: str | None
    mobile_phone: str | None
    city: str | None
    region: str | None


def fetch_contacts(
    search: str | None = None,
    kind: ContactKind | None = None,
) -> list[ContactRow]:
    """Contacts matching *search* and *kind*, ordered by name.

    *search* is a case-insensitive substring matched against the name,
    email, city, region, and both phone numbers. *kind* narrows the
    list to contacts playing that role; a CLIENT or VENDOR filter also
    matches BOTH contacts, since they play that role too.
    """
    stmt = select(Contact)
    if search:
        pattern = f"%{search}%"
        stmt = stmt.where(
            Contact.name.ilike(pattern)
            | Contact.email.ilike(pattern)
            | Contact.city.ilike(pattern)
            | Contact.region.ilike(pattern)
            | Contact.main_phone.ilike(pattern)
            | Contact.mobile_phone.ilike(pattern)
        )
    if kind is not None:
        if kind is ContactKind.BOTH:
            stmt = stmt.where(Contact.kind == ContactKind.BOTH)
        else:
            stmt = stmt.where(Contact.kind.in_([kind, ContactKind.BOTH]))
    with session_scope() as session:
        contacts = session.scalars(stmt.order_by(Contact.name)).all()
    return [
        ContactRow(
            id=contact.id,
            name=contact.name,
            kind=contact.kind,
            email=contact.email,
            main_phone=contact.main_phone,
            mobile_phone=contact.mobile_phone,
            city=contact.city,
            region=contact.region,
        )
        for contact in contacts
    ]


def fetch_contact(contact_id: int) -> ContactData | None:
    """One contact's full data as plain values, or None if the id is unknown.

    Unlike ContactRow, which carries only the fields the table shows,
    this returns every field, so an editor can prefill from it.
    """
    with session_scope() as session:
        contact = session.get(Contact, contact_id)
        if contact is None:
            return None
        return ContactData(
            name=contact.name,
            kind=contact.kind,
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