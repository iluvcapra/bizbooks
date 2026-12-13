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

from app.core import database as database_module
from app.core.database import default_database
from app.core.fetch import DaybookRow, fetch_accounts
from app.core.mutate import SplitLeg, add_split_entries
from app.core.types import AccountSide, Debit
from app.views.table_state import TableStateMixin
from app.windows.ui_state import UiStateMixin


@dataclass
class _SplitLeg:
    """A split row the user adds by hand, edited in place in the table.

    Unlike a DaybookRow, a leg has no database identity yet and its
    account comes from the chart popup. Its amount rides the ledger
    scale — positive debits, negative credits — and shows in the
    Debit/Credit column pair.
    """

    date: date
    reference: str = ""
    account_name: str = ""
    name: str = ""
    memo: str = ""
    amount: Debit = Decimal(0)
    account_id: int | None = None


# Table columns.
_DATE_COLUMN = 0
_REF_COLUMN = 1
_ACCOUNT_COLUMN = 2
_NAME_COLUMN = 3
_MEMO_COLUMN = 4
_DEBIT_COLUMN = 5
_CREDIT_COLUMN = 6
_COLUMN_COUNT = 7

# The text columns map onto the leg's fields.
_LEG_TEXT_FIELDS = {
    _REF_COLUMN: "reference",
    _ACCOUNT_COLUMN: "account_name",
    _NAME_COLUMN: "name",
    _MEMO_COLUMN: "memo",
}


def _readonly(item: QTableWidgetItem) -> QTableWidgetItem:
    """Lock an item against editing; only added rows are editable."""
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return item


def _money_pair(amount: Debit) -> tuple[str, str]:
    """Split a ledger-scale amount into (debit, credit) display strings.

    Debits show positive, credits their magnitude; a zero amount shows
    in neither column.
    """
    if amount > 0:
        return f"{amount:,.2f}", ""
    if amount < 0:
        return "", f"{-amount:,.2f}"
    return "", ""


def _money_cell(text: str) -> QTableWidgetItem:
    """A right-aligned currency cell; empty text leaves it blank."""
    item = QTableWidgetItem(text)
    item.setData(
        Qt.ItemDataRole.TextAlignmentRole, int(Qt.AlignmentFlag.AlignRight)
    )
    return item


class _SplitTable(TableStateMixin, QTableWidget):
    """The dialog's entry table, persisting its sort and column widths.

    Name is user-resizable; a change to it is a settled moment to save
    widths (Memo stretches to fit the viewport). The table has no
    user-driven sort yet, so the sort wiring stays dormant until it
    gains one.
    """

    def __init__(
        self, rows: int, columns: int, parent: QWidget | None = None
    ) -> None:
        super().__init__(rows, columns, parent)
        self._restore_table_state()
        self.horizontalHeader().sortIndicatorChanged.connect(self._save_sort)
        self.horizontalHeader().sectionResized.connect(self._on_width_section_resized)

    def _on_width_section_resized(
        self, logical: int, old_size: int, new_size: int
    ) -> None:
        """Save widths when the user-resizable column changes.

        Name is the resizable column; Memo stretches to fit the
        viewport, so its programmatic changes don't save.
        """
        if logical == _NAME_COLUMN:
            self._save_column_widths()


