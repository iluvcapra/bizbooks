# pyright: reportOptionalMemberAccess=false
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import NamedTuple

import pytest
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QComboBox, QDialog, QMessageBox, QPushButton
from sqlalchemy import select

from app.core.database import initialize
from app.core.fetch import AccountMenuItem, fetch_entries
from app.core.modify.accounts import (
    AccountData,
    create_account,
)
from app.core.modify.transactions import (
    EntryUpdate,
    SplitLeg,
)
from app.core.schema import Account, Entry, ImportedTransaction, Transaction
from app.core.settings import get_setting
from app.core.types import (
    CLEARED_SYMBOL,
    LOCK_SYMBOL,
    MATCHED_MARK,
    AccountClass,
    AccountSide,
    Amount,
    EntryStatus,
    ImportStatus,
)
from app.gui.views.transaction_table import TransactionTable
from app.gui.windows.transaction_window import _NEW_ACCOUNT, SplitDialog


class _Leg(NamedTuple):
    """One leg to seed onto a transaction."""

    account: str
    amount: Amount
    name: str | None = "Coffee"
    memo: str | None = "Morning fuel"
    reference: str | None = "RCP-0001"
    status: EntryStatus = EntryStatus.UNSET


@pytest.fixture
def split_db(tmp_path):
    """A default database with the chart the dialog tests post against."""
    return initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(
                name="Assets",
                side=AccountSide.DEBIT,
                children=[Account(name="Cash", side=AccountSide.DEBIT)],
            ),
            Account(
                name="Revenue",
                side=AccountSide.CREDIT,
                children=[Account(name="Sales Revenue", side=AccountSide.CREDIT)],
            ),
            Account(name="Rent Expense", side=AccountSide.DEBIT),
        ],
    )


def _transaction(split_db, legs: list[_Leg]) -> int:
    """Book one transaction carrying *legs*; returns its id."""
    with split_db.session_scope() as session:
        txn = Transaction(date=date(2026, 1, 15))
        # Added to the session first, so the entries appended below
        # cascade in cleanly.
        session.add(txn)
        for leg in legs:
            account = session.scalars(
                select(Account).where(Account.name == leg.account)
            ).one()
            txn.entries.append(
                Entry(
                    amount=leg.amount,
                    account=account,
                    name=leg.name,
                    memo=leg.memo,
                    reference=leg.reference,
                    status=leg.status,
                )
            )
    # The id is assigned by the commit above; reading it inside the
    # scope would return None.
    return txn.id


def _dialog(qtbot, split_db, legs: list[_Leg]) -> SplitDialog:
    dialog = SplitDialog(_transaction(split_db, legs))
    qtbot.addWidget(dialog)
    return dialog


def _button(dialog: SplitDialog, name: str) -> QPushButton:
    button = dialog.findChild(QPushButton, name)
    assert button is not None
    return button


# --- Window setup ---


def test_dialog_window_properties(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [])
    assert dialog.windowModality() == Qt.WindowModality.ApplicationModal
    assert _button(dialog, "save_transaction_button").isDefault()


# --- Rendering ---


def test_dialog_renders_entries(qtbot, split_db):
    dialog = _dialog(
        qtbot,
        split_db,
        [
            _Leg("Cash", Decimal("100.00")),
            _Leg(
                "Sales Revenue",
                Decimal("50.25"),
                name=None,
                memo=None,
                reference=None,
            ),
        ],
    )
    table = dialog._table

    assert table.rowCount() == 2
    assert table.columnCount() == 7

    # Every field of the first row is rendered. The date is not a
    # column: it belongs to the transaction and shows in the picker.
    assert table.item(0, 3).text() == "RCP-0001"
    account_combo = table.cellWidget(0, 0)
    assert isinstance(account_combo, QComboBox)
    assert account_combo.currentText().strip() == "Cash"
    assert account_combo.currentData() == dialog._entries[0].account_id
    assert table.item(0, 1).text() == "Coffee"
    assert table.item(0, 2).text() == "Morning fuel"
    # A debit-side entry lands in the Debit column; its Credit cell is
    # empty.
    assert table.item(0, 5).text() == "100.00"
    assert table.item(0, 6).text() == ""

    # Missing name, memo, and reference render as empty cells.
    assert table.item(1, 3).text() == ""
    assert table.item(1, 1).text() == ""
    assert table.item(1, 2).text() == ""
    # A credit-side entry lands in the Credit column, magnitude only.
    assert table.item(1, 5).text() == ""
    assert table.item(1, 6).text() == "50.25"

    # The transaction's date shows in the picker above the table.
    assert dialog._date_edit.date() == QDate(2026, 1, 15)


def test_dialog_status_column(qtbot, split_db):
    """The dialog shows each entry's status flag, read-only."""
    dialog = _dialog(
        qtbot,
        split_db,
        [
            _Leg("Cash", Decimal("100.00")),
            _Leg("Sales Revenue", Decimal("100.00"), status=EntryStatus.CLEARED),
        ],
    )
    table = dialog._table
    assert table.item(0, 4).text() == " "
    assert table.item(1, 4).text() == CLEARED_SYMBOL
    # Added legs start unset, like the entries they join.
    _button(dialog, "add_split_button").click()
    assert table.item(2, 4).text() == " "


def test_dialog_shows_the_matched_mark(qtbot, split_db):
    """An entry standing for an imported bank line shows the mark."""
    txn_id = _transaction(split_db, [_Leg("Cash", Decimal("100.00"))])
    # Link the entry to an import record so it comes back matched.
    with split_db.session_scope() as session:
        entry = session.scalars(
            select(Entry).where(Entry.transaction_id == txn_id)
        ).one()
        session.add(
            ImportedTransaction(
                account_id=entry.account_id,
                source="QFX",
                source_key="matched",
                date=date(2026, 1, 15),
                amount=Decimal("100.00"),
                status=ImportStatus.MATCHED,
                entry_id=entry.id,
            )
        )

    dialog = SplitDialog(txn_id)
    qtbot.addWidget(dialog)
    # The leg is unset, so the mark stands alone in the status column.
    assert dialog._table.item(0, 4).text() == MATCHED_MARK


