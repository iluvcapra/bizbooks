"""The startup chooser: how a session begins.

A proper window rather than a message box, and its options are rows of
a table: click selects a row, a double-click or Enter confirms it, and
Escape cancels. When the caller supplies a remembered document, a third
row offers to reopen it. The outcome is read from ``choice()`` after
``exec()``.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QKeyEvent, QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.gui.windows import APP_NAME

# The static rows of the choice table: (option key, title, description).
# The keys are what choice() returns and what the launch flow dispatches
# on; a "last" row is appended when a remembered document is offered.
# The labels are translated when the dialog is built, not at import time.


class StartupDialog(QDialog):
    """Asks how to start: open an existing document, create a new one,
    or reopen the last one.

    The options are rows of a table rather than buttons: click selects
    a row, a double-click or Enter confirms it, and Escape cancels. The
    "last document" row appears only when a last document is given. The
    dialog centers itself on the primary screen.
    """

    def __init__(
        self, parent: QWidget | None = None, last_document: str | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(APP_NAME)
        self._choice: str | None = None
        self._build(last_document)

    def choice(self) -> str | None:
        """The chosen option ("open", "new", or "last"), or None if
        cancelled.
        """
        return self._choice

    def _build(self, last_document: str | None) -> None:
        layout = QVBoxLayout(self)

        layout.addWidget(QLabel(self.tr("How would you like to start?")))
        hint = QLabel(
            self.tr(
                "Double-click a choice, or select it and press Enter. "
                "Escape cancels."
            )
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        rows = [
            (
                "open",
                self.tr("Open an existing document…"),
                self.tr("Choose a .books file to open"),
            ),
            (
                "new",
                self.tr("Create a new document…"),
                self.tr("Choose where to save a new .books file"),
            ),
        ]
        if last_document is not None:
            rows.append(
                ("last", self.tr("Open the last document…"), str(last_document))
            )
        self._rows = rows

        table = QTableWidget(len(rows), 2)
        # The table is a chooser, not an editor.
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        header.setVisible(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        for row, (_key, title, description) in enumerate(rows):
            table.setItem(row, 0, QTableWidgetItem(title))
            table.setItem(row, 1, QTableWidgetItem(description))

        table.itemDoubleClicked.connect(lambda item: self._choose(item.row()))
        # Highlight the first option so Enter confirms straight away.
        table.selectRow(0)

        layout.addWidget(table)
        self.resize(520, 200)

        self.table = table

    def _choose(self, row: int) -> None:
        self._choice = self._rows[row][0]
        self.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # Enter (or the numpad's) confirms the selected row, standing in
        # for a button. Other keys — Escape included — pass through to
        # QDialog's default handling.
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            row = self.table.currentRow()
            if row >= 0:
                self._choose(row)
                return
        super().keyPressEvent(event)

    def showEvent(self, event: QShowEvent) -> None:
        # The dialog's parent (the main window) is hidden while the
        # prompt is up, so positioning relative to it is meaningless;
        # center on the primary screen instead. showEvent is where the
        # final size is known, so the centering is exact.
        super().showEvent(event)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            self.move(available.center() - self.rect().center())


def prompt_for_startup_choice(
    parent: QWidget | None = None, last_document: str | None = None
) -> str | None:
    """Show the startup chooser; "open", "new", "last", or None if
    cancelled.
    """
    dialog = StartupDialog(parent, last_document=last_document)
    dialog.exec()
    return dialog.choice()