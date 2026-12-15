"""Tests for the common report elements stored in document settings."""

from app.core.reports.common import (
    ReportCommon,
    get_report_common,
    set_report_common,
)
from app.core.settings import get_setting


def test_default_is_empty(initialized_db):
    """With nothing stored, reports get an empty company name."""
    assert get_report_common() == ReportCommon(company_name="")


def test_round_trip(initialized_db):
    """What is stored comes back out unchanged."""
    set_report_common(ReportCommon(company_name="Acme Widgets"))
    assert get_report_common().company_name == "Acme Widgets"


def test_name_is_stripped_on_store(initialized_db):
    """Surrounding whitespace never reaches the rendered report."""
    set_report_common(ReportCommon(company_name="  Acme Widgets  "))
    assert get_report_common().company_name == "Acme Widgets"


def test_replaces_previous_value(initialized_db):
    """Setting again overwrites rather than merging."""
    set_report_common(ReportCommon(company_name="Acme Widgets"))
    set_report_common(ReportCommon(company_name="Other Co"))
    assert get_report_common().company_name == "Other Co"


def test_stored_under_its_own_settings_key(initialized_db):
    """The values live in the settings table under reports.common."""
    set_report_common(ReportCommon(company_name="Acme Widgets"))
    assert get_setting("reports.common") == {"company_name": "Acme Widgets"}
