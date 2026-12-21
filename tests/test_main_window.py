#pyright: reportOptionalMemberAccess=false
from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QKeySequence
from PySide6.QtWidgets import QComboBox, QDialog, QLineEdit, QListWidget, QMessageBox
from sqlalchemy import create_engine, select, text

from app.core.config import last_document
from app.core.database import Database, initialize, session_scope
from app.core.sample_data import SAMPLE_ACCOUNTS
from app.core.schema import Account, Entry, Settings, Transaction
from app.core.settings import get_setting
from app.ingest.qfx import import_qfx
from app.ingest.receipts import import_receipts
from app.reports.profile import (
    CompanyProfile,
    get_company_profile,
    set_company_profile,
)
from app.sections.chart_of_accounts import ChartOfAccountsItem
from app.sections.contacts import ContactsItem
from app.sections.import_review import ImportReviewItem
from app.sections.ledger import LedgerItem
from app.sections.receipts import ReceiptsItem
from app.sections.reports import ReportsItem
from app.sections.statements import StatementsSourceItem
from app.windows.main_window import (
    MainWindow,
    _ensure_document_extension,
    prompt_for_database,
    prompt_for_new_database,
)
from app.windows.startup import StartupDialog


def test_main_window_builds_with_all_sources(qtbot, initialized_db):
    window = MainWindow()
    qtbot.addWidget(window)

    assert window.windowTitle() == "BizBooks"
    assert window.sources_list.count() == 7


def test_main_window_title_includes_document_name(qtbot, initialized_db, tmp_path):
    window = MainWindow(str(tmp_path / "ledger.books"))
    qtbot.addWidget(window)

    assert window.windowTitle() == "ledger.books — BizBooks"


# --- Document path helper ---


def test_ensure_document_extension_appends_when_missing():
    assert _ensure_document_extension("/tmp/ledger") == "/tmp/ledger.books"


def test_ensure_document_extension_keeps_existing_suffix():
    assert _ensure_document_extension("/tmp/ledger.books") == "/tmp/ledger.books"
    assert _ensure_document_extension("/tmp/ledger.sqlite") == "/tmp/ledger.sqlite"


# --- Startup choice dialog ---


def test_startup_dialog_lists_both_choices(qtbot):
    dialog = StartupDialog()
    qtbot.addWidget(dialog)

    assert dialog.table.rowCount() == 2
    # The first option is highlighted, so Enter confirms straight away.
    assert dialog.table.currentRow() == 0
    assert dialog.choice() is None


def test_startup_dialog_double_click_confirms(qtbot):
    dialog = StartupDialog()
    qtbot.addWidget(dialog)

    dialog.table.itemDoubleClicked.emit(dialog.table.item(1, 0))
    assert dialog.choice() == "new"


def test_startup_dialog_enter_confirms_selection(qtbot):
    dialog = StartupDialog()
    qtbot.addWidget(dialog)

    # The key reaches the dialog through the table: unhandled keys
    # propagate up the widget hierarchy, as they do for Escape in
    # everyday use.
    dialog.table.selectRow(1)
    qtbot.keyClick(dialog.table, Qt.Key.Key_Return)
    assert dialog.choice() == "new"


def test_startup_dialog_escape_cancels(qtbot):
    dialog = StartupDialog()
    qtbot.addWidget(dialog)

    qtbot.keyClick(dialog.table, Qt.Key.Key_Escape)
    assert dialog.choice() is None


def test_startup_dialog_centers_on_primary_screen(qtbot):
    """The dialog lands centered on the primary screen — its parent
    (the main window) is hidden, so parent-relative positioning would
    be meaningless."""
    dialog = StartupDialog()
    qtbot.addWidget(dialog)
    dialog.show()

    screen = QGuiApplication.primaryScreen()
    assert screen is not None
    # The offscreen platform nudges windows a couple of pixels after
    # show, so allow a little slack; a genuinely uncentred dialog would
    # miss by far more than this.
    offset = dialog.geometry().center() - screen.availableGeometry().center()
    assert offset.manhattanLength() <= 8


def test_startup_dialog_offers_last_document(qtbot):
    """The remembered document appears as a third row when given."""
    dialog = StartupDialog(last_document="/tmp/ledger.books")
    qtbot.addWidget(dialog)

    assert dialog.table.rowCount() == 3
    assert dialog.table.item(2, 1).text() == "/tmp/ledger.books"

    dialog.table.itemDoubleClicked.emit(dialog.table.item(2, 0))
    assert dialog.choice() == "last"


