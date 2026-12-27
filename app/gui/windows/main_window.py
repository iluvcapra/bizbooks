from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication, QSize, Qt
from PySide6.QtGui import QAction, QCloseEvent, QFont
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QSplitter,
    QStyle,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy.exc import SQLAlchemyError

from app.core.company_accounts import (
    get_designated_accounts,
    set_designated_accounts,
)
from app.core.config import set_last_document
from app.core.database import default_database, initialize
from app.core.fetch import (
    fetch_accounts,
    fetch_pending_receipt_count,
    fetch_pending_review_count,
    fetch_unbalanced_transaction_count,
)
from app.core.migration import SchemaError
from app.core.sample_data import SAMPLE_ACCOUNTS
from app.gui.sections.chart_of_accounts import ChartOfAccountsItem
from app.gui.sections.contacts import ContactsItem
from app.gui.sections.import_review import ImportReviewItem
from app.gui.sections.ledger import LedgerItem
from app.gui.sections.receipts import ReceiptsItem
from app.gui.sections.reconciliation import ReconciliationItem
from app.gui.sections.reports import ReportsItem
from app.gui.sections.statements import StatementsSourceItem
from app.gui.views.detail_pane import DetailPane
from app.gui.views.source_item import (
    SourceItem,
)
from app.gui.windows import APP_NAME, DOCUMENT_EXTENSION
from app.gui.windows.company_dialog import CompanyDialog, prompt_for_company_profile
from app.gui.windows.ui_state import UiStateMixin
from app.i18n import format_placeholders
from app.reports.profile import get_company_profile, set_company_profile

# Documents are SQLite databases stored with this extension.


def _document_filter() -> str:
    """The file-dialog filter for BizBooks documents."""
    return format_placeholders(
        QCoreApplication.translate(
            "MainWindow", "%1 documents (*%2);;All files (*)"
        ),
        APP_NAME,
        DOCUMENT_EXTENSION,
    )


def _ensure_document_extension(path: str) -> str:
    """Append the document extension unless the name already carries one."""
    candidate = Path(path)
    if candidate.suffix:
        return str(candidate)
    return str(candidate.with_suffix(DOCUMENT_EXTENSION))


def prompt_for_new_database(parent: QWidget | None = None) -> str | None:
    """Show the save dialog for creating a new document; None if cancelled."""
    path, _ = QFileDialog.getSaveFileName(
        parent,
        QCoreApplication.translate("MainWindow", "New database file"),
        "",
        _document_filter(),
    )
    if not path:
        return None
    return _ensure_document_extension(path)


def prompt_for_database(parent: QWidget | None = None) -> str | None:
    """Show the platform's native open dialog; None if cancelled."""
    path, _ = QFileDialog.getOpenFileName(
        parent,
        QCoreApplication.translate("MainWindow", "Open database file"),
        "",
        _document_filter(),
    )
    return path or None


_SOURCES = [
    ChartOfAccountsItem(),
    LedgerItem(),
    StatementsSourceItem(),
    ReconciliationItem(),
    ReportsItem(),
    ImportReviewItem(),
    ReceiptsItem(),
    ContactsItem(),
]