class SplitDialog(UiStateMixin, QDialog):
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
        table = _SplitTable(len(self._entries), _COLUMN_COUNT, self)
        table.setHorizontalHeaderLabels(
            ["Date", "Ref", "Account", "Name", "Memo", "Debit", "Credit"]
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
        for column in (
            _DATE_COLUMN,
            _ACCOUNT_COLUMN,
            _DEBIT_COLUMN,
            _CREDIT_COLUMN,
        ):
            header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        # Name is user-resizable; its width is saved on change (see
        # _SplitTable._on_width_section_resized). Memo stretches to
        # make up the difference, so the table fills the viewport.
        header.setSectionResizeMode(_NAME_COLUMN, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(_MEMO_COLUMN, QHeaderView.ResizeMode.Stretch)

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

        self.resize(760, 360)

        # Saving is wired to the finished signal, which fires on every
        # exit path: accept(), reject(), and window close alike.
        self.finished.connect(self._save_ui_state)
        self._restore_ui_state()

    def _persist_enabled(self) -> bool:
        """The dialog persists while any database is open.

        Unlike the main window, the dialog has no document path of its
        own — it is always opened over the active document — so an open
        database is the signal to persist against. The check goes
        through the database module itself, not the dialog-level name,
        so it reflects the real database state.
        """
        return database_module.default_database() is not None

    def _repaint(self) -> None:
        table = self._table
        amounts = self._ledger_amounts()
        self._repainting = True
        try:
            table.setRowCount(len(self._entries) + len(self._added_legs))
            for i, entry in enumerate(self._entries):
                table.setItem(
                    i,
                    _DATE_COLUMN,
                    _readonly(QTableWidgetItem(entry.date.isoformat())),
                )
                table.setItem(
                    i,
                    _REF_COLUMN,
                    _readonly(QTableWidgetItem(entry.reference or "")),
                )
                # Show the short account name; the full path goes on a
                # hover tooltip, mirroring the daybook table.
                account_item = _readonly(
                    QTableWidgetItem(entry.account_name)
                )
                account_item.setToolTip(entry.account_full_name)
                table.setItem(i, _ACCOUNT_COLUMN, account_item)
                table.setItem(
                    i,
                    _NAME_COLUMN,
                    _readonly(QTableWidgetItem(entry.name or "")),
                )
                table.setItem(
                    i,
                    _MEMO_COLUMN,
                    _readonly(QTableWidgetItem(entry.memo or "")),
                )
                debit_text, credit_text = _money_pair(amounts[i])
                table.setItem(
                    i, _DEBIT_COLUMN, _readonly(_money_cell(debit_text))
                )
                table.setItem(
                    i, _CREDIT_COLUMN, _readonly(_money_cell(credit_text))
                )
            for j, leg in enumerate(self._added_legs):
                i = len(self._entries) + j
                table.setItem(
                    i, _DATE_COLUMN, QTableWidgetItem(leg.date.isoformat())
                )
                table.setItem(i, _REF_COLUMN, QTableWidgetItem(leg.reference))
                # Accounts come from the chart popup, not free typing.
                account_item = _readonly(QTableWidgetItem(leg.account_name))
                account_item.setToolTip("Double-click to choose an account")
                table.setItem(i, _ACCOUNT_COLUMN, account_item)
                table.setItem(i, _NAME_COLUMN, QTableWidgetItem(leg.name))
                table.setItem(i, _MEMO_COLUMN, QTableWidgetItem(leg.memo))
                debit_text, credit_text = _money_pair(amounts[i])
                table.setItem(i, _DEBIT_COLUMN, _money_cell(debit_text))
                table.setItem(i, _CREDIT_COLUMN, _money_cell(credit_text))
        finally:
            self._repainting = False

    def _ledger_amounts(self) -> list[Debit]:
        """Every row's amount on the debit-positive ledger scale."""
        amounts = [
            entry.amount if entry.side == AccountSide.DEBIT else -entry.amount
            for entry in self._entries
        ]
        # Added legs carry their ledger-scale amount directly.
        amounts.extend(leg.amount for leg in self._added_legs)
        return amounts

    def _update_totals(self) -> None:
        # An entry's amount is signed relative to its account's natural
        # balance, so amounts on credit-side accounts are flipped to put
        # every leg on one scale (debits positive, credits negative);
        # equal totals mean the selection balances, flagged green, while
        # mismatched totals are shown in red.
        ledger_amounts = self._ledger_amounts()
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

    def _balance_amount(self) -> Debit:
        """The ledger-scale amount that would balance the table now."""
        amount = -sum(self._ledger_amounts(), Decimal(0))
        # Negating a zero sum would yield a negative zero, which renders
        # as "-0.00".
        return amount if amount else Decimal(0)

    def _add_split_row(self) -> None:
        self._added_legs.append(
            _SplitLeg(date=date.today(), amount=self._balance_amount())
        )
        self._repaint()
        self._update_totals()
        self._table.selectRow(len(self._entries) + len(self._added_legs) - 1)

    def _on_cell_double_clicked(self, row: int, column: int) -> None:
        # Only an added row's Account cell opens the chart popup; the
        # daybook rows' accounts are fixed.
        if column == _ACCOUNT_COLUMN and row >= len(self._entries):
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
        rect = self._table.visualRect(
            self._table.model().index(row, _ACCOUNT_COLUMN)
        )
        menu.exec(self._table.viewport().mapToGlobal(rect.bottomLeft()))

    def _assign_account(
        self, leg_index: int, account_id: int, display_name: str
    ) -> None:
        leg = self._added_legs[leg_index]
        leg.account_id = account_id
        # fetch_accounts indents by depth for the menu; the cell shows
        # the bare name.
        leg.account_name = display_name.strip()
        item = self._table.item(len(self._entries) + leg_index, _ACCOUNT_COLUMN)
        if item is not None:
            self._set_cell_text(item, leg.account_name)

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
        if column == _DATE_COLUMN:
            try:
                leg.date = date.fromisoformat(text)
            except ValueError:
                self._restore_cell(leg, row, column)
                return
        elif column in (_DEBIT_COLUMN, _CREDIT_COLUMN):
            try:
                amount = Decimal(text.replace(",", "").lstrip("$"))
            except InvalidOperation:
                self._restore_cell(leg, row, column)
                return
            # The column picks the side, so a negative magnitude does
            # not belong in either one.
            if amount < 0:
                self._restore_cell(leg, row, column)
                return
            leg.amount = amount if column == _DEBIT_COLUMN else -amount
            # Re-render the pair: the edited column takes the formatted
            # magnitude and the other one clears.
            self._render_money_cells(row, leg)
        else:
            setattr(leg, _LEG_TEXT_FIELDS[column], text)
        self._update_totals()

    def _render_money_cells(self, row: int, leg: _SplitLeg) -> None:
        """Write the leg's amount into its Debit/Credit cell pair."""
        debit_text, credit_text = _money_pair(leg.amount)
        table = self._table
        for column, text in (
            (_DEBIT_COLUMN, debit_text),
            (_CREDIT_COLUMN, credit_text),
        ):
            item = table.item(row, column)
            if item is not None:
                self._set_cell_text(item, text)

    def _set_cell_text(self, item: QTableWidgetItem, text: str) -> None:
        """Write cell text without echoing back through cellChanged."""
        self._repainting = True
        item.setText(text)
        self._repainting = False

    def _restore_cell(self, leg: _SplitLeg, row: int, column: int) -> None:
        """Snap an invalid edit back to the leg's last valid value."""
        if column in (_DEBIT_COLUMN, _CREDIT_COLUMN):
            self._render_money_cells(row, leg)
            return
        if column == _DATE_COLUMN:
            text = leg.date.isoformat()
        else:
            text = getattr(leg, _LEG_TEXT_FIELDS[column])
        item = self._table.item(row, column)
        if item is not None:
            self._set_cell_text(item, text)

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