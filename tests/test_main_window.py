from __future__ import annotations

import pytest

import app.core.database as database_module
from app.core.database import initialize
from app.core.sample_data import SAMPLE_ACCOUNTS
from app.main_window import MainWindow


@pytest.fixture
def initialized_db(tmp_path):
    """Activate a default database for the window to query at build time.

    MainWindow's chart-of-accounts view reads through the module-level
    session_scope(), so the process-wide default must exist. Reset it
    afterwards so other tests don't inherit a stale database.
    """
    db = initialize(tmp_path / "test.books", SAMPLE_ACCOUNTS)
    yield db
    database_module._default_db = None


def test_main_window_builds_with_all_sources(qtbot, initialized_db):
    window = MainWindow()
    qtbot.addWidget(window)

    assert window.windowTitle() == "Qt Test"
    assert window.sources_list.count() == 3


def test_main_window_title_includes_document_name(qtbot, initialized_db, tmp_path):
    window = MainWindow(str(tmp_path / "ledger.books"))
    qtbot.addWidget(window)

    assert window.windowTitle() == "ledger.books — Qt Test"