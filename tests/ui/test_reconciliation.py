from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import ClassVar

import pytest
from PySide6.QtCore import QDate, QPoint, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
)
from sqlalchemy import select

from app.core.database import initialize
from app.core.fetch import (
    fetch_attachment_content,
    fetch_deletable_account_ids,
    fetch_entries,
    fetch_in_progress_reconciliation,
    fetch_reconciliation,
    fetch_reconciliation_attachments,
    fetch_reconciliation_view,
    fetch_reconciliations,
)
from app.core.modify.accounts import (
    AccountData,
    create_account,
    delete_account,
)
from app.core.modify.reconciliation import (
    add_reconciliation_attachment,
    delete_reconciliation,
    finish_reconciliation,
    set_reconciliation_entry,
    start_reconciliation,
    update_reconciliation,
)
from app.core.modify.transactions import (
    EntryUpdate,
    set_entry_status,
    update_transaction_date,
    update_transaction_entries,
)
from app.core.schema import (
    Account,
    Attachment,
    Entry,
    Reconciliation,
    ReconciliationEntry,
    Transaction,
)
from app.core.settings import get_setting
from app.core.types import (
    PAPERCLIP_SYMBOL,
    AccountClass,
    AccountSide,
    EntryStatus,
    ReconciliationStatus,
)
from app.gui.sections.reconciliation import ReconciliationItem
from app.gui.views.reconciliation_table import ReconciliationTable


def _add_entry(session, account, entry_date, amount, name, status=EntryStatus.UNSET):
    session.add(
        Transaction(
            date=entry_date,
            entries=[
                Entry(
                    amount=Decimal(amount),
                    account=account,
                    name=name,
                    status=status,
                )
            ],
        )
    )


@pytest.fixture
def recon_db(tmp_path):
    """Cash entries spanning a Jan 31 statement, plus a prior reconciliation."""
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Sales Revenue", side=AccountSide.CREDIT),
            Account(name="Other", side=AccountSide.DEBIT),
        ],
    )
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        other = session.scalars(
            select(Account).where(Account.name == "Other")
        ).one()
        _add_entry(
            session,
            cash,
            date(2025, 12, 15),
            "200.00",
            "Prior reconciled",
            EntryStatus.RECONCILED,
        )
        _add_entry(session, cash, date(2026, 1, 1), "100.00", "Jan 1 deposit")
        _add_entry(
            session,
            cash,
            date(2026, 1, 5),
            "50.00",
            "Jan 5 cleared deposit",
            EntryStatus.CLEARED,
        )
        _add_entry(
            session,
            cash,
            date(2026, 1, 10),
            "-20.00",
            "Jan 10 cleared withdrawal",
            EntryStatus.CLEARED,
        )
        _add_entry(session, cash, date(2026, 1, 31), "10.00", "Jan 31 deposit")
        _add_entry(session, cash, date(2026, 2, 1), "30.00", "Feb 1 deposit")
        _add_entry(session, other, date(2026, 1, 15), "5.00", "Other entry")
    return db


def _account_id(db, name):
    with db.session_scope() as session:
        return session.scalars(
            select(Account.id).where(Account.name == name)
        ).one()


def _entry_id(db, name):
    with db.session_scope() as session:
        return session.scalars(select(Entry.id).where(Entry.name == name)).one()


def _entry_status(db, name):
    with db.session_scope() as session:
        return EntryStatus(
            session.scalars(select(Entry.status).where(Entry.name == name)).one()
        )


def _entry_row(db, account_id, name):
    return next(
        row for row in fetch_entries(account_id) if row.name == name
    )


def _selected_names(view):
    return {entry.name for entry in view.entries if entry.selected}


# --- Starting and updating ---


def test_start_reconciliation_preselects_cleared_entries(recon_db):
    cash_id = _account_id(recon_db, "Cash")
    rec_id = start_reconciliation(
        cash_id, date(2026, 1, 31), Decimal("230.00")
    )

    view = fetch_reconciliation_view(cash_id, reconciliation_id=rec_id)
    assert view.reconciliation is not None
    assert view.reconciliation.status is ReconciliationStatus.IN_PROGRESS
    assert view.beginning_balance == Decimal("200.00")
    assert view.cleared_balance == Decimal("230.00")
    assert view.difference == Decimal("0.00")
    assert _selected_names(view) == {
        "Jan 5 cleared deposit",
        "Jan 10 cleared withdrawal",
    }
    # Reconciled entries are hidden; after-date entries are visible but
    # not included.
    names = [entry.name for entry in view.entries]
    assert "Prior reconciled" not in names
    assert names == [
        "Jan 1 deposit",
        "Jan 5 cleared deposit",
        "Jan 10 cleared withdrawal",
        "Jan 31 deposit",
        "Feb 1 deposit",
    ]
    feb = next(entry for entry in view.entries if entry.name == "Feb 1 deposit")
    assert feb.included is False
    assert feb.cleared_balance is None
    # The draft leaves entry statuses untouched.
    assert _entry_status(recon_db, "Jan 5 cleared deposit") is EntryStatus.CLEARED
    assert _entry_status(recon_db, "Jan 1 deposit") is EntryStatus.UNSET


