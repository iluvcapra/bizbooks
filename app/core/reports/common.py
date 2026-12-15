"""Common elements shared by every report.

Every report renders the same business-level facts alongside its own
data — today, the company name that heads the document. They live in
the document's settings (app.core.settings) under a single key, so they
travel with the .books file and every report picks them up the same
way. The values are serialized into each report's payload (see
app.core.reports.contract) so templates read them through ``data``
like everything else.
"""

from __future__ import annotations

from typing import NamedTuple

from app.core.settings import get_setting, set_setting

# Settings key under which the common report elements are stored.
_KEY_COMMON = "reports.common"


class ReportCommon(NamedTuple):
    """The elements every report shares.

    ``company_name`` heads the report. It may be empty until the user
    fills it in; reports render whatever they are given, so an unset
    name is not an error.
    """

    company_name: str


def get_report_common() -> ReportCommon:
    """Return the document's common report elements.

    Falls back to an empty company name when nothing has been stored
    yet, so reports can render before the user configures anything.
    """
    value = get_setting(_KEY_COMMON)
    if value is None:
        return ReportCommon(company_name="")
    return ReportCommon(company_name=str(value.get("company_name", "")))


def set_report_common(common: ReportCommon) -> None:
    """Store *common* as the document's common report elements.

    The company name is stripped of surrounding whitespace on the way
    in, so what reports render is what the user meant to type.
    """
    set_setting(_KEY_COMMON, {"company_name": common.company_name.strip()})
