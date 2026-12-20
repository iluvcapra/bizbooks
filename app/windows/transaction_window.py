from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDateEdit,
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
from app.core.fetch import (
    TransactionEntryRow,
    fetch_account,
    fetch_account_lookup,
    fetch_accounts,
    fetch_transaction_date,
    fetch_transaction_entries,
)
from app.core.modify.transactions import (
    EntryUpdate,
    SplitLeg,
    add_split_entries,
    create_transaction,
    delete_entries,
    delete_transaction,
    update_transaction_date,
    update_transaction_entries,
)
from app.core.types import (
    CLEARED_SYMBOL,
    CONFIRMED_STATUSES,
    AccountSide,
    Debit,
    EntryStatus,
)
from app.i18n import format_placeholders
from app.util import (
    STATUS_COLUMN_WIDTH,
    confirm_delete_transaction,
    create_account_via_dialog,
    money_cell,
    money_pair,
    status_item,
)
from app.views.table_state import TableStateMixin
from app.windows.ui_state import UiStateMixin


@dataclass
class _SplitLeg:
    """A split row the user adds by hand, edited in place in the table.

    Unlike a fetched entry, a leg has no database identity yet and its
    account comes from the chart popup. Its amount rides the ledger
    scale — positive debits, negative credits — and shows in the
    Debit/Credit column pair. The date belongs to the transaction the
    leg is booked onto, not to the leg itself, so the leg carries none.
    """

    reference: str = ""
    account_name: str = ""
    name: str = ""
    memo: str = ""
    amount: Debit = Decimal(0)
    account_id: int | None = None


# Table columns. The date is not one of them: it belongs to the
# transaction as a whole and is shown by the picker above the table.
_REF_COLUMN = 0
_ACCOUNT_COLUMN = 1
_NAME_COLUMN = 2
_MEMO_COLUMN = 3
_STATUS_COLUMN = 4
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


def _lock(item: QTableWidgetItem) -> QTableWidgetItem:
    """Lock an item against editing; only added rows are editable."""
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return item


