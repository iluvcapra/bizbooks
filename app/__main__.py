from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from app.core.config import last_document
from app.windows.main_window import (
    MainWindow,
    prompt_for_database,
    prompt_for_new_database,
)
from app.windows.startup import prompt_for_startup_choice


def _bring_to_front(window: MainWindow) -> None:
    window.raise_()
    window.activateWindow()


def _document_from_argv(app: QApplication) -> str | None:
    """The first document path named on the command line, if any.

    QApplication consumes its own options (e.g. -platform), so whatever
    remains in arguments() belongs to the caller.
    """
    args = app.arguments()[1:]
    return args[0] if args else None


def _remembered_document() -> str | None:
    """The last document the app opened, if its file is still on disk."""
    last = last_document()
    if last is None or not Path(last).exists():
        return None
    return last


def _prompt_for_document(window: MainWindow) -> str | None:
    """Ask which document to start with; None if the user cancelled."""
    choice = prompt_for_startup_choice(
        window, last_document=_remembered_document()
    )
    if choice == "open":
        return prompt_for_database(window)
    if choice == "new":
        return prompt_for_new_database(window)
    if choice == "last":
        return last_document()
    return None


def main() -> None:
    app = QApplication(sys.argv)

    # Build the window hidden: the startup dialogs still parent to it —
    # proper window grouping and activation, macOS included — without an
    # empty window flashing up before a document is chosen. It is shown
    # only once a document is active.
    window = MainWindow()

    # A document named on the command line opens directly, skipping the
    # prompt. If it can't be opened, the window reports the failure and
    # the flow falls through to the prompt.
    opened = False
    path = _document_from_argv(app)
    if path is not None:
        opened = window.open_document(path)

    if not opened:
        path = _prompt_for_document(window)
        if path is not None:
            opened = window.open_document(path)

    if not opened:
        # Cancelled at the prompt, or the document could not be opened:
        # nothing meaningful to show.
        return

    window.show()
    _bring_to_front(window)
    # Repeat once the event loop is running: some platforms (notably
    # macOS) settle focus only after the first show pass.
    QTimer.singleShot(0, lambda: _bring_to_front(window))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()