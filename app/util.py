from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QVBoxLayout,
    QWidget,
)


def qdate_to_date(qdate: QDate) -> date:
    """Convert a QDate to a datetime.date.

    Built from components because this PySide6 build's QDate.toPython()
    is untyped (returns object) and toPyDate() does not exist.
    """
    return date(qdate.year(), qdate.month(), qdate.day())


def show_wip_dialog(parent: QWidget, title: str) -> None:
    """Show a placeholder dialog for features that aren't built yet."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("This feature is a work in progress."))
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
    buttons.accepted.connect(dialog.accept)
    layout.addWidget(buttons)
    dialog.exec()