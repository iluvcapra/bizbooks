import os

# Force Qt's headless platform so widget tests run without a display.
# Must be set before PySide6 is imported anywhere in the test session.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

import app.core.database as database_module
from app.core.database import initialize
from app.core.sample_data import SAMPLE_ACCOUNTS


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