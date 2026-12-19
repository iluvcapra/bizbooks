# pyright: reportOptionalMemberAccess=false
from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core.database import Database, initialize
from app.core.fetch import fetch_contact, fetch_contacts
from app.core.modify.contacts import (
    ContactData,
    create_contact,
    update_contact,
)
from app.core.schema import Attachment, Contact
from app.core.types import ContactKind


def test_contact_round_trips(tmp_path):
    db = Database.create(tmp_path / "test.books")
    with db.session_scope() as session:
        session.add(
            Contact(
                name="Acme Consulting",
                kind=ContactKind.CLIENT,
                email="billing@acme.example",
                website="https://acme.example",
                main_phone="+1-555-0100",
                mobile_phone="+1-555-0101",
                address_line_1="12 Main St",
                address_line_2="Suite 300",
                city="Springfield",
                region="IL",
                postal_code="62701",
                country="USA",
                notes="Net-30 terms",
            )
        )
    with db.session_scope() as session:
        contact = session.scalars(select(Contact)).one()
        assert contact.name == "Acme Consulting"
        assert contact.kind is ContactKind.CLIENT
        assert contact.email == "billing@acme.example"
        assert contact.website == "https://acme.example"
        assert contact.main_phone == "+1-555-0100"
        assert contact.mobile_phone == "+1-555-0101"
        assert contact.address_line_1 == "12 Main St"
        assert contact.address_line_2 == "Suite 300"
        assert contact.city == "Springfield"
        assert contact.region == "IL"
        assert contact.postal_code == "62701"
        assert contact.country == "USA"
        assert contact.notes == "Net-30 terms"
        assert isinstance(contact.created_at, datetime)


def test_contact_kind_is_stored_as_its_name(tmp_path):
    db = Database.create(tmp_path / "test.books")
    with db.session_scope() as session:
        session.add(Contact(name="Acme Consulting", kind=ContactKind.BOTH))
    with db.session_scope() as session:
        raw = session.execute(
            text("SELECT kind FROM contacts WHERE name = 'Acme Consulting'")
        ).scalar_one()
        assert raw == "BOTH"


def test_contacts_can_be_filtered_by_kind(tmp_path):
    db = Database.create(tmp_path / "test.books")
    with db.session_scope() as session:
        session.add_all(
            [
                Contact(name="Acme Consulting", kind=ContactKind.CLIENT),
                Contact(name="Office Supplies Co", kind=ContactKind.VENDOR),
                Contact(name="Dual Role Ltd", kind=ContactKind.BOTH),
            ]
        )
    with db.session_scope() as session:
        clients = session.scalars(
            select(Contact).where(Contact.kind.in_([ContactKind.CLIENT, ContactKind.BOTH]))
        ).all()
        assert {contact.name for contact in clients} == {
            "Acme Consulting",
            "Dual Role Ltd",
        }


def test_contact_requires_name(tmp_path):
    db = Database.create(tmp_path / "test.books")
    with pytest.raises(IntegrityError), db.session_scope() as session:
        session.add(Contact(kind=ContactKind.CLIENT))
        session.flush()


def test_attachment_can_be_owned_by_a_contact(tmp_path):
    db = Database.create(tmp_path / "test.books")
    with db.session_scope() as session:
        contact = Contact(name="Acme Consulting", kind=ContactKind.CLIENT)
        session.add(contact)
        session.flush()
        session.add(
            Attachment(
                title="Signed contract",
                content=b"contract bytes",
                mime_type="application/pdf",
                owner_id=contact.id,
                owner_type="Contact",
            )
        )
    with db.session_scope() as session:
        attachment = session.scalars(
            select(Attachment).where(
                Attachment.owner_id == 1,
                Attachment.owner_type == "Contact",
            )
        ).one()
        assert attachment.title == "Signed contract"
        assert attachment.content == b"contract bytes"


# --- Fetching ---


def _seed_contacts(tmp_path, contacts: list[Contact]):
    """Activate a default database holding *contacts*."""
    db = initialize(tmp_path / "test.books")
    with db.session_scope() as session:
        session.add_all(contacts)
    return db


def test_fetch_contacts_orders_by_name(tmp_path):
    _seed_contacts(
        tmp_path,
        [
            Contact(name="Zeta Ltd", kind=ContactKind.VENDOR),
            Contact(name="Acme Consulting", kind=ContactKind.CLIENT),
        ],
    )
    rows = fetch_contacts()
    assert [row.name for row in rows] == ["Acme Consulting", "Zeta Ltd"]


