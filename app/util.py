from __future__ import annotations

import mimetypes
import tempfile
from collections.abc import Callable
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import cast

from PySide6.QtCore import QCoreApplication, QDate, Qt, QUrl
from PySide6.QtGui import QDesktopServices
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
from sqlalchemy import and_, or_, select

from app.core.database import default_database, session_scope
from app.core.fetch import fetch_transaction_ids_with_attachments
from app.core.modify.accounts import create_account
from app.core.modify.transactions import set_entry_status
from app.core.schema import Attachment, Entry
from app.core.types import (
    CLEARED_SYMBOL,
    MATCHED_MARK,
    PAPERCLIP_SYMBOL,
    RECONCILED_SYMBOL,
    Amount,
    Debit,
    EntryStatus,
)
from app.i18n import format_placeholders
from app.windows.account_dialog import AccountDialog

# Light gray for the tables' vertical column separators.
GRIDLINE_COLOR = "#dcdcdc"

# Width of the narrow Status column in the entry tables. Sized for the
# status character plus the matched mark beside it.
STATUS_COLUMN_WIDTH = 40

# How each clearing flag is drawn in the Status column.
_STATUS_SYMBOLS = {
    EntryStatus.CLEARED: CLEARED_SYMBOL,
    EntryStatus.RECONCILED: RECONCILED_SYMBOL,
}


def qdate_to_date(qdate: QDate) -> date:
    """Convert a QDate to a datetime.date.

    Built from components because this PySide6 build's QDate.toPython()
    is untyped (returns object) and toPyDate() does not exist.
    """
    return date(qdate.year(), qdate.month(), qdate.day())


def money_item(amount: Amount) -> QTableWidgetItem:
    """A right-aligned table item formatted as currency."""
    item = QTableWidgetItem(f"{amount:,.2f}")
    # An explicit alignment replaces the default AlignLeft|AlignVCenter,
    # so the vertical flag must be set or the text paints top-aligned.
    item.setData(
        Qt.ItemDataRole.TextAlignmentRole,
        int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
    )
    return item


def parse_money(text: str, *, allow_negative: bool = True) -> Decimal | None:
    """Parse a money string into a Decimal, or None when unusable.

    Commas and a leading dollar sign are ignored. With
    ``allow_negative=False`` a negative value is rejected, as the split
    dialog's Debit/Credit columns pick the sign themselves.
    """
    cleaned = text.strip().replace(",", "").lstrip("$")
    if not cleaned:
        return None
    try:
        amount = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not allow_negative and amount < 0:
        return None
    return amount


def money_pair(amount: Debit) -> tuple[str, str]:
    """Split a ledger-scale amount into (debit, credit) display strings.

    Debits show positive, credits their magnitude; a zero amount shows
    in neither column.
    """
    if amount > 0:
        return f"{amount:,.2f}", ""
    if amount < 0:
        return "", f"{-amount:,.2f}"
    return "", ""


def money_cell(text: str) -> QTableWidgetItem:
    """A right-aligned currency cell; empty text leaves it blank."""
    item = QTableWidgetItem(text)
    # See money_item: the vertical flag keeps the text on the same
    # baseline as unaligned cells like Date and Memo.
    item.setData(
        Qt.ItemDataRole.TextAlignmentRole,
        int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
    )
    return item


def status_item(
    status: EntryStatus,
    fitid: str | None = None,
    matched: bool = False,
) -> QTableWidgetItem:
    """A centered table item showing an entry's status and, when it
    stands for an imported bank line, a matched mark.

    The status character carries the clearing flag; a matched entry gains
    the mark beside it — a blank status shows the mark alone. When the
    entry has a FITID, hovering the cell shows it as a tooltip.
    """
    text = _STATUS_SYMBOLS.get(status, str(status))
    if matched:
        # A blank status carries no character of its own, so the mark
        # stands alone rather than trailing a space.
        text = (text if text.strip() else "") + MATCHED_MARK
    item = QTableWidgetItem(text)
    item.setData(Qt.ItemDataRole.TextAlignmentRole, int(Qt.AlignmentFlag.AlignCenter))
    tips: list[str] = []
    if matched:
        tips.append(
            QCoreApplication.translate(
                "util", "Matched to an imported transaction"
            )
        )
    if fitid:
        tips.append(
            format_placeholders(
                QCoreApplication.translate("util", "FITID: %1"), fitid
            )
        )
    if tips:
        item.setToolTip("\n".join(tips))
    return item


