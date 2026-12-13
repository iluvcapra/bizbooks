from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSize, Qt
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

from app.core.database import initialize
from app.core.sample_data import SAMPLE_ACCOUNTS
from app.sections.chart_of_accounts import ChartOfAccountsItem
from app.sections.daybook import DaybookSourceItem
from app.sections.ledger import LedgerItem
from app.sections.statements import StatementsSourceItem
from app.views.detail_pane import DetailPane
from app.views.source_item import (
    SourceItem,
)
from app.windows.ui_state import UiStateMixin

_APP_NAME = "Qt Test"

# Documents are SQLite databases stored with this extension.
DOCUMENT_EXTENSION = ".books"
DOCUMENT_FILTER = f"Books documents (*{DOCUMENT_EXTENSION});;All files (*)"


def _ensure_document_extension(path: str) -> str:
    """Append the document extension unless the name already carries one."""
    candidate = Path(path)
    if candidate.suffix:
        return str(candidate)
    return str(candidate.with_suffix(DOCUMENT_EXTENSION))


def prompt_for_startup_choice(parent: QWidget | None = None) -> str | None:
    """Ask whether to open an existing document or create a new one.

    Returns ``"open"``, ``"new"``, or ``None`` if cancelled.
    """
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(_APP_NAME)
    box.setText("How would you like to start?")
    box.setInformativeText("Open an existing document, or create a new one.")

    choice: dict[str, str | None] = {"value": None}

    def pick(value: str) -> Callable[[], None]:
        def handler() -> None:
            choice["value"] = value
            # done() rather than accept(): keeps the outcome explicit and
            # immune to dialogs that validate accept() (see below).
            box.done(QDialog.DialogCode.Accepted)

        return handler

    open_button = box.addButton("Open...", QMessageBox.ButtonRole.AcceptRole)
    new_button = box.addButton("New...", QMessageBox.ButtonRole.ActionRole)
    cancel_button = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)

    open_button.clicked.connect(pick("open"))
    new_button.clicked.connect(pick("new"))
    cancel_button.clicked.connect(lambda: box.done(QDialog.DialogCode.Rejected))

    box.exec()
    return choice["value"]


def prompt_for_new_database(parent: QWidget | None = None) -> str | None:
    """Show the save dialog for creating a new document; None if cancelled."""
    path, _ = QFileDialog.getSaveFileName(
        parent, "New database file", "", DOCUMENT_FILTER
    )
    if not path:
        return None
    return _ensure_document_extension(path)


def prompt_for_database(parent: QWidget | None = None) -> str | None:
    """Show the platform's native open dialog; None if cancelled."""
    path, _ = QFileDialog.getOpenFileName(
        parent, "Open database file", "", DOCUMENT_FILTER
    )
    return path or None


_SOURCES = [
    ChartOfAccountsItem(),
    DaybookSourceItem(),
    LedgerItem(),
    StatementsSourceItem(),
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

        file_menu = menubar.addMenu("&File")

        new_action = QAction("&New...", self)
        new_action.triggered.connect(self._on_new_database)
        file_menu.addAction(new_action)

        open_action = QAction("&Open...", self)
        open_action.triggered.connect(self._on_open_database)
        file_menu.addAction(open_action)

        file_menu.addSeparator()

        exit_action = QAction("E&xit", self)
        exit_action.setShortcut("Ctrl+Q")
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

        help_menu = menubar.addMenu("&Help")

        about_action = QAction("&About", self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)

    def _on_new_database(self) -> None:
        path = prompt_for_new_database(self)
        if path:
            self._activate_database(path)

    def _on_open_database(self) -> None:
        path = prompt_for_database(self)
        if path:
            self._activate_database(path)

    def _activate_database(self, path: str) -> None:
        # Persist the outgoing document's UI state while its database is
        # still the default; initialize() below disposes of it.
        self._save_ui_state()
        initialize(path, SAMPLE_ACCOUNTS)
        self._set_document(path)
        self._restore_ui_state()

    def _set_document(self, path: str | None) -> None:
        """Record the active document and sync the window title."""
        self._document_path = path
        if path is None:
            self.setWindowTitle(_APP_NAME)
        else:
            self.setWindowTitle(f"{Path(path).name} — {_APP_NAME}")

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

        self.sources_list.setIconSize(
            QSize(
                QStyle.PixelMetric.PM_LargeIconSize, QStyle.PixelMetric.PM_LargeIconSize
            )
        )

        self.sources_list.currentItemChanged.connect(self._on_source_changed)
        layout.addWidget(self.sources_list)

        self._wire_source_navigation()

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
