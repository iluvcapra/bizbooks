from __future__ import annotations

from app.main_window import MainWindow


def test_main_window_builds_with_all_sources(qtbot, initialized_db):
    window = MainWindow()
    qtbot.addWidget(window)

    assert window.windowTitle() == "Qt Test"
    assert window.sources_list.count() == 3


def test_main_window_title_includes_document_name(qtbot, initialized_db, tmp_path):
    window = MainWindow(str(tmp_path / "ledger.books"))
    qtbot.addWidget(window)

    assert window.windowTitle() == "ledger.books — Qt Test"