def test_start_reconciliation_refuses_locked_account(recon_db):
    locked_id = create_account(
        AccountData(
            name="Locked",
            side=AccountSide.DEBIT,
            locked=True,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    with pytest.raises(ValueError):
        start_reconciliation(locked_id, date(2026, 1, 31), Decimal(0))


def test_start_reconciliation_refuses_duplicate_in_progress(recon_db):
    cash_id = _account_id(recon_db, "Cash")
    start_reconciliation(cash_id, date(2026, 1, 31), Decimal("230.00"))
    with pytest.raises(ValueError):
        start_reconciliation(cash_id, date(2026, 1, 31), Decimal("230.00"))


def test_start_reconciliation_refuses_unknown_account(recon_db):
    with pytest.raises(ValueError):
        start_reconciliation(999, date(2026, 1, 31), Decimal(0))


def test_update_reconciliation_deselects_late_entries(recon_db):
    cash_id = _account_id(recon_db, "Cash")
    rec_id = start_reconciliation(
        cash_id, date(2026, 1, 31), Decimal("230.00")
    )
    update_reconciliation(rec_id, date(2026, 1, 7), Decimal("230.00"))

    view = fetch_reconciliation_view(cash_id, reconciliation_id=rec_id)
    assert view.statement_date == date(2026, 1, 7)
    assert _selected_names(view) == {"Jan 5 cleared deposit"}
    jan10 = _entry_id(recon_db, "Jan 10 cleared withdrawal")
    with recon_db.session_scope() as session:
        assert session.get(ReconciliationEntry, (rec_id, jan10)) is None


def test_update_reconciliation_refuses_completed(recon_db):
    cash_id = _account_id(recon_db, "Cash")
    rec_id = start_reconciliation(
        cash_id, date(2026, 1, 31), Decimal("230.00")
    )
    finish_reconciliation(rec_id)
    with pytest.raises(ValueError):
        update_reconciliation(rec_id, date(2026, 1, 31), Decimal("230.00"))


# --- Selecting entries ---


def test_set_reconciliation_entry_selects_and_deselects(recon_db):
    cash_id = _account_id(recon_db, "Cash")
    rec_id = start_reconciliation(
        cash_id, date(2026, 1, 31), Decimal("230.00")
    )
    jan1 = _entry_id(recon_db, "Jan 1 deposit")
    jan5 = _entry_id(recon_db, "Jan 5 cleared deposit")

    set_reconciliation_entry(rec_id, jan1, True)
    view = fetch_reconciliation_view(cash_id, reconciliation_id=rec_id)
    assert view.cleared_balance == Decimal("330.00")
    assert view.difference == Decimal("-100.00")

    set_reconciliation_entry(rec_id, jan5, False)
    view = fetch_reconciliation_view(cash_id, reconciliation_id=rec_id)
    assert view.cleared_balance == Decimal("280.00")
    assert view.difference == Decimal("-50.00")


def test_set_reconciliation_entry_refuses_ineligible_entries(recon_db):
    cash_id = _account_id(recon_db, "Cash")
    rec_id = start_reconciliation(
        cash_id, date(2026, 1, 31), Decimal("230.00")
    )
    with pytest.raises(ValueError):
        set_reconciliation_entry(
            rec_id, _entry_id(recon_db, "Feb 1 deposit"), True
        )
    with pytest.raises(ValueError):
        set_reconciliation_entry(
            rec_id, _entry_id(recon_db, "Prior reconciled"), True
        )
    with pytest.raises(ValueError):
        set_reconciliation_entry(
            rec_id, _entry_id(recon_db, "Other entry"), True
        )


# --- Finishing and deleting ---


def test_finish_reconciliation_refuses_out_of_balance(recon_db):
    cash_id = _account_id(recon_db, "Cash")
    rec_id = start_reconciliation(
        cash_id, date(2026, 1, 31), Decimal("999.00")
    )
    with pytest.raises(ValueError):
        finish_reconciliation(rec_id)
    assert (
        fetch_reconciliation(rec_id).status
        is ReconciliationStatus.IN_PROGRESS
    )
    assert _entry_status(recon_db, "Jan 5 cleared deposit") is EntryStatus.CLEARED


def test_finish_reconciliation_marks_selected_entries_reconciled(recon_db):
    cash_id = _account_id(recon_db, "Cash")
    rec_id = start_reconciliation(
        cash_id, date(2026, 1, 31), Decimal("230.00")
    )
    finish_reconciliation(rec_id)

    assert _entry_status(recon_db, "Jan 5 cleared deposit") is EntryStatus.RECONCILED
    assert (
        _entry_status(recon_db, "Jan 10 cleared withdrawal")
        is EntryStatus.RECONCILED
    )
    assert _entry_status(recon_db, "Jan 1 deposit") is EntryStatus.UNSET
    assert _entry_status(recon_db, "Feb 1 deposit") is EntryStatus.UNSET

    record = fetch_reconciliation(rec_id)
    assert record is not None
    assert record.status is ReconciliationStatus.COMPLETED
    assert record.beginning_balance == Decimal("200.00")
    assert record.cleared_balance == Decimal("230.00")
    assert record.completed_at is not None
    assert fetch_in_progress_reconciliation(cash_id) is None
    history = fetch_reconciliations(
        cash_id, status=ReconciliationStatus.COMPLETED
    )
    assert [row.id for row in history] == [rec_id]

    jan5 = _entry_id(recon_db, "Jan 5 cleared deposit")
    with recon_db.session_scope() as session:
        join = session.get(ReconciliationEntry, (rec_id, jan5))
        assert join is not None
        assert join.previous_status == "C"


def test_delete_in_progress_reconciliation_leaves_entries_untouched(recon_db):
    cash_id = _account_id(recon_db, "Cash")
    rec_id = start_reconciliation(
        cash_id, date(2026, 1, 31), Decimal("230.00")
    )
    delete_reconciliation(rec_id)

    assert fetch_reconciliation(rec_id) is None
    assert _entry_status(recon_db, "Jan 5 cleared deposit") is EntryStatus.CLEARED
    assert _entry_status(recon_db, "Jan 1 deposit") is EntryStatus.UNSET
    with recon_db.session_scope() as session:
        assert session.scalars(select(ReconciliationEntry)).all() == []


def test_delete_completed_reconciliation_restores_previous_statuses(recon_db):
    cash_id = _account_id(recon_db, "Cash")
    rec_id = start_reconciliation(
        cash_id, date(2026, 1, 31), Decimal("330.00")
    )
    set_reconciliation_entry(rec_id, _entry_id(recon_db, "Jan 1 deposit"), True)
    finish_reconciliation(rec_id)
    assert _entry_status(recon_db, "Jan 1 deposit") is EntryStatus.RECONCILED

    delete_reconciliation(rec_id)

    # The UNSET entry returns to UNSET; the CLEARED entries return to
    # CLEARED.
    assert _entry_status(recon_db, "Jan 1 deposit") is EntryStatus.UNSET
    assert _entry_status(recon_db, "Jan 5 cleared deposit") is EntryStatus.CLEARED
    assert (
        _entry_status(recon_db, "Jan 10 cleared withdrawal")
        is EntryStatus.CLEARED
    )
    assert fetch_reconciliation(rec_id) is None


def test_locked_account_cannot_finish_but_can_delete(recon_db):
    cash_id = _account_id(recon_db, "Cash")
    rec_id = start_reconciliation(
        cash_id, date(2026, 1, 31), Decimal("230.00")
    )
    with recon_db.session_scope() as session:
        session.get(Account, cash_id).locked = True
    with pytest.raises(ValueError):
        finish_reconciliation(rec_id)
    delete_reconciliation(rec_id)
    assert fetch_reconciliation(rec_id) is None


# --- Attachments ---


def test_reconciliation_attachment_round_trip_and_unlink(recon_db):
    cash_id = _account_id(recon_db, "Cash")
    rec_id = start_reconciliation(
        cash_id, date(2026, 1, 31), Decimal("230.00")
    )
    attachment_id = add_reconciliation_attachment(
        rec_id, "statement.pdf", b"pdf bytes", "application/pdf"
    )

    attachments = fetch_reconciliation_attachments(rec_id)
    assert [(row.id, row.title) for row in attachments] == [
        (attachment_id, "statement.pdf")
    ]
    assert fetch_attachment_content(attachment_id) == (
        "statement.pdf",
        b"pdf bytes",
    )
    record = fetch_reconciliation(rec_id)
    assert record is not None
    assert record.has_attachment is True

    delete_reconciliation(rec_id)
    with recon_db.session_scope() as session:
        attachment = session.get(Attachment, attachment_id)
        assert attachment is not None
        assert attachment.owner_id is None
        assert attachment.owner_type is None


# --- Account deletion ---


def test_account_with_reconciliation_cannot_be_deleted(recon_db):
    empty_id = create_account(
        AccountData(
            name="Empty",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    start_reconciliation(empty_id, date(2026, 1, 31), Decimal(0))
    assert empty_id not in fetch_deletable_account_ids()
    with pytest.raises(ValueError):
        delete_account(empty_id)


# --- Reconciled entry immutability ---


def test_cleared_entry_guards(recon_db):
    cash_id = _account_id(recon_db, "Cash")
    other_id = _account_id(recon_db, "Other")
    row = _entry_row(recon_db, cash_id, "Jan 5 cleared deposit")
    assert row.status is EntryStatus.CLEARED

    # Account is immutable for a cleared entry.
    with pytest.raises(ValueError):
        update_transaction_entries(
            [
                EntryUpdate(
                    entry_id=row.entry_id,
                    account_id=other_id,
                    name=row.name,
                    memo=row.memo,
                    reference=row.reference,
                    amount=row.amount,
                )
            ]
        )
    # Date is immutable for a cleared entry.
    with pytest.raises(ValueError):
        update_transaction_date(row.transaction_id, date(2026, 2, 2))
    # Amount remains editable for a cleared entry.
    update_transaction_entries(
        [
            EntryUpdate(
                entry_id=row.entry_id,
                account_id=cash_id,
                name=row.name,
                memo=row.memo,
                reference=row.reference,
                amount=row.amount + Decimal("1.00"),
            )
        ]
    )
    with recon_db.session_scope() as session:
        entry = session.get(Entry, row.entry_id)
        assert entry is not None
        assert entry.amount == row.amount + Decimal("1.00")
    # A cleared entry can still be toggled back to unset.
    set_entry_status(row.entry_id, EntryStatus.UNSET)
    assert _entry_status(recon_db, "Jan 5 cleared deposit") is EntryStatus.UNSET


def test_update_transaction_entries_changes_cleared_status(recon_db):
    cash_id = _account_id(recon_db, "Cash")
    row = _entry_row(recon_db, cash_id, "Jan 5 cleared deposit")
    update_transaction_entries(
        [
            EntryUpdate(
                entry_id=row.entry_id,
                account_id=cash_id,
                name=row.name,
                memo=row.memo,
                reference=row.reference,
                amount=row.amount,
                status=EntryStatus.UNSET,
            )
        ]
    )
    assert _entry_status(recon_db, "Jan 5 cleared deposit") is EntryStatus.UNSET


def test_reconciled_entry_guards(recon_db):
    cash_id = _account_id(recon_db, "Cash")
    other_id = _account_id(recon_db, "Other")
    rec_id = start_reconciliation(
        cash_id, date(2026, 1, 31), Decimal("230.00")
    )
    finish_reconciliation(rec_id)

    row = _entry_row(recon_db, cash_id, "Jan 5 cleared deposit")
    assert row.status is EntryStatus.RECONCILED

    # Amount is immutable.
    with pytest.raises(ValueError):
        update_transaction_entries(
            [
                EntryUpdate(
                    entry_id=row.entry_id,
                    account_id=cash_id,
                    name=row.name,
                    memo=row.memo,
                    reference=row.reference,
                    amount=row.amount + Decimal("1.00"),
                )
            ]
        )
    # Account is immutable.
    with pytest.raises(ValueError):
        update_transaction_entries(
            [
                EntryUpdate(
                    entry_id=row.entry_id,
                    account_id=other_id,
                    name=row.name,
                    memo=row.memo,
                    reference=row.reference,
                    amount=row.amount,
                )
            ]
        )
    # Date is immutable.
    with pytest.raises(ValueError):
        update_transaction_date(row.transaction_id, date(2026, 2, 2))
    # Status cannot be toggled, through either setter.
    with pytest.raises(ValueError):
        set_entry_status(row.entry_id, EntryStatus.UNSET)
    with pytest.raises(ValueError):
        update_transaction_entries(
            [
                EntryUpdate(
                    entry_id=row.entry_id,
                    account_id=cash_id,
                    name=row.name,
                    memo=row.memo,
                    reference=row.reference,
                    amount=row.amount,
                    status=EntryStatus.UNSET,
                )
            ]
        )
    # Text fields remain mutable.
    update_transaction_entries(
        [
            EntryUpdate(
                entry_id=row.entry_id,
                account_id=cash_id,
                name="Renamed",
                memo=row.memo,
                reference=row.reference,
                amount=row.amount,
            )
        ]
    )
    with recon_db.session_scope() as session:
        entry = session.get(Entry, row.entry_id)
        assert entry is not None
        assert entry.name == "Renamed"


# --- UI ---


def _detail(qtbot, item):
    container = item.detail()
    qtbot.addWidget(container)
    return container


def _button(container, name):
    button = container.findChild(QPushButton, name)
    assert button is not None
    return button


def _account_combo(container):
    return container.findChild(QComboBox)


def _date_edit(container):
    return container.findChild(QDateEdit)


def _balance_edit(container):
    edit = container.findChild(QLineEdit, "balance_edit")
    assert edit is not None
    return edit


def _table(container):
    return container.findChild(ReconciliationTable)


def _history(container):
    return container.findChild(QListWidget)


def _label(container, name):
    label = container.findChild(QLabel, name)
    assert label is not None
    return label


def _patch_question(monkeypatch, answer):
    messages = []

    class FakeMessageBox:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(*args):
            return answer

        @staticmethod
        def warning(parent, title, text):
            messages.append(text)

    monkeypatch.setattr(
        "app.gui.sections.reconciliation.QMessageBox", FakeMessageBox
    )
    return messages


class _FakeSignal:
    def __init__(self):
        self._slots = []

    def connect(self, slot):
        self._slots.append(slot)

    def emit(self):
        for slot in self._slots:
            slot()


class _FakeAction:
    def __init__(self, text):
        self.text = text
        self.enabled = True
        self._object_name = ""
        self.triggered = _FakeSignal()

    def setEnabled(self, enabled):
        self.enabled = enabled

    def setObjectName(self, name):
        self._object_name = name

    def objectName(self):
        return self._object_name


class _FakeMenu:
    instances: ClassVar[list] = []

    def __init__(self, parent=None):
        self.actions = []
        self.exec_called = False
        _FakeMenu.instances.append(self)

    def addAction(self, text):
        action = _FakeAction(text)
        self.actions.append(action)
        return action

    def addSeparator(self):
        self.actions.append(None)

    def exec(self, *args):
        self.exec_called = True


def _history_menu(container, monkeypatch):
    """Open the history list's context menu and return the fake menu."""
    _FakeMenu.instances.clear()
    monkeypatch.setattr("app.gui.sections.reconciliation.QMenu", _FakeMenu)
    history = _history(container)
    item = history.item(0)
    assert item is not None
    pos = history.visualItemRect(item).center()
    history.customContextMenuRequested.emit(pos)
    assert _FakeMenu.instances
    return _FakeMenu.instances[-1]


def _history_action(menu, name):
    for action in menu.actions:
        if action is not None and action.objectName() == name:
            return action
    raise AssertionError(f"no action named {name!r}")


def _start(qtbot, recon_db, statement_date, balance):
    item = ReconciliationItem()
    container = _detail(qtbot, item)
    _date_edit(container).setDate(
        QDate(statement_date.year, statement_date.month, statement_date.day)
    )
    _balance_edit(container).setText(balance)
    _button(container, "start_reconciliation_button").click()
    return container


def test_reconciliation_detail_builds_and_previews(qtbot, recon_db):
    container = _detail(qtbot, ReconciliationItem())
    combo = _account_combo(container)
    assert combo.count() == 3
    table = _table(container)
    assert table.rowCount() == 5
    names = [
        table.item(row, ReconciliationTable.COL_NAME).text()
        for row in range(table.rowCount())
    ]
    assert "Prior reconciled" not in names
    assert "Feb 1 deposit" in names
    assert "200.00" in _label(container, "beginning_label").text()
    assert "200.00" in _label(container, "cleared_label").text()
    assert "-200.00" in _label(container, "difference_label").text()
    assert _button(container, "start_reconciliation_button").isEnabled()
    assert not _button(container, "finish_reconciliation_button").isEnabled()
    assert not _button(container, "delete_reconciliation_button").isEnabled()
    assert table._interactive is False


def test_reconciliation_start_and_finish_flow(qtbot, recon_db, monkeypatch):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    table = _table(container)
    assert table.rowCount() == 5
    assert "230.00" in _label(container, "cleared_label").text()
    assert "0.00" in _label(container, "difference_label").text()
    assert _button(container, "finish_reconciliation_button").isEnabled()
    assert not _button(container, "start_reconciliation_button").isEnabled()

    _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)
    _button(container, "finish_reconciliation_button").click()

    assert _entry_status(recon_db, "Jan 5 cleared deposit") is EntryStatus.RECONCILED
    assert (
        _entry_status(recon_db, "Jan 10 cleared withdrawal")
        is EntryStatus.RECONCILED
    )
    history = _history(container)
    assert history.count() == 1
    assert "2026-01-31" in history.item(0).text()
    assert "230.00" in history.item(0).text()
    # Reconciled entries are hidden from the preview.
    assert table.rowCount() == 3


def test_reconciliation_toggle_entry_updates_summary(qtbot, recon_db):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    table = _table(container)
    row = next(
        row
        for row in range(table.rowCount())
        if table.item(row, ReconciliationTable.COL_NAME).text()
        == "Jan 1 deposit"
    )
    table._on_cell_clicked(row, ReconciliationTable.COL_STATUS)

    assert "330.00" in _label(container, "cleared_label").text()
    assert "-100.00" in _label(container, "difference_label").text()
    assert not _button(container, "finish_reconciliation_button").isEnabled()
    jan1 = _entry_id(recon_db, "Jan 1 deposit")
    with recon_db.session_scope() as session:
        assert (
            session.scalars(
                select(ReconciliationEntry).where(
                    ReconciliationEntry.entry_id == jan1
                )
            ).one()
            is not None
        )


def test_reconciliation_after_statement_entry_ignored(qtbot, recon_db):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    table = _table(container)
    row = next(
        row
        for row in range(table.rowCount())
        if table.item(row, ReconciliationTable.COL_NAME).text()
        == "Feb 1 deposit"
    )
    table._on_cell_clicked(row, ReconciliationTable.COL_STATUS)
    assert "230.00" in _label(container, "cleared_label").text()
    feb1 = _entry_id(recon_db, "Feb 1 deposit")
    with recon_db.session_scope() as session:
        assert (
            session.scalars(
                select(ReconciliationEntry).where(
                    ReconciliationEntry.entry_id == feb1
                )
            ).first()
            is None
        )


def test_reconciliation_delete_in_progress_abandons(qtbot, recon_db, monkeypatch):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)
    _button(container, "delete_reconciliation_button").click()

    assert _entry_status(recon_db, "Jan 5 cleared deposit") is EntryStatus.CLEARED
    assert _entry_status(recon_db, "Jan 1 deposit") is EntryStatus.UNSET
    with recon_db.session_scope() as session:
        assert session.scalars(select(Reconciliation)).all() == []


def test_reconciliation_attach_and_view_statement(qtbot, recon_db, monkeypatch, tmp_path):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    statement = tmp_path / "statement.pdf"
    statement.write_bytes(b"pdf bytes")

    class FakeFileDialog:
        @staticmethod
        def getOpenFileName(*args, **kwargs):
            return (str(statement), "")

    monkeypatch.setattr(
        "app.gui.sections.reconciliation.QFileDialog", FakeFileDialog
    )
    _button(container, "attach_statement_button").click()

    assert _button(container, "view_statement_button").isEnabled()
    with recon_db.session_scope() as session:
        attachment = session.scalars(select(Attachment)).one()
        assert attachment.title == "statement.pdf"
        assert attachment.owner_type == "Reconciliation"

    opened = []
    monkeypatch.setattr(
        "app.gui.sections.reconciliation.open_attachment_file",
        lambda title, content: opened.append((title, content)),
    )
    _button(container, "view_statement_button").click()
    assert opened == [("statement.pdf", b"pdf bytes")]


def test_reconciliation_locked_account_disables_start(qtbot, recon_db):
    locked_id = create_account(
        AccountData(
            name="Locked",
            side=AccountSide.DEBIT,
            locked=True,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    container = _detail(qtbot, ReconciliationItem())
    combo = _account_combo(container)
    combo.setCurrentIndex(combo.findData(locked_id))

    assert not _button(container, "start_reconciliation_button").isEnabled()
    assert not _date_edit(container).isEnabled()
    assert not _balance_edit(container).isEnabled()
    assert _table(container)._interactive is False
    assert _label(container, "message_label").text()


def test_reconciliation_settings_persist(qtbot, recon_db):
    other_id = _account_id(recon_db, "Other")
    container = _detail(qtbot, ReconciliationItem())
    combo = _account_combo(container)
    combo.setCurrentIndex(combo.findData(other_id))
    assert get_setting("reconciliation.view") == {"account_id": other_id}

    restored = _detail(qtbot, ReconciliationItem())
    assert _account_combo(restored).currentData() == other_id


def test_reconciliation_without_accounts_disables_controls(qtbot, tmp_path):
    initialize(tmp_path / "test.books", [])
    container = _detail(qtbot, ReconciliationItem())

    assert _account_combo(container).count() == 0
    for name in (
        "start_reconciliation_button",
        "save_reconciliation_button",
        "finish_reconciliation_button",
        "delete_reconciliation_button",
        "attach_statement_button",
        "view_statement_button",
    ):
        assert not _button(container, name).isEnabled()
    assert not _date_edit(container).isEnabled()
    assert not _balance_edit(container).isEnabled()
    assert _table(container)._interactive is False
    assert _label(container, "beginning_label").text() == ""
    assert _label(container, "cleared_label").text() == ""
    assert _label(container, "difference_label").text() == ""

    # Changing the date with no account selected is a no-op.
    _date_edit(container).setDate(QDate(2026, 1, 1))
    assert _label(container, "cleared_label").text() == ""

    # The guarded handlers return quietly when there is nothing to act on.
    _button(container, "start_reconciliation_button").clicked.emit()
    _button(container, "finish_reconciliation_button").clicked.emit()
    _button(container, "delete_reconciliation_button").clicked.emit()


def test_reconciliation_preview_updates_before_start(qtbot, recon_db):
    item = ReconciliationItem()
    assert item.name
    container = _detail(qtbot, item)
    _balance_edit(container).setText("200.00")
    _balance_edit(container).editingFinished.emit()
    _date_edit(container).setDate(QDate(2026, 1, 31))

    assert "200.00" in _label(container, "cleared_label").text()
    assert "0.00" in _label(container, "difference_label").text()
    assert _button(container, "start_reconciliation_button").isEnabled()

    # Saving before a reconciliation exists is a harmless no-op.
    _button(container, "save_reconciliation_button").clicked.emit()
    assert _label(container, "message_label").text()


def test_reconciliation_start_rejects_invalid_balance(qtbot, recon_db, monkeypatch):
    container = _detail(qtbot, ReconciliationItem())
    _balance_edit(container).setText("not money")
    messages = _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)

    _button(container, "start_reconciliation_button").click()

    assert messages
    assert fetch_in_progress_reconciliation(_account_id(recon_db, "Cash")) is None


def test_reconciliation_start_reports_failure(qtbot, recon_db, monkeypatch):
    cash_id = _account_id(recon_db, "Cash")
    container = _detail(qtbot, ReconciliationItem())
    # Start one behind the view's back, so the view's Start hits the
    # duplicate-in-progress refusal.
    start_reconciliation(cash_id, date(2026, 1, 31), Decimal("230.00"))
    _balance_edit(container).setText("230.00")
    messages = _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)

    _button(container, "start_reconciliation_button").click()

    assert messages


def test_reconciliation_save_progress_persists_fields(qtbot, recon_db, monkeypatch):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    cash_id = _account_id(recon_db, "Cash")
    _balance_edit(container).setText("250.00")
    messages = _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)

    _button(container, "save_reconciliation_button").click()

    record = fetch_in_progress_reconciliation(cash_id)
    assert record is not None
    assert record.statement_balance == Decimal("250.00")
    assert _label(container, "message_label").text()
    assert messages == []


def test_reconciliation_save_progress_rejects_invalid_balance(
    qtbot, recon_db, monkeypatch
):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    _balance_edit(container).setText("bad")
    messages = _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)

    _button(container, "save_reconciliation_button").click()

    assert messages
    record = fetch_in_progress_reconciliation(_account_id(recon_db, "Cash"))
    assert record is not None
    assert record.statement_balance == Decimal("230.00")


