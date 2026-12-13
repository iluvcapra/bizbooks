#pyright: reportOptionalMemberAccess=false
from __future__ import annotations

from datetime import date
from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QPushButton

from app.core.database import initialize
from app.core.fetch import DaybookRow
from app.core.mutate import SplitLeg
from app.core.settings import get_setting
from app.core.types import AccountSide, Amount, EntryStatus
from app.windows.split_dialog import SplitDialog


def _entry(
    amount: Amount, side: AccountSide = AccountSide.DEBIT, **overrides
) -> DaybookRow:
    """A DaybookRow with sensible defaults; overrides replace any field."""
    fields = {
        "transaction_id": 1,
        "entry_id": 1,
        "date": date(2026, 1, 15),
        "account_name": "Cash",
        "account_full_name": "Assets:Current Assets:Cash",
        "side": side,
        "name": "Coffee",
        "memo": "Morning fuel",
        "reference": "RCP-0001",
        "fitid": None,
        "status": EntryStatus.UNSET,
        "amount": amount,
    }
    fields.update(overrides)
    return DaybookRow(**fields)


def _dialog(qtbot, entries) -> SplitDialog:
    dialog = SplitDialog(entries)
    qtbot.addWidget(dialog)
    return dialog


def _button(dialog: SplitDialog, text: str) -> QPushButton:
    matches = [b for b in dialog.findChildren(QPushButton) if b.text() == text]
    assert len(matches) == 1
    return matches[0]


# --- Window setup ---


def test_dialog_window_properties(qtbot):
    dialog = _dialog(qtbot, [])
    assert dialog.windowTitle() == "Split Transaction"
    assert dialog.windowModality() == Qt.WindowModality.ApplicationModal


# --- Rendering ---


def test_dialog_renders_entries(qtbot):
    entries = [
        _entry(Decimal("100.00")),
        _entry(
            Decimal("50.25"),
            side=AccountSide.CREDIT,
            account_name="Sales Revenue",
            account_full_name="Revenue:Sales Revenue",
            name=None,
            memo=None,
            reference=None,
        ),
    ]
    dialog = _dialog(qtbot, entries)
    table = dialog._table

    assert table.rowCount() == 2
    assert table.columnCount() == 7

    # Every field of the first row is rendered.
    assert table.item(0, 0).text() == "2026-01-15"
    assert table.item(0, 1).text() == "RCP-0001"
    assert table.item(0, 2).text() == "Cash"
    assert table.item(0, 2).toolTip() == "Assets:Current Assets:Cash"
    assert table.item(0, 3).text() == "Coffee"
    assert table.item(0, 4).text() == "Morning fuel"
    # A debit-side entry lands in the Debit column; its Credit cell is
    # empty.
    assert table.item(0, 5).text() == "100.00"
    assert table.item(0, 6).text() == ""

    # Missing name, memo, and reference render as empty cells.
    assert table.item(1, 1).text() == ""
    assert table.item(1, 3).text() == ""
    assert table.item(1, 4).text() == ""
    # A credit-side entry lands in the Credit column, magnitude only.
    assert table.item(1, 5).text() == ""
    assert table.item(1, 6).text() == "50.25"


def test_dialog_empty_selection(qtbot):
    dialog = _dialog(qtbot, [])
    assert dialog._table.rowCount() == 0
    # Zero totals balance, but there is nothing to post.
    assert not dialog._post_button.isEnabled()


# --- Totals ---


def test_dialog_balanced_totals_enable_post(qtbot):
    entries = [
        _entry(Decimal("100.00")),
        _entry(
            Decimal("100.00"),
            side=AccountSide.CREDIT,
            account_name="Sales Revenue",
        ),
    ]
    dialog = _dialog(qtbot, entries)
    assert "green" in dialog._debits_label.text()
    assert "100.00" in dialog._debits_label.text()
    assert "green" in dialog._credits_label.text()
    assert "100.00" in dialog._credits_label.text()
    assert dialog._post_button.isEnabled()


def test_dialog_debit_side_negative_counts_as_credit(qtbot):
    # A negative amount on a debit-side account (cash paid out) lands on
    # the credit side of the ledger.
    entries = [
        _entry(Decimal("250.00")),
        _entry(Decimal("-250.00"), account_name="Rent Expense"),
    ]
    dialog = _dialog(qtbot, entries)
    assert "250.00" in dialog._credits_label.text()
    assert dialog._post_button.isEnabled()