class _SplitTable(TableStateMixin, QTableWidget):
    """The dialog's entry table, persisting its sort and column widths.

    Name is user-resizable; a change to it is a settled moment to save
    widths (Memo stretches to fit the viewport). The table has no
    user-driven sort yet, so the sort wiring stays dormant until it
    gains one.
    """

    def __init__(self, rows: int, columns: int, parent: QWidget | None = None) -> None:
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
    """Modal dialog editing one transaction.

    The transaction's existing entries are fetched by id and editable in
    place; the user may remove them or add counterpart legs. Posting
    saves the edited entries, deletes the removed ones, and books the
    added legs onto the same transaction — removing every entry deletes
    the transaction itself. An existing transaction can also be deleted
    outright with the Delete button, mirroring the ledger's context-menu
    action.
    """

    def __init__(
        self, transaction_id: int | None, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        # A None transaction_id means the dialog is creating a new
        # transaction rather than editing an existing one.
        self.setWindowTitle(
            self.tr("New Transaction")
            if transaction_id is None
            else self.tr("Split Transaction")
        )
        self.setWindowModality(Qt.WindowModality.ApplicationModal)

        self._transaction_id = transaction_id
        # Without an open database there are no legs to fetch; the
        # dialog still opens so posting can warn about the missing
        # database (see _post_split). A new transaction has no id to
        # fetch legs by at all.
        self._entries: list[TransactionEntryRow] = (
            fetch_transaction_entries(transaction_id)
            if default_database() is not None and transaction_id is not None
            else []
        )
        # The rows as fetched, kept to diff against on posting: only
        # rows that changed become updates.
        self._fetched: list[TransactionEntryRow] = list(self._entries)
        self._added_legs: list[_SplitLeg] = []
        # Fetched entries the user removed, by id; posting deletes them.
        self._removed_entry_ids: list[int] = []
        self._repainting = False
        # The date is a property of the transaction, not of its entries:
        # every entry row carries the transaction's own date, so the
        # first one speaks for all. A new transaction has no rows yet,
        # so it starts at today; an empty existing transaction has no
        # rows to speak for it either, so fetch the date directly; with
        # no database at all, fall back to today.
        if self._entries:
            self._transaction_date = self._entries[0].date
        elif transaction_id is not None and default_database() is not None:
            self._transaction_date = (
                fetch_transaction_date(transaction_id) or date.today()
            )
        else:
            self._transaction_date = date.today()

        layout = QVBoxLayout(self)

        # One calendar picker stands for every row's date: the date is
        # the transaction's, shown once above the table.
        date_row = QHBoxLayout()
        date_row.addWidget(QLabel(self.tr("Date:")))
        self._date_edit = QDateEdit()
        self._date_edit.setCalendarPopup(True)
        self._date_edit.setDisplayFormat("yyyy-MM-dd")
        self._date_edit.setDate(
            QDate(
                self._transaction_date.year,
                self._transaction_date.month,
                self._transaction_date.day,
            )
        )
        date_row.addWidget(self._date_edit)
        date_row.addStretch()
        layout.addLayout(date_row)

        table = _SplitTable(len(self._entries), _COLUMN_COUNT, self)
        table.setHorizontalHeaderLabels(
            [
                self.tr("Ref"),
                self.tr("Account"),
                self.tr("Name"),
                self.tr("Memo"),
                CLEARED_SYMBOL,
                self.tr("Debit"),
                self.tr("Credit"),
            ]
        )
        # Editing is allowed at the view level; individual items decide
        # whether they accept it (account and status cells opt out in
        # _repaint).
        table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.verticalHeader().setVisible(False)
        self._table = table

        header = table.horizontalHeader()
        for column in (
            _ACCOUNT_COLUMN,
            _DEBIT_COLUMN,
            _CREDIT_COLUMN,
        ):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        # Name is user-resizable; its width is saved on change (see
        # _SplitTable._on_width_section_resized). Memo stretches to
        # make up the difference, so the table fills the viewport.
        header.setSectionResizeMode(_NAME_COLUMN, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(_MEMO_COLUMN, QHeaderView.ResizeMode.Stretch)
        # Status is a narrow fixed column.
        header.setSectionResizeMode(_STATUS_COLUMN, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(_STATUS_COLUMN, STATUS_COLUMN_WIDTH)

        layout.addWidget(table)

        self._debits_label = QLabel()
        self._credits_label = QLabel()
        totals_row = QHBoxLayout()
        totals_row.addStretch()
        totals_row.addWidget(self._debits_label)
        totals_row.addSpacing(24)
        totals_row.addWidget(self._credits_label)
        layout.addLayout(totals_row)

        add_split_button = QPushButton(self.tr("Add Split..."))
        add_split_button.clicked.connect(self._add_split_row)

        remove_button = QPushButton(self.tr("Remove"))
        remove_button.setEnabled(False)
        remove_button.clicked.connect(self._remove_selected)

        delete_button = QPushButton(self.tr("Delete transaction..."))
        delete_button.setVisible(transaction_id is not None)
        delete_button.clicked.connect(self._delete_transaction)
        self._delete_button = delete_button

        post_transaction_button = QPushButton(self.tr("Save Transaction"))
        post_transaction_button.clicked.connect(self._post_split)
        self._post_button = post_transaction_button

        button_row = QHBoxLayout()
        button_row.addWidget(delete_button)
        button_row.addStretch()
        button_row.addWidget(add_split_button)
        button_row.addWidget(remove_button)
        button_row.addWidget(post_transaction_button)
        layout.addLayout(button_row)

        def sync_remove_button() -> None:
            """Remove stays disabled while the selection holds a confirmed
            entry or an entry on a locked account.

            Cleared and reconciled entries are confirmed bank records
            and may not be deleted (see the Entry mapper's guard); a
            locked account refuses removal of its entries; added legs
            carry no status and stay removable.
            """
            rows = {item.row() for item in table.selectedItems()}
            remove_button.setEnabled(
                bool(rows)
                and all(
                    row >= len(self._entries)
                    or (
                        self._entries[row].status not in CONFIRMED_STATUSES
                        and not self._entries[row].locked
                    )
                    for row in rows
                )
            )

        table.itemSelectionChanged.connect(sync_remove_button)
        table.cellChanged.connect(self._on_cell_changed)
        table.cellDoubleClicked.connect(self._on_cell_double_clicked)

        self._repaint()
        self._update_totals()
        self._sync_delete_button()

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
                table.setItem(i, _REF_COLUMN, QTableWidgetItem(entry.reference or ""))
                # Show the short account name; the full path goes on a
                # hover tooltip, mirroring the entry tables. Double-click
                # opens the chart popup, like added rows; free typing
                # stays off.
                account_item = _lock(QTableWidgetItem(entry.account_name))
                account_item.setToolTip(entry.account_full_name)
                table.setItem(i, _ACCOUNT_COLUMN, account_item)
                table.setItem(i, _NAME_COLUMN, QTableWidgetItem(entry.name or ""))
                table.setItem(i, _MEMO_COLUMN, QTableWidgetItem(entry.memo or ""))
                # The entry's status flag, shown read-only: toggling it
                # is the ledger table's job, not the dialog's. A matched
                # entry shows the mark beside its status.
                table.setItem(
                    i,
                    _STATUS_COLUMN,
                    _lock(status_item(entry.status, entry.fitid, entry.matched)),
                )
                debit_text, credit_text = money_pair(amounts[i])
                table.setItem(i, _DEBIT_COLUMN, money_cell(debit_text))
                table.setItem(i, _CREDIT_COLUMN, money_cell(credit_text))
            for j, leg in enumerate(self._added_legs):
                i = len(self._entries) + j
                table.setItem(i, _REF_COLUMN, QTableWidgetItem(leg.reference))
                # Accounts come from the chart popup, not free typing.
                account_item = _lock(QTableWidgetItem(leg.account_name))
                account_item.setToolTip(
                    self.tr("Double-click to choose an account")
                )
                table.setItem(i, _ACCOUNT_COLUMN, account_item)
                table.setItem(i, _NAME_COLUMN, QTableWidgetItem(leg.name))
                table.setItem(i, _MEMO_COLUMN, QTableWidgetItem(leg.memo))
                # A new leg starts unset, like the entries it joins.
                table.setItem(i, _STATUS_COLUMN, _lock(status_item(EntryStatus.UNSET)))
                debit_text, credit_text = money_pair(amounts[i])
                table.setItem(i, _DEBIT_COLUMN, money_cell(debit_text))
                table.setItem(i, _CREDIT_COLUMN, money_cell(credit_text))
        finally:
            self._repainting = False

    def _ledger_amounts(self) -> list[Debit]:
        """Every row's amount on the debit-positive ledger scale."""
        amounts = [self._ledger_amount(entry) for entry in self._entries]
        # Added legs carry their ledger-scale amount directly.
        amounts.extend(leg.amount for leg in self._added_legs)
        return amounts

    @staticmethod
    def _ledger_amount(row: _SplitLeg | TransactionEntryRow) -> Debit:
        """The row's amount on the debit-positive ledger scale.

        A fetched entry's amount rides its account's natural balance,
        so credit-side amounts flip; added legs already ride the ledger
        scale.
        """
        if isinstance(row, TransactionEntryRow):
            return row.amount if row.side == AccountSide.DEBIT else -row.amount
        return row.amount

    @staticmethod
    def _parse_money(text: str) -> Decimal | None:
        """Parse a money cell's text into a non-negative magnitude.

        Returns None when the text is not a valid amount or is negative,
        since the column already picks the side.
        """
        try:
            amount = Decimal(text.replace(",", "").lstrip("$"))
        except InvalidOperation:
            return None
        return amount if amount >= 0 else None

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
            format_placeholders(
                self.tr("Debits: <b><span style='color: %1'>%2</span></b>"),
                color,
                f"{total_debits:,.2f}",
            )
        )
        self._credits_label.setText(
            format_placeholders(
                self.tr("Credits: <b><span style='color: %1'>%2</span></b>"),
                color,
                f"{total_credits:,.2f}",
            )
        )
        # Saving is unconditional: the save button stays live whatever
        # the totals say; the labels only inform.

    def _balance_amount(self) -> Debit:
        """The ledger-scale amount that would balance the table now."""
        amount = -sum(self._ledger_amounts(), Decimal(0))
        # Negating a zero sum would yield a negative zero, which renders
        # as "-0.00".
        return amount if amount else Decimal(0)

    def _default_leg_name(self) -> str:
        """The name a newly added leg starts with.

        The last added leg's name, so repeated splits share one
        description; failing that, the fetched entries' — the legs on
        the other side of the split.
        """
        if self._added_legs:
            return self._added_legs[-1].name
        for entry in self._entries:
            if entry.name:
                return entry.name
        return ""

    def _add_split_row(self) -> None:
        self._added_legs.append(
            _SplitLeg(
                name=self._default_leg_name(),
                amount=self._balance_amount(),
            )
        )
        self._repaint()
        self._update_totals()
        self._table.selectRow(len(self._entries) + len(self._added_legs) - 1)

    def _on_cell_double_clicked(self, row: int, column: int) -> None:
        # Any row's Account cell opens the chart popup, fetched legs
        # included: moving a leg to another account is an edit.
        if column == _ACCOUNT_COLUMN:
            self._open_account_menu(row)

    def _account_menu(self, row: int) -> QMenu:
        """Build the chart-of-accounts picker for one table row."""
        menu = QMenu(self._table)
        for account in fetch_accounts():
            action = menu.addAction(account.label)
            action.setData(account.id)
            # A locked account refuses new transactions, and moving a
            # leg onto one is refused too, so both are disabled.
            action.setEnabled(not account.locked)
            action.triggered.connect(
                lambda checked=False, r=row, aid=account.id, name=account.indented_display_name: (
                    self._assign_account(r, aid, name)
                )
            )
        # An account that doesn't exist yet can be created here and
        # assigned to the row straight away.
        menu.addSeparator()
        new_action = menu.addAction(self.tr("New Account..."))
        new_action.triggered.connect(lambda: self._new_account_for_row(row))
        return menu

    def _new_account_for_row(self, row: int) -> None:
        """Create an account via the dialog and assign it to the row."""
        account_id = create_account_via_dialog(self)
        if account_id is None:
            return
        account = fetch_account(account_id)
        if account is not None:
            self._assign_account(row, account_id, account.name)

    def _open_account_menu(self, row: int) -> None:
        menu = self._account_menu(row)
        rect = self._table.visualRect(self._table.model().index(row, _ACCOUNT_COLUMN))
        menu.exec(self._table.viewport().mapToGlobal(rect.bottomLeft()))

    def _sync_delete_button(self) -> None:
        """Delete stays disabled while any entry is confirmed or locked."""
        self._delete_button.setEnabled(
            self._transaction_id is not None
            and all(
                entry.status not in CONFIRMED_STATUSES and not entry.locked
                for entry in self._entries
            )
        )

    def _delete_transaction(self) -> None:
        """Delete the transaction after confirming and close the dialog.

        Mirrors the ledger's context-menu Delete: the same confirmation
        and the same guards (confirmed entries and locked accounts block
        it). Accepting the dialog tells the host to reload.
        """
        if self._transaction_id is None:
            return
        if not confirm_delete_transaction(self):
            return
        try:
            delete_transaction(self._transaction_id)
        except ValueError as exc:
            QMessageBox.warning(
                self,
                self.tr("Delete Transaction"),
                str(exc),
            )
            return
        self.accept()

    def _assign_account(self, row: int, account_id: int, display_name: str) -> None:
        # fetch_accounts indents by depth for the menu; the cell shows
        # the bare name.
        name = display_name.strip()
        if row < len(self._entries):
            self._move_entry_to_account(row, account_id, name)
        else:
            leg = self._added_legs[row - len(self._entries)]
            leg.account_id = account_id
            leg.account_name = name
        self._repaint()
        self._update_totals()
        self._sync_delete_button()

    def _move_entry_to_account(self, row: int, account_id: int, name: str) -> None:
        """Move a fetched leg to another account.

        The stored amount stays: the leg's value is unchanged, and the
        new account's side decides which column it shows in (see
        _ledger_amount). The row's side and name follow the account.
        """
        info = fetch_account_lookup()[account_id]
        entry = self._entries[row]._replace(
            account_id=account_id,
            account_name=name,
            account_full_name=info.full_name,
            side=info.side,
            locked=info.locked,
        )
        self._entries[row] = entry

    def _build_legs(self) -> list[SplitLeg] | None:
        """Build the SplitLeg list from the added rows.

        Returns None (after warning) if any added row lacks an account:
        every added leg must carry one before posting.
        """
        legs: list[SplitLeg] = []
        for leg in self._added_legs:
            if leg.account_id is None:
                QMessageBox.warning(
                    self,
                    self.tr("Post Split"),
                    self.tr(
                        "Assign an account to every added row before posting."
                    ),
                )
                return None
            legs.append(
                SplitLeg(
                    account_id=leg.account_id,
                    amount=leg.amount,
                    name=leg.name or None,
                    memo=leg.memo or None,
                    reference=leg.reference or None,
                )
            )
        return legs

    def _post_split(self) -> None:
        """Save the transaction's edits and book the added legs.

        Saving is unconditional: with no changes the dialog simply
        dismisses. Only an open database is required, and every added
        leg must carry an account. A new transaction (no id) is created
        from the added legs instead of updating an existing one.
        """
        if default_database() is None:
            QMessageBox.warning(
                self, self.tr("Post Split"), self.tr("No database is open.")
            )
            return
        legs = self._build_legs()
        if legs is None:
            return
        picked = self._date_edit.date()
        new_date = date(picked.year(), picked.month(), picked.day())
        transaction_id = self._transaction_id
        if transaction_id is None:
            # A new transaction: create it carrying the added legs. An
            # empty one would be a date-only shell, so require a row.
            if not legs:
                QMessageBox.warning(
                    self,
                    self.tr("New Transaction"),
                    self.tr("Add at least one row before posting."),
                )
                return
            try:
                create_transaction(new_date, legs)
            except ValueError as exc:
                QMessageBox.critical(
                    self,
                    self.tr("New Transaction"),
                    format_placeholders(self.tr("Post failed:\n%1"), exc),
                )
                return
            self.accept()
            return
        # Only rows that changed since the fetch become updates.
        updates = [
            EntryUpdate(
                entry_id=entry.entry_id,
                account_id=entry.account_id,
                name=entry.name,
                memo=entry.memo,
                reference=entry.reference,
                amount=entry.amount,
            )
            for entry, original in zip(self._entries, self._fetched)
            if entry != original
        ]
        try:
            if updates:
                update_transaction_entries(updates)
            if self._removed_entry_ids:
                delete_entries(self._removed_entry_ids)
            if legs:
                add_split_entries(transaction_id, legs)
            if self._removed_entry_ids and not self._entries and not self._added_legs:
                # Every entry is gone: drop the transaction too rather
                # than leaving a date-only shell behind.
                delete_transaction(transaction_id)
            elif new_date != self._transaction_date:
                # The transaction survives: save a moved date with it.
                update_transaction_date(transaction_id, new_date)
        except ValueError as exc:
            QMessageBox.critical(
                self,
                self.tr("Post Split"),
                format_placeholders(self.tr("Post failed:\n%1"), exc),
            )
            return
        self.accept()

    def _on_cell_changed(self, row: int, column: int) -> None:
        if self._repainting:
            return
        if row < len(self._entries):
            self._on_entry_changed(row, column)
            return
        leg = self._added_legs[row - len(self._entries)]
        item = self._table.item(row, column)
        if item is None:
            return
        text = item.text().strip()
        if column in (_DEBIT_COLUMN, _CREDIT_COLUMN):
            amount = self._parse_money(text)
            if amount is None:
                self._restore_cell(row, column, leg)
                return
            leg.amount = amount if column == _DEBIT_COLUMN else -amount
            # Re-render the pair: the edited column takes the formatted
            # magnitude and the other one clears.
            self._render_money_cells(row, leg.amount)
        else:
            setattr(leg, _LEG_TEXT_FIELDS[column], text)
        self._update_totals()

    def _on_entry_changed(self, row: int, column: int) -> None:
        """Apply an edit to a fetched entry, replacing its row.

        The row is a NamedTuple, so an edit swaps in a replaced copy;
        the pristine copy kept at fetch time is what posting diffs
        against.
        """
        entry = self._entries[row]
        item = self._table.item(row, column)
        if item is None:
            return
        text = item.text().strip()
        if column in (_REF_COLUMN, _NAME_COLUMN, _MEMO_COLUMN):
            entry = entry._replace(**{_LEG_TEXT_FIELDS[column]: text or None})
        elif column in (_DEBIT_COLUMN, _CREDIT_COLUMN):
            amount = self._parse_money(text)
            if amount is None:
                self._restore_cell(row, column, entry)
                return
            # The cell speaks the ledger scale; the row stores the
            # entry's natural-balance scale.
            ledger = amount if column == _DEBIT_COLUMN else -amount
            entry = entry._replace(
                amount=ledger if entry.side == AccountSide.DEBIT else -ledger
            )
            self._render_money_cells(row, ledger)
        else:
            return
        self._entries[row] = entry
        self._update_totals()

    def _render_money_cells(self, row: int, amount: Debit) -> None:
        """Write *amount* into the row's Debit/Credit cell pair."""
        debit_text, credit_text = money_pair(amount)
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

    def _restore_cell(
        self, row: int, column: int, leg: _SplitLeg | TransactionEntryRow
    ) -> None:
        """Snap an invalid edit back to the row's last valid value."""
        if column in (_DEBIT_COLUMN, _CREDIT_COLUMN):
            self._render_money_cells(row, self._ledger_amount(leg))
            return
        text = getattr(leg, _LEG_TEXT_FIELDS[column]) or ""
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
                # Remember the id so posting deletes it from the
                # database. Keep the pristine copy aligned so
                # posting's diff still matches rows to their
                # fetched originals.
                self._removed_entry_ids.append(self._entries[row].entry_id)
                del self._entries[row]
                del self._fetched[row]
            else:
                del self._added_legs[row - len(self._entries)]
        self._repaint()
        self._update_totals()
        self._sync_delete_button()