def test_reconciliation_persist_fields_reports_completed(
    qtbot, recon_db, monkeypatch
):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    cash_id = _account_id(recon_db, "Cash")
    rec_id = fetch_in_progress_reconciliation(cash_id).id
    finish_reconciliation(rec_id)
    messages = _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)

    _balance_edit(container).setText("240.00")
    _balance_edit(container).editingFinished.emit()

    assert messages


def test_reconciliation_finish_cancel_keeps_in_progress(
    qtbot, recon_db, monkeypatch
):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    _patch_question(monkeypatch, QMessageBox.StandardButton.No)

    _button(container, "finish_reconciliation_button").click()

    assert fetch_in_progress_reconciliation(_account_id(recon_db, "Cash")) is not None
    assert _entry_status(recon_db, "Jan 5 cleared deposit") is EntryStatus.CLEARED


def test_reconciliation_finish_rejects_invalid_balance(
    qtbot, recon_db, monkeypatch
):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    _balance_edit(container).setText("bad")
    messages = _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)

    _button(container, "finish_reconciliation_button").click()

    assert messages
    assert fetch_in_progress_reconciliation(_account_id(recon_db, "Cash")) is not None


def test_reconciliation_finish_reports_failure(qtbot, recon_db, monkeypatch):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    messages = _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)

    def fail(reconciliation_id):
        raise ValueError("refused")

    monkeypatch.setattr(
        "app.gui.sections.reconciliation.finish_reconciliation", fail
    )
    _button(container, "finish_reconciliation_button").click()

    assert messages


