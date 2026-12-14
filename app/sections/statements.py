from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from app.core.database import default_database, session_scope
from app.core.fetch import (
    fetch_account_by_bank_ids,
    fetch_accounts,
    fetch_entries,
)
from app.core.mutate import set_account_bank_ids
from app.core.schema import Account
from app.core.settings import get_setting, set_setting
from app.ingest.qfx import QfxAccountIds, import_qfx, parse_qfx_account_ids
from app.ingest.qif import import_qif
from app.ingest.result import ImportResult
from app.views.date_filter import (
    DateFilter,
    DateFilterSettings,
    date_filter_from_json,
    date_filter_to_json,
)
from app.views.source_item import SourceItem
from app.views.transaction_table import TransactionTable
from app.windows.import_dialog import ImportDialog


class _ViewSettings(NamedTuple):
    """Detail-view settings worth restoring on the next rebuild."""

    account_id: int
    dates: DateFilterSettings


# Settings key under which the detail view stores its last selected
# account and date filters.
_KEY_VIEW = "statements.view"

# Settings key under which the import dialog stores the account the
# last import used, so the next import defaults to it.
_KEY_IMPORT = "statements.import"


def _view_settings_to_json(settings: _ViewSettings) -> dict[str, Any]:
    """Convert view settings to their JSON-storable form."""
    return {"account_id": settings.account_id, **date_filter_to_json(settings.dates)}


def _view_settings_from_json(value: dict[str, Any]) -> _ViewSettings:
    """Rebuild view settings from their JSON-storable form."""
    return _ViewSettings(
        account_id=int(value["account_id"]),
        dates=date_filter_from_json(value),
    )


def _pick_import_file(parent: QWidget) -> str | None:
    """Prompt for a QIF/QFX file to import; None if the user cancelled."""
    path, _ = QFileDialog.getOpenFileName(
        parent,
        "Import transactions",
        "",
        "Quicken files (*.qif *.qfx);;All files (*)",
    )
    return path or None


def _default_import_account(bank_ids: QfxAccountIds | None) -> int | None:
    """The account the import dialog should preselect, or None.

    When the file is a QFX carrying bank identifiers, an account
    recorded with the same pair wins; failing that, the account the last
    import used is the default, restored from the document's settings.
    With nothing to go on, the dialog falls back to its first account.
    """
    if bank_ids is not None:
        matched = fetch_account_by_bank_ids(bank_ids.bank_id, bank_ids.acct_id)
        if matched is not None:
            return matched
    saved = get_setting(_KEY_IMPORT)
    saved_id = saved.get("account_id") if saved is not None else None
    return saved_id if isinstance(saved_id, int) else None


def _show_account_in_view(
    account_combo: QComboBox,
    account_id: int,
    reload_entries: Callable[[], None],
) -> None:
    """Point the statement view at *account_id* after an import.

    Switching the combo reloads via its signal, so only an unchanged
    selection — or one the combo doesn't hold — needs the manual reload.
    """
    index = account_combo.findData(account_id)
    if index >= 0 and index != account_combo.currentIndex():
        account_combo.setCurrentIndex(index)
    else:
        reload_entries()


def _import_message(result: ImportResult) -> str:
    """The completion message for an import result."""
    message = (
        f"Imported {result.imported}"
        f" transaction{'' if result.imported == 1 else 's'}"
    )
    if result.matched:
        message += (
            f", matched {result.matched}"
            f" duplicate{'' if result.matched == 1 else 's'}"
        )
    if result.linked:
        message += (
            f", linked {result.linked}"
            f" existing entr{'y' if result.linked == 1 else 'ies'}"
        )
    if result.review:
        message += f", {result.review} awaiting review"
    return message + "."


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

        date_filter = DateFilter()
        layout.addWidget(date_filter)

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
                dates=date_filter.settings(),
            )
            self._saved_settings = settings
            set_setting(_KEY_VIEW, _view_settings_to_json(settings))

        def reload_entries() -> None:
            index = account_combo.currentIndex()
            if index < 0:
                return
            account_id = int(account_combo.itemData(index))
            remember_settings()
            table.load_entries(
                fetch_entries(
                    account_id, date_filter.start_date(), date_filter.end_date()
                )
            )

        # Statements uses a two-row layout plus the running Balance
        # column; the sub-row shows each transaction's
        # counterparty. "Balance With" books a counterpart leg against
        # the account picked in the menu; the table emits
        # entries_changed and the statement reloads from that.
        table = TransactionTable(identifier="statements")
        table.entries_changed.connect(reload_entries)
        layout.addWidget(table, 1)

        import_button = QPushButton("Import...")
        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(import_button)
        layout.addLayout(button_row)

        def run_import() -> None:
            """Import QIF/QFX transactions into an account picked in a dialog."""
            path = _pick_import_file(container)
            if path is None:
                return
            suffix = Path(path).suffix.lower()
            if suffix not in (".qfx", ".qif"):
                QMessageBox.warning(
                    container, "Import", f"Unsupported file type: {path}"
                )
                return
            db = default_database()
            if db is None:
                QMessageBox.warning(container, "Import", "No database is open.")
                return

            # A QFX carries the bank identifiers of its source account;
            # they preselect a matching account and are recorded on the
            # account the import lands in.
            bank_ids: QfxAccountIds | None = None
            if suffix == ".qfx":
                try:
                    bank_ids = parse_qfx_account_ids(path)
                except OSError as exc:
                    QMessageBox.critical(
                        container, "Import", f"Could not read file:\n{exc}"
                    )
                    return

            dialog = ImportDialog(
                container,
                file_path=path,
                default_account_id=_default_import_account(bank_ids),
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            account_id = dialog.account_id()
            # Remember the pick as this document's default import account.
            set_setting(_KEY_IMPORT, {"account_id": account_id})

            with session_scope() as session:
                account = session.get(Account, account_id)
            if account is None:
                QMessageBox.warning(
                    container, "Import", "The selected account no longer exists."
                )
                return
            importer = import_qfx if suffix == ".qfx" else import_qif
            try:
                result = importer(path, account, db)
            except (OSError, ValueError, ArithmeticError) as exc:
                QMessageBox.critical(container, "Import", f"Import failed:\n{exc}")
                return
            if bank_ids is not None and (bank_ids.bank_id or bank_ids.acct_id):
                set_account_bank_ids(
                    account_id, bank_ids.bank_id, bank_ids.acct_id
                )
            _show_account_in_view(account_combo, account_id, reload_entries)
            QMessageBox.information(container, "Import", _import_message(result))

        # Default filter: "All Entries" (no date filters active). Settings
        # saved from an earlier visit take precedence; with nothing in
        # memory (e.g. a fresh process), fall back to the settings
        # persisted in the document. With nothing saved at all the
        # filters stay inactive.
        saved = self._saved_settings
        if saved is None:
            persisted = get_setting(_KEY_VIEW)
            if persisted is not None:
                saved = _view_settings_from_json(persisted)
                self._saved_settings = saved
        if saved is not None:
            date_filter.restore(saved.dates)

        account_combo.currentIndexChanged.connect(reload_entries)
        import_button.clicked.connect(run_import)
        date_filter.filter_changed.connect(reload_entries)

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