def test_dialog_unbalanced_totals_disable_post(qtbot):
    dialog = _dialog(qtbot, [_entry(Decimal("100.00"))])
    assert "red" in dialog._debits_label.text()
    assert "100.00" in dialog._debits_label.text()
    assert "red" in dialog._credits_label.text()
    assert "0.00" in dialog._credits_label.text()
    assert not dialog._post_button.isEnabled()


# --- Adding split rows ---


def test_add_split_appends_editable_row(qtbot):
    dialog = _dialog(qtbot, [_entry(Decimal("100.00"))])
    table = dialog._table

    _button(dialog, "Add Split...").click()

    assert table.rowCount() == 2
    # The new row is dated today and starts empty apart from the
    # balancing amount: a 100.00 credit offsets the +100.00 debit.
    assert table.item(1, 0).text() == date.today().isoformat()
    assert table.item(1, 2).text() == ""
    assert table.item(1, 5).text() == ""
    assert table.item(1, 6).text() == "100.00"
    # Added rows accept edits; daybook rows do not.
    assert table.item(1, 3).flags() & Qt.ItemFlag.ItemIsEditable
    assert not table.item(0, 3).flags() & Qt.ItemFlag.ItemIsEditable


def test_new_split_row_defaults_to_balancing_amount(qtbot):
    dialog = _dialog(qtbot, [_entry(Decimal("-89.99"))])

    _button(dialog, "Add Split...").click()

    # A cash debit of 89.99 wants a +89.99 counterpart on the ledger
    # scale; the row arrives balanced and ready to post.
    assert dialog._table.item(1, 5).text() == "89.99"
    assert dialog._table.item(1, 6).text() == ""
    assert dialog._added_legs[0].amount == Decimal("89.99")
    assert "green" in dialog._debits_label.text()
    assert dialog._post_button.isEnabled()


def test_second_split_row_defaults_to_zero_when_balanced(qtbot):
    dialog = _dialog(qtbot, [_entry(Decimal("-89.99"))])
    _button(dialog, "Add Split...").click()

    _button(dialog, "Add Split...").click()

    # The first leg already balances the table, so the second one
    # defaults to zero rather than double-counting: neither column
    # carries an amount.
    assert dialog._table.item(2, 5).text() == ""
    assert dialog._table.item(2, 6).text() == ""
    assert dialog._added_legs[1].amount == Decimal(0)


def test_balancing_default_avoids_negative_zero(qtbot):
    dialog = _dialog(qtbot, [])

    _button(dialog, "Add Split...").click()

    # A zero amount shows in neither column — and certainly not as
    # "-0.00".
    assert dialog._table.item(0, 5).text() == ""
    assert dialog._table.item(0, 6).text() == ""


def test_added_amount_edits_update_totals(qtbot):
    dialog = _dialog(qtbot, [_entry(Decimal("100.00"))])
    table = dialog._table
    _button(dialog, "Add Split...").click()
    # The new row defaults to the balancing amount: a 100.00 credit.
    assert table.item(1, 6).text() == "100.00"
    assert "green" in dialog._debits_label.text()

    # Editing off the balance turns the totals red and disables posting.
    table.item(1, 6).setText("50.00")
    assert "red" in dialog._debits_label.text()
    assert not dialog._post_button.isEnabled()

    # Back to the balancing amount restores it.
    table.item(1, 6).setText("100.00")
    assert "green" in dialog._debits_label.text()
    assert dialog._post_button.isEnabled()


def test_text_edits_reach_the_leg(qtbot):
    dialog = _dialog(qtbot, [])
    table = dialog._table
    _button(dialog, "Add Split...").click()

    table.item(0, 1).setText("RCP-0002")
    table.item(0, 4).setText("Lunch")

    leg = dialog._added_legs[0]
    assert leg.reference == "RCP-0002"
    assert leg.memo == "Lunch"


def test_invalid_amount_snaps_back(qtbot):
    dialog = _dialog(qtbot, [])
    table = dialog._table
    _button(dialog, "Add Split...").click()

    # A valid edit lands first, so the snap-back has a currency-formatted
    # value to return to.
    table.item(0, 5).setText("50")
    table.item(0, 5).setText("abc")

    assert table.item(0, 5).text() == "50.00"
    assert table.item(0, 6).text() == ""
    assert dialog._added_legs[0].amount == Decimal(50)


