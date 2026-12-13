from __future__ import annotations

from pathlib import Path
from typing import Any, NamedTuple

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from app.core.database import default_database, session_scope
from app.core.fetch import DaybookRow, EntryRow, fetch_accounts, fetch_entries
from app.core.mutate import add_balancing_entry
from app.core.schema import Account
from app.core.settings import get_setting, set_setting
from app.ingest.qfx import import_qfx
from app.ingest.qif import import_qif
from app.util import qdate_to_date
from app.views.source_item import SourceItem
from app.views.transaction_table import TransactionTable


class _ViewSettings(NamedTuple):
    """Detail-view settings worth restoring on the next rebuild."""

    account_id: int
    start: QDate
    end: QDate
    start_active: bool
    end_active: bool


# Settings key under which the detail view stores its last selected
# account and date filters.
_KEY_VIEW = "statements.view"


def _view_settings_to_json(settings: _ViewSettings) -> dict[str, Any]:
    """Convert view settings to their JSON-storable form.

    Dates are stored as ISO strings (``yyyy-MM-dd``), the form QDate
    round-trips through JSON without losing precision.
    """
    return {
        "account_id": settings.account_id,
        "start": settings.start.toString(Qt.DateFormat.ISODate),
        "end": settings.end.toString(Qt.DateFormat.ISODate),
        "start_active": settings.start_active,
        "end_active": settings.end_active,
    }


def _view_settings_from_json(value: dict[str, Any]) -> _ViewSettings:
    """Rebuild view settings from their JSON-storable form."""
    return _ViewSettings(
        account_id=int(value["account_id"]),
        start=QDate.fromString(value["start"], Qt.DateFormat.ISODate),
        end=QDate.fromString(value["end"], Qt.DateFormat.ISODate),
        start_active=bool(value["start_active"]),
        end_active=bool(value["end_active"]),
    )


