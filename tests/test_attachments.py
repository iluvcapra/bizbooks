from __future__ import annotations

import gzip
from datetime import datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core.database import Database
from app.core.schema import Attachment


def test_attachment_content_round_trips(tmp_path):
    db = Database.create(tmp_path / "test.books")
    payload = b"%PDF-1.4 fake pdf bytes"
    with db.session_scope() as session:
        session.add(
            Attachment(
                title="Q1 report",
                content=payload,
                mime_type="application/pdf",
                owner_id=7,
                owner_type="Transaction",
            )
        )
    with db.session_scope() as session:
        attachment = session.scalars(select(Attachment)).one()
        assert attachment.title == "Q1 report"
        assert attachment.content == payload
        assert attachment.mime_type == "application/pdf"
        assert attachment.owner_id == 7
        assert attachment.owner_type == "Transaction"
        assert isinstance(attachment.created_at, datetime)


def test_attachment_content_is_stored_gzipped(tmp_path):
    db = Database.create(tmp_path / "test.books")
    payload = b"hello world" * 100
    with db.session_scope() as session:
        session.add(
            Attachment(
                title="Notes",
                content=payload,
                mime_type="text/plain",
                owner_id=1,
                owner_type="Account",
            )
        )
    # Read the raw column, bypassing the Gzip type, to confirm the bytes
    # on disk are the compressed form rather than the plaintext.
    with db.session_scope() as session:
        raw = session.execute(text("SELECT content FROM attachments")).scalar_one()
        assert raw[:2] == b"\x1f\x8b"  # gzip magic number
        assert gzip.decompress(raw) == payload


def test_owner_can_have_many_attachments(tmp_path):
    db = Database.create(tmp_path / "test.books")
    with db.session_scope() as session:
        for title, mime, payload in [
            ("Invoice", "application/pdf", b"pdf bytes"),
            ("Screenshot", "image/png", b"\x89PNG fake"),
            ("Notes", "text/plain", b"plain text"),
        ]:
            session.add(
                Attachment(
                    title=title,
                    content=payload,
                    mime_type=mime,
                    owner_id=42,
                    owner_type="Transaction",
                )
            )
    with db.session_scope() as session:
        rows = session.scalars(
            select(Attachment).where(
                Attachment.owner_id == 42,
                Attachment.owner_type == "Transaction",
            )
        ).all()
        assert len(rows) == 3
        assert {row.mime_type for row in rows} == {
            "application/pdf",
            "image/png",
            "text/plain",
        }
        assert {row.content for row in rows} == {
            b"pdf bytes",
            b"\x89PNG fake",
            b"plain text",
        }


def test_attachment_requires_title(tmp_path):
    db = Database.create(tmp_path / "test.books")
    with pytest.raises(IntegrityError), db.session_scope() as session:
        session.add(
            Attachment(
                content=b"bytes",
                mime_type="text/plain",
                owner_id=1,
                owner_type="Account",
            )
        )
        session.flush()


def test_attachment_owner_columns_are_nullable(tmp_path):
    db = Database.create(tmp_path / "test.books")
    with db.session_scope() as session:
        session.add(
            Attachment(
                title="Unlinked",
                content=b"bytes",
                mime_type="text/plain",
                owner_id=None,
                owner_type=None,
            )
        )
    with db.session_scope() as session:
        attachment = session.scalars(select(Attachment)).one()
        assert attachment.owner_id is None
        assert attachment.owner_type is None
