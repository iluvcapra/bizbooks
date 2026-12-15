"""Tests for report type inference and dispatch."""

from __future__ import annotations

from datetime import date

import pytest

from app.core.database import session_scope
from app.core.reports.report_types import (
    BALANCE_SHEET,
    INCOME_STATEMENT,
    TRIAL_BALANCE,
    collect_report,
    report_type_for_template_name,
)


def test_report_type_for_built_in_names():
    assert report_type_for_template_name("Trial Balance") == TRIAL_BALANCE
    assert report_type_for_template_name("Income Statement") == INCOME_STATEMENT
    assert report_type_for_template_name("Balance Sheet") == BALANCE_SHEET


def test_report_type_for_user_names():
    assert report_type_for_template_name("My P&L") == INCOME_STATEMENT
    assert report_type_for_template_name("Annual Balance") == BALANCE_SHEET
    assert report_type_for_template_name("Custom") == TRIAL_BALANCE


def test_collect_report_dispatches(initialized_db):
    with session_scope() as session:
        trial_balance = collect_report(
            TRIAL_BALANCE, session, as_of=date(2026, 3, 31)
        )
        income_statement = collect_report(
            INCOME_STATEMENT,
            session,
            start=date(2026, 1, 1),
            end=date(2026, 3, 31),
        )
        balance_sheet = collect_report(
            BALANCE_SHEET, session, as_of=date(2026, 3, 31)
        )

    assert trial_balance["report"] == "trial_balance"
    assert income_statement["report"] == "income_statement"
    assert balance_sheet["report"] == "balance_sheet"


def test_collect_report_requires_dates(initialized_db):
    with session_scope() as session:
        with pytest.raises(ValueError):
            collect_report(TRIAL_BALANCE, session)
        with pytest.raises(ValueError):
            collect_report(INCOME_STATEMENT, session, start=date(2026, 1, 1))
        with pytest.raises(ValueError):
            collect_report(BALANCE_SHEET, session)


def test_collect_report_unknown_type_raises(initialized_db):
    with session_scope() as session, pytest.raises(ValueError):
        collect_report("nope", session, as_of=date(2026, 3, 31))