def test_dialog_shows_the_transaction_date(qtbot, split_db):
    """The transaction's date shows in a picker, not in a column."""
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    # One calendar picker stands for every row's date.
    assert dialog._date_edit.calendarPopup()
    assert dialog._date_edit.date() == QDate(2026, 1, 15)
    # The table carries no date column.
    assert dialog._table.columnCount() == 7


def test_dialog_fetches_date_for_empty_transaction(qtbot, split_db):
    """An entry-less transaction still shows its own date, not today's."""
    # No entries to carry the date, so it is fetched from the
    # transaction itself.
    dialog = _dialog(qtbot, split_db, [])
    assert dialog._date_edit.date() == QDate(2026, 1, 15)


def test_dialog_empty_selection(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [])
    assert dialog._table.rowCount() == 0
    # Saving is unconditional: the button stays live even with nothing
    # in the table.
    assert dialog._post_button.isEnabled()


# --- Totals ---


def test_dialog_balanced_totals_enable_post(qtbot, split_db):
    dialog = _dialog(
        qtbot,
        split_db,
        [
            _Leg("Cash", Decimal("100.00")),
            _Leg("Sales Revenue", Decimal("100.00")),
        ],
    )
    assert "100.00" in dialog._debits_label.text()
    assert "100.00" in dialog._credits_label.text()
    assert dialog._balanced is True
    assert dialog._post_button.isEnabled()


def test_dialog_debit_side_negative_counts_as_credit(qtbot, split_db):
    # A negative amount on a debit-side account (cash paid out) lands on
    # the credit side of the ledger.
    dialog = _dialog(
        qtbot,
        split_db,
        [
            _Leg("Cash", Decimal("250.00")),
            _Leg("Rent Expense", Decimal("-250.00")),
        ],
    )
    assert "250.00" in dialog._credits_label.text()
    assert dialog._balanced is True
    assert dialog._post_button.isEnabled()


def test_dialog_unbalanced_totals_keep_post_enabled(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    assert "100.00" in dialog._debits_label.text()
    assert "0.00" in dialog._credits_label.text()
    assert dialog._balanced is False
    assert "100.00" in dialog._balance_label.text()
    # Saving is unconditional: the totals only inform.
    assert dialog._post_button.isEnabled()
    _button(dialog, "add_split_button").click()
    dialog._table.item(1, 6).setText("50.00")
    assert dialog._balanced is False
    assert "50.00" in dialog._balance_label.text()
    assert dialog._post_button.isEnabled()


# --- Adding split rows ---


def test_add_split_appends_editable_row(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    table = dialog._table

    _button(dialog, "add_split_button").click()

    assert table.rowCount() == 2
    # The new row starts empty apart from the balancing amount: a
    # 100.00 credit offsets the +100.00 debit.
    assert table.item(1, 0) is None
    combo = table.cellWidget(1, 0)
    assert isinstance(combo, QComboBox)
    assert combo.currentData() is None
    assert table.item(1, 5).text() == ""
    assert table.item(1, 6).text() == "100.00"
    # Added rows accept edits; fetched entries' status does not, and the
    # account column is a picker on every row.
    assert table.item(1, 1).flags() & Qt.ItemFlag.ItemIsEditable
    assert table.item(0, 0) is None
    assert isinstance(table.cellWidget(0, 0), QComboBox)
    assert not table.item(0, 4).flags() & Qt.ItemFlag.ItemIsEditable


def test_added_split_row_copies_a_name(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    _button(dialog, "add_split_button").click()

    # The new leg borrows the fetched entry's name...
    assert dialog._added_legs[0].name == "Coffee"
    assert dialog._table.item(1, 1).text() == "Coffee"

    # ...and further splits copy the last added leg's name.
    dialog._table.item(1, 1).setText("Renamed")
    _button(dialog, "add_split_button").click()
    assert dialog._added_legs[1].name == "Renamed"


def test_added_split_row_name_without_entries(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [])
    _button(dialog, "add_split_button").click()
    assert dialog._added_legs[0].name == ""


def test_new_split_row_defaults_to_balancing_amount(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("-89.99"))])

    _button(dialog, "add_split_button").click()

    # A cash debit of 89.99 wants a +89.99 counterpart on the ledger
    # scale; the row arrives balanced and ready to post.
    assert dialog._table.item(1, 5).text() == "89.99"
    assert dialog._table.item(1, 6).text() == ""
    assert dialog._added_legs[0].amount == Decimal("89.99")
    assert dialog._balanced is True
    assert dialog._post_button.isEnabled()


def test_second_split_row_defaults_to_zero_when_balanced(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("-89.99"))])
    _button(dialog, "add_split_button").click()

    _button(dialog, "add_split_button").click()

    # The first leg already balances the table, so the second one
    # defaults to zero rather than double-counting: neither column
    # carries an amount.
    assert dialog._table.item(2, 5).text() == ""
    assert dialog._table.item(2, 6).text() == ""
    assert dialog._added_legs[1].amount == Decimal(0)


def test_balancing_default_avoids_negative_zero(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [])

    _button(dialog, "add_split_button").click()

    # A zero amount shows in neither column — and certainly not as
    # "-0.00".
    assert dialog._table.item(0, 5).text() == ""
    assert dialog._table.item(0, 6).text() == ""