def test_amount_edit_reformats_as_currency(qtbot):
    dialog = _dialog(qtbot, [])
    table = dialog._table
    _button(dialog, "Add Split...").click()

    table.item(0, 5).setText("1000.5")

    assert table.item(0, 5).text() == "1,000.50"
    assert table.item(0, 6).text() == ""
    assert dialog._added_legs[0].amount == Decimal("1000.5")


def test_amount_edit_normalizes_symbols_and_commas(qtbot):
    dialog = _dialog(qtbot, [])
    table = dialog._table
    _button(dialog, "Add Split...").click()

    table.item(0, 6).setText("$1,234.5")

    assert table.item(0, 6).text() == "1,234.50"
    assert table.item(0, 5).text() == ""
    assert dialog._added_legs[0].amount == Decimal("-1234.5")


def test_debit_and_credit_columns_exclude_each_other(qtbot):
    dialog = _dialog(qtbot, [])
    table = dialog._table
    _button(dialog, "Add Split...").click()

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


def test_negative_magnitude_is_rejected(qtbot):
    dialog = _dialog(qtbot, [])
    table = dialog._table
    _button(dialog, "Add Split...").click()

    table.item(0, 5).setText("-50")

    # The column picks the side, so a negative snaps back to blank.
    assert table.item(0, 5).text() == ""
    assert table.item(0, 6).text() == ""
    assert dialog._added_legs[0].amount == Decimal(0)


def test_invalid_date_snaps_back(qtbot):
    dialog = _dialog(qtbot, [])
    table = dialog._table
    _button(dialog, "Add Split...").click()

    table.item(0, 0).setText("not-a-date")

    assert table.item(0, 0).text() == date.today().isoformat()


def test_remove_added_row(qtbot):
    dialog = _dialog(qtbot, [_entry(Decimal("100.00"))])
    table = dialog._table
    _button(dialog, "Add Split...").click()
    table.selectRow(1)

    _button(dialog, "Remove").click()

    assert table.rowCount() == 1
    assert dialog._added_legs == []
    assert [entry.amount for entry in dialog._entries] == [Decimal("100.00")]


# --- Account picker ---


def _patch_accounts(monkeypatch, accounts):
    monkeypatch.setattr(
        "app.windows.split_dialog.fetch_accounts", lambda: accounts
    )


def test_account_menu_lists_chart(qtbot, monkeypatch):
    _patch_accounts(
        monkeypatch, [(1, "Assets"), (2, "  Cash"), (3, "Expenses")]
    )
    dialog = _dialog(qtbot, [])
    _button(dialog, "Add Split...").click()

    menu = dialog._account_menu(0)

    assert [action.text() for action in menu.actions()] == [
        "Assets",
        "  Cash",
        "Expenses",
    ]
    assert [action.data() for action in menu.actions()] == [1, 2, 3]


def test_account_menu_assigns_account(qtbot, monkeypatch):
    _patch_accounts(monkeypatch, [(1, "Assets"), (2, "  Cash")])
    dialog = _dialog(qtbot, [])
    table = dialog._table
    _button(dialog, "Add Split...").click()

    dialog._account_menu(0).actions()[1].trigger()

    # The indent is menu dressing; the cell holds the bare name.
    assert dialog._added_legs[0].account_id == 2
    assert dialog._added_legs[0].account_name == "Cash"
    assert table.item(0, 2).text() == "Cash"


def test_double_click_opens_account_menu_for_added_rows(qtbot, monkeypatch):
    _patch_accounts(monkeypatch, [(1, "Cash")])
    dialog = _dialog(qtbot, [_entry(Decimal("100.00"))])
    _button(dialog, "Add Split...").click()

    opened = []
    monkeypatch.setattr(
        dialog, "_open_account_menu", lambda leg_index: opened.append(leg_index)
    )

    # An added row's Account cell opens the picker for that leg.
    dialog._table.cellDoubleClicked.emit(1, 2)
    assert opened == [0]

    # Daybook rows and other columns are ignored.
    dialog._table.cellDoubleClicked.emit(0, 2)
    dialog._table.cellDoubleClicked.emit(1, 3)
    assert opened == [0]


