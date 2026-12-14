# pyright: reportOptionalMemberAccess=false
from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDialog, QLineEdit, QTableWidget
from sqlalchemy import select

import app.sections.import_review as import_review_mod
from app.core.database import initialize
from app.core.fetch import fetch_imported_rows
from app.core.schema import Account, Entry, ImportedTransaction, Transaction
from app.core.types import AccountSide, EntryStatus, ImportStatus
from app.ingest.qfx import import_qfx
from app.sections.import_review import ImportReviewItem

QFX_PATH = str(
    Path(__file__).parent / "test_files" / "sample-bank-statement.qfx"
)
FIRST_LINE_DATE = date(2025, 1, 2)
FIRST_LINE_AMOUNT = Decimal("3850.00")


@pytest.fixture
def review_db(tmp_path):
    """A database with one parked line and nineteen matched ones.

    Two identical manual entries park the first sample line between
    them; everything else books as usual.
    """
    db = initialize(
        tmp_path / "test.books",
        [Account(name="Cash", side=AccountSide.DEBIT)],
    )
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        cash_id = cash.id
        for name in ("First", "Second"):
            entry = Entry(
                amount=FIRST_LINE_AMOUNT,
                name=name,
                status=EntryStatus.UNSET,
            )
            entry.transaction = Transaction(date=FIRST_LINE_DATE)
            cash.entries.append(entry)
    import_qfx(QFX_PATH, Account(id=cash_id), db)
    parked = next(
        record
        for record in _records(db)
        if record.status is ImportStatus.UNMATCHED
    )
    matched = next(
        record
        for record in _records(db)
        if record.status is ImportStatus.MATCHED
    )
    return SimpleNamespace(
        db=db, cash_id=cash_id, parked_id=parked.id, matched_id=matched.id
    )


def _records(db) -> list[ImportedTransaction]:
    with db.session_scope() as session:
        return list(session.scalars(select(ImportedTransaction)))


def _detail(item: ImportReviewItem):
    """Build the detail view and return it with its table."""
    detail = item.detail()
    table = detail.findChild(QTableWidget)
    assert table is not None
    return detail, table


def _status_combo(detail) -> QComboBox:
    combo = detail.findChild(QComboBox)
    assert combo is not None
    return combo


def _row_ids(table: QTableWidget) -> set[int]:
    return {
        table.item(row, 0).data(Qt.ItemDataRole.UserRole).id
        for row in range(table.rowCount())
    }


# --- The table and its filters ---


def test_detail_opens_on_awaiting_review(qtbot, review_db):
    detail, table = _detail(ImportReviewItem())
    qtbot.addWidget(detail)

    # The parked line is the only one awaiting a decision.
    assert table.rowCount() == 1
    assert _status_combo(detail).currentText() == "Awaiting review"


def test_detail_status_filter(qtbot, review_db):
    detail, table = _detail(ImportReviewItem())
    qtbot.addWidget(detail)

    combo = _status_combo(detail)
    combo.setCurrentIndex(1)  # Matched
    assert table.rowCount() == 19
    combo.setCurrentIndex(2)  # Ignored
    assert table.rowCount() == 0
    combo.setCurrentIndex(3)  # All
    assert table.rowCount() == 20


def test_detail_search(qtbot, review_db):
    detail, table = _detail(ImportReviewItem())
    qtbot.addWidget(detail)

    _status_combo(detail).setCurrentIndex(3)  # All
    search = detail.findChild(QLineEdit)
    assert search is not None
    # The parked line's FITID belongs to it alone.
    search.setText("3hdsutd88xk00")
    assert table.rowCount() == 1


# --- The context menu ---


def _menu_labels(item: ImportReviewItem, status: ImportStatus) -> list[str]:
    line = fetch_imported_rows(status=status)[0]
    menu = item._build_context_menu(line)
    return [action.text() for action in menu.actions()]


