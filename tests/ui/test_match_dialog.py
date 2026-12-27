# pyright: reportOptionalMemberAccess=false
from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QTableWidget,
)
from sqlalchemy import select

from app.core.database import initialize
from app.core.fetch import fetch_receipt_match_candidates
from app.core.schema import (
    Account,
    Attachment,
    Entry,
    ImportedTransaction,
    Receipt,
    Transaction,
)
from app.core.types import AccountSide, EntryStatus, ImportStatus, ReceiptStatus
from app.gui.windows.match_dialog import MatchDialog

FIRST_LINE_DATE = date(2025, 1, 2)
FIRST_LINE_AMOUNT = Decimal("3850.00")


@pytest.fixture
def match_db(tmp_path):
    """A database with a parked line on Cash and entries to match it to.

    Cash holds two unlinked entries plus one the import booked (claimed
    by its own record, so the picker must show it disabled); Petty Cash
    and Savings each hold one, to prove the picker is scoped to the
    line's account. A record already stands for Petty Cash's entry.
    """
    db = initialize(
        tmp_path / "test.books",
        [
            Account(
                name="Cash",
                side=AccountSide.DEBIT,
                children=[Account(name="Petty Cash", side=AccountSide.DEBIT)],
            ),
            Account(name="Savings", side=AccountSide.DEBIT),
        ],
    )
    with db.session_scope() as session:
        ids = {
            account.name: account.id
            for account in session.scalars(select(Account))
        }
        # The accounts stay referenced for the scope: an Account whose
        # only references die mid-session cannot emit collection changes.
        cash_account = session.get(Account, ids["Cash"])
        petty_account = session.get(Account, ids["Petty Cash"])
        savings_account = session.get(Account, ids["Savings"])
        cash_first = Entry(
            amount=FIRST_LINE_AMOUNT, name="My deposit", status=EntryStatus.UNSET
        )
        cash_first.transaction = Transaction(date=FIRST_LINE_DATE)
        cash_account.entries.append(cash_first)
        cash_second = Entry(
            amount=Decimal("10.00"), name="Coffee", status=EntryStatus.UNSET
        )
        cash_second.transaction = Transaction(date=FIRST_LINE_DATE)
        cash_account.entries.append(cash_second)
        # The entry the import booked for Cash, claimed by its own
        # record: the picker shows it, disabled.
        booked = Entry(
            amount=Decimal("9.99"),
            name="Booked import",
            status=EntryStatus.CLEARED,
        )
        booked.transaction = Transaction(date=date(2025, 1, 3))
        cash_account.entries.append(booked)
        petty = Entry(
            amount=FIRST_LINE_AMOUNT, name="Petty entry", status=EntryStatus.UNSET
        )
        petty.transaction = Transaction(date=FIRST_LINE_DATE)
        petty_account.entries.append(petty)
        savings = Entry(
            amount=FIRST_LINE_AMOUNT, name="Savings entry"
        )
        savings.transaction = Transaction(date=FIRST_LINE_DATE)
        savings_account.entries.append(savings)
        session.flush()
        cash_first_id = cash_first.id
        cash_second_id = cash_second.id
        # A record already claims the Petty Cash entry.
        session.add(
            ImportedTransaction(
                account_id=ids["Petty Cash"],
                source="QFX",
                source_key="claimed",
                date=FIRST_LINE_DATE,
                amount=FIRST_LINE_AMOUNT,
                status=ImportStatus.MATCHED,
                entry=petty,
                booked_entry=True,
            )
        )
        # And one claims the booked Cash entry.
        session.add(
            ImportedTransaction(
                account_id=ids["Cash"],
                source="QFX",
                source_key="booked-1",
                date=date(2025, 1, 3),
                amount=Decimal("9.99"),
                status=ImportStatus.MATCHED,
                entry=booked,
                booked_entry=True,
            )
        )
        # The parked line under review sits on Cash.
        record = ImportedTransaction(
            account_id=ids["Cash"],
            source="QFX",
            source_key="parked",
            date=FIRST_LINE_DATE,
            amount=FIRST_LINE_AMOUNT,
            name="Direct Deposit - Payroll",
            status=ImportStatus.UNMATCHED,
            booked_entry=False,
        )
        session.add(record)
        session.flush()
        record_id = record.id
    return SimpleNamespace(
        db=db,
        cash_id=ids["Cash"],
        record_id=record_id,
        cash_first_id=cash_first_id,
        cash_second_id=cash_second_id,
        booked_id=booked.id,
    )


