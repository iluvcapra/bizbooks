from __future__ import annotations

from typing import cast

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QPushButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from app.core.fetch import DaybookRow, fetch_unbalanced_transactions
from app.views.source_item import SourceItem
from app.views.transaction_table import TransactionTable
from app.windows.split_dialog import SplitDialog


class DaybookSourceItem(SourceItem):
    """The Daybook View

    The Daybook displays all entries that are not yet a part of a balanced transaction.

    """

    def __init__(self) -> None:
        super().__init__("Daybook", QStyle.StandardPixmap.SP_FileIcon)

    def detail(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)

        table = TransactionTable(state_namespace="daybook")
        layout.addWidget(table)

        post_button = QPushButton("Split...")
        post_button.setEnabled(False)

        def sync_post_button() -> None:
            post_button.setEnabled(bool(table.selectedItems()))

        table.itemSelectionChanged.connect(sync_post_button)

        def open_new_post_dialog() -> None:
            # The daybook table only ever holds DaybookRow entries.
            entries = cast(list[DaybookRow], table.selected_entries())
            if SplitDialog(entries, container).exec() == (
                QDialog.DialogCode.Accepted
            ):
                # A posted split balances its transaction, which leaves
                # the daybook; reload so the posted rows drop off.
                table.load_entries(fetch_unbalanced_transactions())

        post_button.clicked.connect(open_new_post_dialog)

        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(post_button)
        layout.addLayout(button_row)

        table.load_entries(fetch_unbalanced_transactions())

        return container
