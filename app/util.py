from __future__ import annotations

from datetime import date
from decimal import Decimal

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

# Light gray for the tables' vertical column separators.
GRIDLINE_COLOR = "#dcdcdc"

# Width of the narrow Status column in the entry tables.
STATUS_COLUMN_WIDTH = 30


def qdate_to_date(qdate: QDate) -> date:
    """Convert a QDate to a datetime.date.

    Built from components because this PySide6 build's QDate.toPython()
    is untyped (returns object) and toPyDate() does not exist.
    """
    return date(qdate.year(), qdate.month(), qdate.day())


def money_item(amount: Decimal) -> QTableWidgetItem:
    """A right-aligned table item formatted as currency."""
    item = QTableWidgetItem(f"{amount:,.2f}")
    item.setData(
        Qt.ItemDataRole.TextAlignmentRole, int(Qt.AlignmentFlag.AlignRight)
    )
    return item


def status_item(status: str) -> QTableWidgetItem:
    """A centered table item showing an entry's single-char status."""
    item = QTableWidgetItem(status)
    item.setData(
        Qt.ItemDataRole.TextAlignmentRole, int(Qt.AlignmentFlag.AlignCenter)
    )
    return item


def toggle_status(current: str) -> str | None:
    """The status a click on the status cell should set, or None for none.

    Clicking alternates between " " (unset) and "C" (cleared); an entry
    that is "R" (reconciled) is locked and returns None.
    """
    if current == "R":
        return None
    return "C" if current == " " else " "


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