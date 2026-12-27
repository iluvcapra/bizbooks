from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import cast

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateEdit,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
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
from app.errors import describe_error
from app.gui.views.table_state import TableStateMixin
from app.gui.windows.ui_state import UiStateMixin
from app.i18n import format_placeholders
from app.util import (
    STATUS_COLUMN_WIDTH,
    confirm_delete_transaction,
    create_account_via_dialog,
    money_cell,
    money_pair,
    parse_money,
    status_item,
    toggle_status,
)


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
    status: EntryStatus = EntryStatus.UNSET


# Table columns. The date is not one of them: it belongs to the
# transaction as a whole and is shown by the picker above the table.
_ACCOUNT_COLUMN = 0
_NAME_COLUMN = 1
_MEMO_COLUMN = 2
_REF_COLUMN = 3
_STATUS_COLUMN = 4
_DEBIT_COLUMN = 5
_CREDIT_COLUMN = 6
_COLUMN_COUNT = 7

# The text columns map onto the leg's fields.
_LEG_TEXT_FIELDS = {
    _REF_COLUMN: "reference",
    _NAME_COLUMN: "name",
    _MEMO_COLUMN: "memo",
}

# Sentinel data for the account picker's "New Account..." entry.
_NEW_ACCOUNT = object()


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
            else self.tr("Edit Transaction")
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
        # The lock warning is updated by _repaint from the entries'
        # current statuses, so it follows a cleared flag change.
        self._lock_warning = QLabel()
        self._lock_warning.setWordWrap(True)
        self._lock_warning.setVisible(False)
        layout.addWidget(self._lock_warning)

        table = _SplitTable(len(self._entries), _COLUMN_COUNT, self)
        table.setHorizontalHeaderLabels(
            [
                self.tr("Account"),
                self.tr("Name"),
                self.tr("Memo"),
                self.tr("Ref"),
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
        self._balance_label = QLabel()
        totals_row = QHBoxLayout()
        totals_row.addWidget(self._debits_label)
        totals_row.addSpacing(16)
        totals_row.addWidget(self._credits_label)
        totals_row.addStretch()
        totals_row.addWidget(self._balance_label)
        layout.addLayout(totals_row)

        add_split_button = QPushButton(self.tr("Add Split..."))
        add_split_button.setObjectName("add_split_button")
        add_split_button.clicked.connect(self._add_split_row)

        remove_button = QPushButton(self.tr("Remove"))
        remove_button.setObjectName("remove_entry_button")
        remove_button.setEnabled(False)
        remove_button.clicked.connect(self._remove_selected)

        delete_button = QPushButton(self.tr("Delete transaction..."))
        delete_button.setObjectName("delete_transaction_button")
        delete_button.setVisible(transaction_id is not None)
        delete_button.clicked.connect(self._delete_transaction)
        self._delete_button = delete_button

        post_transaction_button = QPushButton(self.tr("Save Transaction"))
        post_transaction_button.setObjectName("save_transaction_button")
        post_transaction_button.clicked.connect(self._post_split)
        post_transaction_button.setDefault(True)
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

        self._sync_remove_button = sync_remove_button
        table.itemSelectionChanged.connect(sync_remove_button)
        table.cellClicked.connect(self._on_cell_clicked)
        table.cellChanged.connect(self._on_cell_changed)

        self._repaint()
        self._update_totals()
        self._sync_delete_button()

        self.resize(760, 360)

        # Saving is wired to the finished signal, which fires on every
        # exit path: accept(), reject(), and window close alike.
        self.finished.connect(self._save_ui_state)
        self._restore_ui_state()

    @property
    def _has_reconciled(self) -> bool:
        """True when any entry or added leg is reconciled."""
        return any(
            entry.status == EntryStatus.RECONCILED for entry in self._entries
        ) or any(
            leg.status == EntryStatus.RECONCILED for leg in self._added_legs
        )

    @property
    def _has_confirmed(self) -> bool:
        """True when any entry or added leg is cleared or reconciled."""
        return any(
            entry.status in CONFIRMED_STATUSES for entry in self._entries
        ) or any(
            leg.status in CONFIRMED_STATUSES for leg in self._added_legs
        )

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
        has_reconciled = self._has_reconciled
        has_cleared = any(
            entry.status == EntryStatus.CLEARED for entry in self._entries
        ) or any(
            leg.status == EntryStatus.CLEARED for leg in self._added_legs
        )
        has_confirmed = has_reconciled or has_cleared
        self._date_edit.setEnabled(not has_confirmed)
        if has_reconciled:
            self._date_edit.setToolTip(
                self.tr("A reconciled entry locks the transaction's date")
            )
            self._lock_warning.setText(
                self.tr(
                    "This transaction contains a reconciled entry. Its date, "
                    "amount, and account are locked; other changes will be "
                    "saved with a warning."
                )
            )
            self._lock_warning.setVisible(True)
        else:
            if has_cleared:
                self._date_edit.setToolTip(
                    self.tr("A cleared entry locks the transaction's date")
                )
            else:
                self._date_edit.setToolTip("")
            self._lock_warning.setVisible(False)
        self._repainting = True
        try:
            table.setRowCount(len(self._entries) + len(self._added_legs))
            for i, entry in enumerate(self._entries):
                reconciled = entry.status == EntryStatus.RECONCILED
                confirmed = entry.status in CONFIRMED_STATUSES
                table.setItem(i, _REF_COLUMN, QTableWidgetItem(entry.reference or ""))
                self._set_account_combo(i, entry.account_id)
                combo = table.cellWidget(i, _ACCOUNT_COLUMN)
                if isinstance(combo, QComboBox):
                    if confirmed:
                        combo.setEnabled(False)
                        combo.setToolTip(
                            self.tr(
                                "A cleared or reconciled entry's account is locked"
                            )
                        )
                    else:
                        combo.setEnabled(True)
                        combo.setToolTip("")
                table.setItem(i, _NAME_COLUMN, QTableWidgetItem(entry.name or ""))
                table.setItem(i, _MEMO_COLUMN, QTableWidgetItem(entry.memo or ""))
                # The entry's status flag: clicking toggles UNSET and
                # CLEARED; a reconciled entry stays locked. A matched
                # entry shows the mark beside its status.
                table.setItem(
                    i,
                    _STATUS_COLUMN,
                    _lock(status_item(entry.status, entry.fitid, entry.matched)),
                )
                debit_text, credit_text = money_pair(amounts[i])
                debit_item = money_cell(debit_text)
                credit_item = money_cell(credit_text)
                if reconciled:
                    debit_item = _lock(debit_item)
                    credit_item = _lock(credit_item)
                table.setItem(i, _DEBIT_COLUMN, debit_item)
                table.setItem(i, _CREDIT_COLUMN, credit_item)
            for j, leg in enumerate(self._added_legs):
                i = len(self._entries) + j
                reconciled = leg.status == EntryStatus.RECONCILED
                confirmed = leg.status in CONFIRMED_STATUSES
                table.setItem(i, _REF_COLUMN, QTableWidgetItem(leg.reference))
                self._set_account_combo(i, leg.account_id)
                combo = table.cellWidget(i, _ACCOUNT_COLUMN)
                if isinstance(combo, QComboBox):
                    if confirmed:
                        combo.setEnabled(False)
                        combo.setToolTip(
                            self.tr(
                                "A cleared or reconciled entry's account is locked"
                            )
                        )
                    else:
                        combo.setEnabled(True)
                        combo.setToolTip("")
                table.setItem(i, _NAME_COLUMN, QTableWidgetItem(leg.name))
                table.setItem(i, _MEMO_COLUMN, QTableWidgetItem(leg.memo))
                # A new leg starts unset, like the entries it joins.
                table.setItem(
                    i, _STATUS_COLUMN, _lock(status_item(leg.status))
                )
                debit_text, credit_text = money_pair(amounts[i])
                debit_item = money_cell(debit_text)
                credit_item = money_cell(credit_text)
                if reconciled:
                    debit_item = _lock(debit_item)
                    credit_item = _lock(credit_item)
                table.setItem(i, _DEBIT_COLUMN, debit_item)
                table.setItem(i, _CREDIT_COLUMN, credit_item)
        finally:
            self._repainting = False

    def _account_combo(self) -> QComboBox:
        """A picker for one leg's account, with locked accounts disabled."""
        combo = QComboBox()
        self._populate_account_combo(combo)
        return combo

    def _populate_account_combo(self, combo: QComboBox) -> None:
        """Fill *combo* with the chart and the New Account action."""
        combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem(self.tr("Select account..."), None)
            if default_database() is not None:
                for account in fetch_accounts():
                    combo.addItem(account.label, account.id)
                    if account.locked:
                        model = cast(QStandardItemModel, combo.model())
                        item = model.item(combo.count() - 1)
                        if item is not None:
                            item.setFlags(Qt.ItemFlag.NoItemFlags)
                combo.insertSeparator(combo.count())
                combo.addItem(self.tr("New Account..."), _NEW_ACCOUNT)
        finally:
            combo.blockSignals(False)

    def _refresh_account_combos(self) -> None:
        """Rebuild every picker after the chart gains an account."""
        for row in range(self._table.rowCount()):
            combo = self._table.cellWidget(row, _ACCOUNT_COLUMN)
            if isinstance(combo, QComboBox):
                self._populate_account_combo(combo)

    def _set_account_combo(self, row: int, account_id: int | None) -> None:
        """Place or update the account picker for one row."""
        table = self._table
        combo = table.cellWidget(row, _ACCOUNT_COLUMN)
        if not isinstance(combo, QComboBox):
            combo = self._account_combo()
            table.setCellWidget(row, _ACCOUNT_COLUMN, combo)
            combo.currentIndexChanged.connect(
                lambda _index, c=combo: self._on_account_combo_changed(c)
            )
        combo.blockSignals(True)
        try:
            index = combo.findData(account_id) if account_id is not None else 0
            combo.setCurrentIndex(max(index, 0))
        finally:
            combo.blockSignals(False)

    def _on_account_combo_changed(self, combo: QComboBox) -> None:
        if self._repainting:
            return
        row = self._row_for_combo(combo)
        if row is None:
            return
        if row < len(self._entries):
            if self._entries[row].status in CONFIRMED_STATUSES:
                self._repaint()
                return
        else:
            leg_index = row - len(self._entries)
            if (
                0 <= leg_index < len(self._added_legs)
                and self._added_legs[leg_index].status
                in CONFIRMED_STATUSES
            ):
                self._repaint()
                return
        account_id = combo.currentData()
        if account_id is _NEW_ACCOUNT:
            self._create_account_for_row(row)
            return
        if account_id is None:
            # The placeholder is not an assignment; snap back to the row's
            # current account.
            self._repaint()
            return
        self._assign_account(row, account_id, combo.currentText())

    def _create_account_for_row(self, row: int) -> None:
        """Create an account via the dialog and assign it to the row."""
        account_id = create_account_via_dialog(self)
        if account_id is None:
            # Cancelled or failed: restore the row's current account.
            self._repaint()
            return
        self._refresh_account_combos()
        account = fetch_account(account_id)
        if account is None:
            self._repaint()
            return
        self._assign_account(row, account_id, account.name)

    def _row_for_combo(self, combo: QComboBox) -> int | None:
        for row in range(self._table.rowCount()):
            if self._table.cellWidget(row, _ACCOUNT_COLUMN) is combo:
                return row
        return None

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
        return parse_money(text, allow_negative=False)

    def _update_totals(self) -> None:
        # An entry's amount is signed relative to its account's natural
        # balance, so amounts on credit-side accounts are flipped to put
        # every leg on one scale (debits positive, credits negative);
        # equal totals mean the selection balances.
        ledger_amounts = self._ledger_amounts()
        total_debits = sum((a for a in ledger_amounts if a > 0), Decimal(0))
        total_credits = sum((-a for a in ledger_amounts if a < 0), Decimal(0))
        self._debits_label.setText(
            format_placeholders(self.tr("Debits: %1"), f"{total_debits:,.2f}")
        )
        self._credits_label.setText(
            format_placeholders(self.tr("Credits: %1"), f"{total_credits:,.2f}")
        )
        self._balanced = total_debits == total_credits
        if self._balanced:
            self._balance_label.setText(self.tr("Balanced"))
        else:
            self._balance_label.setText(
                format_placeholders(
                    self.tr("Out of balance by %1"),
                    f"{abs(total_debits - total_credits):,.2f}",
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
                describe_error(exc),
            )
            return
        self.accept()

    def _assign_account(self, row: int, account_id: int, display_name: str) -> None:
        # fetch_accounts indents by depth for the picker; the model keeps
        # the bare name.
        name = display_name.strip()
        if row < len(self._entries):
            if self._entries[row].status in CONFIRMED_STATUSES:
                self._repaint()
                return
            self._move_entry_to_account(row, account_id, name)
        else:
            leg = self._added_legs[row - len(self._entries)]
            if leg.status in CONFIRMED_STATUSES:
                self._repaint()
                return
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
                    status=leg.status,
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
                    format_placeholders(
                        self.tr("Post failed:\n%1"), describe_error(exc)
                    ),
                )
                return
            self.accept()
            return
        # A reconciled entry's text fields may change, but only after a
        # warning: the reconciliation was balanced against its date and
        # amount, which stay locked.
        reconciled_changed = any(
            entry.status == EntryStatus.RECONCILED and entry != original
            for entry, original in zip(self._entries, self._fetched)
        )
        if reconciled_changed:
            answer = QMessageBox.question(
                self,
                self.tr("Edit Reconciled Entry"),
                self.tr(
                    "This transaction contains a reconciled entry. Changing "
                    "its name, memo, or reference will not change the "
                    "reconciliation. Continue?"
                ),
            )
            if answer != QMessageBox.StandardButton.Yes:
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
                status=entry.status,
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
                format_placeholders(
                    self.tr("Post failed:\n%1"), describe_error(exc)
                ),
            )
            return
        self.accept()

    def _on_cell_clicked(self, row: int, column: int) -> None:
        """Toggle an entry's cleared flag when its status cell is clicked.

        Fetched entries stage the change in _entries for posting; added
        legs carry their own status. A reconciled entry is locked and
        toggle_status returns None. The repaint refreshes the date and
        account locks from the new statuses.
        """
        if column != _STATUS_COLUMN:
            return
        if row < len(self._entries):
            entry = self._entries[row]
            new_status = toggle_status(entry.status)
            if new_status is None:
                return
            self._entries[row] = entry._replace(status=new_status)
            self._repaint()
            self._sync_delete_button()
            self._sync_remove_button()
            return
        leg_index = row - len(self._entries)
        if leg_index < 0 or leg_index >= len(self._added_legs):
            return
        leg = self._added_legs[leg_index]
        new_status = toggle_status(leg.status)
        if new_status is None:
            return
        leg.status = new_status
        self._repaint()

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
        elif column in _LEG_TEXT_FIELDS:
            setattr(leg, _LEG_TEXT_FIELDS[column], text)
        else:
            return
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
            if entry.status == EntryStatus.RECONCILED:
                self._restore_cell(row, column, entry)
                return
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