def test_added_amount_edits_update_totals(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    table = dialog._table
    _button(dialog, "add_split_button").click()
    # The new row defaults to the balancing amount: a 100.00 credit.
    assert table.item(1, 6).text() == "100.00"
    assert dialog._balanced is True

    # Editing off the balance shows the shortfall; saving stays live.
    table.item(1, 6).setText("50.00")
    assert dialog._balanced is False
    assert "50.00" in dialog._balance_label.text()
    assert dialog._post_button.isEnabled()

    # Back to the balancing amount restores the balanced state.
    table.item(1, 6).setText("100.00")
    assert dialog._balanced is True


def test_text_edits_reach_the_leg(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [])
    table = dialog._table
    _button(dialog, "add_split_button").click()

    table.item(0, 3).setText("RCP-0002")
    table.item(0, 2).setText("Lunch")

    leg = dialog._added_legs[0]
    assert leg.reference == "RCP-0002"
    assert leg.memo == "Lunch"


def test_invalid_amount_snaps_back(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [])
    table = dialog._table
    _button(dialog, "add_split_button").click()

    # A valid edit lands first, so the snap-back has a currency-formatted
    # value to return to.
    table.item(0, 5).setText("50")
    table.item(0, 5).setText("abc")

    assert table.item(0, 5).text() == "50.00"
    assert table.item(0, 6).text() == ""
    assert dialog._added_legs[0].amount == Decimal(50)


def test_amount_edit_reformats_as_currency(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [])
    table = dialog._table
    _button(dialog, "add_split_button").click()

    table.item(0, 5).setText("1000.5")

    assert table.item(0, 5).text() == "1,000.50"
    assert table.item(0, 6).text() == ""
    assert dialog._added_legs[0].amount == Decimal("1000.5")


def test_amount_edit_normalizes_symbols_and_commas(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [])
    table = dialog._table
    _button(dialog, "add_split_button").click()

    table.item(0, 6).setText("$1,234.5")

    assert table.item(0, 6).text() == "1,234.50"
    assert table.item(0, 5).text() == ""
    assert dialog._added_legs[0].amount == Decimal("-1234.5")


def test_debit_and_credit_columns_exclude_each_other(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [])
    table = dialog._table
    _button(dialog, "add_split_button").click()

    # Entering a debit fills the Debit column...
    table.item(0, 5).setText("40.00")
    assert table.item(0, 5).text() == "40.00"
    assert table.item(0, 6).text() == ""

    # ...and entering a credit clears it, and vice versa.
    table.item(0, 6).setText("25.00")
    assert table.item(0, 5).text() == ""
    assert table.item(0, 6).text() == "25.00"
    assert dialog._added_legs[0].amount == Decimal("-25.00")

    table.item(0, 5).setText("10.00")
    assert table.item(0, 5).text() == "10.00"
    assert table.item(0, 6).text() == ""
    assert dialog._added_legs[0].amount == Decimal("10.00")


def test_negative_magnitude_is_rejected(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [])
    table = dialog._table
    _button(dialog, "add_split_button").click()

    table.item(0, 5).setText("-50")

    # The column picks the side, so a negative snaps back to blank.
    assert table.item(0, 5).text() == ""
    assert table.item(0, 6).text() == ""
    assert dialog._added_legs[0].amount == Decimal(0)


def test_remove_added_row(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    table = dialog._table
    _button(dialog, "add_split_button").click()
    table.selectRow(1)

    _button(dialog, "remove_entry_button").click()

    assert table.rowCount() == 1
    assert dialog._added_legs == []
    assert [entry.amount for entry in dialog._entries] == [Decimal("100.00")]


# --- Editing fetched entries ---


def test_fetched_entry_cells_are_editable(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    table = dialog._table
    # The text and money cells accept edits...
    for column in (1, 2, 3, 5, 6):
        assert table.item(0, column).flags() & Qt.ItemFlag.ItemIsEditable
    # ...while status stays out of free text and the account is a picker.
    assert not table.item(0, 4).flags() & Qt.ItemFlag.ItemIsEditable
    assert table.item(0, 0) is None
    assert isinstance(table.cellWidget(0, 0), QComboBox)


def test_editing_fetched_entry_text_reaches_the_row(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    table = dialog._table
    table.item(0, 1).setText("Renamed leg")
    table.item(0, 2).setText("")

    assert dialog._entries[0].name == "Renamed leg"
    assert dialog._entries[0].memo is None
    # The pristine copy is untouched, so posting diffs against it.
    assert dialog._fetched[0].name == "Coffee"


def test_editing_fetched_entry_amount_reformats(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    table = dialog._table
    table.item(0, 6).setText("25.00")

    # The credit column takes the magnitude; the debit cell clears.
    assert table.item(0, 6).text() == "25.00"
    assert table.item(0, 5).text() == ""
    # A credit on a debit-side account stores the flipped sign.
    assert dialog._entries[0].amount == Decimal("-25.00")
    assert "25.00" in dialog._credits_label.text()


def _record_entry_updates(monkeypatch):
    """Record update_transaction_entries calls instead of writing."""
    calls: list[list[EntryUpdate]] = []
    monkeypatch.setattr(
        "app.gui.windows.transaction_window.update_transaction_entries",
        lambda updates: calls.append(list(updates)),
    )
    return calls


def test_post_split_saves_edited_entries(qtbot, split_db, monkeypatch):
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    dialog._table.item(0, 1).setText("Renamed leg")
    updates = _record_entry_updates(monkeypatch)
    calls = _record_posts(monkeypatch)

    _button(dialog, "save_transaction_button").click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    # Edits alone save without booking any leg.
    assert calls == []
    assert updates == [
        [
            EntryUpdate(
                entry_id=dialog._entries[0].entry_id,
                account_id=dialog._entries[0].account_id,
                name="Renamed leg",
                memo="Morning fuel",
                reference="RCP-0001",
                amount=Decimal("100.00"),
                status=EntryStatus.UNSET,
            )
        ]
    ]


# --- Account picker ---


def _patch_accounts(monkeypatch, accounts):
    monkeypatch.setattr(
        "app.gui.windows.transaction_window.fetch_accounts",
        lambda: [
            AccountMenuItem(account_id, display_name, False)
            for account_id, display_name in accounts
        ],
    )


def _account_combo(dialog: SplitDialog, row: int) -> QComboBox:
    combo = dialog._table.cellWidget(row, 0)
    assert isinstance(combo, QComboBox)
    return combo


def _select_account(dialog: SplitDialog, row: int, account_id: int) -> None:
    combo = _account_combo(dialog, row)
    index = combo.findData(account_id)
    assert index >= 0
    combo.setCurrentIndex(index)


def test_account_combo_lists_chart(qtbot, split_db, monkeypatch):
    _patch_accounts(monkeypatch, [(1, "Assets"), (2, "  Cash"), (3, "Expenses")])
    dialog = _dialog(qtbot, split_db, [])
    _button(dialog, "add_split_button").click()

    combo = _account_combo(dialog, 0)

    # The placeholder comes first, then the chart in order.
    assert combo.itemData(0) is None
    account_items = [
        (combo.itemText(i), combo.itemData(i))
        for i in range(combo.count())
        if isinstance(combo.itemData(i), int)
    ]
    assert account_items == [
        ("Assets", 1),
        ("  Cash", 2),
        ("Expenses", 3),
    ]
    # The picker ends with the New Account action.
    assert combo.itemData(combo.count() - 1) is _NEW_ACCOUNT


def test_account_combo_assigns_account(qtbot, split_db, monkeypatch):
    _patch_accounts(monkeypatch, [(1, "Assets"), (2, "  Cash")])
    dialog = _dialog(qtbot, split_db, [])
    table = dialog._table
    _button(dialog, "add_split_button").click()

    _select_account(dialog, 0, 2)

    # The indent is picker dressing; the model holds the bare name.
    assert dialog._added_legs[0].account_id == 2
    assert dialog._added_legs[0].account_name == "Cash"
    assert table.item(0, 0) is None


def test_account_cells_use_combo_boxes(qtbot, split_db, monkeypatch):
    _patch_accounts(monkeypatch, [(2, "Cash")])
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    _button(dialog, "add_split_button").click()

    # Fetched legs and added legs both get a picker.
    for row in (0, 1):
        assert isinstance(dialog._table.cellWidget(row, 0), QComboBox)
        assert dialog._table.item(row, 0) is None


def test_assign_account_moves_fetched_leg(qtbot, split_db, monkeypatch):
    """Assigning a new account to a fetched leg moves it, on save too."""
    with split_db.session_scope() as session:
        revenue_id = (
            session.scalars(select(Account).where(Account.name == "Sales Revenue"))
            .one()
            .id
        )
    _patch_accounts(monkeypatch, [(revenue_id, "Sales Revenue")])
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    table = dialog._table
    entry_id = dialog._entries[0].entry_id

    _select_account(dialog, 0, revenue_id)

    # The amount is unchanged; the credit-side account flips the
    # presentation, moving the magnitude from Debit to Credit.
    moved = dialog._entries[0]
    assert moved.account_id == revenue_id
    assert moved.account_name == "Sales Revenue"
    assert moved.side == AccountSide.CREDIT
    assert moved.amount == Decimal("100.00")
    assert table.item(0, 5).text() == ""
    assert table.item(0, 6).text() == "100.00"

    # Posting persists the move.
    _button(dialog, "save_transaction_button").click()

    with split_db.session_scope() as session:
        entry = session.get(Entry, entry_id)
        assert entry is not None
        assert entry.account_id == revenue_id
        assert entry.amount == Decimal("100.00")


def test_added_account_cell_is_a_combo(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [])
    _button(dialog, "add_split_button").click()

    combo = _account_combo(dialog, 0)
    assert combo.currentData() is None
    assert dialog._table.item(0, 0) is None


def test_account_combo_new_account_creates_and_assigns(qtbot, split_db, monkeypatch):
    """New Account in the picker creates the account and assigns it."""
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])

    created: list[int] = []

    def fake_create(parent):
        account_id = create_account(
            AccountData(
                name="Misc Expense",
                side=AccountSide.DEBIT,
                account_class=AccountClass.OPERATING,
            )
        )
        created.append(account_id)
        return account_id

    monkeypatch.setattr(
        "app.gui.windows.transaction_window.create_account_via_dialog", fake_create
    )

    combo = _account_combo(dialog, 0)
    new_index = combo.findData(_NEW_ACCOUNT)
    assert new_index >= 0
    combo.setCurrentIndex(new_index)

    # The Cash leg moved onto the newly created account.
    assert dialog._entries[0].account_id == created[0]
    assert dialog._entries[0].account_name == "Misc Expense"
    # The picker now lists the new account and selects it.
    assert combo.findData(created[0]) >= 0
    assert combo.currentData() == created[0]


def test_account_combo_new_account_cancel_restores_selection(
    qtbot, split_db, monkeypatch
):
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    monkeypatch.setattr(
        "app.gui.windows.transaction_window.create_account_via_dialog",
        lambda parent: None,
    )

    combo = _account_combo(dialog, 0)
    previous = combo.currentData()
    combo.setCurrentIndex(combo.findData(_NEW_ACCOUNT))

    assert combo.currentData() == previous


# --- Removing entries ---


def test_remove_disabled_for_confirmed_entries(qtbot, split_db):
    """Remove stays disabled while a confirmed entry is selected."""
    dialog = _dialog(
        qtbot,
        split_db,
        [
            _Leg("Cash", Decimal("100.00")),
            _Leg("Sales Revenue", Decimal("100.00"), status=EntryStatus.CLEARED),
        ],
    )
    table = dialog._table
    remove_button = _button(dialog, "remove_entry_button")

    # Selecting the cleared entry's row disables Remove...
    table.selectRow(1)
    assert not remove_button.isEnabled()
    # ...while an unset entry's row keeps it enabled.
    table.clearSelection()
    table.selectRow(0)
    assert remove_button.isEnabled()
    # Added legs carry no status and stay removable.
    _button(dialog, "add_split_button").click()
    assert remove_button.isEnabled()


def test_dialog_remove_selected(qtbot, split_db):
    dialog = _dialog(
        qtbot,
        split_db,
        [
            _Leg("Cash", Decimal("100.00")),
            _Leg("Cash", Decimal("200.00")),
            _Leg("Sales Revenue", Decimal("-300.00")),
        ],
    )
    remove_button = _button(dialog, "remove_entry_button")
    assert not remove_button.isEnabled()

    # Selecting a row enables Remove.
    dialog._table.selectRow(1)
    assert remove_button.isEnabled()

    # Removing the selected row drops that entry and re-totals.
    remove_button.click()
    assert dialog._table.rowCount() == 2
    assert [entry.amount for entry in dialog._entries] == [
        Decimal("100.00"),
        Decimal("-300.00"),
    ]
    # 400 debit vs 0 credit: still unbalanced, and the selection is gone.
    assert dialog._balanced is False
    assert "400.00" in dialog._balance_label.text()
    assert not remove_button.isEnabled()


def test_dialog_remove_multiple_rows(qtbot, split_db):
    dialog = _dialog(
        qtbot,
        split_db,
        [_Leg("Cash", Decimal(str(amount))) for amount in (100, 200, 300)],
    )
    table = dialog._table
    table.item(0, 3).setSelected(True)
    table.item(2, 3).setSelected(True)

    _button(dialog, "remove_entry_button").click()

    assert dialog._table.rowCount() == 1
    assert [entry.amount for entry in dialog._entries] == [Decimal(200)]
    assert table.item(0, 5).text() == "200.00"


# --- Posting ---


def _record_messages(monkeypatch):
    """Capture QMessageBox warnings/criticals shown by the dialog."""
    messages: list[tuple[str, str]] = []

    class FakeBox:
        @staticmethod
        def warning(parent, title, text):
            messages.append(("warning", text))

        @staticmethod
        def critical(parent, title, text):
            messages.append(("critical", text))

    monkeypatch.setattr("app.gui.windows.transaction_window.QMessageBox", FakeBox)
    return messages


def _record_posts(monkeypatch):
    """Record add_split_entries calls instead of touching a database."""
    calls: list[tuple[int, list[SplitLeg]]] = []
    monkeypatch.setattr(
        "app.gui.windows.transaction_window.add_split_entries",
        lambda txn_id, legs: calls.append((txn_id, list(legs))),
    )
    return calls


def test_post_split_books_added_legs(qtbot, split_db, monkeypatch):
    _patch_accounts(monkeypatch, [(7, "Sales Revenue")])
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("-89.99"))])
    _button(dialog, "add_split_button").click()
    dialog._table.item(1, 5).setText("89.99")
    _select_account(dialog, 1, 7)
    calls = _record_posts(monkeypatch)

    _button(dialog, "save_transaction_button").click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    txn_id, legs = calls[0]
    assert txn_id == dialog._transaction_id
    # The leg carries the default name copied from the fetched entry.
    assert legs == [
        SplitLeg(
            account_id=7,
            amount=Decimal("89.99"),
            name="Coffee",
            memo=None,
            reference=None,
        )
    ]


