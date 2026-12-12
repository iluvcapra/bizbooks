from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.fetch import DaybookRow
from app.core.types import AccountSide
from app.util import money_item, show_wip_dialog


class NewSplitDialog(QDialog):
    """Modal dialog listing the daybook entries selected for posting."""

    def __init__(
        self, entries: Sequence[DaybookRow], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("New Split Transaction")
        self.setWindowModality(Qt.WindowModality.ApplicationModal)

        self._entries: list[DaybookRow] = list(entries)

        layout = QVBoxLayout(self)
        table = QTableWidget(len(self._entries), 6, self)
        table.setHorizontalHeaderLabels(
            ["Date", "Ref", "Account", "Name", "Memo", "Amount"]
        )
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.verticalHeader().setVisible(False)
        self._table = table

        header = table.horizontalHeader()
        for column in (0, 2, 5):
            header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        for column in (3, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)

        layout.addWidget(table)

        self._debits_label = QLabel()
        self._credits_label = QLabel()
        totals_row = QHBoxLayout()
        totals_row.addStretch()
        totals_row.addWidget(self._debits_label)
        totals_row.addSpacing(24)
        totals_row.addWidget(self._credits_label)
        layout.addLayout(totals_row)

        remove_button = QPushButton("Remove")
        remove_button.setEnabled(False)
        remove_button.clicked.connect(self._remove_selected)

        post_transaction_button = QPushButton("Post Split...")
        post_transaction_button.clicked.connect(
            lambda: show_wip_dialog(self, "Post Split")
        )
        self._post_button = post_transaction_button

        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(remove_button)
        button_row.addWidget(post_transaction_button)
        layout.addLayout(button_row)

        table.itemSelectionChanged.connect(
            lambda: remove_button.setEnabled(bool(table.selectedItems()))
        )

        self._repaint()
        self._update_totals()

        self.resize(640, 360)

    def _repaint(self) -> None:
        table = self._table
        table.setRowCount(len(self._entries))
        for i, entry in enumerate(self._entries):
            table.setItem(i, 0, QTableWidgetItem(entry.date.isoformat()))
            table.setItem(i, 1, QTableWidgetItem(entry.reference or ""))
            # Show the short account name; the full path goes on a hover
            # tooltip, mirroring the daybook table.
            account_item = QTableWidgetItem(entry.account_name)
            account_item.setToolTip(entry.account_full_name)
            table.setItem(i, 2, account_item)
            table.setItem(i, 3, QTableWidgetItem(entry.name or ""))
            table.setItem(i, 4, QTableWidgetItem(entry.memo or ""))
            table.setItem(i, 5, money_item(entry.amount))

    def _update_totals(self) -> None:
        # An entry's amount is signed relative to its account's natural
        # balance, so amounts on credit-side accounts are flipped to put
        # every leg on one scale (debits positive, credits negative);
        # equal totals mean the selection balances, flagged green, while
        # mismatched totals are shown in red.
        ledger_amounts = [
            entry.amount if entry.side == AccountSide.DEBIT else -entry.amount
            for entry in self._entries
        ]
        total_debits = sum((a for a in ledger_amounts if a > 0), Decimal(0))
        total_credits = sum((-a for a in ledger_amounts if a < 0), Decimal(0))
        balanced = total_debits == total_credits
        color = "green" if balanced else "red"
        self._debits_label.setText(
            f"Debits: <b><span style='color: {color}'>"
            f"{total_debits:,.2f}</span></b>"
        )
        self._credits_label.setText(
            f"Credits: <b><span style='color: {color}'>"
            f"{total_credits:,.2f}</span></b>"
        )
        # Nothing to post until the table holds at least one entry.
        self._post_button.setEnabled(bool(self._entries) and balanced)

    def _remove_selected(self) -> None:
        rows = sorted(
            {item.row() for item in self._table.selectedItems()}, reverse=True
        )
        self._table.clearSelection()
        for row in rows:
            del self._entries[row]
        self._repaint()
        self._update_totals()