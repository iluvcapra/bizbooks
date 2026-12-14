from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core.database import Database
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