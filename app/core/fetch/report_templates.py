"""Read-only queries for report templates."""

from __future__ import annotations

from typing import NamedTuple

from sqlalchemy import select

from app.core.database import session_scope
from app.core.schema import ReportTemplate


class ReportTemplateRow(NamedTuple):
    """One report template as fetched for display and editing."""

    id: int
    name: str
    source: str
    built_in: bool


def fetch_report_templates() -> list[ReportTemplateRow]:
    """All report templates in the document, ordered by name."""
    with session_scope() as session:
        templates = session.scalars(
            select(ReportTemplate).order_by(ReportTemplate.name)
        ).all()
        return [
            ReportTemplateRow(
                id=template.id,
                name=template.name,
                source=template.source,
                built_in=template.built_in,
            )
            for template in templates
        ]


def fetch_report_template(template_id: int) -> ReportTemplateRow | None:
    """One report template by id, or None if the id is unknown."""
    with session_scope() as session:
        template = session.get(ReportTemplate, template_id)
        if template is None:
            return None
        return ReportTemplateRow(
            id=template.id,
            name=template.name,
            source=template.source,
            built_in=template.built_in,
        )
