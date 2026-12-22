import os

# Force Qt's headless platform so widget tests run without a display.
# Must be set before PySide6 is imported anywhere in the test session.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QLocale

import app.core.database as database_module
from app.core.database import initialize
from app.core.sample_data import SAMPLE_ACCOUNTS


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


@pytest.fixture(autouse=True)
def _reset_default_database():
    """No test may leak a process-wide default database to the next one."""
    yield
    database_module._default_db = None


@pytest.fixture(autouse=True)
def _isolate_app_config(tmp_path, monkeypatch):
    """No test may read or write the user's real app config.

    Pointing XDG_CONFIG_HOME at a per-test directory routes the INI file
    app.core.config reads and writes into tmp; tests probing the config
    location itself override the variable again.
    """
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))


@pytest.fixture
def initialized_db(tmp_path):
    """Activate a default database seeded with the sample chart of accounts."""
    return initialize(tmp_path / "test.books", SAMPLE_ACCOUNTS)