from __future__ import annotations

from datetime import date

from app.core.reports.profile import (
    CompanyProfile,
    get_company_profile,
    set_company_profile,
)
from app.core.settings import set_setting


def test_get_company_profile_returns_none_when_unset(initialized_db):
    assert get_company_profile() is None


def test_company_profile_round_trip(initialized_db):
    set_company_profile("Acme Co", date(2025, 12, 31))
    assert get_company_profile() == CompanyProfile(
        name="Acme Co", fiscal_year_end=date(2025, 12, 31)
    )


def test_set_company_profile_replaces_existing(initialized_db):
    set_company_profile("Acme Co", date(2025, 12, 31))
    set_company_profile("Other Co", date(2024, 6, 30))
    assert get_company_profile() == CompanyProfile(
        name="Other Co", fiscal_year_end=date(2024, 6, 30)
    )


def test_get_company_profile_ignores_malformed_value(initialized_db):
    # A stored value missing the fiscal year-end is treated as absent
    # rather than raising, so a corrupt setting degrades gracefully.
    set_setting("reports.profile", {"name": "Acme Co"})
    assert get_company_profile() is None