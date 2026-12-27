from __future__ import annotations

from typing import Any, NamedTuple

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from app.core.fetch import fetch_accounts, fetch_entries
from app.core.settings import get_setting, set_setting
from app.gui.views.date_filter import (
    DateFilter,
    DateFilterSettings,
    date_filter_from_json,
    date_filter_to_json,
)
from app.gui.views.source_item import SourceItem
from app.gui.views.transaction_table import TransactionTable


class _ViewSettings(NamedTuple):
    """Detail-view settings worth restoring on the next rebuild."""

    account_id: int
    dates: DateFilterSettings


# Settings key under which the detail view stores its last selected
# account and date filters.
_KEY_VIEW = "statements.view"


def _view_settings_to_json(settings: _ViewSettings) -> dict[str, Any]:
    """Convert view settings to their JSON-storable form."""
    return {"account_id": settings.account_id, **date_filter_to_json(settings.dates)}


def _view_settings_from_json(value: dict[str, Any]) -> _ViewSettings:
    """Rebuild view settings from their JSON-storable form."""
    return _ViewSettings(
        account_id=int(value["account_id"]),
        dates=date_filter_from_json(value),
    )


class StatementsSourceItem(SourceItem):
    def __init__(self) -> None:
        super().__init__(QStyle.StandardPixmap.SP_FileIcon)
        # Account to preselect in the next detail view, if requested.
        self._pending_account_id: int | None = None
        # Settings from the last visit, restored when the detail view is
        # rebuilt (e.g. after switching to another source and back).
        self._saved_settings: _ViewSettings | None = None

    @property
    def name(self) -> str:
        return QCoreApplication.translate("sources", "Statements")

    def request_account(self, account_id: int) -> None:
        """Ask the next detail view to preselect this account."""
        self._pending_account_id = account_id

    def detail(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)

        selector_row = QHBoxLayout()
        selector_row.addWidget(
            QLabel(QCoreApplication.translate("StatementsSourceItem", "Account:"))
        )
        account_combo = QComboBox()
        selector_row.addWidget(account_combo, 1)
        layout.addLayout(selector_row)

        date_filter = DateFilter()
        layout.addWidget(date_filter)

        for account in fetch_accounts():
            account_combo.addItem(account.label, account.id)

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
