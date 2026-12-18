"""Tests for report template storage and CRUD."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.database import initialize
from app.core.fetch import fetch_report_template, fetch_report_templates
from app.core.mutate import (
    ReportTemplateData,
    create_report_template,
    delete_report_template,
    reset_report_template,
    update_report_template,
)
from app.core.reports.templates import BUILT_IN_TEMPLATES
from app.core.schema import ReportTemplate


def test_built_in_templates_seeded_on_open(tmp_path):
    initialize(tmp_path / "test.books")
    rows = fetch_report_templates()
    assert sorted(row.name for row in rows) == sorted(
        t.name for t in BUILT_IN_TEMPLATES
    )
    assert all(row.built_in for row in rows)


def test_fetch_report_template_unknown_id_returns_none(tmp_path):
    initialize(tmp_path / "test.books")
    assert fetch_report_template(999) is None


def test_create_report_template_persists_and_returns_id(tmp_path):
    initialize(tmp_path / "test.books")
    template_id = create_report_template(
        ReportTemplateData(name="  My Report  ", source="Hello")
    )
    row = fetch_report_template(template_id)
    assert row is not None
    assert row.name == "My Report"
    assert row.source == "Hello"
    assert row.built_in is False


def test_create_report_template_rejects_blank_name(tmp_path):
    initialize(tmp_path / "test.books")
    with pytest.raises(ValueError):
        create_report_template(ReportTemplateData(name="   ", source=""))


def test_create_report_template_rejects_duplicate_name(tmp_path):
    initialize(tmp_path / "test.books")
    with pytest.raises(ValueError):
        create_report_template(ReportTemplateData(name="Trial Balance", source=""))


def test_fetch_report_templates_orders_by_name(tmp_path):
    initialize(tmp_path / "test.books")
    create_report_template(ReportTemplateData(name="Zeta", source=""))
    create_report_template(ReportTemplateData(name="Alpha", source=""))
    names = [row.name for row in fetch_report_templates()]
    assert names == sorted(names)


def test_update_report_template_rewrites_name_and_source(tmp_path):
    initialize(tmp_path / "test.books")
    template_id = create_report_template(
        ReportTemplateData(name="Old", source="old")
    )
    update_report_template(
        template_id, ReportTemplateData(name="New", source="new")
    )
    row = fetch_report_template(template_id)
    assert row is not None
    assert row.name == "New"
    assert row.source == "new"


def test_update_report_template_unknown_id_raises(tmp_path):
    initialize(tmp_path / "test.books")
    with pytest.raises(ValueError):
        update_report_template(999, ReportTemplateData(name="X", source=""))


def test_update_report_template_rejects_duplicate_name(tmp_path):
    initialize(tmp_path / "test.books")
    template_id = create_report_template(
        ReportTemplateData(name="Mine", source="")
    )
    with pytest.raises(ValueError):
        update_report_template(
            template_id, ReportTemplateData(name="Trial Balance", source="")
        )


def test_update_report_template_keeps_own_name(tmp_path):
    initialize(tmp_path / "test.books")
    template_id = create_report_template(
        ReportTemplateData(name="Mine", source="")
    )
    update_report_template(
        template_id, ReportTemplateData(name="Mine", source="changed")
    )
    row = fetch_report_template(template_id)
    assert row is not None
    assert row.source == "changed"


def test_delete_report_template_removes_user_template(tmp_path):
    initialize(tmp_path / "test.books")
    template_id = create_report_template(
        ReportTemplateData(name="Mine", source="")
    )
    delete_report_template(template_id)
    assert fetch_report_template(template_id) is None


def test_delete_report_template_refuses_built_in(tmp_path):
    initialize(tmp_path / "test.books")
    built_in = fetch_report_templates()[0]
    with pytest.raises(ValueError):
        delete_report_template(built_in.id)
    assert fetch_report_template(built_in.id) is not None


def test_delete_report_template_unknown_id_raises(tmp_path):
    initialize(tmp_path / "test.books")
    with pytest.raises(ValueError):
        delete_report_template(999)


def test_reset_report_template_restores_factory_source(tmp_path):
    initialize(tmp_path / "test.books")
    built_in = fetch_report_templates()[0]
    factory = next(t for t in BUILT_IN_TEMPLATES if t.name == built_in.name)
    update_report_template(
        built_in.id, ReportTemplateData(name=built_in.name, source="edited")
    )
    reset_report_template(built_in.id)
    row = fetch_report_template(built_in.id)
    assert row is not None
    assert row.source == factory.source
    assert row.name == built_in.name


def test_reset_report_template_refuses_user_template(tmp_path):
    initialize(tmp_path / "test.books")
    template_id = create_report_template(
        ReportTemplateData(name="Mine", source="")
    )
    with pytest.raises(ValueError):
        reset_report_template(template_id)


def test_reset_report_template_unknown_id_raises(tmp_path):
    initialize(tmp_path / "test.books")
    with pytest.raises(ValueError):
        reset_report_template(999)


def _stale_trial_balance_source() -> str:
    """The broken Trial Balance source seeded by earlier builds."""
    return BUILT_IN_TEMPLATES[0].source.replace(
        "..data.lines.map(line => (\n", "..data.lines.map(line => [\n"
    ).replace("  )).flatten(),", "  ]).flatten(),")


def _trial_balance_template(session) -> ReportTemplate:
    return session.scalars(
        select(ReportTemplate).where(ReportTemplate.name == "Trial Balance")
    ).one()


def test_open_repairs_stale_built_in_template(tmp_path):
    db = initialize(tmp_path / "test.books")
    with db.session_scope() as session:
        template = _trial_balance_template(session)
        template.source = _stale_trial_balance_source()

    db = initialize(tmp_path / "test.books")
    with db.session_scope() as session:
        template = _trial_balance_template(session)
        assert template.source == BUILT_IN_TEMPLATES[0].source


def test_open_repair_preserves_other_built_in_edits(tmp_path):
    db = initialize(tmp_path / "test.books")
    with db.session_scope() as session:
        template = _trial_balance_template(session)
        template.source = _stale_trial_balance_source() + "// my edit\n"

    db = initialize(tmp_path / "test.books")
    with db.session_scope() as session:
        template = _trial_balance_template(session)
        assert template.source == BUILT_IN_TEMPLATES[0].source + "// my edit\n"


def test_open_leaves_user_template_alone(tmp_path):
    db = initialize(tmp_path / "test.books")
    template_id = create_report_template(
        ReportTemplateData(name="Mine", source=_stale_trial_balance_source())
    )

    db = initialize(tmp_path / "test.books")
    with db.session_scope() as session:
        template = session.get(ReportTemplate, template_id)
        assert template is not None
        assert template.source == _stale_trial_balance_source()


def test_open_adds_missing_built_in_templates(tmp_path):
    db = initialize(tmp_path / "test.books")
    with db.session_scope() as session:
        for template in session.scalars(
            select(ReportTemplate).where(ReportTemplate.name != "Trial Balance")
        ):
            session.delete(template)

    db = initialize(tmp_path / "test.books")
    with db.session_scope() as session:
        names = set(session.scalars(select(ReportTemplate.name)))
    assert names == {t.name for t in BUILT_IN_TEMPLATES}