def test_reconciliation_delete_cancel_keeps_in_progress(
    qtbot, recon_db, monkeypatch
):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    _patch_question(monkeypatch, QMessageBox.StandardButton.No)

    _button(container, "delete_reconciliation_button").click()

    assert fetch_in_progress_reconciliation(_account_id(recon_db, "Cash")) is not None


def test_reconciliation_delete_reports_failure(qtbot, recon_db, monkeypatch):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    cash_id = _account_id(recon_db, "Cash")
    rec_id = fetch_in_progress_reconciliation(cash_id).id
    delete_reconciliation(rec_id)
    messages = _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)

    _button(container, "delete_reconciliation_button").click()

    assert messages


def test_reconciliation_attach_cancelled(qtbot, recon_db, monkeypatch):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")

    class FakeFileDialog:
        @staticmethod
        def getOpenFileName(*args, **kwargs):
            return ("", "")

    monkeypatch.setattr(
        "app.gui.sections.reconciliation.QFileDialog", FakeFileDialog
    )
    _button(container, "attach_statement_button").click()

    rec_id = fetch_in_progress_reconciliation(_account_id(recon_db, "Cash")).id
    assert fetch_reconciliation_attachments(rec_id) == []


def test_reconciliation_attach_unreadable_file(
    qtbot, recon_db, monkeypatch, tmp_path
):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    missing = tmp_path / "missing.pdf"

    class FakeFileDialog:
        @staticmethod
        def getOpenFileName(*args, **kwargs):
            return (str(missing), "")

    monkeypatch.setattr(
        "app.gui.sections.reconciliation.QFileDialog", FakeFileDialog
    )
    messages = _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)
    _button(container, "attach_statement_button").click()

    assert messages


