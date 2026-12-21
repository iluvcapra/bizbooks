from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtCore import QDate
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
    AccountClass,
    AccountSide,
    EntryStatus,
    ReconciliationStatus,
)
from app.sections.reconciliation import ReconciliationItem
from app.views.reconciliation_table import ReconciliationTable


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
    # Status cannot be toggled.
    with pytest.raises(ValueError):
        set_entry_status(row.entry_id, EntryStatus.UNSET)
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


def _button(container, text):
    matches = [b for b in container.findChildren(QPushButton) if b.text() == text]
    assert len(matches) == 1
    return matches[0]


def _account_combo(container):
    return container.findChild(QComboBox)


def _date_edit(container):
    return container.findChild(QDateEdit)


def _balance_edit(container):
    return next(
        edit
        for edit in container.findChildren(QLineEdit)
        if edit.placeholderText() == "0.00"
    )


def _table(container):
    return container.findChild(ReconciliationTable)


def _history(container):
    return container.findChild(QListWidget)


def _label_texts(container):
    return [label.text() for label in container.findChildren(QLabel)]


def _patch_question(monkeypatch, answer):
    class FakeMessageBox:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(*args):
            return answer

        @staticmethod
        def warning(*args):
            pass

    monkeypatch.setattr(
        "app.sections.reconciliation.QMessageBox", FakeMessageBox
    )


def _start(qtbot, recon_db, statement_date, balance):
    item = ReconciliationItem()
    container = _detail(qtbot, item)
    _date_edit(container).setDate(
        QDate(statement_date.year, statement_date.month, statement_date.day)
    )
    _balance_edit(container).setText(balance)
    _button(container, "Start Reconciliation").click()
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
    labels = _label_texts(container)
    assert any("Beginning: 200.00" in text for text in labels)
    assert any("Cleared: 200.00" in text for text in labels)
    assert any("Difference: -200.00" in text for text in labels)
    assert _button(container, "Start Reconciliation").isEnabled()
    assert not _button(container, "Finish Reconciliation").isEnabled()
    assert not _button(container, "Delete Reconciliation...").isEnabled()
    assert table._interactive is False


def test_reconciliation_start_and_finish_flow(qtbot, recon_db, monkeypatch):
    container = _start(qtbot, recon_db, date(2026, 1, 31), "230.00")
    table = _table(container)
    assert table.rowCount() == 5
    labels = _label_texts(container)
    assert any("Cleared: 230.00" in text for text in labels)
    assert any("Difference: 0.00" in text for text in labels)
    assert _button(container, "Finish Reconciliation").isEnabled()
    assert not _button(container, "Start Reconciliation").isEnabled()

    _patch_question(monkeypatch, QMessageBox.StandardButton.Yes)
    _button(container, "Finish Reconciliation").click()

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

    labels = _label_texts(container)
    assert any("Cleared: 330.00" in text for text in labels)
    assert any("Difference: -100.00" in text for text in labels)
    assert not _button(container, "Finish Reconciliation").isEnabled()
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
    labels = _label_texts(container)
    assert any("Cleared: 230.00" in text for text in labels)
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
    _button(container, "Delete Reconciliation...").click()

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
        "app.sections.reconciliation.QFileDialog", FakeFileDialog
    )
    _button(container, "Attach Statement...").click()

    assert _button(container, "View Statement").isEnabled()
    with recon_db.session_scope() as session:
        attachment = session.scalars(select(Attachment)).one()
        assert attachment.title == "statement.pdf"
        assert attachment.owner_type == "Reconciliation"

    opened = []
    monkeypatch.setattr(
        "app.sections.reconciliation.open_attachment_file",
        lambda title, content: opened.append((title, content)),
    )
    _button(container, "View Statement").click()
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

    assert not _button(container, "Start Reconciliation").isEnabled()
    assert not _date_edit(container).isEnabled()
    assert not _balance_edit(container).isEnabled()
    assert _table(container)._interactive is False
    assert any(
        "Locked accounts cannot be reconciled." in text
        for text in _label_texts(container)
    )


def test_reconciliation_settings_persist(qtbot, recon_db):
    other_id = _account_id(recon_db, "Other")
    container = _detail(qtbot, ReconciliationItem())
    combo = _account_combo(container)
    combo.setCurrentIndex(combo.findData(other_id))
    assert get_setting("reconciliation.view") == {"account_id": other_id}

    restored = _detail(qtbot, ReconciliationItem())
    assert _account_combo(restored).currentData() == other_id
