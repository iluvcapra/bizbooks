"""The report registry and the interface every report type implements.

Each report type is a :class:`Report` subclass that declares its identifier
and display name and generates its contracted payload from the database. The
class registers itself with :func:`register_report` (a decorator), and report
collection, type inference, and the Reports view read the global
:data:`REPORTS` map instead of naming report types directly.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date
from importlib import resources
from typing import ClassVar

from sqlalchemy.orm import Session

from app.reports.contract import (
    BalanceSheetReport,
    IncomeStatementReport,
    TrialBalanceReport,
)

# Every report payload shape a registered report can generate.
ReportPayload = TrialBalanceReport | IncomeStatementReport | BalanceSheetReport


class Report(ABC):
    """A report type: its identity and how it generates its payload."""

    # Stable identifier used in payloads and in the Reports view.
    report_type: ClassVar[str]
    # Display name shown in the Reports view and on built-in templates.
    name: ClassVar[str]
    # Keywords in a template's name that infer this report type.
    template_name_keywords: ClassVar[tuple[str, ...]] = ()
    # Whether collection needs a start..end range instead of an as-of date.
    uses_date_range: ClassVar[bool] = False

    @classmethod
    @abstractmethod
    def collect(
        cls,
        session: Session,
        *,
        as_of: date | None = None,
        start: date | None = None,
        end: date | None = None,
        exclude_unbalanced: bool = False,
    ) -> ReportPayload:
        """Generate this report's payload from *session*.

        A report that is missing a date it needs raises ValueError.
        """

    @classmethod
    def template_source(cls) -> str:
        """This report's factory Typst template source.

        Built-in templates are stored as ``templates/<report_type>.typ``
        alongside the report classes.
        """
        template = resources.files(__package__).joinpath(
            "templates", f"{cls.report_type}.typ"
        )
        return template.read_text(encoding="utf-8")


# Every registered report type, keyed by report type identifier.
REPORTS: dict[str, type[Report]] = {}


def register_report(cls: type[Report]) -> type[Report]:
    """Register a report class in :data:`REPORTS`; use as a decorator."""
    if not (isinstance(cls, type) and issubclass(cls, Report)):
        raise TypeError(f"{cls!r} must be a Report subclass")
    report_type = getattr(cls, "report_type", None)
    name = getattr(cls, "name", None)
    if not isinstance(report_type, str) or not report_type:
        raise ValueError(f"{cls.__name__} must define a non-empty report_type")
    if not isinstance(name, str) or not name:
        raise ValueError(f"{cls.__name__} must define a non-empty name")
    if report_type in REPORTS:
        existing = REPORTS[report_type]
        raise ValueError(
            f"Report type {report_type!r} is already registered"
            f" by {existing.__name__}"
        )
    REPORTS[report_type] = cls
    return cls


def report_class(report_type: str) -> type[Report]:
    """Return the registered report class for *report_type*."""
    try:
        return REPORTS[report_type]
    except KeyError:
        raise ValueError(f"Unknown report type {report_type!r}") from None


def registered_reports() -> list[type[Report]]:
    """The registered report classes, ordered by report type identifier."""
    return sorted(REPORTS.values(), key=lambda report: report.report_type)
