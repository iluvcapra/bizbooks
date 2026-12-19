"""Write operations on contacts."""

from __future__ import annotations

from typing import NamedTuple

from PySide6.QtCore import QCoreApplication

from app.core.database import session_scope
from app.core.schema import Contact
from app.core.types import ContactKind
from app.i18n import format_placeholders


class ContactData(NamedTuple):
    """A contact's fields as plain values, for creation.

    Optional fields are None when the contact has no value for them;
    the caller decides what counts as blank (the contact dialog strips
    whitespace before building one).
    """

    name: str
    kind: ContactKind
    email: str | None = None
    website: str | None = None
    main_phone: str | None = None
    mobile_phone: str | None = None
    address_line_1: str | None = None
    address_line_2: str | None = None
    city: str | None = None
    region: str | None = None
    postal_code: str | None = None
    country: str | None = None
    notes: str | None = None


def create_contact(data: ContactData) -> int:
    """Persist a new contact and return its id.

    Raises ValueError if the name is blank: a contact without a name
    cannot be found in the address book.
    """
    name = data.name.strip()
    if not name:
        raise ValueError(
            QCoreApplication.translate("contacts", "A contact needs a name")
        )
    with session_scope() as session:
        contact = Contact(
            name=name,
            kind=data.kind,
            email=data.email,
            website=data.website,
            main_phone=data.main_phone,
            mobile_phone=data.mobile_phone,
            address_line_1=data.address_line_1,
            address_line_2=data.address_line_2,
            city=data.city,
            region=data.region,
            postal_code=data.postal_code,
            country=data.country,
            notes=data.notes,
        )
        session.add(contact)
        # Assign the id before the scope commits, so it can be returned.
        session.flush()
        return contact.id


def update_contact(contact_id: int, data: ContactData) -> None:
    """Rewrite an existing contact's fields from *data*.

    Every field is replaced, so a field left blank in *data* clears the
    contact's value for it. Raises ValueError if the contact id is
    unknown or the name is blank.
    """
    name = data.name.strip()
    if not name:
        raise ValueError(
            QCoreApplication.translate("contacts", "A contact needs a name")
        )
    with session_scope() as session:
        contact = session.get(Contact, contact_id)
        if contact is None:
            raise ValueError(
                format_placeholders(
                    QCoreApplication.translate(
                        "contacts", "Contact %1 was not found"
                    ),
                    repr(contact_id),
                )
            )
        contact.name = name
        contact.kind = data.kind
        contact.email = data.email
        contact.website = data.website
        contact.main_phone = data.main_phone
        contact.mobile_phone = data.mobile_phone
        contact.address_line_1 = data.address_line_1
        contact.address_line_2 = data.address_line_2
        contact.city = data.city
        contact.region = data.region
        contact.postal_code = data.postal_code
        contact.country = data.country
        contact.notes = data.notes
