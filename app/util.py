from __future__ import annotations

from collections.abc import Callable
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

from app.core.mutate import set_entry_status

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
    item.setData(Qt.ItemDataRole.TextAlignmentRole, int(Qt.AlignmentFlag.AlignRight))
    return item


def status_item(status: str, fitid: str | None = None) -> QTableWidgetItem:
    """A centered table item showing an entry's single-char status.

    When the entry has a FITID, hovering the cell shows it as a tooltip.
    """
    item = QTableWidgetItem(status)
    item.setData(Qt.ItemDataRole.TextAlignmentRole, int(Qt.AlignmentFlag.AlignCenter))
    if fitid:
        item.setToolTip(f"FITID: {fitid}")
    return item


def toggle_status(current: str) -> str | None:
    """The status a click on the status cell should set, or None for none.

    Clicking alternates between " " (unset) and "C" (cleared); an entry
    that is "R" (reconciled) is locked and returns None.
    """
    if current == "R":
        return None
    return "C" if current == " " else " "


class StatusToggleMixin:
    """Click-to-toggle behavior for a table's status column.

    Mixed into QTableWidget subclasses that display entries with a
    single-char status flag. The host table must provide a COL_STATUS
    column index, a _rows list of entry rows, and a _repaint() method.
    """

    # Interface the host table must supply; declared here so the mixin
    # type-checks on its own.
    COL_STATUS: int
    _rows: list
    item: Callable[[int, int], QTableWidgetItem | None]
    _repaint: Callable[[], None]

    def _on_cell_clicked(self, row: int, column: int) -> None:
        """Toggle the status of the entry whose status cell was clicked.

        Clicking alternates " " and "C"; an "R" (reconciled) entry is
        left unchanged. Cells that carry no entry — such as the daybook's
        sub-row placeholders — are ignored.
        """
        if column != self.COL_STATUS:
            return
        item = self.item(row, self.COL_STATUS)
        if item is None:
            return
        entry = item.data(Qt.ItemDataRole.UserRole)
        if entry is None:
            return
        new_status = toggle_status(entry.status)
        if new_status is None:
            return
        set_entry_status(entry.entry_id, new_status)
        for i, current in enumerate(self._rows):
            if current is entry:
                self._rows[i] = entry._replace(status=new_status)
                break
        self._repaint()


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
