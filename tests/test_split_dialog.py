#pyright: reportOptionalMemberAccess=false
from __future__ import annotations

from datetime import date
from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton

from app.core.fetch import DaybookRow
from app.core.types import AccountSide, EntryStatus
from app.windows.split_dialog import SplitDialog


def _entry(
    amount: Decimal, side: AccountSide = AccountSide.DEBIT, **overrides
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
            Decimal("-50.25"),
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
    assert table.columnCount() == 6

    # Every field of the first row is rendered.
    assert table.item(0, 0).text() == "2026-01-15"
    assert table.item(0, 1).text() == "RCP-0001"
    assert table.item(0, 2).text() == "Cash"
    assert table.item(0, 2).toolTip() == "Assets:Current Assets:Cash"
    assert table.item(0, 3).text() == "Coffee"
    assert table.item(0, 4).text() == "Morning fuel"
    assert table.item(0, 5).text() == "100.00"

    # Missing name, memo, and reference render as empty cells.
    assert table.item(1, 1).text() == ""
    assert table.item(1, 3).text() == ""
    assert table.item(1, 4).text() == ""
    assert table.item(1, 5).text() == "-50.25"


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


def test_dialog_post_button_shows_wip(qtbot, monkeypatch):
    entries = [
        _entry(Decimal("100.00")),
        _entry(
            Decimal("100.00"),
            side=AccountSide.CREDIT,
            account_name="Sales Revenue",
        ),
    ]
    dialog = _dialog(qtbot, entries)
    calls = []
    monkeypatch.setattr(
        "app.windows.split_dialog.show_wip_dialog",
        lambda parent, title: calls.append((parent, title)),
    )

    _button(dialog, "Post Split...").click()

    assert calls == [(dialog, "Post Split")]
