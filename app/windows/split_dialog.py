from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.database import default_database
from app.core.fetch import DaybookRow, fetch_accounts
from app.core.mutate import SplitLeg, add_split_entries
from app.core.types import AccountSide
from app.util import money_item


@dataclass
class _SplitLeg:
    """A split row the user adds by hand, edited in place in the table.

    Unlike a DaybookRow, a leg has no database identity yet, its account
    comes from the chart popup, and its amount is typed straight onto the
    ledger scale: debits positive, credits negative.
    """

    date: date
    reference: str = ""
    account_name: str = ""
    name: str = ""
    memo: str = ""
    amount: Decimal = Decimal(0)
    account_id: int | None = None


# Table columns 1-4 map onto the leg's fields.
_LEG_TEXT_FIELDS = {1: "reference", 2: "account_name", 3: "name", 4: "memo"}


def _readonly(item: QTableWidgetItem) -> QTableWidgetItem:
    """Lock an item against editing; only added rows are editable."""
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return item


class SplitDialog(QDialog):
    """Modal dialog listing the daybook entries selected for posting."""

    def __init__(
        self, entries: Sequence[DaybookRow], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Split Transaction")
        self.setWindowModality(Qt.WindowModality.ApplicationModal)

        self._entries: list[DaybookRow] = list(entries)
        self._added_legs: list[_SplitLeg] = []
        self._repainting = False

        layout = QVBoxLayout(self)
        table = QTableWidget(len(self._entries), 6, self)
        table.setHorizontalHeaderLabels(
            ["Date", "Ref", "Account", "Name", "Memo", "Amount"]
        )
        # Editing is allowed at the view level; individual items decide
        # whether they accept it (daybook rows opt out in _repaint).
        table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
        )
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

        add_split_button = QPushButton("Add Split...")
        add_split_button.clicked.connect(self._add_split_row)

        remove_button = QPushButton("Remove")
        remove_button.setEnabled(False)
        remove_button.clicked.connect(self._remove_selected)

        post_transaction_button = QPushButton("Post Split...")
        post_transaction_button.clicked.connect(self._post_split)
        self._post_button = post_transaction_button

        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(add_split_button)
        button_row.addWidget(remove_button)
        button_row.addWidget(post_transaction_button)
        layout.addLayout(button_row)

        table.itemSelectionChanged.connect(
            lambda: remove_button.setEnabled(bool(table.selectedItems()))
        )
        table.cellChanged.connect(self._on_cell_changed)
        table.cellDoubleClicked.connect(self._on_cell_double_clicked)

        self._repaint()
        self._update_totals()

        self.resize(640, 360)

    def _repaint(self) -> None:
        table = self._table
        self._repainting = True
        try:
            table.setRowCount(len(self._entries) + len(self._added_legs))
            for i, entry in enumerate(self._entries):
                table.setItem(
                    i, 0, _readonly(QTableWidgetItem(entry.date.isoformat()))
                )
                table.setItem(
                    i, 1, _readonly(QTableWidgetItem(entry.reference or ""))
                )
                # Show the short account name; the full path goes on a
                # hover tooltip, mirroring the daybook table.
                account_item = _readonly(QTableWidgetItem(entry.account_name))
                account_item.setToolTip(entry.account_full_name)
                table.setItem(i, 2, account_item)
                table.setItem(
                    i, 3, _readonly(QTableWidgetItem(entry.name or ""))
                )
                table.setItem(
                    i, 4, _readonly(QTableWidgetItem(entry.memo or ""))
                )
                table.setItem(i, 5, _readonly(money_item(entry.amount)))
            for j, leg in enumerate(self._added_legs):
                i = len(self._entries) + j
                table.setItem(i, 0, QTableWidgetItem(leg.date.isoformat()))
                table.setItem(i, 1, QTableWidgetItem(leg.reference))
                # Accounts come from the chart popup, not free typing.
                account_item = _readonly(QTableWidgetItem(leg.account_name))
                account_item.setToolTip("Double-click to choose an account")
                table.setItem(i, 2, account_item)
                table.setItem(i, 3, QTableWidgetItem(leg.name))
                table.setItem(i, 4, QTableWidgetItem(leg.memo))
                table.setItem(i, 5, money_item(leg.amount))
        finally:
            self._repainting = False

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
        # Added legs are typed already signed on the ledger scale.
        ledger_amounts.extend(leg.amount for leg in self._added_legs)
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
        self._post_button.setEnabled(
            bool(self._entries or self._added_legs) and balanced
        )

    def _add_split_row(self) -> None:
        self._added_legs.append(_SplitLeg(date=date.today()))
        self._repaint()
        self._update_totals()
        self._table.selectRow(len(self._entries) + len(self._added_legs) - 1)

    def _on_cell_double_clicked(self, row: int, column: int) -> None:
        # Only an added row's Account cell opens the chart popup; the
        # daybook rows' accounts are fixed.
        if column == 2 and row >= len(self._entries):
            self._open_account_menu(row - len(self._entries))

    def _account_menu(self, leg_index: int) -> QMenu:
        """Build the chart-of-accounts picker for one added leg."""
        menu = QMenu(self._table)
        for account_id, display_name in fetch_accounts():
            action = menu.addAction(display_name)
            action.setData(account_id)
            action.triggered.connect(
                lambda checked=False, idx=leg_index, aid=account_id,
                       name=display_name: self._assign_account(idx, aid, name)
            )
        return menu

    def _open_account_menu(self, leg_index: int) -> None:
        menu = self._account_menu(leg_index)
        row = len(self._entries) + leg_index
        rect = self._table.visualRect(self._table.model().index(row, 2))
        menu.exec(self._table.viewport().mapToGlobal(rect.bottomLeft()))

    def _assign_account(
        self, leg_index: int, account_id: int, display_name: str
    ) -> None:
        leg = self._added_legs[leg_index]
        leg.account_id = account_id
        # fetch_accounts indents by depth for the menu; the cell shows
        # the bare name.
        leg.account_name = display_name.strip()
        item = self._table.item(len(self._entries) + leg_index, 2)
        if item is not None:
            self._repainting = True
            item.setText(leg.account_name)
            self._repainting = False

    def _post_split(self) -> None:
        """Book the added legs onto the selected transaction."""
        if default_database() is None:
            QMessageBox.warning(self, "Post Split", "No database is open.")
            return
        if not self._entries:
            QMessageBox.warning(
                self,
                "Post Split",
                "Select at least one daybook entry: the posted legs join "
                "their transaction.",
            )
            return
        if not self._added_legs:
            QMessageBox.warning(
                self, "Post Split", "Add at least one split row before posting."
            )
            return
        if len({entry.transaction_id for entry in self._entries}) > 1:
            QMessageBox.warning(
                self,
                "Post Split",
                "The selected entries span more than one transaction.",
            )
            return
        legs: list[SplitLeg] = []
        for leg in self._added_legs:
            if leg.account_id is None:
                QMessageBox.warning(
                    self,
                    "Post Split",
                    "Assign an account to every added row before posting.",
                )
                return
            legs.append(
                SplitLeg(
                    account_id=leg.account_id,
                    amount=leg.amount,
                    name=leg.name or None,
                    memo=leg.memo or None,
                    reference=leg.reference or None,
                )
            )
        try:
            add_split_entries(self._entries[0].transaction_id, legs)
        except ValueError as exc:
            QMessageBox.critical(self, "Post Split", f"Post failed:\n{exc}")
            return
        self.accept()

    def _on_cell_changed(self, row: int, column: int) -> None:
        # Only rows past the daybook entries belong to an added leg.
        if self._repainting or row < len(self._entries):
            return
        leg = self._added_legs[row - len(self._entries)]
        item = self._table.item(row, column)
        if item is None:
            return
        text = item.text().strip()
        try:
            if column == 0:
                leg.date = date.fromisoformat(text)
            elif column == 5:
                leg.amount = Decimal(text.replace(",", "").lstrip("$"))
            else:
                setattr(leg, _LEG_TEXT_FIELDS[column], text)
        except (ValueError, InvalidOperation):
            self._restore_cell(leg, row, column)
            return
        self._update_totals()

    def _restore_cell(self, leg: _SplitLeg, row: int, column: int) -> None:
        """Snap an invalid edit back to the leg's last valid value."""
        if column == 0:
            text = leg.date.isoformat()
        elif column == 5:
            text = f"{leg.amount:,.2f}"
        else:
            text = getattr(leg, _LEG_TEXT_FIELDS[column])
        self._repainting = True
        item = self._table.item(row, column)
        if item is not None:
            item.setText(text)
        self._repainting = False

    def _remove_selected(self) -> None:
        rows = sorted(
            {item.row() for item in self._table.selectedItems()}, reverse=True
        )
        self._table.clearSelection()
        for row in rows:
            if row < len(self._entries):
                del self._entries[row]
            else:
                del self._added_legs[row - len(self._entries)]
        self._repaint()
        self._update_totals()