def test_post_split_carries_leg_text_fields(qtbot, split_db, monkeypatch):
    _patch_accounts(monkeypatch, [(7, "Sales Revenue")])
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("-89.99"))])
    table = dialog._table
    _button(dialog, "add_split_button").click()
    table.item(1, 3).setText("RCP-0456")
    table.item(1, 1).setText("Office supplies")
    table.item(1, 2).setText("Paper and toner")
    table.item(1, 5).setText("89.99")
    _select_account(dialog, 1, 7)
    calls = _record_posts(monkeypatch)

    _button(dialog, "save_transaction_button").click()

    assert calls[0][1] == [
        SplitLeg(
            account_id=7,
            amount=Decimal("89.99"),
            name="Office supplies",
            memo="Paper and toner",
            reference="RCP-0456",
        )
    ]


def test_post_split_without_changes_dismisses(qtbot, split_db, monkeypatch):
    """Saving with no changes dismisses without touching the database."""
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    messages = _record_messages(monkeypatch)
    calls = _record_posts(monkeypatch)
    updates = _record_entry_updates(monkeypatch)

    _button(dialog, "save_transaction_button").click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    assert calls == []
    assert updates == []
    assert messages == []


def test_post_split_books_legs_on_empty_transaction(qtbot, split_db, monkeypatch):
    """A transaction with no entries accepts its first legs."""
    _patch_accounts(monkeypatch, [(7, "Sales Revenue")])
    dialog = _dialog(qtbot, split_db, [])
    _button(dialog, "add_split_button").click()
    dialog._table.item(0, 5).setText("100.00")
    _select_account(dialog, 0, 7)
    calls = _record_posts(monkeypatch)

    _button(dialog, "save_transaction_button").click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    assert len(calls) == 1