def _ok_button(dialog: MatchDialog):
    button = dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert button is not None
    return button


def _row_ids(table: QTableWidget) -> set[int]:
    return {
        table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        for row in range(table.rowCount())
    }


def _row_of(table: QTableWidget, entry_id: int) -> int:
    """The table row carrying the given entry id."""
    for row in range(table.rowCount()):
        item = table.item(row, 0)
        assert item is not None
        if item.data(Qt.ItemDataRole.UserRole) == entry_id:
            return row
    raise AssertionError(f"no row for entry {entry_id}")


def test_dialog_lists_the_line_account_entries(qtbot, match_db):
    dialog = MatchDialog(import_id=match_db.record_id)
    qtbot.addWidget(dialog)

    # Every Cash entry appears — including the booked one; the Petty
    # Cash and Savings entries do not.
    assert _row_ids(dialog._table) == {
        match_db.cash_first_id,
        match_db.cash_second_id,
        match_db.booked_id,
    }


def test_dialog_claimed_entry_is_disabled(qtbot, match_db):
    dialog = MatchDialog(import_id=match_db.record_id)
    qtbot.addWidget(dialog)

    row = _row_of(dialog._table, match_db.booked_id)
    item = dialog._table.item(row, 0)
    assert item is not None
    # The claimed entry is shown, but not pickable, and says why.
    assert not item.flags() & Qt.ItemFlag.ItemIsEnabled
    assert item.toolTip() == dialog._claimed_tooltip
    # The pickable rows stay enabled.
    for entry_id in (match_db.cash_first_id, match_db.cash_second_id):
        other = dialog._table.item(_row_of(dialog._table, entry_id), 0)
        assert other is not None
        assert other.flags() & Qt.ItemFlag.ItemIsEnabled


def test_dialog_search_finds_claimed_entry(qtbot, match_db):
    """A search for a claimed entry's name finds it — and shows why it
    cannot be picked."""
    dialog = MatchDialog(import_id=match_db.record_id)
    qtbot.addWidget(dialog)

    dialog._search.setText("booked")
    assert _row_ids(dialog._table) == {match_db.booked_id}
    item = dialog._table.item(_row_of(dialog._table, match_db.booked_id), 0)
    assert item is not None
    assert not item.flags() & Qt.ItemFlag.ItemIsEnabled


def test_dialog_cannot_pick_claimed_row(qtbot, match_db):
    dialog = MatchDialog(import_id=match_db.record_id)
    qtbot.addWidget(dialog)

    dialog._table.selectRow(_row_of(dialog._table, match_db.booked_id))

    # Whether the disabled row takes a selection at all, OK stays
    # disabled and there is no entry to return.
    assert not _ok_button(dialog).isEnabled()
    with pytest.raises(ValueError):
        dialog.selected_entry_id()


def test_dialog_shows_the_line_summary(qtbot, match_db):
    dialog = MatchDialog(import_id=match_db.record_id)
    qtbot.addWidget(dialog)

    summary = dialog.findChildren(QLabel)[0]
    text = summary.text()
    assert "2025-01-02" in text
    assert "3,850.00" in text
    assert "Direct Deposit - Payroll" in text


def test_dialog_search_filters(qtbot, match_db):
    dialog = MatchDialog(import_id=match_db.record_id)
    qtbot.addWidget(dialog)

    dialog._search.setText("coffee")
    assert _row_ids(dialog._table) == {match_db.cash_second_id}

    dialog._search.setText("3,850.00")
    assert _row_ids(dialog._table) == {match_db.cash_first_id}

    dialog._search.setText("nothing here")
    assert dialog._table.rowCount() == 0


