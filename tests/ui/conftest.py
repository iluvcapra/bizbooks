"""Qt-specific test setup for widget tests."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QLocale


@pytest.fixture(autouse=True, scope="session")
def _pin_english_locale():
    """Keep the suite deterministic regardless of the developer's locale.

    The app translates its UI through Qt. Tests assert on structure rather
    than translated copy, but pinning the locale also keeps any remaining
    Qt-provided text (standard buttons, calendar widgets) in English.
    """
    previous = QLocale()
    QLocale.setDefault(
        QLocale(QLocale.Language.English, QLocale.Country.UnitedStates)
    )
    yield
    QLocale.setDefault(previous)
