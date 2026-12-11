from __future__ import annotations

import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from app.core.database import (
    Database,
    cleanup_unbalanced_transactions,
    initialize,
)
from app.core.sample_data import SAMPLE_ACCOUNTS, SAMPLE_ENTRIES
from app.main_window import (
    MainWindow,
    prompt_for_database,
    prompt_for_new_database,
    prompt_for_startup_choice,
)


def _bring_to_front(window: MainWindow) -> None:
    window.raise_()
    window.activateWindow()


def _cleanup_on_exit(db: Database) -> None:
    """Sweep out unbalanced transactions and report what was removed.

    Runs from aboutToQuit. The message box is modal, so its nested
    event loop holds the exit open until the user dismisses it.
    """
    count = cleanup_unbalanced_transactions(db)
    if count:
        noun = "transaction" if count == 1 else "transactions"
        QMessageBox.information(
            None, "Exit cleanup", f"Removed {count} unbalanced {noun}."
        )


def main() -> None:
    app = QApplication(sys.argv)

    choice = prompt_for_startup_choice()
    if choice == "open":
        db_path = prompt_for_database()
    elif choice == "new":
        db_path = prompt_for_new_database()
    else:
        # Cancelled at the startup prompt; nothing meaningful to show.
        return
    if not db_path:
        return

    db = initialize(db_path, SAMPLE_ACCOUNTS, SAMPLE_ENTRIES)
    # Sweep out any unbalanced transactions that reached the database
    # outside the ORM's balance check (e.g. via raw SQL) as the app
    # winds down.
    app.aboutToQuit.connect(lambda: _cleanup_on_exit(db))

    window = MainWindow(db_path)
    window.show()
    _bring_to_front(window)
    # Repeat once the event loop is running: some platforms (notably
    # macOS) settle focus only after the first show pass.
    QTimer.singleShot(0, lambda: _bring_to_front(window))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()