def test_open_document_records_last_document(qtbot, tmp_path):
    """Activating a document records it as the last one opened."""
    window = MainWindow()
    qtbot.addWidget(window)

    path = tmp_path / "ledger.books"
    assert window.open_document(str(path)) is True
    assert last_document() == str(path.resolve())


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
    assert [action.text() for action in menubar.actions()] == [
        "&File",
        "&Settings",
        "&Help",
    ]

    file_texts = [
        action.text()
        for action in menubar.actions()[0].menu().actions()  # pyright: ignore[reportAttributeAccessIssue]
        if action.text()
    ]
    assert file_texts == ["&New...", "&Open...", "E&xit"]

    settings_texts = [
        action.text()
        for action in menubar.actions()[1].menu().actions()  # pyright: ignore[reportAttributeAccessIssue]
        if action.text()
    ]
    assert settings_texts == ["&Company..."]

    help_texts = [
        action.text()
        for action in menubar.actions()[2].menu().actions()  # pyright: ignore[reportAttributeAccessIssue]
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


def test_edit_company_profile_saves(qtbot, initialized_db, monkeypatch):
    """The Settings action edits the document's company profile."""
    window = MainWindow()
    qtbot.addWidget(window)

    set_company_profile("Old Co", date(2024, 1, 1))
    old = CompanyProfile(name="Old Co", fiscal_year_end=date(2024, 1, 1))
    new = CompanyProfile(name="New Co", fiscal_year_end=date(2025, 12, 31))

    prefilled: list = []

    class _FakeDialog:
        def __init__(self, parent=None, profile=None):
            prefilled.append(profile)

        def exec(self):
            return QDialog.DialogCode.Accepted

        def company_profile(self):
            return new

    monkeypatch.setattr("app.windows.main_window.CompanyDialog", _FakeDialog)
    window._on_edit_company_profile()

    # The dialog opened pre-filled with the document's current profile...
    assert prefilled == [old]
    # ...and accepting wrote the edited profile back to its settings.
    assert get_company_profile() == new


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
    monkeypatch.setattr(
        "app.windows.main_window.prompt_for_company_profile",
        lambda parent=None: CompanyProfile(
            name="Acme Co", fiscal_year_end=date(2025, 12, 31)
        ),
    )
    window._on_new_database()

    assert path.exists()
    assert window.windowTitle() == "ledger.books — BizBooks"
    # The wizard's answers land in the new document's settings.
    profile = get_company_profile()
    assert profile is not None
    assert profile.name == "Acme Co"
    assert profile.fiscal_year_end == date(2025, 12, 31)


def test_on_new_database_cancelled(qtbot, initialized_db, monkeypatch):
    window = MainWindow()
    qtbot.addWidget(window)
    monkeypatch.setattr(
        "app.windows.main_window.prompt_for_new_database", lambda parent=None: None
    )
    window._on_new_database()
    assert window.windowTitle() == "BizBooks"


def test_on_new_database_wizard_cancelled(
    qtbot, initialized_db, tmp_path, monkeypatch
):
    window = MainWindow()
    qtbot.addWidget(window)

    path = tmp_path / "ledger.books"
    monkeypatch.setattr(
        "app.windows.main_window.prompt_for_new_database", lambda parent=None: str(path)
    )
    monkeypatch.setattr(
        "app.windows.main_window.prompt_for_company_profile", lambda parent=None: None
    )
    window._on_new_database()

    # Cancelling the wizard abandons the whole flow: no document is created.
    assert not path.exists()
    assert window.windowTitle() == "BizBooks"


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
    assert window.windowTitle() == "existing.books — BizBooks"


def test_on_open_database_cancelled(qtbot, initialized_db, monkeypatch):
    window = MainWindow()
    qtbot.addWidget(window)
    monkeypatch.setattr(
        "app.windows.main_window.prompt_for_database", lambda parent=None: None
    )
    window._on_open_database()
    assert window.windowTitle() == "BizBooks"


# --- Launch: window before document ---


def test_window_without_database_shows_empty_detail(qtbot):
    """The window can be built before any document is chosen.

    The sources' detail views query the database directly, so with no
    database active the pane must stay empty rather than raise.
    """
    window = MainWindow()
    qtbot.addWidget(window)

    assert window.sources_list.currentRow() == 0
    assert window.detail_pane._content_layout.count() == 0


def test_open_document_activates_and_builds_detail(qtbot, tmp_path):
    window = MainWindow()
    qtbot.addWidget(window)

    path = tmp_path / "ledger.books"
    assert window.open_document(str(path)) is True
    assert window.windowTitle() == "ledger.books — BizBooks"
    # The detail pane, empty for lack of a database, was rebuilt
    # against the new document.
    assert window.detail_pane._content_layout.count() == 1


def test_open_document_failure_reports_and_keeps_window(
    qtbot, tmp_path, monkeypatch
):
    reported = []
    monkeypatch.setattr(
        QMessageBox, "critical", lambda *args: reported.append(args)
    )

    path = tmp_path / "real.books"
    initialize(path, SAMPLE_ACCOUNTS)
    window = MainWindow(str(path))
    qtbot.addWidget(window)

    # A directory cannot be opened as a SQLite database.
    blocked = tmp_path / "not-a-db"
    blocked.mkdir()
    assert window.open_document(str(blocked)) is False

    assert len(reported) == 1
    # The window still shows the document it had.
    assert window.windowTitle() == "real.books — BizBooks"


def test_open_document_refuses_newer_schema_and_keeps_window(
    qtbot, tmp_path, monkeypatch
):
    reported = []
    monkeypatch.setattr(
        QMessageBox, "critical", lambda *args: reported.append(args)
    )

    path = tmp_path / "real.books"
    initialize(path, SAMPLE_ACCOUNTS)
    window = MainWindow(str(path))
    qtbot.addWidget(window)

    future = tmp_path / "future.books"
    future_db = Database.create(future)
    future_db.dispose()
    engine = create_engine(f"sqlite:///{future}")
    with engine.begin() as connection:
        connection.execute(
            text("update alembic_version set version_num = '9999'")
        )
    engine.dispose()

    assert window.open_document(str(future)) is False
    assert len(reported) == 1
    assert "newer version" in str(reported[0][-1])
    assert window.windowTitle() == "real.books — BizBooks"


def test_activate_database_rebuilds_current_detail(qtbot, tmp_path):
    """Switching documents rebuilds the detail of the current source.

    The same source is selected across the switch, so no selection
    signal fires; the refresh must rebuild the pane against the new
    document instead of leaving the old one's view in place.
    """
    path_a = tmp_path / "a.books"
    path_b = tmp_path / "b.books"
    initialize(path_a, SAMPLE_ACCOUNTS)

    window = MainWindow(str(path_a))
    qtbot.addWidget(window)
    before = window.detail_pane._content_layout.itemAt(0).widget()

    window._activate_database(str(path_b))
    after = window.detail_pane._content_layout.itemAt(0).widget()

    assert after is not before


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


def test_contacts_source_shows_its_detail(qtbot, initialized_db):
    window = MainWindow()
    qtbot.addWidget(window)

    row, source = _source_row(window, ContactsItem)
    assert source.name == "Contacts"

    window.sources_list.setCurrentRow(row)
    assert window.detail_pane._content_layout.count() == 1
    # The contacts detail view is showing: it carries a search box.
    assert window.detail_pane.findChild(QLineEdit) is not None


def test_receipts_source_shows_its_detail(qtbot, initialized_db):
    window = MainWindow()
    qtbot.addWidget(window)

    row, source = _source_row(window, ReceiptsItem)
    assert source.name == "Receipts"

    window.sources_list.setCurrentRow(row)
    assert window.detail_pane._content_layout.count() == 1
    # The receipts detail view is showing: it carries a search box.
    assert window.detail_pane.findChild(QLineEdit) is not None


def test_reports_source_shows_its_detail(qtbot, initialized_db):
    window = MainWindow()
    qtbot.addWidget(window)

    row, source = _source_row(window, ReportsItem)
    assert source.name == "Reports"

    window.sources_list.setCurrentRow(row)
    assert window.detail_pane._content_layout.count() == 1
    # The reports detail view is showing: it carries a template list.
    assert window.detail_pane.findChild(QListWidget) is not None


# --- UI state persistence ---


# Settings keys UiStateMixin writes for MainWindow, qualified by the
# window's class name.
_GEOMETRY_KEY = "MainWindow.geometry"
_LAST_SOURCE_KEY = "MainWindow.last_source"


def test_ui_state_round_trip(qtbot, tmp_path):
    """Geometry and the last source survive a close-and-reopen cycle."""
    db_path = tmp_path / "ledger.books"
    initialize(db_path, SAMPLE_ACCOUNTS)

    window = MainWindow(str(db_path))
    qtbot.addWidget(window)
    window.show()
    window.setGeometry(50, 60, 1024, 768)
    statements_row, _ = _source_row(window, StatementsSourceItem)
    window.sources_list.setCurrentRow(statements_row)
    window.close()

    assert get_setting(_GEOMETRY_KEY) == {
        "x": 50,
        "y": 60,
        "width": 1024,
        "height": 768,
        "maximized": False,
    }
    assert get_setting(_LAST_SOURCE_KEY) == {"class": "StatementsSourceItem"}

    # A new window on the same document restores both.
    restored = MainWindow(str(db_path))
    qtbot.addWidget(restored)
    assert restored.geometry().getRect() == (50, 60, 1024, 768)
    assert restored.sources_list.currentRow() == statements_row


def test_activate_database_saves_outgoing_state(qtbot, tmp_path):
    """Switching documents persists the old UI state before the swap."""
    path_a = tmp_path / "a.books"
    path_b = tmp_path / "b.books"
    initialize(path_a, SAMPLE_ACCOUNTS)

    window = MainWindow(str(path_a))
    qtbot.addWidget(window)
    window.setGeometry(100, 100, 800, 600)
    ledger_row, _ = _source_row(window, LedgerItem)
    window.sources_list.setCurrentRow(ledger_row)

    window._activate_database(str(path_b))

    # The new document is fresh: no settings of its own yet.
    assert get_setting(_GEOMETRY_KEY) is None
    assert get_setting(_LAST_SOURCE_KEY) is None

    # The outgoing document holds the state from before the switch.
    db_a = Database.create(path_a)
    try:
        with db_a.session_scope() as session:
            geometry = session.get(Settings, _GEOMETRY_KEY)
            assert geometry is not None
            assert geometry.value == {
                "x": 100,
                "y": 100,
                "width": 800,
                "height": 600,
                "maximized": False,
            }
            source = session.get(Settings, _LAST_SOURCE_KEY)
            assert source is not None
            assert source.value == {"class": "LedgerItem"}
    finally:
        db_a.dispose()


def test_maximized_state_round_trip(qtbot, tmp_path):
    """A maximized window restores maximized, keeping its normal size."""
    db_path = tmp_path / "ledger.books"
    initialize(db_path, SAMPLE_ACCOUNTS)

    window = MainWindow(str(db_path))
    qtbot.addWidget(window)
    window.show()
    window.resize(800, 600)
    window.showMaximized()
    assert window.isMaximized()
    window.close()

    geometry = get_setting(_GEOMETRY_KEY)
    assert geometry is not None
    assert geometry["maximized"] is True
    # The pre-maximized size survives, so un-maximizing returns to it.
    assert geometry["width"] == 800
    assert geometry["height"] == 600

    restored = MainWindow(str(db_path))
    qtbot.addWidget(restored)
    assert restored.isMaximized()
    assert restored.geometry().width() == 800
    assert restored.geometry().height() == 600


def test_import_badge_counts_pending_review(qtbot, initialized_db):
    """The Import source's label counts the lines awaiting review."""
    window = MainWindow()
    qtbot.addWidget(window)

    # A manual entry the first imported line matches makes it a
    # tentative match; the rest park. Both await review, so all 20
    # lines count.
    cash_id = _account_id("Cash")
    with session_scope() as session:
        cash = session.get(Account, cash_id)
        entry = Entry(amount=Decimal("3850.00"), name="My deposit")
        entry.transaction = Transaction(date=date(2025, 1, 2))
        cash.entries.append(entry)
    qfx_path = (
        Path(__file__).parent / "test_files" / "sample-bank-statement.qfx"
    )
    import_qfx(qfx_path, Account(id=cash_id), initialized_db)

    window._refresh_import_badge()

    row, _source = _source_row(window, ImportReviewItem)
    item = window.sources_list.item(row)
    assert item.text() == "Import (20)"


def test_import_badge_is_plain_when_nothing_is_parked(qtbot, initialized_db):
    """With no lines awaiting review, the Import source carries no count."""
    window = MainWindow()
    qtbot.addWidget(window)

    window._refresh_import_badge()

    row, _source = _source_row(window, ImportReviewItem)
    item = window.sources_list.item(row)
    assert item.text() == "Import"


def test_receipts_badge_counts_pending_receipts(
    qtbot, initialized_db, tmp_path
):
    """The Receipts source's label counts the receipts awaiting booking."""
    path = tmp_path / "receipt.png"
    path.write_bytes(b"png bytes")
    import_receipts([path], initialized_db)

    window = MainWindow()
    qtbot.addWidget(window)

    row, _source = _source_row(window, ReceiptsItem)
    item = window.sources_list.item(row)
    assert item.text() == "Receipts (1)"


def test_receipts_badge_is_plain_when_nothing_is_pending(
    qtbot, initialized_db
):
    """With no pending receipts, the Receipts source carries no count."""
    window = MainWindow()
    qtbot.addWidget(window)

    window._refresh_receipts_badge()

    row, _source = _source_row(window, ReceiptsItem)
    item = window.sources_list.item(row)
    assert item.text() == "Receipts"


def test_receipts_badge_refreshes_when_the_view_reloads(
    qtbot, initialized_db, tmp_path
):
    """The badge tracks the view: rebuilding it refreshes the count."""
    window = MainWindow()
    qtbot.addWidget(window)

    row, _source = _source_row(window, ReceiptsItem)
    assert window.sources_list.item(row).text() == "Receipts"

    path = tmp_path / "receipt.png"
    path.write_bytes(b"png bytes")
    import_receipts([path], initialized_db)

    # Selecting the Receipts source rebuilds it, which refreshes the badge.
    window.sources_list.setCurrentRow(row)
    assert window.sources_list.item(row).text() == "Receipts (1)"


def test_ledger_badge_counts_unbalanced_transactions(qtbot, initialized_db):
    """The Ledger source counts the transactions that are not balanced."""
    cash_id = _account_id("Cash")
    with initialized_db.session_scope() as session:
        cash = session.get(Account, cash_id)
        # Each single-entry transaction is unbalanced.
        for amount in ("100.00", "250.50"):
            session.add(
                Transaction(
                    date=date(2026, 1, 1),
                    entries=[Entry(amount=Decimal(amount), account=cash)],
                )
            )

    window = MainWindow()
    qtbot.addWidget(window)

    row, _source = _source_row(window, LedgerItem)
    item = window.sources_list.item(row)
    assert item.text() == "Ledger (2)"


def test_ledger_badge_ignores_balanced_transactions(qtbot, initialized_db):
    """A balanced transaction is not counted on the Ledger badge."""
    cash_id = _account_id("Cash")
    with initialized_db.session_scope() as session:
        cash = session.get(Account, cash_id)
        # Two legs that cancel balance out, so nothing is counted.
        session.add(
            Transaction(
                date=date(2026, 1, 1),
                entries=[
                    Entry(amount=Decimal("100.00"), account=cash),
                    Entry(amount=Decimal("-100.00"), account=cash),
                ],
            )
        )

    window = MainWindow()
    qtbot.addWidget(window)

    row, _source = _source_row(window, LedgerItem)
    item = window.sources_list.item(row)
    assert item.text() == "Ledger"


def test_ledger_badge_refreshes_when_the_ledger_reloads(qtbot, initialized_db):
    """The badge tracks the ledger: rebuilding the view refreshes it."""
    window = MainWindow()
    qtbot.addWidget(window)

    row, _source = _source_row(window, LedgerItem)
    # No transactions yet: the badge is plain.
    assert window.sources_list.item(row).text() == "Ledger"

    cash_id = _account_id("Cash")
    with initialized_db.session_scope() as session:
        cash = session.get(Account, cash_id)
        session.add(
            Transaction(
                date=date(2026, 1, 1),
                entries=[Entry(amount=Decimal("100.00"), account=cash)],
            )
        )

    # Selecting the Ledger rebuilds it, which refreshes the badge.
    window.sources_list.setCurrentRow(row)
    assert window.sources_list.item(row).text() == "Ledger (1)"