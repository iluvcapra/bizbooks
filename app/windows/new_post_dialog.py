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

from app.core.fetch import UnassignedEntryRow
from app.util import money_item, show_wip_dialog


class NewPostDialog(QDialog):
    """Modal dialog listing the daybook entries selected for posting."""

    def __init__(
        self, entries: Sequence[UnassignedEntryRow], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("New Post")
        self.setWindowModality(Qt.WindowModality.ApplicationModal)

        self._entries: list[UnassignedEntryRow] = list(entries)

        layout = QVBoxLayout(self)
        table = QTableWidget(len(self._entries), 5, self)
        table.setHorizontalHeaderLabels(["Date", "Ref", "Name", "Memo", "Amount"])
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.verticalHeader().setVisible(False)
        self._table = table

        header = table.horizontalHeader()
        for column in (0, 4):
            header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        for column in (2, 3):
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

        post_transaction_button = QPushButton("Post Transaction...")
        post_transaction_button.clicked.connect(
            lambda: show_wip_dialog(self, "Post Transaction")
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
            table.setItem(i, 2, QTableWidgetItem(entry.name or ""))
            table.setItem(i, 3, QTableWidgetItem(entry.memo or ""))
            table.setItem(i, 4, money_item(entry.amount))

    def _update_totals(self) -> None:
        # Positive amounts are debits and negative amounts are credits,
        # mirroring the transaction balance invariant (entries must sum
        # to zero); a balanced selection shows equal totals, flagged
        # green, while mismatched totals are shown in red.
        total_debits = sum(
            (entry.amount for entry in self._entries if entry.amount > 0),
            Decimal(0),
        )
        total_credits = sum(
            (-entry.amount for entry in self._entries if entry.amount < 0),
            Decimal(0),
        )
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
        self._post_button.setEnabled(balanced)

    def _remove_selected(self) -> None:
        rows = sorted(
            {item.row() for item in self._table.selectedItems()}, reverse=True
        )
        self._table.clearSelection()
        for row in rows:
            del self._entries[row]
        self._repaint()
        self._update_totals()