def test_post_split_persists_removed_leg(qtbot, split_db):
    """Removing a fetched leg and saving deletes it from the database."""
    dialog = _dialog(
        qtbot,
        split_db,
        [
            _Leg("Cash", Decimal("100.00")),
            _Leg("Rent Expense", Decimal("-100.00")),
        ],
    )
    txn_id = dialog._transaction_id
    dialog._table.selectRow(0)

    _button(dialog, "remove_entry_button").click()
    _button(dialog, "save_transaction_button").click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    with split_db.session_scope() as session:
        txn = session.get(Transaction, txn_id)
        assert txn is not None
        assert len(txn.entries) == 1
        assert txn.entries[0].account.name == "Rent Expense"


def test_post_split_saves_moved_date(qtbot, split_db):
    """Moving the date picker and saving rewrites the transaction's date."""
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    txn_id = dialog._transaction_id

    dialog._date_edit.setDate(QDate(2026, 2, 20))
    _button(dialog, "save_transaction_button").click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    with split_db.session_scope() as session:
        txn = session.get(Transaction, txn_id)
        assert txn is not None
        assert txn.date == date(2026, 2, 20)
        # The legs are untouched by a date-only move.
        assert len(txn.entries) == 1


def test_post_split_deletes_emptied_transaction(qtbot, split_db):
    """Removing every leg deletes the transaction itself."""
    dialog = _dialog(
        qtbot,
        split_db,
        [
            _Leg("Cash", Decimal("100.00")),
            _Leg("Rent Expense", Decimal("-100.00")),
        ],
    )
    txn_id = dialog._transaction_id
    dialog._table.selectRow(0)
    _button(dialog, "remove_entry_button").click()
    # The remaining leg shifts to row 0; remove it too.
    dialog._table.selectRow(0)
    _button(dialog, "remove_entry_button").click()

    _button(dialog, "save_transaction_button").click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    with split_db.session_scope() as session:
        assert session.get(Transaction, txn_id) is None
        assert session.scalars(select(Entry)).all() == []


