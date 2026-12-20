"""The company profile shared by every report.

Every report header carries the company's name, and the boundary between
retained earnings and net income is the fiscal year-end. Both are
document-level values: the new-document wizard collects them and they are
stored in the document's settings, so they travel with the ``.books`` file.
"""

from __future__ import annotations

from datetime import date
from typing import NamedTuple

from app.core.settings import get_setting, set_setting

# Settings key under which the company profile is stored.
_KEY = "reports.profile"


class CompanyProfile(NamedTuple):
    """The company's name and fiscal year-end.

    ``fiscal_year_end`` is the date the company's fiscal year ends; the
    balance sheet uses it to split income into retained earnings (before
    the last fiscal year-end) and net income (after it).
    """

    name: str
    fiscal_year_end: date


def get_company_profile() -> CompanyProfile | None:
    """Return the stored company profile, or None if the document has none.

    A stored value that is missing or malformed is treated as absent, so
    a corrupt setting degrades to "no profile" rather than raising.
    """
    value = get_setting(_KEY)
    if not isinstance(value, dict):
        return None
    name = value.get("name")
    fiscal_year_end = value.get("fiscal_year_end")
    if not isinstance(name, str) or not isinstance(fiscal_year_end, str):
        return None
    try:
        parsed_end = date.fromisoformat(fiscal_year_end)
    except ValueError:
        return None
    return CompanyProfile(name=name, fiscal_year_end=parsed_end)


def set_company_profile(name: str, fiscal_year_end: date) -> None:
    """Store the company profile under the reports settings key."""
    set_setting(
        _KEY,
        {
            "name": name,
            "fiscal_year_end": fiscal_year_end.isoformat(),
        },
    )