def test_reconciliation_attach_reports_failure(
    qtbot, recon_db, monkeypatch, tmp_path
):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    cash_id = _account_id(recon_db, "Cash")
    rec_id = fetch_in_progress_reconciliation(cash_id).id
    delete_reconciliation(rec_id)
    statement = tmp_path / "statement.pdf"
    statement.write_bytes(b"pdf bytes")

    class FakeFileDialog:
        @staticmethod
        def getOpenFileName(*args, **kwargs):
            return (str(statement), "")

    monkeypatch.setattr(
        "app.gui.sections.reconciliation.QFileDialog", FakeFileDialog
    )
    messages = _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)
    _button(container, "attach_statement_button").click()

    assert messages


def test_reconciliation_view_statement_without_attachment(
    qtbot, recon_db, monkeypatch
):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    opened = []
    monkeypatch.setattr(
        "app.gui.sections.reconciliation.open_attachment_file",
        lambda title, content: opened.append((title, content)),
    )

    # No attachment yet: the handler returns without opening anything.
    _button(container, "view_statement_button").clicked.emit()
    assert opened == []


def test_reconciliation_view_statement_missing_content(
    qtbot, recon_db, monkeypatch, tmp_path
):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    statement = tmp_path / "statement.pdf"
    statement.write_bytes(b"pdf bytes")

    class FakeFileDialog:
        @staticmethod
        def getOpenFileName(*args, **kwargs):
            return (str(statement), "")

    monkeypatch.setattr(
        "app.gui.sections.reconciliation.QFileDialog", FakeFileDialog
    )
    _button(container, "attach_statement_button").click()
    opened = []
    monkeypatch.setattr(
        "app.gui.sections.reconciliation.open_attachment_file",
        lambda title, content: opened.append((title, content)),
    )
    monkeypatch.setattr(
        "app.gui.sections.reconciliation.fetch_attachment_content",
        lambda attachment_id: None,
    )

    _button(container, "view_statement_button").click()
    assert opened == []


