#pyright: reportOptionalMemberAccess=false
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QComboBox, QMessageBox
from sqlalchemy import select

from app.core.database import session_scope
from app.core.schema import Account
from app.sections.chart_of_accounts import ChartOfAccountsItem
from app.sections.statements import StatementsSourceItem
from app.windows.main_window import (
    MainWindow,
    _ensure_document_extension,
    prompt_for_database,
    prompt_for_new_database,
    prompt_for_startup_choice,
)


def test_main_window_builds_with_all_sources(qtbot, initialized_db):
    window = MainWindow()
    qtbot.addWidget(window)

    assert window.windowTitle() == "Qt Test"
    assert window.sources_list.count() == 3


def test_main_window_title_includes_document_name(qtbot, initialized_db, tmp_path):
    window = MainWindow(str(tmp_path / "ledger.books"))
    qtbot.addWidget(window)

    assert window.windowTitle() == "ledger.books — Qt Test"


# --- Document path helper ---


def test_ensure_document_extension_appends_when_missing():
    assert _ensure_document_extension("/tmp/ledger") == "/tmp/ledger.books"


def test_ensure_document_extension_keeps_existing_suffix():
    assert _ensure_document_extension("/tmp/ledger.books") == "/tmp/ledger.books"
    assert _ensure_document_extension("/tmp/ledger.sqlite") == "/tmp/ledger.sqlite"


# --- Startup choice prompt ---


def _click_button_during_exec(target_text: str):
    """A QMessageBox.exec replacement that clicks the named button."""

    def fake_exec(self):
        for button in self.buttons():
            if button.text() == target_text:
                button.click()
                return
        raise AssertionError(f"no button named {target_text!r}")

    return fake_exec


def test_prompt_for_startup_choice_open(monkeypatch):
    monkeypatch.setattr(QMessageBox, "exec", _click_button_during_exec("Open..."))
    assert prompt_for_startup_choice() == "open"


def test_prompt_for_startup_choice_new(monkeypatch):
    monkeypatch.setattr(QMessageBox, "exec", _click_button_during_exec("New..."))
    assert prompt_for_startup_choice() == "new"


def test_prompt_for_startup_choice_cancelled(monkeypatch):
    monkeypatch.setattr(QMessageBox, "exec", _click_button_during_exec("Cancel"))
    assert prompt_for_startup_choice() is None


# --- File dialogs ---


def test_prompt_for_new_database_appends_extension(monkeypatch):
    class FakeFileDialog:
        @staticmethod
        def getSaveFileName(*args, **kwargs):
            return ("/tmp/ledger", "")

    monkeypatch.setattr("app.windows.main_window.QFileDialog", FakeFileDialog)
    assert prompt_for_new_database() == "/tmp/ledger.books"


def test_prompt_for_new_database_cancelled(monkeypatch):
    class FakeFileDialog:
        @staticmethod
        def getSaveFileName(*args, **kwargs):
            return ("", "")

    monkeypatch.setattr("app.windows.main_window.QFileDialog", FakeFileDialog)
    assert prompt_for_new_database() is None


def test_prompt_for_database_returns_path(monkeypatch):
    class FakeFileDialog:
        @staticmethod
        def getOpenFileName(*args, **kwargs):
            return ("/tmp/ledger.books", "")

    monkeypatch.setattr("app.windows.main_window.QFileDialog", FakeFileDialog)
    assert prompt_for_database() == "/tmp/ledger.books"


def test_prompt_for_database_cancelled(monkeypatch):
    class FakeFileDialog:
        @staticmethod
        def getOpenFileName(*args, **kwargs):
            return ("", "")

    monkeypatch.setattr("app.windows.main_window.QFileDialog", FakeFileDialog)
    assert prompt_for_database() is None


# --- Menus ---


def _find_action(menubar, text: str):
    for menu_action in menubar.actions():
        menu = menu_action.menu()
        if menu is None:
            continue
        for action in menu.actions():
            if action.text() == text:
                return action
    raise AssertionError(f"no action named {text!r}")


def test_menu_structure(qtbot, initialized_db):
    window = MainWindow()
    qtbot.addWidget(window)

    menubar = window.menuBar()
    assert [action.text() for action in menubar.actions()] == ["&File", "&Help"]

    file_texts = [
        action.text()
        for action in menubar.actions()[0].menu().actions()  # pyright: ignore[reportAttributeAccessIssue]
        if action.text()
    ]
    assert file_texts == ["&New...", "&Open...", "E&xit"]

    help_texts = [
        action.text()
        for action in menubar.actions()[1].menu().actions()  # pyright: ignore[reportAttributeAccessIssue]
        if action.text()
    ]
    assert help_texts == ["&About"]


