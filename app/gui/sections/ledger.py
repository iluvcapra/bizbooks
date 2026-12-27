from __future__ import annotations

from collections.abc import Callable
from typing import Any, NamedTuple

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QPushButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from app.core.fetch import fetch_ledger_transactions
from app.core.settings import get_setting, set_setting
from app.gui.views.date_filter import (
    DateFilter,
    DateFilterSettings,
    date_filter_from_json,
    date_filter_to_json,
)
from app.gui.views.ledger_table import LedgerTable
from app.gui.views.source_item import SourceItem
from app.gui.windows.transaction_window import SplitDialog


class _ViewSettings(NamedTuple):
    """Detail-view settings worth restoring on the next rebuild."""

    dates: DateFilterSettings
    unbalanced_only: bool


# Settings key under which the detail view stores its filters.
_KEY_VIEW = "ledger.view"


def _view_settings_to_json(settings: _ViewSettings) -> dict[str, Any]:
    """Convert view settings to their JSON-storable form."""
    return {
        **date_filter_to_json(settings.dates),
        "unbalanced_only": settings.unbalanced_only,
    }


def _view_settings_from_json(value: dict[str, Any]) -> _ViewSettings:
    """Rebuild view settings from their JSON-storable form."""
    return _ViewSettings(
        dates=date_filter_from_json(value),
        # Documents saved before the checkbox existed have no key.
        unbalanced_only=bool(value.get("unbalanced_only", False)),
    )


class LedgerItem(SourceItem):
    """The Ledger view.

    Displays the complete history, balanced and unbalanced alike: each
    transaction is a row by date, with one sub-row per entry beneath it.
    A date filter narrows the range shown, and a checkbox restricts the
    view to unbalanced transactions.
    """

    def __init__(self) -> None:
        super().__init__(QStyle.StandardPixmap.SP_FileIcon)
        # Settings from the last visit, restored when the detail view is
        # rebuilt (e.g. after switching to another source and back).
        self._saved_settings: _ViewSettings | None = None
        # Set by the host window to refresh the source's unbalanced-
        # transaction badge after the ledger reloads.
        self.on_counts_changed: Callable[[], None] | None = None

    @property
    def name(self) -> str:
        return QCoreApplication.translate("sources", "Ledger")

    def detail(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)

        date_filter = DateFilter()
        layout.addWidget(date_filter)

        unbalanced_check = QCheckBox(
            QCoreApplication.translate(
                "LedgerItem", "Show only unbalanced transactions"
            )
        )
        unbalanced_check.setObjectName("unbalanced_only_check")
        layout.addWidget(unbalanced_check)

        table = LedgerTable()
        layout.addWidget(table, 1)

        # The action sits below the table, right-aligned like the split
        # dialog's own button row.
        new_transaction_button = QPushButton(
            QCoreApplication.translate("LedgerItem", "New Transaction...")
        )
        new_transaction_button.setObjectName("new_transaction_button")
        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(new_transaction_button)
        layout.addLayout(button_row)

        def remember_settings() -> None:
            """Record the current controls so a rebuilt view restores them.

            The settings are also persisted to the document, so the next
            session on this document restores them.
            """
            settings = _ViewSettings(
                dates=date_filter.settings(),
                unbalanced_only=unbalanced_check.isChecked(),
            )
            self._saved_settings = settings
            set_setting(_KEY_VIEW, _view_settings_to_json(settings))

        def reload_transactions() -> None:
            remember_settings()
            transactions = fetch_ledger_transactions(
                date_filter.start_date(), date_filter.end_date()
            )
            if unbalanced_check.isChecked():
                transactions = [t for t in transactions if not t.is_balanced]
            table.load_transactions(transactions)
            if self.on_counts_changed is not None:
                self.on_counts_changed()

        def open_transaction(transaction_id: int) -> None:
            """Open the transaction in the split dialog; reload on save."""
            if (
                SplitDialog(transaction_id, container).exec()
                == QDialog.DialogCode.Accepted
            ):
                reload_transactions()

        def new_transaction() -> None:
            """Open the split dialog to create a new transaction.

            A None transaction id puts the dialog in create mode; it is
            accepted only after a transaction is booked, so a reload
            picks the new transaction up.
            """
            if (
                SplitDialog(None, container).exec()
                == QDialog.DialogCode.Accepted
            ):
                reload_transactions()

        # Default: everything shown, no filters active. Settings saved
        # from an earlier visit take precedence; with nothing in memory
        # (e.g. a fresh process), fall back to the settings persisted in
        # the document. With nothing saved at all the controls stay at
        # their defaults.
        saved = self._saved_settings
        if saved is None:
            persisted = get_setting(_KEY_VIEW)
            if persisted is not None:
                saved = _view_settings_from_json(persisted)
                self._saved_settings = saved
        if saved is not None:
            date_filter.restore(saved.dates)
            unbalanced_check.setChecked(saved.unbalanced_only)

        date_filter.filter_changed.connect(reload_transactions)
        unbalanced_check.toggled.connect(reload_transactions)
        new_transaction_button.clicked.connect(new_transaction)
        table.transaction_opened.connect(open_transaction)
        table.entries_changed.connect(reload_transactions)

        reload_transactions()

        return container