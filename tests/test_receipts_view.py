# pyright: reportOptionalMemberAccess=false
from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox, QPushButton
from sqlalchemy import select

from app.core.database import initialize, session_scope
from app.core.fetch import fetch_receipt, fetch_receipts
from app.core.modify.receipts import ReceiptDetails, book_receipt
from app.core.schema import Account
from app.core.types import AccountSide, ReceiptStatus
from app.ingest.receipts import import_receipts
from app.sections.receipts import ReceiptsItem


@pytest.fixture
def receipt_db(tmp_path):
    """A default database with the chart the view tests book against."""
    return initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Supplies Expense", side=AccountSide.DEBIT),
        ],
    )


def _account_id(name: str) -> int:
    with session_scope() as session:
        return session.scalars(
            select(Account).where(Account.name == name)
        ).one().id


def _import_receipt(
    db,
    tmp_path: Path,
    name: str = "receipt.png",
    content: bytes = b"png bytes",
) -> int:
    path = tmp_path / name
    path.write_bytes(content)
    import_receipts([path], db)
    return fetch_receipts()[0].id


def _book(db, receipt_id: int) -> int:
    cash_id = _account_id("Cash")
    return book_receipt(
        receipt_id,
        ReceiptDetails(
            date=date(2026, 3, 1),
            account_id=cash_id,
            amount=Decimal("-10.00"),
            name="Paper Co",
            memo="supplies",
        ),
    )


def _cell_text(table, row: int, column: int) -> str:
    item = table.item(row, column)
    assert item is not None
    return item.text()


def _button(widget, text: str) -> QPushButton:
    matches = [b for b in widget.findChildren(QPushButton) if b.text() == text]
    assert len(matches) == 1
    return matches[0]


def _fake_message_box(
    monkeypatch, *, question_answer=QMessageBox.StandardButton.No
):
    """Capture QMessageBox calls made by the view."""
    messages: list[tuple[str, str]] = []

    class FakeBox:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(parent, title, text):
            return question_answer

        @staticmethod
        def warning(parent, title, text):
            messages.append(("warning", text))

        @staticmethod
        def critical(parent, title, text):
            messages.append(("critical", text))

        @staticmethod
        def information(parent, title, text):
            messages.append(("information", text))

    monkeypatch.setattr("app.sections.receipts.QMessageBox", FakeBox)
    return messages


def test_view_lists_imported_receipts(qtbot, receipt_db, tmp_path):
    _import_receipt(receipt_db, tmp_path, "groceries.png")
    _import_receipt(receipt_db, tmp_path, "taxi.pdf", b"%PDF-1.4")
    source = ReceiptsItem()
    widget = source.detail()
    qtbot.addWidget(widget)

    assert source._table.rowCount() == 2
    names = {
        _cell_text(source._table, row, 0)
        for row in range(source._table.rowCount())
    }
    assert names == {"groceries.png", "taxi.pdf"}
    statuses = {
        _cell_text(source._table, row, 1)
        for row in range(source._table.rowCount())
    }
    assert statuses == {"Pending"}


def test_view_shows_booked_details(qtbot, receipt_db, tmp_path):
    receipt_id = _import_receipt(receipt_db, tmp_path, "supplies.png")
    _book(receipt_db, receipt_id)
    source = ReceiptsItem()
    widget = source.detail()
    qtbot.addWidget(widget)

    assert _cell_text(source._table, 0, 1) == "Booked"
    assert _cell_text(source._table, 0, 3) == "Cash"
    assert _cell_text(source._table, 0, 4) == "-10.00"
    assert _cell_text(source._table, 0, 5) == "Paper Co"
    assert _cell_text(source._table, 0, 6) == "supplies"


def test_view_filters_by_status_and_search(qtbot, receipt_db, tmp_path):
    first_id = _import_receipt(receipt_db, tmp_path, "groceries.png")
    _import_receipt(receipt_db, tmp_path, "taxi.pdf", b"%PDF-1.4")
    _book(receipt_db, first_id)
    source = ReceiptsItem()
    widget = source.detail()
    qtbot.addWidget(widget)
    assert source._table.rowCount() == 2

    pending_index = source._status_combo.findData(ReceiptStatus.PENDING)
    assert pending_index >= 0
    source._status_combo.setCurrentIndex(pending_index)
    assert source._table.rowCount() == 1
    assert _cell_text(source._table, 0, 0) == "taxi.pdf"

    booked_index = source._status_combo.findData(ReceiptStatus.BOOKED)
    assert booked_index >= 0
    source._status_combo.setCurrentIndex(booked_index)
    assert source._table.rowCount() == 1
    assert _cell_text(source._table, 0, 0) == "groceries.png"

    source._status_combo.setCurrentIndex(0)
    source._search_edit.setText("taxi")
    assert source._table.rowCount() == 1
    assert _cell_text(source._table, 0, 0) == "taxi.pdf"


def test_view_buttons_follow_selection(qtbot, receipt_db, tmp_path):
    receipt_id = _import_receipt(receipt_db, tmp_path, "groceries.png")
    source = ReceiptsItem()
    widget = source.detail()
    qtbot.addWidget(widget)

    assert not source._book_button.isEnabled()
    assert not source._discard_button.isEnabled()
    assert not source._view_button.isEnabled()
    assert not source._unmatch_button.isEnabled()

    source._table.selectRow(0)
    assert source._book_button.isEnabled()
    assert source._discard_button.isEnabled()
    assert not source._view_button.isEnabled()
    assert not source._unmatch_button.isEnabled()

    _book(receipt_db, receipt_id)
    source._reload_receipts()
    source._table.selectRow(0)
    assert not source._book_button.isEnabled()
    assert not source._discard_button.isEnabled()
    assert source._view_button.isEnabled()
    assert source._unmatch_button.isEnabled()