def test_reconciliation_entry_toggle_ignored_without_in_progress(
    qtbot, recon_db
):
    container = _detail(qtbot, ReconciliationItem())
    jan1 = _entry_id(recon_db, "Jan 1 deposit")

    _table(container).entry_toggled.emit(jan1, True)

    assert _entry_status(recon_db, "Jan 1 deposit") is EntryStatus.UNSET


def test_reconciliation_entry_toggle_reports_failure(
    qtbot, recon_db, monkeypatch
):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    cash_id = _account_id(recon_db, "Cash")
    rec_id = fetch_in_progress_reconciliation(cash_id).id
    finish_reconciliation(rec_id)
    messages = _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)
    jan1 = _entry_id(recon_db, "Jan 1 deposit")

    _table(container).entry_toggled.emit(jan1, True)

    assert messages


def test_reconciliation_history_menu_actions(qtbot, recon_db, monkeypatch):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)
    _button(container, "finish_reconciliation_button").click()
    container.show()
    qtbot.waitExposed(container)

    menu = _history_menu(container, monkeypatch)
    actions = [action for action in menu.actions if action is not None]
    assert [action.objectName() for action in actions] == [
        "view_statement_action",
        "attach_statement_action",
        "delete_history_action",
    ]
    # No attachment yet: View Statement is disabled.
    assert not actions[0].enabled
    assert actions[1].enabled
    assert actions[2].enabled
    assert menu.exec_called