def test_context_menu_actions_follow_status(qtbot, review_db):
    item = ImportReviewItem()

    assert _menu_labels(item, ImportStatus.UNMATCHED) == [
        "Match...",
        "Book",
        "Ignore",
    ]
    assert _menu_labels(item, ImportStatus.MATCHED) == ["Unmatch"]

    # Ignoring the parked line gives it the ignored menu.
    import_review_mod.ignore_import(review_db.parked_id)
    assert _menu_labels(item, ImportStatus.IGNORED) == ["Restore"]


# --- The action handlers ---


def test_book_handler_books_and_reloads(qtbot, review_db):
    item = ImportReviewItem()
    detail, table = _detail(item)
    qtbot.addWidget(detail)
    assert table.rowCount() == 1

    item._book(review_db.parked_id)

    # The line left the awaiting-review filter; it is matched and booked.
    assert table.rowCount() == 0
    record = next(
        record
        for record in _records(review_db.db)
        if record.id == review_db.parked_id
    )
    assert record.status is ImportStatus.MATCHED
    assert record.booked_entry is True


def test_ignore_and_restore_handlers(qtbot, review_db):
    item = ImportReviewItem()
    detail, table = _detail(item)
    qtbot.addWidget(detail)

    item._ignore(review_db.parked_id)
    assert table.rowCount() == 0  # left the awaiting-review filter

    combo = _status_combo(detail)
    combo.setCurrentIndex(2)  # Ignored
    assert table.rowCount() == 1

    item._restore(review_db.parked_id)
    assert table.rowCount() == 0  # left the ignored filter


def test_unmatch_handler_unlinks_and_leaves_entry_alive(qtbot, review_db):
    item = ImportReviewItem()
    detail, table = _detail(item)
    qtbot.addWidget(detail)

    _status_combo(detail).setCurrentIndex(1)  # Matched
    assert table.rowCount() == 19
    matched_entry_id = next(
        record.entry_id
        for record in _records(review_db.db)
        if record.id == review_db.matched_id
    )

    item._unmatch(review_db.matched_id)

    # The booked entry survives the unlink...
    with review_db.db.session_scope() as session:
        entry = session.get(Entry, matched_entry_id)
        assert entry is not None
        assert entry.status == EntryStatus.CLEARED
    # ...and the line left the matched filter.
    assert table.rowCount() == 18


def test_match_handler_links_and_reloads(qtbot, review_db, monkeypatch):
    opened: list[int] = []

    class FakeMatchDialog:
        def __init__(self, parent=None, *, import_id):
            opened.append(import_id)

        def exec(self):
            return QDialog.DialogCode.Accepted

        def selected_entry_id(self):
            # The first manual entry: the parked line's counterpart.
            with review_db.db.session_scope() as session:
                return session.scalars(
                    select(Entry).where(
                        Entry.account_id == review_db.cash_id,
                        Entry.name == "First",
                    )
                ).one().id

    monkeypatch.setattr(
        import_review_mod, "MatchDialog", FakeMatchDialog
    )

    item = ImportReviewItem()
    detail, table = _detail(item)
    qtbot.addWidget(detail)
    assert table.rowCount() == 1

    item._match(review_db.parked_id)

    assert opened == [review_db.parked_id]
    # The line left the awaiting-review filter, linked to the entry.
    assert table.rowCount() == 0
    record = next(
        record
        for record in _records(review_db.db)
        if record.id == review_db.parked_id
    )
    assert record.status is ImportStatus.MATCHED
    assert record.booked_entry is False


def test_match_handler_cancel_changes_nothing(qtbot, review_db, monkeypatch):
    class RejectedDialog:
        def __init__(self, parent=None, *, import_id):
            pass

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr(
        import_review_mod, "MatchDialog", RejectedDialog
    )

    item = ImportReviewItem()
    detail, table = _detail(item)
    qtbot.addWidget(detail)

    item._match(review_db.parked_id)

    assert table.rowCount() == 1
    record = next(
        record
        for record in _records(review_db.db)
        if record.id == review_db.parked_id
    )
    assert record.status is ImportStatus.UNMATCHED