def toggle_status(current: EntryStatus) -> EntryStatus | None:
    """The status a click on the status cell should set, or None for none.

    Clicking alternates between UNSET and CLEARED; an entry that is
    RECONCILED is locked and returns None.
    """
    if current == EntryStatus.RECONCILED:
        return None
    return EntryStatus.UNSET if current == EntryStatus.CLEARED else EntryStatus.CLEARED


class StatusToggleMixin:
    """Click-to-toggle behavior for a table's status column.

    Mixed into QTableWidget subclasses that display entries with a
    single-char status flag. The host table must provide a COL_STATUS
    column index and a _repaint() method; the in-memory row update goes
    through _replace_entry(), which block-structured tables override.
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
        left unchanged. Cells that carry no entry — such as the entry
        table's sub-row placeholders — are ignored.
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
        self._replace_entry(entry, new_status)
        self._repaint()

    def _replace_entry(self, entry, new_status: EntryStatus) -> None:
        """Swap the entry's row in _rows for a replaced copy.

        Tables holding their entries inside other objects — blocks of
        rows, say — override this to update the entry where it lives.
        """
        for i, current in enumerate(self._rows):
            if current is entry:
                self._rows[i] = entry._replace(status=new_status)
                break


def attach_document(
    parent: QWidget, owner_type: str, owner_id: int
) -> bool:
    """Prompt for a file and attach it to the given owner.

    Returns True when the file was attached. A read failure or a missing
    database shows a warning and returns False.
    """
    path, _ = QFileDialog.getOpenFileName(
        parent,
        QCoreApplication.translate("AttachmentMixin", "Add attachment"),
        "",
        QCoreApplication.translate("AttachmentMixin", "All files (*)"),
    )
    if not path:
        return False
    try:
        content = Path(path).read_bytes()
    except OSError as exc:
        QMessageBox.warning(
            parent,
            QCoreApplication.translate("AttachmentMixin", "Add attachment"),
            format_placeholders(
                QCoreApplication.translate(
                    "AttachmentMixin", "Could not read file:\n%1"
                ),
                exc,
            ),
        )
        return False
    mime_type, _ = mimetypes.guess_type(path)
    if default_database() is None:
        QMessageBox.warning(
            parent,
            QCoreApplication.translate("AttachmentMixin", "Add attachment"),
            QCoreApplication.translate(
                "AttachmentMixin", "No database is open."
            ),
        )
        return False
    with session_scope() as session:
        session.add(
            Attachment(
                title=Path(path).name,
                content=content,
                mime_type=mime_type or "application/octet-stream",
                owner_id=owner_id,
                owner_type=owner_type,
            )
        )
    return True


def open_attachment_file(title: str, content: bytes) -> None:
    """Write an attachment's bytes to a temp file and open it."""
    temp_dir = tempfile.mkdtemp()
    file_path = Path(temp_dir) / Path(title).name
    file_path.write_bytes(content)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(file_path)))


