"""Read and write settings stored in the active document's database.

Settings live in the Settings entity (app.core.schema.Settings) as JSON
objects keyed by name. These helpers are the single access point, so
callers never touch the table directly. Both operate against the
process-wide default database and require one to be active.
"""

from __future__ import annotations

from typing import Any

from app.core.database import session_scope
from app.core.schema import Settings


def get_setting(key: str) -> dict[str, Any] | None:
    """Return the JSON object stored under *key*, or None if absent."""
    with session_scope() as session:
        row = session.get(Settings, key)
        return row.value if row is not None else None


def set_setting(key: str, value: dict[str, Any]) -> None:
    """Store *value* under *key*, replacing any previous value."""
    with session_scope() as session:
        row = session.get(Settings, key)
        if row is None:
            session.add(Settings(key=key, value=value))
        else:
            row.value = value