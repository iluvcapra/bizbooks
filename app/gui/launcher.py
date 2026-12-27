"""Qt presentation launcher.

The shell entrypoint (``app.__main__``) is presentation-agnostic; this
module owns everything that needs a QApplication: creating it, installing
Qt translators, running the startup flow, and entering the event loop.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from app.core.config import last_document
from app.gui.windows.main_window import MainWindow, prompt_for_database
from app.gui.windows.startup import prompt_for_startup_choice
from app.i18n import install_translators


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


def _prompt_for_document(window: MainWindow) -> bool:
    """Ask which document to start with; True if one was activated."""
    choice = prompt_for_startup_choice(
        window, last_document=_remembered_document()
    )
    if choice == "open":
        path = prompt_for_database(window)
        if path is not None:
            return window.open_document(path)
        return False
    if choice == "new":
        return window.create_new_document()
    if choice == "last":
        path = last_document()
        if path is not None:
            return window.open_document(path)
    return False


def launch(args: Sequence[str] | None = None) -> int:
    """Run the Qt presentation and return the process exit code.

    *args* are the user arguments (without the program name); when None,
    ``sys.argv[1:]`` is used. QApplication receives the program name plus
    these arguments so it can consume its own Qt options.
    """
    user_args = list(sys.argv[1:] if args is None else args)
    program = sys.argv[0] if sys.argv else "bizbooks"
    app = QApplication([program, *user_args])
    # Install translators before any widget is built so every tr() call
    # sees the active catalog.
    install_translators(app)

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
        opened = _prompt_for_document(window)

    if not opened:
        # Cancelled at the prompt, or the document could not be opened:
        # nothing meaningful to show.
        return 0

    window.show()
    _bring_to_front(window)
    # Repeat once the event loop is running: some platforms (notably
    # macOS) settle focus only after the first show pass.
    QTimer.singleShot(0, lambda: _bring_to_front(window))
    return app.exec()
