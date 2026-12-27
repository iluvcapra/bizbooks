from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core import database as database_module
from app.core.fetch import (
    MatchCandidate,
    fetch_imported_record,
    fetch_match_candidates,
)
from app.core.types import EntryStatus
from app.gui.windows.ui_state import UiStateMixin
from app.i18n import format_placeholders
from app.util import money_item

# Table columns of the candidate picker.
_COL_DATE = 0
_COL_AMOUNT = 1
_COL_NAME = 2
_COL_MEMO = 3
_COL_STATUS = 4
_COLUMN_COUNT = 5

def _status_label(status: EntryStatus) -> str:
    """How an entry's status flag is spelled in the picker."""
    if status is EntryStatus.UNSET:
        return QCoreApplication.translate("MatchDialog", "Unset")
    if status is EntryStatus.CLEARED:
        return QCoreApplication.translate("MatchDialog", "Cleared")
    return QCoreApplication.translate("MatchDialog", "Reconciled")


class MatchDialog(UiStateMixin, QDialog):
    """Picks the entry an awaiting-review line or receipt matches.

    Serves an imported line (by *import_id*) and a receipt (by
    *account_id*, *summary*, and optionally *candidates*). The summary
    heads the dialog; below it sits the account's entries, searchable by
    name, memo, or amount text. Entries already claimed by the caller's
    kind of record, and entries in the wrong direction for a receipt,
    appear but stay disabled — one entry stands for at most one bank
    line, and carries at most one receipt — so a search for their name
    finds them, with the reason they cannot be picked.
    The OK button stays disabled until a pickable row is selected, and
    double-clicking a row picks it. selected_entry_id() returns the
    chosen entry. The window's geometry persists in the document's
    settings, like the other dialogs'.
    """

    # Shown on the rows that cannot be picked, and why. Kept as the
    # English source string for callers/tests; the runtime text is
    # translated at the point of use.
    _CLAIMED_TOOLTIP = "Already matched to an imported line"

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        import_id: int | None = None,
        account_id: int | None = None,
        summary: str | None = None,
        candidates: Sequence[MatchCandidate] | None = None,
        title: str | None = None,
        claimed_tooltip: str | None = None,
        wrong_direction_tooltip: str | None = None,
    ) -> None:
        super().__init__(parent)
        self._claimed_tooltip = (
            claimed_tooltip
            if claimed_tooltip is not None
            else self.tr("Already matched to an imported line")
        )
        self._wrong_direction_tooltip = (
            wrong_direction_tooltip
            if wrong_direction_tooltip is not None
            else self.tr("Wrong direction for this receipt")
        )
        if import_id is not None:
            record = fetch_imported_record(import_id)
            if record is None:
                raise ValueError(
                    format_placeholders(
                        self.tr("Imported transaction %1 was not found"),
                        repr(import_id),
                    )
                )
            summary_text = (
                f"{record.date.isoformat()}  {record.amount:,.2f}"
                f"  {record.name or ''}".rstrip()
            )
            candidates_list = fetch_match_candidates(record.account_id)
            default_title = self.tr("Match Imported Transaction")
        else:
            if account_id is None or summary is None:
                raise ValueError(
                    self.tr("A match dialog needs an import or an account")
                )
            summary_text = summary
            candidates_list = (
                list(candidates)
                if candidates is not None
                else fetch_match_candidates(account_id)
            )
            default_title = self.tr("Select Entry")
        self.setWindowTitle(title or default_title)

        summary_label = QLabel(summary_text)
        self._search = QLineEdit()
        self._search.setPlaceholderText(self.tr("Search entries..."))
        self._search.setClearButtonEnabled(True)

        self._table = QTableWidget(0, _COLUMN_COUNT)
        self._table.setHorizontalHeaderLabels(
            [
                self.tr("Date"),
                self.tr("Amount"),
                self.tr("Name"),
                self.tr("Memo"),
                self.tr("Status"),
            ]
        )
        self._table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self._table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._table.verticalHeader().setVisible(False)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(_COL_NAME, QHeaderView.ResizeMode.Stretch)

        search_row = QHBoxLayout()
        search_row.addWidget(self._search, 1)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(summary_label)
        layout.addLayout(search_row)
        layout.addWidget(self._table, 1)
        layout.addWidget(self.buttons)

        self._candidates = candidates_list
        # Why each currently visible row cannot be picked, in table order;
        # None for a pickable row. Rebuilt by _populate.
        self._disabled_reasons: list[str | None] = []
        self._populate()

        self._search.textChanged.connect(lambda _text: self._populate())
        self._table.itemSelectionChanged.connect(self._update_ok_enabled)
        self._table.itemDoubleClicked.connect(
            lambda _item: self._on_double_clicked()
        )
        self._update_ok_enabled()

        # Saving is wired to the finished signal, which fires on every
        # exit path: accept(), reject(), and window close alike.
        self.finished.connect(self._save_ui_state)
        self._restore_ui_state()

    def _persist_enabled(self) -> bool:
        """The dialog persists while any database is open.

        Unlike the main window, the dialog has no document path of its
        own — it is always opened over the active document — so an open
        database is the signal to persist against.
        """
        return database_module.default_database() is not None

    def _populate(self) -> None:
        """Refill the picker with the candidates the search matches."""
        text = self._search.text().strip().casefold()
        visible = [
            candidate
            for candidate in self._candidates
            if not text
            or text in (candidate.name or "").casefold()
            or text in (candidate.memo or "").casefold()
            or text in f"{candidate.amount:,.2f}".casefold()
        ]
        self._disabled_reasons = [
            self._disabled_reason(candidate) for candidate in visible
        ]
        self._table.setRowCount(len(visible))
        for row, candidate in enumerate(visible):
            values = [
                candidate.date.isoformat(),
                None,  # the amount cell is a money item
                candidate.name or "",
                candidate.memo or "",
                _status_label(candidate.status),
            ]
            for column, value in enumerate(values):
                item = (
                    money_item(candidate.amount)
                    if column == _COL_AMOUNT
                    else QTableWidgetItem(value)
                )
                self._table.setItem(row, column, item)
            # Carry the entry id on the date cell so the selection can
            # be read back.
            self._table.item(row, _COL_DATE).setData(  # pyright: ignore[reportOptionalMemberAccess]
                Qt.ItemDataRole.UserRole, candidate.entry_id
            )
            reason = self._disabled_reasons[row]
            if reason is not None:
                # Shown, with the reason, but not pickable — the same
                # show-and-disable pattern the account pickers use for
                # locked accounts.
                for column in range(_COLUMN_COUNT):
                    item = self._table.item(row, column)
                    if item is not None:
                        item.setFlags(Qt.ItemFlag.NoItemFlags)
                        item.setToolTip(reason)
        self._update_ok_enabled()

    def _disabled_reason(self, candidate: MatchCandidate) -> str | None:
        """Why *candidate* cannot be picked, or None if it can."""
        if candidate.claimed:
            return self._claimed_tooltip
        if candidate.wrong_direction:
            return self._wrong_direction_tooltip
        return None

    def _on_double_clicked(self) -> None:
        """Double-clicking a pickable row picks it."""
        row = self._table.currentRow()
        if row >= 0 and self._disabled_reasons[row] is None:
            self.accept()

    def _update_ok_enabled(self) -> None:
        """Enable OK only while a pickable candidate row is selected."""
        row = self._table.currentRow()
        ok_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setEnabled(
                row >= 0 and self._disabled_reasons[row] is None
            )

    def selected_entry_id(self) -> int:
        """The entry the picker currently holds."""
        row = self._table.currentRow()
        if row < 0:
            raise ValueError(self.tr("No entry is selected"))
        reason = self._disabled_reasons[row]
        if reason is not None:
            raise ValueError(reason)
        item = self._table.item(row, _COL_DATE)
        if item is None:
            raise ValueError(self.tr("No entry is selected"))
        return int(item.data(Qt.ItemDataRole.UserRole))