class MainWindow(UiStateMixin, QMainWindow):
    """Main application window."""

    # This window's sources list, built in _build_sources_pane; the
    # UiStateMixin source persistence reads it via _sources_list().
    sources_list: QListWidget

    def __init__(self, document_path: str | None = None) -> None:
        super().__init__()
        self.resize(QSize(900, 600))

        self._build_menu()
        self._build_central_widget()
        self._set_document(document_path)
        self._restore_ui_state()

    def _build_menu(self) -> None:
        menubar = self.menuBar()

        file_menu = menubar.addMenu(self.tr("&File"))
        file_menu.menuAction().setObjectName("file_menu")

        new_action = QAction(self.tr("&New..."), self)
        new_action.setObjectName("new_document_action")
        new_action.triggered.connect(self._on_new_database)
        file_menu.addAction(new_action)

        open_action = QAction(self.tr("&Open..."), self)
        open_action.setObjectName("open_document_action")
        open_action.triggered.connect(self._on_open_database)
        file_menu.addAction(open_action)

        file_menu.addSeparator()

        exit_action = QAction(self.tr("E&xit"), self)
        exit_action.setObjectName("exit_action")
        exit_action.setShortcut("Ctrl+Q")
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

        settings_menu = menubar.addMenu(self.tr("&Settings"))
        settings_menu.menuAction().setObjectName("settings_menu")

        company_action = QAction(self.tr("&Company..."), self)
        company_action.setObjectName("company_profile_action")
        company_action.triggered.connect(self._on_edit_company_profile)
        settings_menu.addAction(company_action)
        # The profile lives in the document's settings, so the action is
        # only enabled while a document is open (see _set_document).
        self._company_action = company_action

        help_menu = menubar.addMenu(self.tr("&Help"))
        help_menu.menuAction().setObjectName("help_menu")

        about_action = QAction(self.tr("&About"), self)
        about_action.setObjectName("about_action")
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)

    def _on_new_database(self) -> None:
        self.create_new_document()

    def _on_open_database(self) -> None:
        path = prompt_for_database(self)
        if path:
            self.open_document(path)

    def _on_edit_company_profile(self) -> None:
        """Open the company profile settings dialog and save the result.

        The dialog is pre-filled with the document's current profile;
        accepting writes the edited values back to its settings.
        """
        current = get_company_profile()
        dialog = CompanyDialog(
            self,
            profile=current,
            accounts=fetch_accounts(),
            designated_accounts=get_designated_accounts(),
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            profile = dialog.company_profile()
            set_company_profile(profile.name, profile.fiscal_year_end)
            designated = dialog.designated_accounts()
            set_designated_accounts(
                designated.accounts_payable_id,
                designated.accounts_receivable_id,
            )

    def create_new_document(self) -> bool:
        """Create a new document and make it the active one.

        Walks the new-document flow: choose a save location, fill in the
        company profile, then create and activate the document. The
        profile is written to the new document's settings once it exists.
        Returns True if the document was created and activated; False if
        the user cancelled at the save dialog or the wizard, or the
        document could not be opened.
        """
        path = prompt_for_new_database(self)
        if path is None:
            return False
        profile = prompt_for_company_profile(self)
        if profile is None:
            return False
        if not self.open_document(path):
            return False
        set_company_profile(profile.name, profile.fiscal_year_end)
        return True

    def open_document(self, path: str) -> bool:
        """Activate *path* as this window's document.

        Returns True on success. On failure the error is reported and
        False is returned, leaving the current document in place.
        """
        try:
            self._activate_database(path)
        except (OSError, SQLAlchemyError, SchemaError) as exc:
            # Database failures arrive as SQLAlchemy errors (the driver
            # wraps the rest); OSError covers file-level surprises.
            QMessageBox.critical(
                self,
                APP_NAME,
                format_placeholders(
                    self.tr("Could not open %1.\n\n%2"), path, exc
                ),
            )
            return False
        return True

    def _activate_database(self, path: str) -> None:
        # Persist the outgoing document's UI state while its database is
        # still the default; initialize() below disposes of it.
        self._save_ui_state()
        initialize(path, SAMPLE_ACCOUNTS)
        # Remember this document, so the next startup can offer it.
        set_last_document(path)
        self._set_document(path)
        self._restore_ui_state()
        # The restored source selection may already be current, in which
        # case no signal fired to rebuild the view against the new
        # document; do it explicitly.
        self._refresh_detail()
        # The new document has its own records; re-badge the sources
        # against them.
        self._refresh_source_badges()

    def _refresh_detail(self) -> None:
        """Rebuild the detail pane for the currently selected source.

        Used after switching documents: without this, the pane would
        keep showing the outgoing document's view when the same source
        stays selected across the switch.
        """
        current = self.sources_list.currentItem()
        if current is None:
            return
        source = current.data(Qt.ItemDataRole.UserRole)
        if isinstance(source, SourceItem):
            self.detail_pane.set_detail(source.detail())

    def _set_document(self, path: str | None) -> None:
        """Record the active document and sync the window title."""
        self._document_path = path
        if path is None:
            self.setWindowTitle(APP_NAME)
        else:
            self.setWindowTitle(
                format_placeholders(
                    self.tr("%1 — %2"), Path(path).name, APP_NAME
                )
            )
        # The company profile lives in the document's settings, so the
        # Settings action is only available while a document is open.
        self._company_action.setEnabled(path is not None)

    def _build_central_widget(self) -> None:
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._build_sources_pane())
        splitter.addWidget(self._build_detail_pane())
        # Keep the sources pane at its current width on resize; the
        # detail pane absorbs all growth and shrinkage.
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([280, 620])
        self.setCentralWidget(splitter)

        # Select the first source now that both panes exist.
        self.sources_list.setCurrentRow(0)

    def _build_sources_pane(self) -> QWidget:
        pane = QWidget()
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)

        self.sources_list = QListWidget()
        font = QFont()
        font.setPointSize(13)
        self.sources_list.setFont(font)

        for source in _SOURCES:
            item = QListWidgetItem(source.name)
            item.setData(Qt.ItemDataRole.UserRole, source)
            item.setIcon(self.style().standardIcon(source.icon))
            self.sources_list.addItem(item)

        icon_size = QStyle.PixelMetric.PM_ListViewIconSize

        self.sources_list.setIconSize(QSize(icon_size, icon_size))

        self.sources_list.currentItemChanged.connect(self._on_source_changed)
        layout.addWidget(self.sources_list)

        self._wire_source_navigation()
        self._refresh_source_badges()

        return pane

    def _wire_source_navigation(self) -> None:
        """Route 'View statement' requests from the chart to Statements."""
        chart = next((s for s in _SOURCES if isinstance(s, ChartOfAccountsItem)), None)
        statements = next(
            (s for s in _SOURCES if isinstance(s, StatementsSourceItem)), None
        )
        if chart is not None and statements is not None:
            chart.on_view_statement = lambda account_id: self._show_statement_for(
                statements, account_id
            )
        # The Import and Ledger views refresh the sources-list badges
        # when their counts change — an import or review action for
        # Import, a ledger reload for Ledger.
        import_review = next(
            (s for s in _SOURCES if isinstance(s, ImportReviewItem)), None
        )
        if import_review is not None:
            import_review.on_counts_changed = self._refresh_source_badges
        ledger = next(
            (s for s in _SOURCES if isinstance(s, LedgerItem)), None
        )
        if ledger is not None:
            ledger.on_counts_changed = self._refresh_source_badges
        receipts = next(
            (s for s in _SOURCES if isinstance(s, ReceiptsItem)), None
        )
        if receipts is not None:
            receipts.on_counts_changed = self._refresh_source_badges

    def _refresh_source_badges(self) -> None:
        """Refresh every sources-list badge from the current document."""
        self._refresh_import_badge()
        self._refresh_ledger_badge()
        self._refresh_receipts_badge()

    def _refresh_import_badge(self) -> None:
        """Show how many imported lines await review on the Import source.

        A no-op when no database is open — there are no records to count.
        """
        if default_database() is None or not hasattr(self, "sources_list"):
            return
        count = fetch_pending_review_count()
        for row in range(self.sources_list.count()):
            item = self.sources_list.item(row)
            source = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(source, ImportReviewItem):
                item.setText(
                    source.name
                    if count == 0
                    else format_placeholders(
                        self.tr("%1 (%2)"), source.name, count
                    )
                )

    def _refresh_receipts_badge(self) -> None:
        """Show how many receipts await booking on the Receipts source.

        A no-op when no database is open — there are no receipts to
        count.
        """
        if default_database() is None or not hasattr(self, "sources_list"):
            return
        count = fetch_pending_receipt_count()
        for row in range(self.sources_list.count()):
            item = self.sources_list.item(row)
            source = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(source, ReceiptsItem):
                item.setText(
                    source.name
                    if count == 0
                    else format_placeholders(
                        self.tr("%1 (%2)"), source.name, count
                    )
                )

    def _refresh_ledger_badge(self) -> None:
        """Show how many transactions on the books are unbalanced on the
        Ledger source.

        A no-op when no database is open — there are no transactions to
        count.
        """
        if default_database() is None or not hasattr(self, "sources_list"):
            return
        count = fetch_unbalanced_transaction_count()
        for row in range(self.sources_list.count()):
            item = self.sources_list.item(row)
            source = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(source, LedgerItem):
                item.setText(
                    source.name
                    if count == 0
                    else format_placeholders(
                        self.tr("%1 (%2)"), source.name, count
                    )
                )

    def _show_statement_for(
        self, statements: StatementsSourceItem, account_id: int
    ) -> None:
        """Switch to the Statements source with *account_id* preselected."""
        statements.request_account(account_id)
        for row in range(self.sources_list.count()):
            source = self.sources_list.item(row).data(Qt.ItemDataRole.UserRole)
            if source is statements:
                if self.sources_list.currentRow() == row:
                    # Already current: no signal will fire, so refresh the
                    # detail view directly to apply the pending selection.
                    self.detail_pane.set_detail(statements.detail())
                else:
                    self.sources_list.setCurrentRow(row)
                break

    def _build_detail_pane(self) -> DetailPane:
        self.detail_pane = DetailPane()
        return self.detail_pane

    def _on_source_changed(
        self, current: QListWidgetItem | None, previous: QListWidgetItem | None
    ) -> None:
        if default_database() is None:
            # No database to query yet — e.g. the window was built before
            # the startup prompt resolved a document. The sources' detail
            # views query the database directly, so keep the pane empty.
            self.detail_pane.set_detail(None)
            return
        source = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        if isinstance(source, SourceItem):
            self.detail_pane.set_detail(source.detail())
        else:
            self.detail_pane.set_detail(None)

    def _show_about(self) -> None:
        pass

    def closeEvent(self, event: QCloseEvent) -> None:
        self._save_ui_state()
        super().closeEvent(event)