def test_view_discard_removes_receipt(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path, "groceries.png")
    source = ReceiptsItem()
    notifications: list[bool] = []
    source.on_counts_changed = lambda: notifications.append(True)
    widget = source.detail()
    qtbot.addWidget(widget)
    source._table.selectRow(0)
    _fake_message_box(
        monkeypatch, question_answer=QMessageBox.StandardButton.Yes
    )

    _button(widget, "Discard...").click()

    assert fetch_receipt(receipt_id) is None
    assert source._table.rowCount() == 0
    assert notifications


def test_view_import_button_imports_files(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    path = tmp_path / "groceries.png"
    path.write_bytes(b"png bytes")
    source = ReceiptsItem()
    notifications: list[bool] = []
    source.on_counts_changed = lambda: notifications.append(True)
    widget = source.detail()
    qtbot.addWidget(widget)
    messages = _fake_message_box(monkeypatch)

    class FakeFileDialog:
        @staticmethod
        def getOpenFileNames(parent, title, directory, file_filter):
            return ([str(path)], "")

    monkeypatch.setattr("app.sections.receipts.QFileDialog", FakeFileDialog)

    _button(widget, "Import Receipts...").click()

    assert source._table.rowCount() == 1
    assert _cell_text(source._table, 0, 0) == "groceries.png"
    assert notifications
    assert messages[0][0] == "information"
    assert "Imported 1 receipt" in messages[0][1]


def test_view_book_receipt_opens_dialog(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path, "groceries.png")
    source = ReceiptsItem()
    widget = source.detail()
    qtbot.addWidget(widget)
    source._table.selectRow(0)
    opened: list[int] = []

    class FakeDialog:
        created_transaction_id = None

        def __init__(self, rid, parent=None):
            opened.append(rid)

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr("app.sections.receipts.ReceiptDialog", FakeDialog)

    _button(widget, "Book Receipt...").click()

    assert opened == [receipt_id]


def test_view_create_transaction_opens_split_dialog(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    _import_receipt(receipt_db, tmp_path, "groceries.png")
    source = ReceiptsItem()
    widget = source.detail()
    qtbot.addWidget(widget)
    source._table.selectRow(0)
    opened: list[int] = []

    class FakeDialog:
        created_transaction_id = 42

        def __init__(self, rid, parent=None):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

    class FakeSplitDialog:
        def __init__(self, tid, parent=None):
            opened.append(tid)

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr("app.sections.receipts.ReceiptDialog", FakeDialog)
    monkeypatch.setattr("app.sections.receipts.SplitDialog", FakeSplitDialog)

    _button(widget, "Book Receipt...").click()

    assert opened == [42]


def test_view_transaction_opens_split_dialog(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path, "groceries.png")
    txn_id = _book(receipt_db, receipt_id)
    source = ReceiptsItem()
    widget = source.detail()
    qtbot.addWidget(widget)
    source._table.selectRow(0)
    opened: list[int] = []

    class FakeSplitDialog:
        def __init__(self, tid, parent=None):
            opened.append(tid)

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr("app.sections.receipts.SplitDialog", FakeSplitDialog)

    _button(widget, "View Transaction...").click()

    assert opened == [txn_id]


def test_view_unmatch_returns_receipt_to_pending(
    qtbot, receipt_db, tmp_path
):
    receipt_id = _import_receipt(receipt_db, tmp_path, "groceries.png")
    _book(receipt_db, receipt_id)
    source = ReceiptsItem()
    widget = source.detail()
    qtbot.addWidget(widget)
    source._table.selectRow(0)

    _button(widget, "Unmatch...").click()

    receipt = fetch_receipt(receipt_id)
    assert receipt is not None
    assert receipt.status is ReceiptStatus.PENDING
    assert _cell_text(source._table, 0, 1) == "Pending"
    source._table.selectRow(0)
    assert source._book_button.isEnabled()
    assert not source._unmatch_button.isEnabled()


def test_view_double_click_pending_opens_dialog(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path, "groceries.png")
    source = ReceiptsItem()
    widget = source.detail()
    qtbot.addWidget(widget)
    opened: list[int] = []

    class FakeDialog:
        created_transaction_id = None

        def __init__(self, rid, parent=None):
            opened.append(rid)

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr("app.sections.receipts.ReceiptDialog", FakeDialog)

    source._table.cellDoubleClicked.emit(0, 0)

    assert opened == [receipt_id]


def test_view_double_click_booked_opens_split_dialog(
    qtbot, receipt_db, tmp_path, monkeypatch
):
    receipt_id = _import_receipt(receipt_db, tmp_path, "groceries.png")
    txn_id = _book(receipt_db, receipt_id)
    source = ReceiptsItem()
    widget = source.detail()
    qtbot.addWidget(widget)
    opened: list[int] = []

    class FakeSplitDialog:
        def __init__(self, tid, parent=None):
            opened.append(tid)

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr("app.sections.receipts.SplitDialog", FakeSplitDialog)

    source._table.cellDoubleClicked.emit(0, 0)

    assert opened == [txn_id]
