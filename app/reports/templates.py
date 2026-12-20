"""The app's built-in (factory) report templates.

Each registered report class supplies its factory template: the report's
display name and the Typst source stored at
``app/reports/templates/<report_type>.typ``. These are seeded into a
document's ``report_templates`` table on first open (see
``app.core.database.seed_report_templates``). The user can edit a seeded
template or reset it to its factory source.
"""

from __future__ import annotations

from typing import NamedTuple

from app.reports import report_types  # noqa: F401  (registers built-in reports)
from app.reports.registry import registered_reports


class BuiltInTemplate(NamedTuple):
    """A factory report template: its default name and Typst source."""

    name: str
    source: str


BUILT_IN_TEMPLATES: list[BuiltInTemplate] = [
    BuiltInTemplate(name=report.name, source=report.template_source())
    for report in registered_reports()
]
