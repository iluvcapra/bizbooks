from __future__ import annotations

from pathlib import Path

from sqlalchemy import select

from app.core.database import initialize
from app.core.ingest.vcf import import_vcf, parse_vcf
from app.core.schema import Contact
from app.core.types import ContactKind

SAMPLE_VCF = Path(__file__).parents[1] / "test_files" / "sample-contacts.vcf"


# --- Unit tests: parse_vcf (pure, no database) ---


def test_parse_vcf_extracts_every_named_card():
    # The fixture's fourth card has no name and is skipped.
    contacts = parse_vcf(SAMPLE_VCF)
    assert len(contacts) == 3
    assert {contact.name for contact in contacts} == {
        "John Smith",
        "Acme Corp",
        "Beta Industries",
    }


def test_parse_vcf_maps_a_full_card():
    john = next(c for c in parse_vcf(SAMPLE_VCF) if c.name == "John Smith")
    assert john.email == "john.smith@example.com"
    # The CELL number lands in mobile, the WORK number in main.
    assert john.mobile_phone == "+1-555-0100"
    assert john.main_phone == "+1-555-0101"
    assert john.address_line_1 == "12 Main St"
    assert john.address_line_2 is None
    assert john.city == "Springfield"
    assert john.region == "IL"
    assert john.postal_code == "62701"
    assert john.country == "USA"
    assert john.website == "https://example.com"
    assert john.notes == "Prefers email"


def test_parse_vcf_falls_back_to_org_for_name():
    # Beta Industries has no FN or N, so its ORG becomes the name.
    beta = next(c for c in parse_vcf(SAMPLE_VCF) if c.name == "Beta Industries")
    assert beta.email == "contact@beta.example"


def test_parse_vcf_ignores_org_when_a_name_is_present():
    # Acme Corp has both FN and ORG; the name comes from FN.
    acme = next(c for c in parse_vcf(SAMPLE_VCF) if c.name == "Acme Corp")
    assert acme.email == "info@acme.example"


def test_parse_vcf_skips_nameless_cards(tmp_path):
    path = tmp_path / "nameless.vcf"
    path.write_text("BEGIN:VCARD\nEMAIL:nobody@example.com\nEND:VCARD\n")
    assert parse_vcf(path) == []


def test_parse_vcf_builds_name_from_structured_n(tmp_path):
    path = tmp_path / "n-only.vcf"
    path.write_text("BEGIN:VCARD\nN:Doe;Jane;;;\nEND:VCARD\n")
    contacts = parse_vcf(path)
    assert contacts[0].name == "Jane Doe"


def test_parse_vcf_structured_n_includes_prefix_and_suffix(tmp_path):
    path = tmp_path / "n-full.vcf"
    path.write_text("BEGIN:VCARD\nN:Doe;Jane;Q.;Dr.;Jr.\nEND:VCARD\n")
    contacts = parse_vcf(path)
    assert contacts[0].name == "Dr. Jane Q. Doe Jr."


def test_parse_vcf_unfolds_folded_lines(tmp_path):
    path = tmp_path / "folded.vcf"
    path.write_text("BEGIN:VCARD\nFN:Jane Marie\n  Smith\nEND:VCARD\n")
    contacts = parse_vcf(path)
    assert contacts[0].name == "Jane Marie Smith"


def test_parse_vcf_unescapes_values(tmp_path):
    path = tmp_path / "escaped.vcf"
    path.write_text(
        "BEGIN:VCARD\nFN:Acme\\, Inc.\nNOTE:Line1\\nLine2\nEND:VCARD\n"
    )
    contacts = parse_vcf(path)
    assert contacts[0].name == "Acme, Inc."
    assert contacts[0].notes == "Line1\nLine2"


# --- Import tests ---


def test_import_vcf_creates_contacts_with_default_kind(tmp_path):
    db = initialize(tmp_path / "test.books")
    result = import_vcf(SAMPLE_VCF, db)
    assert result.imported == 3
    assert result.matched == 0
    with db.session_scope() as session:
        contacts = session.scalars(select(Contact)).all()
        assert len(contacts) == 3
        john = next(c for c in contacts if c.name == "John Smith")
        assert john.kind is ContactKind.CLIENT
        assert john.email == "john.smith@example.com"
        assert john.mobile_phone == "+1-555-0100"
        assert john.city == "Springfield"


def test_import_vcf_accepts_a_kind(tmp_path):
    db = initialize(tmp_path / "test.books")
    import_vcf(SAMPLE_VCF, db, kind=ContactKind.VENDOR)
    with db.session_scope() as session:
        contacts = session.scalars(select(Contact)).all()
        assert len(contacts) == 3
        assert all(contact.kind is ContactKind.VENDOR for contact in contacts)


def test_import_vcf_dedupes_by_email(tmp_path):
    db = initialize(tmp_path / "test.books")
    first = import_vcf(SAMPLE_VCF, db)
    assert first.imported == 3
    # Re-importing the same file matches every email already on file.
    second = import_vcf(SAMPLE_VCF, db)
    assert second.imported == 0
    assert second.matched == 3


def test_import_vcf_imports_emailless_cards(tmp_path):
    db = initialize(tmp_path / "test.books")
    path = tmp_path / "no-email.vcf"
    path.write_text(
        "BEGIN:VCARD\nFN:John Smith\nEND:VCARD\n"
        "BEGIN:VCARD\nFN:John Smith\nEND:VCARD\n"
    )
    # Without an email there is nothing to match on, so both import.
    result = import_vcf(path, db)
    assert result.imported == 2
    assert result.matched == 0