def test_added_account_cell_is_not_free_text(qtbot):
    dialog = _dialog(qtbot, [])
    _button(dialog, "Add Split...").click()

    item = dialog._table.item(0, 2)
    assert not item.flags() & Qt.ItemFlag.ItemIsEditable
    assert "account" in item.toolTip().lower()


# --- Removing entries ---


def test_dialog_remove_selected(qtbot):
    entries = [
        _entry(Decimal("100.00")),
        _entry(Decimal("200.00")),
        _entry(Decimal("-300.00"), side=AccountSide.CREDIT),
    ]
    dialog = _dialog(qtbot, entries)
    remove_button = _button(dialog, "Remove")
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
    # 100 debit vs 300 credit: still unbalanced, and the selection is gone.
    assert "red" in dialog._debits_label.text()
    assert not remove_button.isEnabled()


def test_dialog_remove_multiple_rows(qtbot):
    entries = [_entry(Decimal(str(amount))) for amount in (100, 200, 300)]
    dialog = _dialog(qtbot, entries)
    table = dialog._table
    table.item(0, 0).setSelected(True)
    table.item(2, 0).setSelected(True)

    _button(dialog, "Remove").click()

    assert dialog._table.rowCount() == 1
    assert [entry.amount for entry in dialog._entries] == [Decimal(200)]
    assert table.item(0, 5).text() == "200.00"


# --- Posting ---


def _open_db(monkeypatch):
    """Pretend a database is active, for the posting tests."""
    monkeypatch.setattr(
        "app.windows.split_dialog.default_database", lambda: object()
    )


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

    monkeypatch.setattr("app.windows.split_dialog.QMessageBox", FakeBox)
    return messages


def _record_posts(monkeypatch):
    """Record add_split_entries calls instead of touching a database."""
    calls: list[tuple[int, list[SplitLeg]]] = []
    monkeypatch.setattr(
        "app.windows.split_dialog.add_split_entries",
        lambda txn_id, legs: calls.append((txn_id, list(legs))),
    )
    return calls


def test_post_split_books_added_legs(qtbot, monkeypatch):
    _patch_accounts(monkeypatch, [(7, "Sales Revenue")])
    _open_db(monkeypatch)
    entries = [_entry(Decimal("-89.99"))]
    dialog = _dialog(qtbot, entries)
    _button(dialog, "Add Split...").click()
    dialog._table.item(1, 5).setText("89.99")
    dialog._account_menu(0).actions()[0].trigger()
    calls = _record_posts(monkeypatch)

    _button(dialog, "Post Split...").click()

    assert dialog.result() == QDialog.DialogCode.Accepted
    txn_id, legs = calls[0]
    assert txn_id == entries[0].transaction_id
    assert legs == [
        SplitLeg(
            account_id=7,
            amount=Decimal("89.99"),
            name=None,
            memo=None,
            reference=None,
        )
    ]


def test_post_split_carries_leg_text_fields(qtbot, monkeypatch):
    _patch_accounts(monkeypatch, [(7, "Sales Revenue")])
    _open_db(monkeypatch)
    dialog = _dialog(qtbot, [_entry(Decimal("-89.99"))])
    table = dialog._table
    _button(dialog, "Add Split...").click()
    table.item(1, 1).setText("RCP-0456")
    table.item(1, 3).setText("Office supplies")
    table.item(1, 4).setText("Paper and toner")
    table.item(1, 5).setText("89.99")
    dialog._account_menu(0).actions()[0].trigger()
    calls = _record_posts(monkeypatch)

    _button(dialog, "Post Split...").click()

    assert calls[0][1] == [
        SplitLeg(
            account_id=7,
            amount=Decimal("89.99"),
            name="Office supplies",
            memo="Paper and toner",
            reference="RCP-0456",
        )
    ]


def test_post_split_requires_a_leg(qtbot, monkeypatch):
    _open_db(monkeypatch)
    entries = [
        _entry(Decimal("100.00")),
        _entry(Decimal("100.00"), side=AccountSide.CREDIT),
    ]
    dialog = _dialog(qtbot, entries)
    messages = _record_messages(monkeypatch)
    calls = _record_posts(monkeypatch)

    _button(dialog, "Post Split...").click()

    assert calls == []
    assert messages[0][0] == "warning"
    assert "split row" in messages[0][1]