def test_post_split_keeps_transaction_when_legs_replace_it(
    qtbot, split_db, monkeypatch
):
    """Removing the last fetched leg but adding one keeps the transaction."""
    # Unlike the recorded-call tests, this one posts for real, so the
    # account must actually exist: a bogus id would make the genuine
    # add_split_entries raise, and its error dialog would block the
    # headless test.
    with split_db.session_scope() as session:
        revenue_id = (
            session.scalars(select(Account).where(Account.name == "Sales Revenue"))
            .one()
            .id
        )
    _patch_accounts(monkeypatch, [(revenue_id, "Sales Revenue")])
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    _button(dialog, "add_split_button").click()
    dialog._table.item(1, 5).setText("100.00")
    _select_account(dialog, 1, revenue_id)
    # Remove the fetched leg; the added leg stays.
    dialog._table.selectRow(0)
    _button(dialog, "remove_entry_button").click()
    txn_id = dialog._transaction_id

    _button(dialog, "save_transaction_button").click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    with split_db.session_scope() as session:
        txn = session.get(Transaction, txn_id)
        assert txn is not None
        assert len(txn.entries) == 1
        assert txn.entries[0].account_id == revenue_id


def test_post_split_requires_an_account_on_every_leg(qtbot, split_db, monkeypatch):
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("-89.99"))])
    _button(dialog, "add_split_button").click()
    dialog._table.item(1, 5).setText("89.99")  # balanced, but no account
    messages = _record_messages(monkeypatch)
    calls = _record_posts(monkeypatch)

    _button(dialog, "save_transaction_button").click()

    assert calls == []
    assert messages[0][0] == "warning"


def test_post_split_reports_failure(qtbot, split_db, monkeypatch):
    _patch_accounts(monkeypatch, [(7, "Sales Revenue")])
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("-89.99"))])
    _button(dialog, "add_split_button").click()
    dialog._table.item(1, 5).setText("89.99")
    _select_account(dialog, 1, 7)
    messages = _record_messages(monkeypatch)

    def boom(txn_id, legs):
        raise ValueError("Account 7 was not found")

    monkeypatch.setattr("app.gui.windows.transaction_window.add_split_entries", boom)

    _button(dialog, "save_transaction_button").click()

    assert messages[0][0] == "critical"
    assert dialog.result() != QDialog.DialogCode.Accepted


def test_post_split_without_database_warns(qtbot, monkeypatch):
    # No initialize() and no patch: default_database() is None, so the
    # dialog opens with no legs and posting warns about the database.
    dialog = SplitDialog(1)
    qtbot.addWidget(dialog)
    messages = _record_messages(monkeypatch)
    calls = _record_posts(monkeypatch)

    _button(dialog, "save_transaction_button").click()

    assert calls == []
    assert len(messages) == 1
    assert messages[0][0] == "warning"


# --- New transaction ---


def test_new_transaction_dialog_starts_empty(qtbot, split_db):
    """A None transaction id opens the dialog in create mode."""
    dialog = SplitDialog(None)
    qtbot.addWidget(dialog)
    assert dialog._transaction_id is None
    assert dialog._entries == []
    # The date picker starts at today; there is no transaction to read.
    today = date.today()
    assert dialog._date_edit.date() == QDate(today.year, today.month, today.day)


def test_new_transaction_posts_creates_transaction(qtbot, split_db, monkeypatch):
    """Saving a new transaction books it with the added legs."""
    with split_db.session_scope() as session:
        revenue = session.scalars(
            select(Account).where(Account.name == "Sales Revenue")
        ).one()
        revenue_id = revenue.id
    _patch_accounts(monkeypatch, [(revenue_id, "Sales Revenue")])

    dialog = SplitDialog(None)
    qtbot.addWidget(dialog)
    _button(dialog, "add_split_button").click()
    _select_account(dialog, 0, revenue_id)
    dialog._table.item(0, 5).setText("100.00")  # a debit
    dialog._date_edit.setDate(QDate(2026, 3, 1))

    _button(dialog, "save_transaction_button").click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    with split_db.session_scope() as session:
        txns = session.scalars(select(Transaction)).all()
        assert len(txns) == 1
        txn = txns[0]
        assert txn.date == date(2026, 3, 1)
        assert len(txn.entries) == 1
        assert txn.entries[0].account_id == revenue_id
        # Credit-side account: the ledger-scale +100.00 stores flipped.
        assert txn.entries[0].amount == Decimal("-100.00")


def test_new_transaction_requires_a_row(qtbot, split_db, monkeypatch):
    """Saving with no added rows warns instead of booking an empty one."""
    dialog = SplitDialog(None)
    qtbot.addWidget(dialog)
    messages = _record_messages(monkeypatch)

    _button(dialog, "save_transaction_button").click()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert messages[0][0] == "warning"


def test_new_transaction_requires_an_account(qtbot, split_db, monkeypatch):
    """An added row without an account blocks the save."""
    dialog = SplitDialog(None)
    qtbot.addWidget(dialog)
    _button(dialog, "add_split_button").click()
    messages = _record_messages(monkeypatch)

    _button(dialog, "save_transaction_button").click()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert messages[0][0] == "warning"


# --- Geometry persistence ---


def test_dialog_geometry_persists_across_opens(qtbot, split_db):
    """The dialog's size and position survive reopening it."""
    legs = [_Leg("Cash", Decimal("100.00"))]

    first = _dialog(qtbot, split_db, legs)
    first.setGeometry(120, 90, 820, 420)
    # accept() fires finished, which saves the state.
    first.accept()

    assert get_setting("SplitDialog.geometry") == {
        "x": 120,
        "y": 90,
        "width": 820,
        "height": 420,
        "maximized": False,
    }

    second = _dialog(qtbot, split_db, legs)
    assert second.geometry().getRect() == (120, 90, 820, 420)


def test_dialog_without_database_skips_persistence(qtbot):
    # No initialize(): persistence is disabled, so closing the dialog
    # touches no database and must not raise.
    dialog = SplitDialog(1)
    qtbot.addWidget(dialog)
    dialog.accept()


def test_dialog_table_column_widths_persist(qtbot, split_db):
    """A resizable column's width survives into the next dialog."""
    legs = [_Leg("Cash", Decimal("100.00"))]

    first = _dialog(qtbot, split_db, legs)
    # Column 1 is Name, one of the dialog table's resizable columns.
    first._table.setColumnWidth(1, 150)

    second = _dialog(qtbot, split_db, legs)
    assert second._table.columnWidth(1) == 150