def test_dialog_ok_disabled_until_selection(qtbot, match_db):
    dialog = MatchDialog(import_id=match_db.record_id)
    qtbot.addWidget(dialog)

    assert not _ok_button(dialog).isEnabled()

    dialog._table.selectRow(0)
    assert _ok_button(dialog).isEnabled()


def test_dialog_selected_entry_id(qtbot, match_db):
    dialog = MatchDialog(import_id=match_db.record_id)
    qtbot.addWidget(dialog)

    # With nothing selected there is no entry to return.
    with pytest.raises(ValueError):
        dialog.selected_entry_id()

    dialog._table.selectRow(0)
    selected = dialog.selected_entry_id()
    assert selected in {
        match_db.cash_first_id,
        match_db.cash_second_id,
    }


def test_dialog_double_click_selects(qtbot, match_db):
    dialog = MatchDialog(import_id=match_db.record_id)
    qtbot.addWidget(dialog)

    # A real double-click arrives with the row already selected; the
    # emit alone doesn't select, so do that part by hand.
    dialog._table.selectRow(0)
    dialog._table.itemDoubleClicked.emit(dialog._table.item(0, 0))

    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.selected_entry_id() == dialog._table.item(0, 0).data(
        Qt.ItemDataRole.UserRole
    )


def test_dialog_unknown_import_id_raises(qtbot, match_db):
    with pytest.raises(ValueError):
        MatchDialog(import_id=999)


def test_dialog_receipt_mode_disables_entries_with_receipts(qtbot, match_db):
    with match_db.db.session_scope() as session:
        session.add(
            Receipt(
                attachment=Attachment(
                    title="receipt.png",
                    content=b"png bytes",
                    mime_type="image/png",
                ),
                status=ReceiptStatus.BOOKED,
                entry_id=match_db.cash_first_id,
                date=date(2025, 1, 2),
            )
        )
    dialog = MatchDialog(
        account_id=match_db.cash_id,
        summary="2025-01-02  3,850.00",
        candidates=fetch_receipt_match_candidates(match_db.cash_id),
        title="Match Receipt to Entry",
        claimed_tooltip="claimed-tooltip",
    )
    qtbot.addWidget(dialog)

    claimed_row = _row_of(dialog._table, match_db.cash_first_id)
    claimed_item = dialog._table.item(claimed_row, 0)
    assert claimed_item is not None
    assert not claimed_item.flags() & Qt.ItemFlag.ItemIsEnabled
    assert claimed_item.toolTip() == "claimed-tooltip"

    # An entry claimed by an imported line is still pickable for a receipt.
    imported_row = _row_of(dialog._table, match_db.booked_id)
    imported_item = dialog._table.item(imported_row, 0)
    assert imported_item is not None
    assert imported_item.flags() & Qt.ItemFlag.ItemIsEnabled

    # The other entry stays pickable too.
    free_row = _row_of(dialog._table, match_db.cash_second_id)
    free_item = dialog._table.item(free_row, 0)
    assert free_item is not None
    assert free_item.flags() & Qt.ItemFlag.ItemIsEnabled


def test_dialog_wrong_direction_entry_is_disabled(qtbot, match_db):
    candidates = [
        candidate._replace(wrong_direction=True)
        if candidate.entry_id == match_db.cash_second_id
        else candidate
        for candidate in fetch_receipt_match_candidates(match_db.cash_id)
    ]
    dialog = MatchDialog(
        account_id=match_db.cash_id,
        summary="2025-01-02  3,850.00",
        candidates=candidates,
        title="Match Receipt to Entry",
        claimed_tooltip="claimed-tooltip",
        wrong_direction_tooltip="wrong-direction-tooltip",
    )
    qtbot.addWidget(dialog)

    wrong_row = _row_of(dialog._table, match_db.cash_second_id)
    wrong_item = dialog._table.item(wrong_row, 0)
    assert wrong_item is not None
    assert not wrong_item.flags() & Qt.ItemFlag.ItemIsEnabled
    assert wrong_item.toolTip() == "wrong-direction-tooltip"

    free_row = _row_of(dialog._table, match_db.cash_first_id)
    free_item = dialog._table.item(free_row, 0)
    assert free_item is not None
    assert free_item.flags() & Qt.ItemFlag.ItemIsEnabled