def test_exit_action_closes_window(qtbot, initialized_db):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()

    exit_action = _find_action(window.menuBar(), "E&xit")
    assert exit_action.shortcut() == QKeySequence("Ctrl+Q")
    exit_action.trigger()
    assert not window.isVisible()


# --- Creating and opening documents ---


def test_on_new_database_activates_document(
    qtbot, initialized_db, tmp_path, monkeypatch
):
    window = MainWindow()
    qtbot.addWidget(window)

    path = tmp_path / "ledger.books"
    monkeypatch.setattr(
        "app.windows.main_window.prompt_for_new_database", lambda parent=None: str(path)
    )
    window._on_new_database()

    assert path.exists()
    assert window.windowTitle() == "ledger.books — Qt Test"


def test_on_new_database_cancelled(qtbot, initialized_db, monkeypatch):
    window = MainWindow()
    qtbot.addWidget(window)
    monkeypatch.setattr(
        "app.windows.main_window.prompt_for_new_database", lambda parent=None: None
    )
    window._on_new_database()
    assert window.windowTitle() == "Qt Test"


def test_on_open_database_activates_document(
    qtbot, initialized_db, tmp_path, monkeypatch
):
    window = MainWindow()
    qtbot.addWidget(window)

    path = tmp_path / "existing.books"
    monkeypatch.setattr(
        "app.windows.main_window.prompt_for_database", lambda parent=None: str(path)
    )
    window._on_open_database()

    assert path.exists()
    assert window.windowTitle() == "existing.books — Qt Test"


def test_on_open_database_cancelled(qtbot, initialized_db, monkeypatch):
    window = MainWindow()
    qtbot.addWidget(window)
    monkeypatch.setattr(
        "app.windows.main_window.prompt_for_database", lambda parent=None: None
    )
    window._on_open_database()
    assert window.windowTitle() == "Qt Test"


# --- Source navigation ---


def _source_row(window, source_type):
    """Row index and source object of the first source of the given type."""
    for row in range(window.sources_list.count()):
        item = window.sources_list.item(row)
        source = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(source, source_type):
            return row, source
    raise AssertionError(f"no {source_type.__name__} source found")


def _account_id(name: str) -> int:
    with session_scope() as session:
        return session.scalars(select(Account).where(Account.name == name)).one().id


def test_first_source_selected_by_default(qtbot, initialized_db):
    window = MainWindow()
    qtbot.addWidget(window)

    assert window.sources_list.currentRow() == 0
    # The chart's detail view is showing in the pane.
    assert window.detail_pane._content_layout.count() == 1


def test_chart_view_statement_routes_to_statements(qtbot, initialized_db):
    window = MainWindow()
    qtbot.addWidget(window)

    _, chart = _source_row(window, ChartOfAccountsItem)
    assert chart.on_view_statement is not None

    cash_id = _account_id("Cash")
    chart.on_view_statement(cash_id)

    statements_row, _ = _source_row(window, StatementsSourceItem)
    assert window.sources_list.currentRow() == statements_row
    combo = window.detail_pane.findChild(QComboBox)
    assert combo is not None
    assert combo.currentData() == cash_id


def test_show_statement_for_already_current_refreshes_detail(qtbot, initialized_db):
    window = MainWindow()
    qtbot.addWidget(window)

    statements_row, statements = _source_row(window, StatementsSourceItem)
    window.sources_list.setCurrentRow(statements_row)

    before = window.detail_pane._content_layout.itemAt(0).widget()
    cash_id = _account_id("Cash")
    window._show_statement_for(statements, cash_id)
    after = window.detail_pane._content_layout.itemAt(0).widget()

    # The detail pane was rebuilt in place, with the account preselected.
    assert after is not before
    combo = window.detail_pane.findChild(QComboBox)
    assert combo is not None
    assert combo.currentData() == cash_id


def test_on_source_changed(qtbot, initialized_db):
    window = MainWindow()
    qtbot.addWidget(window)

    # A None current item clears the detail pane.
    window._on_source_changed(None, None)
    assert window.detail_pane._content_layout.count() == 0

    # A real source item shows its detail.
    window._on_source_changed(window.sources_list.item(0), None)
    assert window.detail_pane._content_layout.count() == 1


def test_show_about_is_a_noop(qtbot, initialized_db):
    window = MainWindow()
    qtbot.addWidget(window)
    # The about dialog is not built yet; calling it must not raise.
    window._show_about()