def test_reconciliation_history_menu_ignores_non_rows(
    qtbot, recon_db, monkeypatch
):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)
    _button(container, "finish_reconciliation_button").click()
    container.show()
    qtbot.waitExposed(container)

    _FakeMenu.instances.clear()
    monkeypatch.setattr("app.gui.sections.reconciliation.QMenu", _FakeMenu)
    history = _history(container)

    # Below the last row: no menu.
    history.customContextMenuRequested.emit(QPoint(0, 9999))
    assert _FakeMenu.instances == []

    # A row whose item carries no reconciliation id: no menu.
    item = history.item(0)
    assert item is not None
    item.setData(Qt.ItemDataRole.UserRole, "not-an-id")
    history.customContextMenuRequested.emit(history.visualItemRect(item).center())
    assert _FakeMenu.instances == []


def test_reconciliation_history_attach_and_view(
    qtbot, recon_db, monkeypatch, tmp_path
):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)
    _button(container, "finish_reconciliation_button").click()
    container.show()
    qtbot.waitExposed(container)

    menu = _history_menu(container, monkeypatch)
    actions = {
        action.objectName(): action
        for action in menu.actions
        if action is not None
    }
    assert not actions["view_statement_action"].enabled

    statement = tmp_path / "statement.pdf"
    statement.write_bytes(b"pdf bytes")

    class FakeFileDialog:
        @staticmethod
        def getOpenFileName(*args, **kwargs):
            return (str(statement), "")

    monkeypatch.setattr(
        "app.gui.sections.reconciliation.QFileDialog", FakeFileDialog
    )
    actions["attach_statement_action"].triggered.emit()

    # The history row now carries the paperclip, and the menu's View
    # action is enabled.
    history = _history(container)
    assert PAPERCLIP_SYMBOL in history.item(0).text()
    menu = _history_menu(container, monkeypatch)
    actions = {
        action.objectName(): action
        for action in menu.actions
        if action is not None
    }
    assert actions["view_statement_action"].enabled

    opened = []
    monkeypatch.setattr(
        "app.gui.sections.reconciliation.open_attachment_file",
        lambda title, content: opened.append((title, content)),
    )
    actions["view_statement_action"].triggered.emit()
    assert opened == [("statement.pdf", b"pdf bytes")]