def test_post_split_requires_daybook_entries(qtbot, monkeypatch):
    _open_db(monkeypatch)
    dialog = _dialog(qtbot, [])
    _button(dialog, "Add Split...").click()
    messages = _record_messages(monkeypatch)
    calls = _record_posts(monkeypatch)

    _button(dialog, "Post Split...").click()

    assert calls == []
    assert messages[0][0] == "warning"
    assert "daybook entry" in messages[0][1]


def test_post_split_rejects_multiple_transactions(qtbot, monkeypatch):
    _open_db(monkeypatch)
    entries = [
        _entry(Decimal("100.00")),
        _entry(
            Decimal("100.00"),
            side=AccountSide.CREDIT,
            transaction_id=2,
        ),
    ]
    dialog = _dialog(qtbot, entries)
    # A zero-amount leg keeps the totals balanced so posting reaches
    # the multi-transaction check.
    _button(dialog, "Add Split...").click()
    messages = _record_messages(monkeypatch)
    calls = _record_posts(monkeypatch)

    _button(dialog, "Post Split...").click()

    assert calls == []
    assert messages[0][0] == "warning"
    assert "transaction" in messages[0][1]


def test_post_split_requires_an_account_on_every_leg(qtbot, monkeypatch):
    _open_db(monkeypatch)
    dialog = _dialog(qtbot, [_entry(Decimal("-89.99"))])
    _button(dialog, "Add Split...").click()
    dialog._table.item(1, 5).setText("89.99")  # balanced, but no account
    messages = _record_messages(monkeypatch)
    calls = _record_posts(monkeypatch)

    _button(dialog, "Post Split...").click()

    assert calls == []
    assert messages[0][0] == "warning"
    assert "account" in messages[0][1]


def test_post_split_reports_failure(qtbot, monkeypatch):
    _patch_accounts(monkeypatch, [(7, "Sales Revenue")])
    _open_db(monkeypatch)
    dialog = _dialog(qtbot, [_entry(Decimal("-89.99"))])
    _button(dialog, "Add Split...").click()
    dialog._table.item(1, 5).setText("89.99")
    dialog._account_menu(0).actions()[0].trigger()
    messages = _record_messages(monkeypatch)

    def boom(txn_id, legs):
        raise ValueError("Account 7 was not found")

    monkeypatch.setattr("app.windows.split_dialog.add_split_entries", boom)

    _button(dialog, "Post Split...").click()

    assert messages[0][0] == "critical"
    assert dialog.result() != QDialog.DialogCode.Accepted


def test_post_split_without_database_warns(qtbot, monkeypatch):
    # No initialize() and no patch: default_database() is None.
    entries = [
        _entry(Decimal("100.00")),
        _entry(Decimal("100.00"), side=AccountSide.CREDIT),
    ]
    dialog = _dialog(qtbot, entries)
    messages = _record_messages(monkeypatch)
    calls = _record_posts(monkeypatch)

    _button(dialog, "Post Split...").click()

    assert calls == []
    assert messages == [("warning", "No database is open.")]


# --- Geometry persistence ---


def test_dialog_geometry_persists_across_opens(qtbot, tmp_path):
    """The dialog's size and position survive reopening it."""
    initialize(tmp_path / "test.books")
    entries = [_entry(Decimal("100.00"))]

    first = _dialog(qtbot, entries)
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

    second = _dialog(qtbot, entries)
    assert second.geometry().getRect() == (120, 90, 820, 420)


def test_dialog_without_database_skips_persistence(qtbot):
    # No initialize(): persistence is disabled, so closing the dialog
    # touches no database and must not raise.
    dialog = _dialog(qtbot, [_entry(Decimal("100.00"))])
    dialog.accept()


def test_dialog_table_column_widths_persist(qtbot, tmp_path):
    """A resizable column's width survives into the next dialog."""
    initialize(tmp_path / "test.books")
    entries = [_entry(Decimal("100.00"))]

    first = _dialog(qtbot, entries)
    # Column 3 is Name, one of the dialog table's resizable columns.
    first._table.setColumnWidth(3, 150)

    second = _dialog(qtbot, entries)
    assert second._table.columnWidth(3) == 150