def test_fetch_contacts_search_matches_name_email_and_city(tmp_path):
    _seed_contacts(
        tmp_path,
        [
            Contact(
                name="Acme Consulting",
                kind=ContactKind.CLIENT,
                email="billing@acme.example",
                city="Springfield",
            ),
            Contact(
                name="Beta Supplies",
                kind=ContactKind.VENDOR,
                email="sales@beta.example",
                city="Portland",
            ),
            Contact(name="Acme Industries", kind=ContactKind.VENDOR, city="Springfield"),
        ],
    )
    # Substring on the name, matched case-insensitively.
    assert {row.name for row in fetch_contacts(search="acme")} == {
        "Acme Consulting",
        "Acme Industries",
    }
    # The same search matches the city too.
    assert {row.name for row in fetch_contacts(search="SPRINGFIELD")} == {
        "Acme Consulting",
        "Acme Industries",
    }
    # And the email.
    assert {row.name for row in fetch_contacts(search="billing@")} == {
        "Acme Consulting",
    }


def test_fetch_contacts_kind_filter_includes_both(tmp_path):
    _seed_contacts(
        tmp_path,
        [
            Contact(name="Client Only", kind=ContactKind.CLIENT),
            Contact(name="Vendor Only", kind=ContactKind.VENDOR),
            Contact(name="Dual Role", kind=ContactKind.BOTH),
        ],
    )
    # A CLIENT or VENDOR filter also matches BOTH contacts.
    assert {row.name for row in fetch_contacts(kind=ContactKind.CLIENT)} == {
        "Client Only",
        "Dual Role",
    }
    assert {row.name for row in fetch_contacts(kind=ContactKind.VENDOR)} == {
        "Vendor Only",
        "Dual Role",
    }
    assert {row.name for row in fetch_contacts(kind=ContactKind.BOTH)} == {"Dual Role"}
    # No filter lists everything.
    assert len(fetch_contacts()) == 3


# --- Creating ---


def test_create_contact_persists_and_returns_id(tmp_path):
    db = initialize(tmp_path / "test.books")
    contact_id = create_contact(
        ContactData(
            name="Acme Consulting",
            kind=ContactKind.CLIENT,
            city="Springfield",
        )
    )
    with db.session_scope() as session:
        contact = session.get(Contact, contact_id)
        assert contact is not None
        assert contact.name == "Acme Consulting"
        assert contact.kind is ContactKind.CLIENT
        assert contact.city == "Springfield"
        # Untouched optional fields stay None.
        assert contact.email is None
        assert contact.notes is None


def test_create_contact_rejects_blank_name(tmp_path):
    initialize(tmp_path / "test.books")
    with pytest.raises(ValueError):
        create_contact(ContactData(name="   ", kind=ContactKind.CLIENT))


# --- Fetching one contact ---


def test_fetch_contact_returns_full_data(tmp_path):
    db = initialize(tmp_path / "test.books")
    with db.session_scope() as session:
        session.add(
            Contact(
                name="Acme Consulting",
                kind=ContactKind.CLIENT,
                email="billing@acme.example",
                website="https://acme.example",
                city="Springfield",
            )
        )
    with db.session_scope() as session:
        contact_id = session.scalars(select(Contact)).one().id
    data = fetch_contact(contact_id)
    assert data is not None
    assert data.name == "Acme Consulting"
    assert data.kind is ContactKind.CLIENT
    assert data.email == "billing@acme.example"
    assert data.website == "https://acme.example"
    assert data.city == "Springfield"
    # Fields the contact never set come back as None.
    assert data.notes is None
    assert data.postal_code is None


def test_fetch_contact_unknown_id_returns_none(tmp_path):
    initialize(tmp_path / "test.books")
    assert fetch_contact(999) is None


# --- Editing ---


def test_update_contact_rewrites_fields(tmp_path):
    db = initialize(tmp_path / "test.books")
    with db.session_scope() as session:
        session.add(
            Contact(
                name="Acme Consulting",
                kind=ContactKind.CLIENT,
                email="billing@acme.example",
                city="Springfield",
            )
        )
    with db.session_scope() as session:
        contact_id = session.scalars(select(Contact)).one().id
    update_contact(
        contact_id,
        ContactData(name="Acme Consulting LLC", kind=ContactKind.BOTH, city="Portland"),
    )
    with db.session_scope() as session:
        contact = session.get(Contact, contact_id)
        assert contact.name == "Acme Consulting LLC"
        assert contact.kind is ContactKind.BOTH
        assert contact.city == "Portland"
        # A field dropped from the update is cleared.
        assert contact.email is None


def test_update_contact_unknown_id_raises(tmp_path):
    initialize(tmp_path / "test.books")
    with pytest.raises(ValueError):
        update_contact(999, ContactData(name="X", kind=ContactKind.CLIENT))


def test_update_contact_rejects_blank_name(tmp_path):
    db = initialize(tmp_path / "test.books")
    with db.session_scope() as session:
        session.add(Contact(name="Acme Consulting", kind=ContactKind.CLIENT))
    with db.session_scope() as session:
        contact_id = session.scalars(select(Contact)).one().id
    with pytest.raises(ValueError):
        update_contact(contact_id, ContactData(name="  ", kind=ContactKind.CLIENT))