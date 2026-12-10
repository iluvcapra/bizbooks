from __future__ import annotations

import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from app.core.database import initialize
from app.main_window import (
    MainWindow,
    prompt_for_database,
    prompt_for_new_database,
    prompt_for_startup_choice,
)
from app.sections.sample_accounts import SAMPLE_ACCOUNTS


def _bring_to_front(window: MainWindow) -> None:
    window.raise_()
    window.activateWindow()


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

    initialize(db_path, SAMPLE_ACCOUNTS)

    window = MainWindow(db_path)
    window.show()
    _bring_to_front(window)
    # Repeat once the event loop is running: some platforms (notably
    # macOS) settle focus only after the first show pass.
    QTimer.singleShot(0, lambda: _bring_to_front(window))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()