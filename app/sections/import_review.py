from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMenu,
    QMessageBox,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.fetch import ImportedRow, fetch_imported_rows
from app.core.mutate import (
    book_import,
    ignore_import,
    match_import,
    restore_import,
    unmatch_import,
)
from app.core.types import ImportStatus
from app.util import money_item
from app.views.source_item import SourceItem
from app.windows.match_dialog import MatchDialog

# Table columns.
_COL_DATE = 0
_COL_AMOUNT = 1
_COL_NAME = 2
_COL_ACCOUNT = 3
_COL_MEMO = 4
_COL_REFERENCE = 5
_COL_SOURCE = 6
_COL_STATUS = 7
_COLUMN_COUNT = 8

# The status filter's entries: a label and the status it selects. The
# view opens on the parked lines — the ones awaiting a decision.
_STATUS_FILTERS: list[tuple[str, ImportStatus | None]] = [
    ("Awaiting review", ImportStatus.UNMATCHED),
    ("Matched", ImportStatus.MATCHED),
    ("Ignored", ImportStatus.IGNORED),
    ("All", None),
]

# How each status is spelled in the table's Status column.
_STATUS_LABELS = {
    ImportStatus.UNMATCHED: "Awaiting review",
    ImportStatus.MATCHED: "Matched",
    ImportStatus.IGNORED: "Ignored",
}


class ImportReviewItem(SourceItem):
    """The Import Review view: imported lines and the decisions on them.

    A table of the lines QFX and QIF imports recorded, narrowed by a
    status filter and a search box. Right-clicking a line offers its
    actions: an awaiting-review line can be Matched to an existing
    entry, Booked as a fresh one, or Ignored; a matched line can be
    Unmatched, which unlinks it — leaving the entry alive — and puts it
    back in review; an ignored line can be Restored.
    """

    def __init__(self) -> None:
        super().__init__(
            "Import Review", QStyle.StandardPixmap.SP_FileDialogDetailedView
        )
        # Set by the last detail() call: the table the rows live in, and
        # the reload the action handlers run after a database change.
        self._table: QTableWidget
        self._reload_imports: Callable[[], None]

    def detail(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)

        search_edit = QLineEdit()
        search_edit.setPlaceholderText("Search imported transactions...")
        search_edit.setClearButtonEnabled(True)

        status_combo = QComboBox()
        for label, status in _STATUS_FILTERS:
            status_combo.addItem(label, status)

        filter_row = QHBoxLayout()
        filter_row.addWidget(search_edit, 1)
        filter_row.addWidget(status_combo)
        layout.addLayout(filter_row)

        table = QTableWidget(0, _COLUMN_COUNT)
        table.setHorizontalHeaderLabels(
            [
                "Date",
                "Amount",
                "Name",
                "Account",
                "Memo",
                "Reference",
                "Source",
                "Status",
            ]
        )
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(_COL_NAME, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(table, 1)

        self._table = table

        def reload_imports() -> None:
            rows = fetch_imported_rows(
                status=status_combo.currentData(),
                search=search_edit.text().strip() or None,
            )
            table.setRowCount(len(rows))
            for row, imported in enumerate(rows):
                self._fill_row(table, row, imported)

        self._reload_imports = reload_imports

        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(
            lambda pos: self._show_context_menu(table, pos)
        )

        search_edit.textChanged.connect(lambda _text: reload_imports())
        status_combo.currentIndexChanged.connect(
            lambda _index: reload_imports()
        )

        reload_imports()

        return container

    def _fill_row(
        self, table: QTableWidget, row: int, imported: ImportedRow
    ) -> None:
        """Write one imported line into the table's *row*."""
        values = [
            imported.date.isoformat(),
            None,  # the amount cell is a money item
            imported.name or "",
            imported.account_name,
            imported.memo or "",
            imported.reference or "",
            imported.source,
            _STATUS_LABELS[imported.status],
        ]
        for column, value in enumerate(values):
            item = (
                money_item(imported.amount)
                if column == _COL_AMOUNT
                else QTableWidgetItem(value)
            )
            table.setItem(row, column, item)
        # Carry the whole line on the date cell so the context menu knows
        # the row's identity and status.
        table.item(row, _COL_DATE).setData(  # pyright: ignore[reportOptionalMemberAccess]
            Qt.ItemDataRole.UserRole, imported
        )

    def _show_context_menu(self, table: QTableWidget, pos: QPoint) -> None:
        """Show the per-line context menu at a viewport position."""
        item = table.itemAt(pos)
        if item is None:
            return
        # The line travels on the date cell, whatever column was hit.
        date_item = table.item(item.row(), _COL_DATE)
        if date_item is None:
            return
        imported = date_item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(imported, ImportedRow):
            return
        menu = self._build_context_menu(imported)
        menu.exec(table.viewport().mapToGlobal(pos))

    def _build_context_menu(self, imported: ImportedRow) -> QMenu:
        """The actions offered for one imported line.

        Which actions apply follows the line's status: awaiting-review
        lines can be matched, booked, or ignored; matched lines can be
        unmatched; ignored lines can be restored to review.
        """
        menu = QMenu()
        if imported.status is ImportStatus.UNMATCHED:
            match_action = menu.addAction("Match...")
            book_action = menu.addAction("Book")
            ignore_action = menu.addAction("Ignore")
            match_action.triggered.connect(
                lambda: self._match(imported.id)
            )
            book_action.triggered.connect(lambda: self._book(imported.id))
            ignore_action.triggered.connect(lambda: self._ignore(imported.id))
        elif imported.status is ImportStatus.MATCHED:
            unmatch_action = menu.addAction("Unmatch")
            unmatch_action.triggered.connect(
                lambda: self._unmatch(imported.id)
            )
        elif imported.status is ImportStatus.IGNORED:
            restore_action = menu.addAction("Restore")
            restore_action.triggered.connect(
                lambda: self._restore(imported.id)
            )
        return menu

    def _match(self, import_id: int) -> None:
        """Open the picker for a line's counterpart entry."""
        dialog = MatchDialog(self._table, import_id=import_id)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            match_import(import_id, dialog.selected_entry_id())
        except ValueError as exc:
            QMessageBox.warning(
                self._table, "Match Transaction", str(exc)
            )
            return
        self._reload_imports()

    def _book(self, import_id: int) -> None:
        """Book a line as a fresh entry carrying its own fields."""
        try:
            book_import(import_id)
        except ValueError as exc:
            QMessageBox.warning(self._table, "Book Transaction", str(exc))
            return
        self._reload_imports()

    def _ignore(self, import_id: int) -> None:
        """Mark a line as needing no counterpart entry."""
        try:
            ignore_import(import_id)
        except ValueError as exc:
            QMessageBox.warning(self._table, "Ignore Transaction", str(exc))
            return
        self._reload_imports()

    def _unmatch(self, import_id: int) -> None:
        """Unlink a matched line; the entry survives, the line returns
        to review."""
        try:
            unmatch_import(import_id)
        except ValueError as exc:
            QMessageBox.warning(self._table, "Unmatch Transaction", str(exc))
            return
        self._reload_imports()

    def _restore(self, import_id: int) -> None:
        """Return an ignored line to awaiting review."""
        try:
            restore_import(import_id)
        except ValueError as exc:
            QMessageBox.warning(
                self._table, "Restore Transaction", str(exc)
            )
            return
        self._reload_imports()