class StatementsSourceItem(SourceItem):
    def __init__(self) -> None:
        super().__init__("Statements", QStyle.StandardPixmap.SP_FileIcon)
        # Account to preselect in the next detail view, if requested.
        self._pending_account_id: int | None = None
        # Settings from the last visit, restored when the detail view is
        # rebuilt (e.g. after switching to another source and back).
        self._saved_settings: _ViewSettings | None = None

    def request_account(self, account_id: int) -> None:
        """Ask the next detail view to preselect this account."""
        self._pending_account_id = account_id

    def detail(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)

        selector_row = QHBoxLayout()
        selector_row.addWidget(QLabel("Account:"))
        account_combo = QComboBox()
        selector_row.addWidget(account_combo, 1)
        layout.addLayout(selector_row)

        filter_row = QHBoxLayout()
        range_button = QPushButton("Range")
        range_menu = QMenu(range_button)
        range_button.setMenu(range_menu)
        filter_row.addWidget(range_button)
        filter_row.addWidget(QLabel("From:"))
        start_edit = QDateEdit()
        start_edit.setCalendarPopup(True)
        start_edit.setDisplayFormat("yyyy-MM-dd")
        filter_row.addWidget(start_edit)
        start_check = QCheckBox()
        filter_row.addWidget(start_check)
        filter_row.addStretch(1)
        filter_row.addWidget(QLabel("To:"))
        end_edit = QDateEdit()
        end_edit.setCalendarPopup(True)
        end_edit.setDisplayFormat("yyyy-MM-dd")
        filter_row.addWidget(end_edit)
        end_check = QCheckBox()
        filter_row.addWidget(end_check)
        layout.addLayout(filter_row)

        accounts = fetch_accounts()
        for account_id, display_name in accounts:
            account_combo.addItem(display_name, account_id)

        def remember_settings() -> None:
            """Record the current controls so a rebuilt view restores them.

            The settings are also persisted to the document, so the next
            session on this document restores them.
            """
            index = account_combo.currentIndex()
            if index < 0:
                return
            settings = _ViewSettings(
                account_id=int(account_combo.itemData(index)),
                start=start_edit.date(),
                end=end_edit.date(),
                start_active=start_check.isChecked(),
                end_active=end_check.isChecked(),
            )
            self._saved_settings = settings
            set_setting(_KEY_VIEW, _view_settings_to_json(settings))

        def reload_entries() -> None:
            index = account_combo.currentIndex()
            if index < 0:
                return
            account_id = int(account_combo.itemData(index))
            remember_settings()
            start = (
                qdate_to_date(start_edit.date()) if start_check.isChecked() else None
            )
            end = qdate_to_date(end_edit.date()) if end_check.isChecked() else None
            table.load_entries(fetch_entries(account_id, start, end))

        def on_balance(entry: DaybookRow | EntryRow, account_id: int) -> None:
            """Book a balancing leg against the chosen account, then reload."""
            index = account_combo.currentIndex()
            source_name = account_combo.itemText(index) if index >= 0 else None
            add_balancing_entry(
                entry.transaction_id,
                account_id,
                entry.entry_id,
                name=entry.name,
                source_account_name=source_name,
            )
            reload_entries()

        # Statements uses the daybook's two-row layout plus the running
        # Balance column; the sub-row shows each transaction's
        # counterparty. "Balance With" books a counterpart leg against
        # the account picked in the menu, then refreshes the statement.
        table = TransactionTable(
            show_balance=True,
            on_balance=on_balance,
            identifier="statements",
        )
        layout.addWidget(table, 1)

        import_button = QPushButton("Import...")
        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(import_button)
        layout.addLayout(button_row)

        def on_start_date_changed(_value: QDate) -> None:
            remember_settings()
            if start_check.isChecked():
                reload_entries()

        def on_end_date_changed(_value: QDate) -> None:
            remember_settings()
            if end_check.isChecked():
                reload_entries()

        def apply_range(start: QDate | None, end: QDate | None) -> None:
            """Set both date fields and activate the filters in one reload."""
            start_edit.blockSignals(True)
            end_edit.blockSignals(True)
            start_check.blockSignals(True)
            end_check.blockSignals(True)
            if start:
                start_edit.setDate(start)
                start_check.setChecked(True)
            else:
                start_check.setChecked(False)

            if end:
                end_edit.setDate(end)
                end_check.setChecked(True)
            else:
                end_check.setChecked(False)

            start_edit.blockSignals(False)
            end_edit.blockSignals(False)
            start_check.blockSignals(False)
            end_check.blockSignals(False)
            reload_entries()

        def run_import() -> None:
            """Import QIF/QFX transactions into the selected account."""
            index = account_combo.currentIndex()
            if index < 0:
                return
            account_id = int(account_combo.itemData(index))
            path, _ = QFileDialog.getOpenFileName(
                container,
                "Import transactions",
                "",
                "Quicken files (*.qif *.qfx);;All files (*)",
            )
            if not path:
                return
            suffix = Path(path).suffix.lower()
            if suffix == ".qfx":
                importer = import_qfx
            elif suffix == ".qif":
                importer = import_qif
            else:
                QMessageBox.warning(
                    container, "Import", f"Unsupported file type: {path}"
                )
                return
            db = default_database()
            if db is None:
                QMessageBox.warning(container, "Import", "No database is open.")
                return
            with session_scope() as session:
                account = session.get(Account, account_id)
            if account is None:
                QMessageBox.warning(
                    container, "Import", "The selected account no longer exists."
                )
                return
            try:
                result = importer(path, account, db)
            except (OSError, ValueError, ArithmeticError) as exc:
                QMessageBox.critical(container, "Import", f"Import failed:\n{exc}")
                return
            reload_entries()
            message = (
                f"Imported {result.imported}"
                f" transaction{'' if result.imported == 1 else 's'}"
            )
            if result.matched:
                message += (
                    f", matched {result.matched}"
                    f" duplicate{'' if result.matched == 1 else 's'}"
                )
            QMessageBox.information(container, "Import", message + ".")

        # Default filter: "All Entries" (no date filters active). Settings
        # saved from an earlier visit take precedence; with nothing in
        # memory (e.g. a fresh process), fall back to the settings
        # persisted in the document.
        today = QDate.currentDate()
        first_of_month = QDate(today.year(), today.month(), 1)
        last_of_month = first_of_month.addMonths(1).addDays(-1)
        saved = self._saved_settings
        if saved is None:
            persisted = get_setting(_KEY_VIEW)
            if persisted is not None:
                saved = _view_settings_from_json(persisted)
                self._saved_settings = saved
        if saved is not None:
            start_edit.setDate(saved.start)
            end_edit.setDate(saved.end)
            start_check.setChecked(saved.start_active)
            end_check.setChecked(saved.end_active)
        else:
            start_check.setChecked(False)
            end_check.setChecked(False)

        range_menu.addAction("All Entries", lambda: apply_range(None, None))
        range_menu.addAction(
            "This Month", lambda: apply_range(first_of_month, last_of_month)
        )
        range_menu.addAction(
            "This Month to Date", lambda: apply_range(first_of_month, today)
        )
        range_menu.addAction(
            "This Year",
            lambda: apply_range(QDate(today.year(), 1, 1), QDate(today.year(), 12, 31)),
        )
        range_menu.addAction(
            "This Year to Date",
            lambda: apply_range(QDate(today.year(), 1, 1), today),
        )
        range_menu.addAction("Custom", lambda: apply_range(None, None))
        account_combo.currentIndexChanged.connect(reload_entries)
        import_button.clicked.connect(run_import)
        start_edit.dateChanged.connect(on_start_date_changed)
        end_edit.dateChanged.connect(on_end_date_changed)
        start_check.toggled.connect(reload_entries)
        end_check.toggled.connect(reload_entries)

        # An explicit request (e.g. "View statement") wins over the saved
        # account; otherwise restore the account from the last visit.
        pending = self._pending_account_id
        self._pending_account_id = None
        wanted = pending
        if wanted is None and self._saved_settings is not None:
            wanted = self._saved_settings.account_id
        if wanted is not None:
            index = account_combo.findData(wanted)
            if index >= 0:
                # Signals stay blocked: the reload below picks up the
                # selection, avoiding a duplicate query per rebuild.
                account_combo.blockSignals(True)
                account_combo.setCurrentIndex(index)
                account_combo.blockSignals(False)

        reload_entries()

        return container