def test_account_combo_disables_locked_accounts(qtbot, split_db):
    """The chart picker disables accounts locked against new transactions."""
    with split_db.session_scope() as session:
        revenue = session.scalars(
            select(Account).where(Account.name == "Sales Revenue")
        ).one()
        revenue.locked = True
        revenue_id = revenue.id
        cash_id = (
            session.scalars(select(Account).where(Account.name == "Cash")).one().id
        )

    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    combo = _account_combo(dialog, 0)
    model = combo.model()

    by_id = {
        combo.itemData(i): i
        for i in range(combo.count())
        if combo.itemData(i) is not None
    }
    cash_index = by_id[cash_id]
    revenue_index = by_id[revenue_id]
    assert model.flags(model.index(cash_index, 0)) & Qt.ItemFlag.ItemIsEnabled
    assert not (
        model.flags(model.index(revenue_index, 0)) & Qt.ItemFlag.ItemIsEnabled
    )
    # The locked entry carries the lock marker; open ones do not.
    assert LOCK_SYMBOL in combo.itemText(revenue_index)
    assert LOCK_SYMBOL not in combo.itemText(cash_index)


# --- Deleting the transaction ---


def test_delete_button_hidden_in_create_mode(qtbot, split_db):
    dialog = SplitDialog(None)
    qtbot.addWidget(dialog)
    assert _button(dialog, "delete_transaction_button").isHidden()