def test_reconciliation_history_delete_removes_completed(
    qtbot, recon_db, monkeypatch
):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)
    _button(container, "finish_reconciliation_button").click()
    container.show()
    qtbot.waitExposed(container)

    menu = _history_menu(container, monkeypatch)
    _history_action(menu, "delete_history_action").triggered.emit()

    assert fetch_reconciliations(_account_id(recon_db, "Cash")) == []
    assert _entry_status(recon_db, "Jan 5 cleared deposit") is EntryStatus.CLEARED


def test_reconciliation_history_delete_cancel_keeps(
    qtbot, recon_db, monkeypatch
):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)
    _button(container, "finish_reconciliation_button").click()
    container.show()
    qtbot.waitExposed(container)

    _patch_question(monkeypatch, QMessageBox.StandardButton.No)
    menu = _history_menu(container, monkeypatch)
    _history_action(menu, "delete_history_action").triggered.emit()

    assert len(fetch_reconciliations(_account_id(recon_db, "Cash"))) == 1


def test_reconciliation_history_delete_reports_failure(
    qtbot, recon_db, monkeypatch
):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)
    _button(container, "finish_reconciliation_button").click()
    container.show()
    qtbot.waitExposed(container)

    def fail(reconciliation_id):
        raise ValueError("refused")

    monkeypatch.setattr(
        "app.gui.sections.reconciliation.delete_reconciliation", fail
    )
    messages = _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)
    menu = _history_menu(container, monkeypatch)
    _history_action(menu, "delete_history_action").triggered.emit()

    assert messages
