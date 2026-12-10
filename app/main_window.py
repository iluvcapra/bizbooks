from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction, QFont
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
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
from app.detail_pane import DetailPane
from app.sections.chart_of_accounts import ChartOfAccountsItem
from app.sections.sample_accounts import SAMPLE_ACCOUNTS
from app.source_item import (
    ComputerSourceItem,
    DirectorySourceItem,
    SourceItem,
)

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
    cancel_button.clicked.connect(
        lambda: box.done(QDialog.DialogCode.Rejected)
    )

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
    """Show the open dialog, extended with a Create New button.

    Returns the path of the opened document or — when Create New is used —
    of a newly created one; None if cancelled. The custom button requires
    the Qt dialog instead of the platform's native panel.
    """
    dialog = QFileDialog(parent, "Open database file")
    dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
    dialog.setNameFilter(DOCUMENT_FILTER)
    dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)

    # QFileDialog exposes no API for custom buttons, so add one to its
    # button box and remember when it was the accepted action.
    state = {"create_new": False}
    button_box = dialog.findChild(QDialogButtonBox)
    if button_box is not None:
        create_new_button = button_box.addButton(
            "Create New", QDialogButtonBox.ButtonRole.AcceptRole
        )

        def on_create_new() -> None:
            state["create_new"] = True
            # done() rather than accept(): QFileDialog swallows accept()
            # while the current selection is invalid, which would leave
            # the dialog open and exec() hanging.
            dialog.done(QDialog.DialogCode.Accepted)

        create_new_button.clicked.connect(on_create_new)

    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    if state["create_new"]:
        return prompt_for_new_database(parent)
    files = dialog.selectedFiles()
    return files[0] if files else None


_SAMPLE_SOURCES = [
    ChartOfAccountsItem(),
    DirectorySourceItem(),
    ComputerSourceItem(),
]


class MainWindow(QMainWindow):
    """Main application window."""

    def __init__(self, document_path: str | None = None) -> None:
        super().__init__()
        self.resize(QSize(900, 600))

        self._build_menu()
        self._build_central_widget()
        self._set_document(document_path)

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
        initialize(path, SAMPLE_ACCOUNTS)
        self._set_document(path)

    def _set_document(self, path: str | None) -> None:
        """Sync the window title with the currently open document."""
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

        for source in _SAMPLE_SOURCES:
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

        return pane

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