def test_delete_button_enabled_for_deletable_transaction(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    delete_button = _button(dialog, "delete_transaction_button")
    assert not delete_button.isHidden()
    assert delete_button.isEnabled()


def test_delete_button_disabled_for_confirmed_entry(qtbot, split_db):
    dialog = _dialog(
        qtbot,
        split_db,
        [_Leg("Cash", Decimal("100.00"), status=EntryStatus.CLEARED)],
    )
    assert not _button(dialog, "delete_transaction_button").isEnabled()


def test_delete_button_disabled_for_locked_account(qtbot, split_db):
    with split_db.session_scope() as session:
        cash = session.scalars(select(Account).where(Account.name == "Cash")).one()
        cash.locked = True

    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    assert not _button(dialog, "delete_transaction_button").isEnabled()

    # Remove is disabled for the locked entry too.
    dialog._table.selectRow(0)
    assert not _button(dialog, "remove_entry_button").isEnabled()


def test_delete_button_enables_after_moving_off_locked_account(qtbot, split_db):
    with split_db.session_scope() as session:
        cash = session.scalars(select(Account).where(Account.name == "Cash")).one()
        cash.locked = True
        rent_id = session.scalars(
            select(Account).where(Account.name == "Rent Expense")
        ).one().id

    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    delete_button = _button(dialog, "delete_transaction_button")
    assert not delete_button.isEnabled()

    _select_account(dialog, 0, rent_id)

    assert delete_button.isEnabled()


def test_delete_button_deletes_and_accepts(qtbot, split_db, monkeypatch):
    class _FakeMessageBox:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(*args):
            return QMessageBox.StandardButton.Yes

        @staticmethod
        def warning(*args):
            raise AssertionError("no warning expected on a successful delete")

    monkeypatch.setattr("app.util.QMessageBox", _FakeMessageBox)
    monkeypatch.setattr(
        "app.gui.windows.transaction_window.QMessageBox", _FakeMessageBox
    )

    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    txn_id = dialog._transaction_id

    _button(dialog, "delete_transaction_button").click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    with split_db.session_scope() as session:
        assert session.get(Transaction, txn_id) is None


def test_delete_button_cancel_keeps_transaction(qtbot, split_db, monkeypatch):
    class _FakeMessageBox:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(*args):
            return QMessageBox.StandardButton.No

        @staticmethod
        def warning(*args):
            raise AssertionError("no warning expected on cancel")

    monkeypatch.setattr("app.util.QMessageBox", _FakeMessageBox)
    monkeypatch.setattr(
        "app.gui.windows.transaction_window.QMessageBox", _FakeMessageBox
    )

    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    txn_id = dialog._transaction_id

    _button(dialog, "delete_transaction_button").click()

    assert dialog.result() == QDialog.DialogCode.Rejected
    with split_db.session_scope() as session:
        assert session.get(Transaction, txn_id) is not None


def test_delete_button_warns_on_failure(qtbot, split_db, monkeypatch):
    shown: list[str] = []

    class _FakeMessageBox:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(*args):
            return QMessageBox.StandardButton.Yes

        @staticmethod
        def warning(parent, title, text):
            shown.append(text)

    monkeypatch.setattr("app.util.QMessageBox", _FakeMessageBox)
    monkeypatch.setattr(
        "app.gui.windows.transaction_window.QMessageBox", _FakeMessageBox
    )

    def fail(transaction_id):
        raise ValueError("refused")

    monkeypatch.setattr("app.gui.windows.transaction_window.delete_transaction", fail)

    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    _button(dialog, "delete_transaction_button").click()

    assert shown == ["refused"]
    assert dialog.result() == QDialog.DialogCode.Rejected


# --- Reconciled entries ---


def test_status_cell_click_toggles_cleared_and_updates_locks(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    table = dialog._table

    # UNSET -> CLEARED: the date and account lock immediately.
    dialog._on_cell_clicked(0, 4)
    assert dialog._entries[0].status is EntryStatus.CLEARED
    assert table.item(0, 4).text() == CLEARED_SYMBOL
    assert not dialog._date_edit.isEnabled()
    combo = table.cellWidget(0, 0)
    assert isinstance(combo, QComboBox)
    assert not combo.isEnabled()
    assert dialog._lock_warning.isHidden()

    # CLEARED -> UNSET: the locks release again.
    dialog._on_cell_clicked(0, 4)
    assert dialog._entries[0].status is EntryStatus.UNSET
    assert table.item(0, 4).text() == " "
    assert dialog._date_edit.isEnabled()
    combo = table.cellWidget(0, 0)
    assert isinstance(combo, QComboBox)
    assert combo.isEnabled()
    assert dialog._lock_warning.isHidden()


def test_status_cell_click_leaves_reconciled_locked(qtbot, split_db):
    dialog = _dialog(
        qtbot,
        split_db,
        [_Leg("Cash", Decimal("100.00"), status=EntryStatus.RECONCILED)],
    )
    table = dialog._table

    dialog._on_cell_clicked(0, 4)

    assert dialog._entries[0].status is EntryStatus.RECONCILED
    assert table.item(0, 4).text() == "R"


def test_status_cell_click_toggles_added_leg(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [])
    _button(dialog, "add_split_button").click()
    table = dialog._table

    dialog._on_cell_clicked(0, 4)

    assert dialog._added_legs[0].status is EntryStatus.CLEARED
    assert table.item(0, 4).text() == CLEARED_SYMBOL
    assert not dialog._date_edit.isEnabled()
    combo = table.cellWidget(0, 0)
    assert isinstance(combo, QComboBox)
    assert not combo.isEnabled()


def test_added_leg_status_is_carried_to_post(qtbot, split_db, monkeypatch):
    _patch_accounts(monkeypatch, [(7, "Sales Revenue")])
    dialog = _dialog(qtbot, split_db, [])
    _button(dialog, "add_split_button").click()
    dialog._table.item(0, 5).setText("100.00")
    _select_account(dialog, 0, 7)
    dialog._on_cell_clicked(0, 4)
    calls = _record_posts(monkeypatch)

    _button(dialog, "save_transaction_button").click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    assert calls[0][1][0].status is EntryStatus.CLEARED


def test_status_change_is_saved_on_post(qtbot, split_db):
    dialog = _dialog(qtbot, split_db, [_Leg("Cash", Decimal("100.00"))])
    entry_id = dialog._entries[0].entry_id
    dialog._on_cell_clicked(0, 4)

    _button(dialog, "save_transaction_button").click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    with split_db.session_scope() as session:
        entry = session.get(Entry, entry_id)
        assert entry is not None
        assert entry.status == EntryStatus.CLEARED


def test_cleared_entry_locks_date_and_account(qtbot, split_db):
    dialog = _dialog(
        qtbot,
        split_db,
        [_Leg("Cash", Decimal("100.00"), status=EntryStatus.CLEARED)],
    )
    table = dialog._table

    assert dialog._has_confirmed is True
    assert not dialog._date_edit.isEnabled()
    # Amount stays editable for a cleared entry; text stays editable too.
    for column in (1, 2, 3, 5, 6):
        assert table.item(0, column).flags() & Qt.ItemFlag.ItemIsEditable
    # The account picker is disabled.
    combo = table.cellWidget(0, 0)
    assert isinstance(combo, QComboBox)
    assert not combo.isEnabled()
    assert dialog._lock_warning.isHidden()


def test_cleared_flag_toggle_updates_split_dialog_locks(qtbot, split_db):
    """Toggling the cleared flag in the table changes the dialog's locks."""
    txn_id = _transaction(split_db, [_Leg("Cash", Decimal("100.00"))])
    with split_db.session_scope() as session:
        cash_id = session.scalars(
            select(Account.id).where(Account.name == "Cash")
        ).one()

    table = TransactionTable()
    qtbot.addWidget(table)
    table.load_entries(fetch_entries(cash_id))
    table._on_cell_clicked(0, TransactionTable.COL_STATUS)
    assert fetch_entries(cash_id)[0].status is EntryStatus.CLEARED

    dialog = SplitDialog(txn_id)
    qtbot.addWidget(dialog)
    assert not dialog._date_edit.isEnabled()
    combo = dialog._table.cellWidget(0, 0)
    assert isinstance(combo, QComboBox)
    assert not combo.isEnabled()
    assert dialog._table.item(0, 5).flags() & Qt.ItemFlag.ItemIsEditable

    # Toggling back to unset releases the locks on the next open.
    table._on_cell_clicked(0, TransactionTable.COL_STATUS)
    assert fetch_entries(cash_id)[0].status is EntryStatus.UNSET
    dialog2 = SplitDialog(txn_id)
    qtbot.addWidget(dialog2)
    assert dialog2._date_edit.isEnabled()
    combo2 = dialog2._table.cellWidget(0, 0)
    assert isinstance(combo2, QComboBox)
    assert combo2.isEnabled()


def test_reconciled_entry_locks_date_amount_and_account(qtbot, split_db):
    dialog = _dialog(
        qtbot,
        split_db,
        [_Leg("Cash", Decimal("100.00"), status=EntryStatus.RECONCILED)],
    )
    table = dialog._table

    assert dialog._has_reconciled is True
    assert not dialog._date_edit.isEnabled()
    # Amount cells are locked; text cells stay editable.
    assert not table.item(0, 5).flags() & Qt.ItemFlag.ItemIsEditable
    assert not table.item(0, 6).flags() & Qt.ItemFlag.ItemIsEditable
    for column in (1, 2, 3):
        assert table.item(0, column).flags() & Qt.ItemFlag.ItemIsEditable
    # The account picker is disabled.
    combo = table.cellWidget(0, 0)
    assert isinstance(combo, QComboBox)
    assert not combo.isEnabled()
    assert not dialog._lock_warning.isHidden()


def test_reconciled_entry_amount_edit_is_ignored(qtbot, split_db):
    dialog = _dialog(
        qtbot,
        split_db,
        [_Leg("Cash", Decimal("100.00"), status=EntryStatus.RECONCILED)],
    )
    table = dialog._table

    table.item(0, 6).setText("25.00")

    assert dialog._entries[0].amount == Decimal("100.00")
    assert table.item(0, 5).text() == "100.00"
    assert table.item(0, 6).text() == ""


def test_reconciled_entry_text_change_warns_on_save(
    qtbot, split_db, monkeypatch
):
    dialog = _dialog(
        qtbot,
        split_db,
        [_Leg("Cash", Decimal("100.00"), status=EntryStatus.RECONCILED)],
    )
    dialog._table.item(0, 1).setText("Renamed")
    updates = _record_entry_updates(monkeypatch)
    answers = []

    class FakeMessageBox:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(*args):
            return answers.pop(0)

        @staticmethod
        def critical(*args):
            raise AssertionError("no critical expected")

    monkeypatch.setattr(
        "app.gui.windows.transaction_window.QMessageBox", FakeMessageBox
    )

    answers.append(QMessageBox.StandardButton.No)
    _button(dialog, "save_transaction_button").click()
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert updates == []

    answers.append(QMessageBox.StandardButton.Yes)
    _button(dialog, "save_transaction_button").click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert len(updates) == 1
