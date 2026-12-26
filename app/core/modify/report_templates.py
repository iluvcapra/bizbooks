"""Write operations on report templates."""

from __future__ import annotations

from typing import NamedTuple

from sqlalchemy import select

from app.core.database import session_scope
from app.core.errors import CoreError, ErrorCode
from app.core.schema import ReportTemplate
from app.reports.templates import BUILT_IN_TEMPLATES


class ReportTemplateData(NamedTuple):
    """A report template's fields as plain values, for creation or update."""

    name: str
    source: str = ""


def _clean_template_name(name: str) -> str:
    """Validate and normalize a report template name."""
    cleaned = name.strip()
    if not cleaned:
        raise CoreError(ErrorCode.REPORT_TEMPLATE_NAME_REQUIRED)
    return cleaned


def _ensure_unique_template_name(
    session, name: str, exclude_id: int | None = None
) -> None:
    """Raise ValueError if another template already carries *name*."""
    stmt = select(ReportTemplate.id).where(ReportTemplate.name == name)
    if exclude_id is not None:
        stmt = stmt.where(ReportTemplate.id != exclude_id)
    if session.scalars(stmt).first() is not None:
        raise CoreError(ErrorCode.REPORT_TEMPLATE_NAME_TAKEN, name)


def create_report_template(data: ReportTemplateData) -> int:
    """Persist a new user report template and return its id.

    Raises ValueError if the name is blank or already used by another
    template in the document.
    """
    name = _clean_template_name(data.name)
    with session_scope() as session:
        _ensure_unique_template_name(session, name)
        template = ReportTemplate(
            name=name, source=data.source, built_in=False
        )
        session.add(template)
        session.flush()
        return template.id


def update_report_template(
    template_id: int, data: ReportTemplateData
) -> None:
    """Rewrite an existing report template's name and source from *data*.

    Raises ValueError if the template id is unknown, the name is blank,
    or another template already carries the name.
    """
    name = _clean_template_name(data.name)
    with session_scope() as session:
        template = session.get(ReportTemplate, template_id)
        if template is None:
            raise CoreError(ErrorCode.REPORT_TEMPLATE_NOT_FOUND, template_id)
        _ensure_unique_template_name(session, name, exclude_id=template_id)
        template.name = name
        template.source = data.source


def delete_report_template(template_id: int) -> None:
    """Delete a user report template.

    Built-in templates cannot be deleted — they can be edited or reset
    to their factory source instead. Raises ValueError if the id is
    unknown or the template is built-in.
    """
    with session_scope() as session:
        template = session.get(ReportTemplate, template_id)
        if template is None:
            raise CoreError(ErrorCode.REPORT_TEMPLATE_NOT_FOUND, template_id)
        if template.built_in:
            raise CoreError(ErrorCode.REPORT_TEMPLATE_BUILTIN_CANNOT_DELETE)
        session.delete(template)


def reset_report_template(template_id: int) -> None:
    """Restore a built-in template's factory source, keeping its name.

    Raises ValueError if the id is unknown, the template is not
    built-in, or no factory template matches its current name.
    """
    with session_scope() as session:
        template = session.get(ReportTemplate, template_id)
        if template is None:
            raise CoreError(ErrorCode.REPORT_TEMPLATE_NOT_FOUND, template_id)
        if not template.built_in:
            raise CoreError(ErrorCode.REPORT_TEMPLATE_NOT_BUILTIN)
        factory = next(
            (t for t in BUILT_IN_TEMPLATES if t.name == template.name), None
        )
        if factory is None:
            raise CoreError(ErrorCode.REPORT_TEMPLATE_NO_FACTORY, template.name)
        template.source = factory.source
