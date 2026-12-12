from __future__ import annotations

import mimetypes
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import cast

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.database import default_database, session_scope
from app.core.fetch import fetch_transaction_ids_with_attachments
from app.core.mutate import set_entry_status
from app.core.schema import Attachment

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


class AttachmentMixin:
    """Attachment behavior for tables that display transactions.

    Mixed into QTableWidget subclasses that display transactions. The
    host table resolves the transaction id for the row under the cursor
    and offers the 'Add attachment...' action via
    _add_attachment_action(); this mixin provides the shared file-picking
    and persistence logic, plus the paperclip indicator shown in the
    attachment column.
    """

    # Transaction ids that currently have an attachment; the host table
    # refreshes this on load via _refresh_attachment_ids().
    _attachment_ids: set[int]

    def _refresh_attachment_ids(self) -> None:
        """Record which transactions currently have attachments."""
        self._attachment_ids = fetch_transaction_ids_with_attachments()

    def _attach_document(self, transaction_id: int) -> None:
        """Prompt for a file and attach it to the given transaction."""
        # The mixin is mixed into a QTableWidget, so self is a QWidget at
        # runtime; the cast lets the type checker see that here.
        parent = cast(QWidget, self)
        path, _ = QFileDialog.getOpenFileName(
            parent, "Add attachment", "", "All files (*)"
        )
        if not path:
            return
        try:
            content = Path(path).read_bytes()
        except OSError as exc:
            QMessageBox.warning(
                parent, "Add attachment", f"Could not read file:\n{exc}"
            )
            return
        mime_type, _ = mimetypes.guess_type(path)
        if default_database() is None:
            QMessageBox.warning(parent, "Add attachment", "No database is open.")
            return
        with session_scope() as session:
            session.add(
                Attachment(
                    title=Path(path).name,
                    content=content,
                    mime_type=mime_type or "application/octet-stream",
                    owner_id=transaction_id,
                    owner_type="Transaction",
                )
            )

    def _add_attachment_action(self, menu: QMenu, transaction_id: int) -> None:
        """Add the 'Add attachment...' action to *menu* for a transaction."""
        action = menu.addAction("Add attachment...")
        action.triggered.connect(
            lambda checked=False, tid=transaction_id: self._attach_document(tid)
        )

    def _attachment_item(self, transaction_id: int) -> QTableWidgetItem:
        """The attachment-column cell: a paperclip when the transaction has one."""
        item = QTableWidgetItem("📎" if transaction_id in self._attachment_ids else "")
        item.setData(
            Qt.ItemDataRole.TextAlignmentRole, int(Qt.AlignmentFlag.AlignCenter)
        )
        return item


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
