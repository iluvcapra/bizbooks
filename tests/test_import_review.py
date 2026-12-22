# pyright: reportOptionalMemberAccess=false
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QLineEdit,
    QPushButton,
    QTableWidget,
)
from sqlalchemy import select

import app.sections.import_review as import_review_mod
from app.core.database import initialize
from app.core.fetch import fetch_imported_rows
from app.core.modify.import_rules import (
    ImportRuleData,
    RuleDecision,
    apply_rule_decisions,
    create_import_rule,
)
from app.core.schema import Account, Entry, ImportedTransaction, Transaction
from app.core.settings import get_setting
from app.core.types import (
    IMPORT_EXCLUDED_SYMBOL,
    IMPORT_MATCHED_SYMBOL,
    IMPORT_TENTATIVE_MATCH_SYMBOL,
    IMPORT_UNMATCHED_SYMBOL,
    AccountSide,
    EntryStatus,
    ImportStatus,
)
from app.ingest.qfx import import_qfx
from app.sections.import_review import ImportReviewItem, _status_label

QFX_PATH = str(
    Path(__file__).parent / "test_files" / "sample-bank-statement.qfx"
)
FIRST_LINE_DATE = date(2025, 1, 2)
FIRST_LINE_AMOUNT = Decimal("3850.00")


