from __future__ import annotations

from sqlalchemy import func, select

from app.core.database import session_scope
from app.core.schema import Settings
from app.core.settings import get_setting, set_setting


def test_set_and_get_setting_round_trip(initialized_db):
    set_setting("window.geometry", {"x": 10, "y": 20, "width": 800, "height": 600})
    assert get_setting("window.geometry") == {
        "x": 10,
        "y": 20,
        "width": 800,
        "height": 600,
    }


def test_get_missing_setting_returns_none(initialized_db):
    assert get_setting("no.such.key") is None


def test_set_setting_replaces_existing(initialized_db):
    set_setting("window.last_source", {"name": "Daybook"})
    set_setting("window.last_source", {"name": "Statements"})

    assert get_setting("window.last_source") == {"name": "Statements"}
    with session_scope() as session:
        count = session.scalar(select(func.count()).select_from(Settings))
    assert count == 1