class AttachmentMixin:
    """Attachment behavior for tables that display transactions.

    Mixed into QTableWidget subclasses that display transactions. The
    host table resolves the transaction id for the row under the cursor
    and offers the 'Add attachment...' action via
    _add_attachment_action(); this mixin provides the shared file-picking
    and persistence logic, plus the paperclip indicator shown in the
    attachment column. Clicking the paperclip unzips the attachment to a
    temp file and opens it with the system's default application.
    """

    # Interface the host table must supply; declared here so the mixin
    # type-checks on its own.
    COL_ATTACHMENT: int
    item: Callable[[int, int], QTableWidgetItem | None]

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
        attach_document(cast(QWidget, self), "Transaction", transaction_id)

    def _add_attachment_action(self, menu: QMenu, transaction_id: int) -> None:
        """Add the 'Add attachment...' action to *menu* for a transaction."""
        action = menu.addAction(
            QCoreApplication.translate("AttachmentMixin", "Add attachment...")
        )
        action.triggered.connect(
            lambda checked=False, tid=transaction_id: self._attach_document(tid)
        )

    def _attachment_item(self, transaction_id: int) -> QTableWidgetItem:
        """The attachment-column cell: a paperclip when the transaction has one."""
        item = QTableWidgetItem(
            PAPERCLIP_SYMBOL if transaction_id in self._attachment_ids else ""
        )
        # Carry the transaction id so a click on this cell can open it.
        item.setData(Qt.ItemDataRole.UserRole, transaction_id)
        item.setData(
            Qt.ItemDataRole.TextAlignmentRole, int(Qt.AlignmentFlag.AlignCenter)
        )
        return item

    def _on_attachment_cell_clicked(self, row: int, column: int) -> None:
        """Open the attachment when the paperclip cell is clicked."""
        if column != self.COL_ATTACHMENT:
            return
        item = self.item(row, self.COL_ATTACHMENT)
        if item is None:
            return
        transaction_id = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(transaction_id, int):
            return
        self._open_attachment(transaction_id)

    def _open_attachment(self, transaction_id: int) -> None:
        """Unzip the transaction's attachment to a temp file and open it.

        The content is stored gzipped but the ORM decompresses it on read,
        so what is written out is the original bytes. The file keeps the
        attachment's title so the system opens it with the right app. A
        transaction's own attachments and those owned by its entries
        (receipts) both count; when there are several, the oldest one is
        opened.
        """
        with session_scope() as session:
            entry_ids = select(Entry.id).where(
                Entry.transaction_id == transaction_id
            )
            attachment = session.execute(
                select(Attachment)
                .where(
                    or_(
                        and_(
                            Attachment.owner_type == "Transaction",
                            Attachment.owner_id == transaction_id,
                        ),
                        and_(
                            Attachment.owner_type == "Entry",
                            Attachment.owner_id.in_(entry_ids),
                        ),
                    )
                )
                .order_by(Attachment.id)
                .limit(1)
            ).scalar_one_or_none()
            if attachment is None:
                return
            title = attachment.title
            content = attachment.content
        open_attachment_file(title, content)


def show_wip_dialog(parent: QWidget, title: str) -> None:
    """Show a placeholder dialog for features that aren't built yet."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    layout = QVBoxLayout(dialog)
    layout.addWidget(
        QLabel(
            QCoreApplication.translate(
                "util", "This feature is a work in progress."
            )
        )
    )
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
    buttons.accepted.connect(dialog.accept)
    layout.addWidget(buttons)
    dialog.exec()


def confirm_delete_transaction(parent: QWidget) -> bool:
    """Ask the user to confirm deleting a transaction.

    Returns True when the user confirms. The prompt is deliberately
    generic: it warns that the transaction will be deleted without
    naming its date or entries.
    """
    answer = QMessageBox.question(
        parent,
        QCoreApplication.translate("util", "Delete Transaction"),
        QCoreApplication.translate(
            "util", "Delete this transaction? This cannot be undone."
        ),
    )
    return answer == QMessageBox.StandardButton.Yes


def create_account_via_dialog(parent: QWidget) -> int | None:
    """Open the account dialog and create the account it describes.

    Returns the new account's id, or None when the user cancelled or
    creation failed — a warning is shown then. The Locked option is
    hidden (allow_lock=False): the account is being created to take a
    transaction, which a locked account would refuse.
    """
    dialog = AccountDialog(parent, allow_lock=False)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    try:
        return create_account(dialog.account_data())
    except ValueError as exc:
        QMessageBox.warning(
            parent, QCoreApplication.translate("util", "New Account"), str(exc)
        )
        return None