@pytest.fixture
def review_db(tmp_path):
    """A database with tentative, parked, and matched lines.

    A manual entry matching the first sample line makes it a tentative
    match; the rest of the lines park, finding no counterpart. One
    parked line is then booked, giving a matched line. The handles
    identify a parked line, the matched line, and the tentative line.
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
        # A manual entry the first sample line logically matches.
        entry = Entry(
            amount=FIRST_LINE_AMOUNT,
            name="My deposit",
            status=EntryStatus.UNSET,
        )
        entry.transaction = Transaction(date=FIRST_LINE_DATE)
        cash.entries.append(entry)
    import_qfx(QFX_PATH, Account(id=cash_id), db)
    records = _records(db)
    tentative = next(
        record
        for record in records
        if record.status is ImportStatus.TENTATIVE_MATCH
    )
    unmatched = [
        record for record in records if record.status is ImportStatus.UNMATCHED
    ]
    parked, other = unmatched[0], unmatched[1]
    # Book a parked line to get a matched record.
    import_review_mod.book_import(other.id)
    matched = next(
        record
        for record in _records(db)
        if record.status is ImportStatus.MATCHED
    )
    return SimpleNamespace(
        db=db,
        cash_id=cash_id,
        parked_id=parked.id,
        matched_id=matched.id,
        tentative_id=tentative.id,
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


def _account_id(db, name: str) -> int:
    with db.session_scope() as session:
        return session.scalars(
            select(Account).where(Account.name == name)
        ).one().id


def _import_detail(qtbot):
    """Build the Import view for the import-flow tests."""
    detail = ImportReviewItem().detail()
    qtbot.addWidget(detail)
    return detail


def _import_button(detail):
    button = detail.findChild(QPushButton, "import_button")
    assert button is not None
    return button


def _undo_button(detail):
    button = detail.findChild(QPushButton, "undo_import_button")
    assert button is not None
    return button


def _action(menu, name: str):
    for action in menu.actions():
        if action.objectName() == name:
            return action
    raise AssertionError(f"no action named {name!r}")


def _patch_import_dialogs(monkeypatch, file_path):
    """Stub the file picker and message boxes; return the message log."""
    messages = []

    class FakeFileDialog:
        @staticmethod
        def getOpenFileName(*args, **kwargs):
            return (file_path, "")

    class FakeMessageBox:
        @staticmethod
        def information(parent, title, text, *args, **kwargs):
            messages.append(("information", text))

        @staticmethod
        def warning(parent, title, text, *args, **kwargs):
            messages.append(("warning", text))

        @staticmethod
        def critical(parent, title, text, *args, **kwargs):
            messages.append(("critical", text))

    monkeypatch.setattr(import_review_mod, "QFileDialog", FakeFileDialog)
    monkeypatch.setattr(import_review_mod, "QMessageBox", FakeMessageBox)
    return messages


def _fake_import_dialog(monkeypatch, account_id, opened=None):
    """Stub ImportDialog: it accepts, landing on *account_id*.

    When *opened* is given, each construction records its arguments, so
    a test can check which account the flow offered as the default.
    """

    class FakeDialog:
        def __init__(
            self, parent=None, *, file_path="", default_account_id=None
        ):
            if opened is not None:
                opened.append(
                    {
                        "file_path": file_path,
                        "default_account_id": default_account_id,
                    }
                )

        def exec(self):
            return QDialog.DialogCode.Accepted

        def account_id(self):
            return account_id

    monkeypatch.setattr(import_review_mod, "ImportDialog", FakeDialog)


# --- The table and its filters ---


def test_detail_opens_on_awaiting_review(qtbot, review_db):
    detail, table = _detail(ImportReviewItem())
    qtbot.addWidget(detail)

    # The tentative line and the parked ones await a decision; the
    # booked one is matched.
    assert table.rowCount() == 19
    assert _status_combo(detail).currentData() == [
        ImportStatus.UNMATCHED,
        ImportStatus.TENTATIVE_MATCH,
    ]


def test_detail_status_filter(qtbot, review_db):
    detail, table = _detail(ImportReviewItem())
    qtbot.addWidget(detail)

    combo = _status_combo(detail)
    combo.setCurrentIndex(1)  # Tentative match
    assert table.rowCount() == 1
    combo.setCurrentIndex(2)  # Matched
    assert table.rowCount() == 1
    combo.setCurrentIndex(3)  # Excluded
    assert table.rowCount() == 0
    combo.setCurrentIndex(4)  # All
    assert table.rowCount() == 20


def test_detail_search(qtbot, review_db):
    detail, table = _detail(ImportReviewItem())
    qtbot.addWidget(detail)

    _status_combo(detail).setCurrentIndex(4)  # All
    search = detail.findChild(QLineEdit)
    assert search is not None
    # The tentative line's FITID belongs to it alone.
    search.setText("3hdsutd88xk00")
    assert table.rowCount() == 1


# --- The context menu ---


def _menu_action_names(item: ImportReviewItem, status: ImportStatus) -> list[str]:
    line = fetch_imported_rows(status=status)[0]
    menu = item._build_context_menu(line)
    return [
        action.objectName()
        for action in menu.actions()
        if not action.isSeparator()
    ]


def test_context_menu_actions_follow_status(qtbot, review_db):
    item = ImportReviewItem()

    assert _menu_action_names(item, ImportStatus.UNMATCHED) == [
        "apply_rules_action",
        "match_action",
        "book_action",
        "balance_with_action",
        "exclude_action",
        "create_rule_action",
    ]
    assert _menu_action_names(item, ImportStatus.TENTATIVE_MATCH) == [
        "approve_action",
        "match_action",
        "book_action",
        "balance_with_action",
        "exclude_action",
    ]
    assert _menu_action_names(item, ImportStatus.MATCHED) == [
        "view_transaction_action",
        "unmatch_action",
    ]

    # Excluding the parked line gives it the excluded menu.
    import_review_mod.exclude_import(review_db.parked_id)
    assert _menu_action_names(item, ImportStatus.EXCLUDED) == ["restore_action"]


def test_context_menu_balance_with_lists_accounts(qtbot, review_db):
    with review_db.db.session_scope() as session:
        locked = Account(name="Locked", side=AccountSide.DEBIT, locked=True)
        session.add(locked)
        session.flush()
        locked_id = locked.id

    item = ImportReviewItem()
    line = fetch_imported_rows(status=ImportStatus.UNMATCHED)[0]
    menu = item._build_context_menu(line)
    balance_action = _action(menu, "balance_with_action")
    submenu = balance_action.menu()
    assert submenu is not None
    sub_actions = {
        action.data(): action
        for action in submenu.actions()
        if action.data() is not None
    }
    # The line's own account is offered; a locked account is listed but
    # disabled, since booking a counterpart onto one is refused.
    assert sub_actions[review_db.cash_id].isEnabled()
    assert not sub_actions[locked_id].isEnabled()
    assert _action(submenu, "new_account_action")


def test_context_menu_disables_booking_on_locked_account(qtbot, review_db):
    with review_db.db.session_scope() as session:
        session.get(Account, review_db.cash_id).locked = True

    item = ImportReviewItem()
    line = fetch_imported_rows(status=ImportStatus.UNMATCHED)[0]
    menu = item._build_context_menu(line)
    actions = {action.objectName(): action for action in menu.actions()}
    # A locked line account refuses both new transactions and their
    # balancing counterparts.
    assert not actions["book_action"].isEnabled()
    assert not actions["balance_with_action"].isEnabled()


# --- The action handlers ---


def test_book_handler_books_and_reloads(qtbot, review_db, monkeypatch):
    opened: list[int] = []

    class FakeSplitDialog:
        def __init__(self, transaction_id, parent=None):
            opened.append(transaction_id)

        def exec(self):
            # The booked line's transaction opens for counterpart legs;
            # cancelling it keeps the single booked leg.
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr(import_review_mod, "SplitDialog", FakeSplitDialog)

    item = ImportReviewItem()
    detail, table = _detail(item)
    qtbot.addWidget(detail)
    assert table.rowCount() == 19

    item._book(review_db.parked_id)

    # The booked line opened its transaction in the split dialog...
    assert len(opened) == 1
    # ...and left the awaiting-review filter; it is matched and booked.
    assert table.rowCount() == 18
    record = next(
        record
        for record in _records(review_db.db)
        if record.id == review_db.parked_id
    )
    assert record.status is ImportStatus.MATCHED
    assert record.booked_entry is True


def test_balance_with_handler_books_and_balances(qtbot, review_db):
    with review_db.db.session_scope() as session:
        income = Account(name="Income", side=AccountSide.CREDIT)
        session.add(income)
        session.flush()
        income_id = income.id

    item = ImportReviewItem()
    detail, table = _detail(item)
    qtbot.addWidget(detail)
    assert table.rowCount() == 19

    item._balance_with(review_db.parked_id, income_id)

    # The line left the awaiting-review filter, booked and balanced
    # against the chosen account in one go.
    assert table.rowCount() == 18
    with review_db.db.session_scope() as session:
        record = session.get(ImportedTransaction, review_db.parked_id)
        assert record.status is ImportStatus.MATCHED
        assert record.booked_entry is True
        entry = record.entry
        assert entry is not None
        txn = entry.transaction
        assert txn.is_balanced
        assert len(txn.entries) == 2
        counterpart = next(
            leg for leg in txn.entries if leg.account_id == income_id
        )
        assert counterpart.amount == record.amount
        assert counterpart.name == entry.name


def test_balance_with_new_account_handler(qtbot, review_db, monkeypatch):
    with review_db.db.session_scope() as session:
        income = Account(name="Income", side=AccountSide.CREDIT)
        session.add(income)
        session.flush()
        income_id = income.id
    monkeypatch.setattr(
        import_review_mod,
        "create_account_via_dialog",
        lambda parent: income_id,
    )

    item = ImportReviewItem()
    detail, table = _detail(item)
    qtbot.addWidget(detail)

    item._balance_with_new_account(review_db.parked_id)

    assert table.rowCount() == 18
    with review_db.db.session_scope() as session:
        record = session.get(ImportedTransaction, review_db.parked_id)
        assert record.status is ImportStatus.MATCHED
        assert record.entry is not None
        assert record.entry.transaction.is_balanced


def test_exclude_and_restore_handlers(qtbot, review_db):
    item = ImportReviewItem()
    detail, table = _detail(item)
    qtbot.addWidget(detail)

    item._exclude(review_db.parked_id)
    assert table.rowCount() == 18  # left the awaiting-review filter

    combo = _status_combo(detail)
    combo.setCurrentIndex(3)  # Excluded
    assert table.rowCount() == 1

    item._restore(review_db.parked_id)
    assert table.rowCount() == 0  # left the excluded filter


def test_unmatch_handler_unlinks_and_leaves_entry_alive(qtbot, review_db):
    item = ImportReviewItem()
    detail, table = _detail(item)
    qtbot.addWidget(detail)

    _status_combo(detail).setCurrentIndex(2)  # Matched
    assert table.rowCount() == 1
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
    assert table.rowCount() == 0


def test_match_handler_links_and_reloads(qtbot, review_db, monkeypatch):
    opened: list[int] = []

    class FakeMatchDialog:
        def __init__(self, parent=None, *, import_id):
            opened.append(import_id)

        def exec(self):
            return QDialog.DialogCode.Accepted

        def selected_entry_id(self):
            # The manual entry: the parked line's counterpart.
            with review_db.db.session_scope() as session:
                return session.scalars(
                    select(Entry).where(
                        Entry.account_id == review_db.cash_id,
                        Entry.name == "My deposit",
                    )
                ).one().id

    monkeypatch.setattr(
        import_review_mod, "MatchDialog", FakeMatchDialog
    )

    item = ImportReviewItem()
    detail, table = _detail(item)
    qtbot.addWidget(detail)
    assert table.rowCount() == 19

    item._match(review_db.parked_id)

    assert opened == [review_db.parked_id]
    # The line left the awaiting-review filter, linked to the entry.
    assert table.rowCount() == 18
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

    assert table.rowCount() == 19
    record = next(
        record
        for record in _records(review_db.db)
        if record.id == review_db.parked_id
    )
    assert record.status is ImportStatus.UNMATCHED


# --- Viewing a matched line's transaction ---


def _fake_split_dialog(monkeypatch, opened: list[int]) -> None:
    class FakeSplitDialog:
        def __init__(self, transaction_id, parent=None):
            opened.append(transaction_id)

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr(import_review_mod, "SplitDialog", FakeSplitDialog)


def test_view_transaction_opens_the_split_dialog(qtbot, review_db, monkeypatch):
    opened: list[int] = []
    _fake_split_dialog(monkeypatch, opened)

    item = ImportReviewItem()
    detail, _ = _detail(item)
    qtbot.addWidget(detail)

    matched = fetch_imported_rows(status=ImportStatus.MATCHED)[0]
    item._view_transaction(matched)

    assert opened == [matched.transaction_id]


# --- Sorting ---


def _amounts_in_order(table: QTableWidget) -> list[Decimal]:
    """The amounts of the rows, top to bottom."""
    return [
        table.item(r, 0).data(Qt.ItemDataRole.UserRole).amount
        for r in range(table.rowCount())
    ]


def _dates_in_order(table: QTableWidget) -> list[date]:
    """The dates of the rows, top to bottom."""
    return [
        table.item(r, 0).data(Qt.ItemDataRole.UserRole).date
        for r in range(table.rowCount())
    ]


def _sort_by(table: QTableWidget, column: int) -> None:
    """Click the column header, as a user would."""
    table.horizontalHeader().sectionClicked.emit(column)


def _all_rows_detail(qtbot, initialized_db) -> QTableWidget:
    """Import the sample file and open the review view on every line."""
    cash_id = _account_id(initialized_db, "Cash")
    import_qfx(QFX_PATH, Account(id=cash_id), initialized_db)
    item = ImportReviewItem()
    detail, table = _detail(item)
    qtbot.addWidget(detail)
    _status_combo(detail).setCurrentIndex(4)  # All
    return table


def test_sort_by_amount_is_numeric(qtbot, initialized_db):
    table = _all_rows_detail(qtbot, initialized_db)

    # The amount column sorts by value, not by its formatted text — the
    # sample file carries negative amounts, where text order would
    # misplace them.
    _sort_by(table, 2)
    amounts = _amounts_in_order(table)
    assert amounts == sorted(amounts)

    # Clicking the same header again flips the direction.
    _sort_by(table, 2)
    assert _amounts_in_order(table) == sorted(amounts, reverse=True)


def test_sort_by_date(qtbot, initialized_db):
    table = _all_rows_detail(qtbot, initialized_db)

    # The view opens sorted by date ascending; clicking the date header
    # flips it to descending, and again back to ascending.
    _sort_by(table, 0)
    descending = _dates_in_order(table)
    assert descending == sorted(descending, reverse=True)
    _sort_by(table, 0)
    ascending = _dates_in_order(table)
    assert ascending == sorted(ascending)


def test_sort_persists_into_the_next_view(qtbot, initialized_db):
    table = _all_rows_detail(qtbot, initialized_db)
    _sort_by(table, 2)  # amount ascending
    assert get_setting("import_review.sort.v2") == {
        "column": 2,
        "ascending": True,
    }

    # A fresh view restores the amount sort and its indicator.
    other = ImportReviewItem()
    detail2, table2 = _detail(other)
    qtbot.addWidget(detail2)
    _status_combo(detail2).setCurrentIndex(4)  # All
    assert table2.horizontalHeader().sortIndicatorSection() == 2
    assert _amounts_in_order(table2) == sorted(_amounts_in_order(table))


def test_status_column_shows_icons(qtbot, review_db):
    item = ImportReviewItem()
    detail, table = _detail(item)
    qtbot.addWidget(detail)
    _status_combo(detail).setCurrentIndex(4)  # All
    item._exclude(review_db.parked_id)

    expected = {
        ImportStatus.UNMATCHED: (
            IMPORT_UNMATCHED_SYMBOL,
            _status_label(ImportStatus.UNMATCHED),
        ),
        ImportStatus.TENTATIVE_MATCH: (
            IMPORT_TENTATIVE_MATCH_SYMBOL,
            _status_label(ImportStatus.TENTATIVE_MATCH),
        ),
        ImportStatus.MATCHED: (
            IMPORT_MATCHED_SYMBOL,
            _status_label(ImportStatus.MATCHED),
        ),
        ImportStatus.EXCLUDED: (
            IMPORT_EXCLUDED_SYMBOL,
            _status_label(ImportStatus.EXCLUDED),
        ),
    }
    seen: dict[ImportStatus, tuple[str, str]] = {}
    for row in range(table.rowCount()):
        imported = table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        status_cell = table.item(row, 1)
        seen[imported.status] = (status_cell.text(), status_cell.toolTip())
    assert seen == expected


def test_sort_by_status_uses_labels(qtbot, review_db):
    item = ImportReviewItem()
    detail, table = _detail(item)
    qtbot.addWidget(detail)
    _status_combo(detail).setCurrentIndex(4)  # All

    _sort_by(table, 1)
    labels = [table.item(row, 1).toolTip() for row in range(table.rowCount())]
    assert labels == sorted(labels)


# --- The Import button ---


def test_undo_button_disabled_without_imports(qtbot, initialized_db):
    detail = _import_detail(qtbot)

    assert not _undo_button(detail).isEnabled()


def test_undo_button_enabled_after_import(qtbot, initialized_db, monkeypatch):
    detail = _import_detail(qtbot)
    _patch_import_dialogs(monkeypatch, QFX_PATH)
    _fake_import_dialog(monkeypatch, _account_id(initialized_db, "Cash"))
    _import_button(detail).click()

    assert _undo_button(detail).isEnabled()


def test_import_qfx(qtbot, initialized_db, monkeypatch):
    detail = _import_detail(qtbot)
    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    _fake_import_dialog(monkeypatch, _account_id(initialized_db, "Cash"))
    _import_button(detail).click()

    assert any(level == "information" for level, _ in messages)
    assert len(_records(initialized_db)) == 20


def test_import_reports_skipped_duplicates(
    qtbot, initialized_db, monkeypatch
):
    detail = _import_detail(qtbot)
    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    _fake_import_dialog(monkeypatch, _account_id(initialized_db, "Cash"))
    _import_button(detail).click()
    assert any(level == "information" for level, _ in messages)

    # Importing the same file again skips every transaction as a duplicate.
    _import_button(detail).click()
    assert len(messages) == 2
    assert all(level == "information" for level, _ in messages)
    assert "0" in messages[1][1]
    assert "20" in messages[1][1]
    assert len(_records(initialized_db)) == 20


def test_import_unsupported_type(qtbot, initialized_db, monkeypatch):
    detail = _import_detail(qtbot)
    messages = _patch_import_dialogs(monkeypatch, "notes.txt")
    _import_button(detail).click()

    assert any(level == "warning" for level, _ in messages)
    assert _records(initialized_db) == []


def test_import_no_database(qtbot, initialized_db, monkeypatch):
    detail = _import_detail(qtbot)
    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    monkeypatch.setattr(import_review_mod, "default_database", lambda: None)
    _import_button(detail).click()

    assert any(level == "warning" for level, _ in messages)


def test_import_cancelled(qtbot, initialized_db, monkeypatch):
    detail = _import_detail(qtbot)
    # An empty path means the user cancelled the file picker.
    messages = _patch_import_dialogs(monkeypatch, "")
    _import_button(detail).click()

    assert messages == []
    assert _records(initialized_db) == []


def test_import_qif(qtbot, initialized_db, monkeypatch):
    detail = _import_detail(qtbot)
    qif_path = str(
        Path(__file__).parent / "test_files" / "sample-bank-statement.qif"
    )
    messages = _patch_import_dialogs(monkeypatch, qif_path)
    _fake_import_dialog(monkeypatch, _account_id(initialized_db, "Cash"))
    _import_button(detail).click()

    assert any(level == "information" for level, _ in messages)
    assert len(_records(initialized_db)) == 20


def test_import_account_gone(qtbot, initialized_db, monkeypatch):
    detail = _import_detail(qtbot)
    cash_id = _account_id(initialized_db, "Cash")
    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    # Remove the account the dialog would book against.
    with initialized_db.session_scope() as session:
        session.delete(session.get(Account, cash_id))
    _fake_import_dialog(monkeypatch, cash_id)
    _import_button(detail).click()

    assert any(level == "warning" for level, _ in messages)


def test_import_failure(qtbot, initialized_db, monkeypatch, tmp_path):
    detail = _import_detail(qtbot)
    # A QFX record with an unparseable date makes the import raise.
    bad = tmp_path / "bad.qfx"
    bad.write_text(
        "<STMTTRN><DTPOSTED>XYZ</DTPOSTED><TRNAMT>10.00</TRNAMT></STMTTRN>",
        encoding="utf-8",
    )
    messages = _patch_import_dialogs(monkeypatch, str(bad))
    _fake_import_dialog(monkeypatch, _account_id(initialized_db, "Cash"))
    _import_button(detail).click()

    assert any(level == "critical" for level, _ in messages)


def test_import_dialog_defaults_to_recorded_bank_ids(
    qtbot, initialized_db, monkeypatch
):
    """A QFX whose identifiers match an account preselects it."""
    detail = _import_detail(qtbot)
    cash_id = _account_id(initialized_db, "Cash")
    # Record the identifiers the sample bank statement carries.
    with initialized_db.session_scope() as session:
        cash = session.get(Account, cash_id)
        cash.bank_id = "021000021"
        cash.acct_id = "******7890"

    opened: list[dict] = []
    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    _fake_import_dialog(monkeypatch, cash_id, opened)
    _import_button(detail).click()

    assert opened[0]["default_account_id"] == cash_id
    assert any(level == "information" for level, _ in messages)
    # The identifiers round-trip onto the account.
    with initialized_db.session_scope() as session:
        cash = session.get(Account, cash_id)
        assert cash.bank_id == "021000021"
        assert cash.acct_id == "******7890"


def test_import_setting_is_remembered(qtbot, initialized_db, monkeypatch):
    """The account the last import used defaults the next one."""
    detail = _import_detail(qtbot)
    expenses_id = _account_id(initialized_db, "Expenses")
    qif_path = str(
        Path(__file__).parent / "test_files" / "sample-bank-statement.qif"
    )

    opened: list[dict] = []
    _patch_import_dialogs(monkeypatch, qif_path)
    _fake_import_dialog(monkeypatch, expenses_id, opened)
    _import_button(detail).click()

    # The pick is persisted to the document...
    assert get_setting("statements.import") == {"account_id": expenses_id}

    # ...and the next import dialog defaults to it.
    opened.clear()
    _import_button(detail).click()
    assert opened[0]["default_account_id"] == expenses_id


def test_import_cancelling_keeps_setting(qtbot, initialized_db, monkeypatch):
    """A cancelled dialog remembers nothing and books nothing."""
    detail = _import_detail(qtbot)
    qif_path = str(
        Path(__file__).parent / "test_files" / "sample-bank-statement.qif"
    )
    messages = _patch_import_dialogs(monkeypatch, qif_path)

    class RejectedDialog:
        def __init__(
            self, parent=None, *, file_path="", default_account_id=None
        ):
            pass

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr(import_review_mod, "ImportDialog", RejectedDialog)
    _import_button(detail).click()

    assert messages == []
    assert get_setting("statements.import") is None


def test_import_reports_tentative_match(qtbot, initialized_db, monkeypatch):
    """A line matching a manual entry becomes a tentative match."""
    detail = _import_detail(qtbot)
    cash_id = _account_id(initialized_db, "Cash")
    # A hand-entered entry the first sample line logically matches.
    with initialized_db.session_scope() as session:
        cash = session.get(Account, cash_id)
        entry = Entry(amount=FIRST_LINE_AMOUNT, name="My deposit")
        entry.transaction = Transaction(date=FIRST_LINE_DATE)
        cash.entries.append(entry)

    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    _fake_import_dialog(monkeypatch, cash_id)
    _import_button(detail).click()

    assert any(level == "information" for level, _ in messages)
    # The first line is a tentative match on the manual entry; the rest
    # park, finding no counterpart.
    records = _records(initialized_db)
    assert (
        sum(
            1 for r in records if r.status is ImportStatus.TENTATIVE_MATCH
        )
        == 1
    )


def test_import_reports_parked_lines(qtbot, initialized_db, monkeypatch):
    """Lines with no counterpart park awaiting review."""
    detail = _import_detail(qtbot)
    cash_id = _account_id(initialized_db, "Cash")
    with initialized_db.session_scope() as session:
        cash = session.get(Account, cash_id)
        for name in ("First", "Second"):
            entry = Entry(amount=FIRST_LINE_AMOUNT, name=name)
            entry.transaction = Transaction(date=FIRST_LINE_DATE)
            cash.entries.append(entry)

    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    _fake_import_dialog(monkeypatch, cash_id)
    _import_button(detail).click()

    assert any(level == "information" for level, _ in messages)
    # Every line parks: the first is ambiguous between the two identical
    # entries, the rest find no counterpart.
    records = _records(initialized_db)
    assert all(r.status is ImportStatus.UNMATCHED for r in records)


# --- Rule matching ---


def _rule_data(balancing_account_id: int, name_pattern: str) -> ImportRuleData:
    return ImportRuleData(
        enabled=True,
        name_pattern=name_pattern,
        memo_pattern=None,
        amount_min=None,
        amount_max=None,
        account_id=None,
        balancing_account_id=balancing_account_id,
    )


def _fake_apply_dialog(monkeypatch, opened=None):
    """Stub ApplyRulesDialog: it accepts and applies every valid proposal."""

    class FakeApplyDialog:
        def __init__(self, parent=None, proposals=(), header_text=None):
            self._proposals = list(proposals)
            self._result = None
            if opened is not None:
                opened.append(self._proposals)

        def exec(self):
            decisions = [
                RuleDecision(p.import_id, p.balancing_account_id)
                for p in self._proposals
                if p.blocked_reason is None
            ]
            self._result = apply_rule_decisions(decisions)
            return QDialog.DialogCode.Accepted

        def application_result(self):
            return self._result

    monkeypatch.setattr(import_review_mod, "ApplyRulesDialog", FakeApplyDialog)


def test_apply_rules_button_books_matching_lines(
    qtbot, initialized_db, monkeypatch
):
    cash_id = _account_id(initialized_db, "Cash")
    office_id = _account_id(initialized_db, "Office Expense")
    create_import_rule(_rule_data(office_id, "Starbucks"))
    import_qfx(QFX_PATH, Account(id=cash_id), initialized_db)
    opened: list = []
    _fake_apply_dialog(monkeypatch, opened)
    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    item = ImportReviewItem()
    detail, table = _detail(item)
    qtbot.addWidget(detail)
    assert table.rowCount() == 20

    item._apply_rules()

    assert len(opened) == 1
    assert len(opened[0]) == 1
    assert any(level == "information" for level, _ in messages)
    record = next(
        r for r in _records(initialized_db) if r.name == "Starbucks"
    )
    assert record.status is ImportStatus.MATCHED
    assert record.booked_entry is True


def test_import_runs_rule_step_when_rules_exist(
    qtbot, initialized_db, monkeypatch
):
    cash_id = _account_id(initialized_db, "Cash")
    office_id = _account_id(initialized_db, "Office Expense")
    create_import_rule(_rule_data(office_id, "Starbucks"))
    opened: list = []
    _fake_apply_dialog(monkeypatch, opened)
    detail = _import_detail(qtbot)
    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    _fake_import_dialog(monkeypatch, cash_id)
    _import_button(detail).click()

    assert len(opened) == 1
    assert any(level == "information" for level, _ in messages)
    record = next(
        r for r in _records(initialized_db) if r.name == "Starbucks"
    )
    assert record.status is ImportStatus.MATCHED


def test_import_skips_rule_step_without_rules(
    qtbot, initialized_db, monkeypatch
):
    def fail(*args, **kwargs):
        raise AssertionError("ApplyRulesDialog should not open")

    monkeypatch.setattr(import_review_mod, "ApplyRulesDialog", fail)
    detail = _import_detail(qtbot)
    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    _fake_import_dialog(monkeypatch, _account_id(initialized_db, "Cash"))
    _import_button(detail).click()

    assert any(level == "information" for level, _ in messages)


def test_apply_rules_button_reports_no_matches(
    qtbot, initialized_db, monkeypatch
):
    cash_id = _account_id(initialized_db, "Cash")
    import_qfx(QFX_PATH, Account(id=cash_id), initialized_db)
    messages = _patch_import_dialogs(monkeypatch, QFX_PATH)
    item = ImportReviewItem()
    detail, _ = _detail(item)
    qtbot.addWidget(detail)

    item._apply_rules()

    assert any(level == "information" for level, _ in messages)


def test_create_rule_from_line_prefills_defaults(
    qtbot, initialized_db, monkeypatch
):
    cash_id = _account_id(initialized_db, "Cash")
    import_qfx(QFX_PATH, Account(id=cash_id), initialized_db)
    captured: list = []

    class FakeRuleDialog:
        def __init__(self, parent=None, rule_id=None, defaults=None):
            captured.append(defaults)

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr(import_review_mod, "ImportRuleDialog", FakeRuleDialog)
    item = ImportReviewItem()
    detail, _ = _detail(item)
    qtbot.addWidget(detail)
    line = fetch_imported_rows(status=ImportStatus.UNMATCHED)[0]

    item._create_rule_from_line(line)

    assert len(captured) == 1
    defaults = captured[0]
    assert defaults.name_pattern == re.escape(line.name)
    assert defaults.amount_min == line.amount
    assert defaults.amount_max == line.amount
    assert defaults.account_id == line.account_id