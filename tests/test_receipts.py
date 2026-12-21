from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.database import Database, initialize
from app.core.fetch import (
    fetch_pending_receipt_count,
    fetch_receipt,
    fetch_receipt_content,
    fetch_receipts,
    fetch_transaction_ids_with_attachments,
)
from app.core.modify.receipts import book_receipt, discard_receipt
from app.core.modify.transactions import SplitLeg, delete_transaction
from app.core.schema import Account, Attachment, Entry, Receipt, Transaction
from app.core.types import AccountSide, ReceiptStatus
from app.ingest.receipts import import_receipts, receipt_mime_type


def _make_db(tmp_path) -> Database:
    return initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Supplies Expense", side=AccountSide.DEBIT),
            Account(name="Credit Card", side=AccountSide.CREDIT),
        ],
    )


def _write_receipt(
    tmp_path: Path, name: str, content: bytes = b"receipt bytes"
) -> Path:
    path = tmp_path / name
    path.write_bytes(content)
    return path


def _account_id(db: Database, name: str) -> int:
    with db.session_scope() as session:
        return session.scalars(
            select(Account).where(Account.name == name)
        ).one().id


def _import_one(db: Database, tmp_path: Path, name: str = "receipt.png") -> int:
    path = _write_receipt(tmp_path, name)
    result = import_receipts([path], db)
    assert result.imported == 1
    return fetch_receipts()[0].id


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("receipt.png", "image/png"),
        ("receipt.jpg", "image/jpeg"),
        ("receipt.jpeg", "image/jpeg"),
        ("receipt.heic", "image/heic"),
        ("receipt.heif", "image/heif"),
        ("receipt.pdf", "application/pdf"),
        ("RECEIPT.PNG", "image/png"),
    ],
)
def test_receipt_mime_type_supports_expected_formats(name, expected):
    assert receipt_mime_type(name) == expected


def test_receipt_mime_type_rejects_unsupported_format():
    with pytest.raises(ValueError, match="Unsupported receipt file type"):
        receipt_mime_type("receipt.txt")


def test_import_receipts_creates_pending_receipts(tmp_path):
    db = _make_db(tmp_path)
    png = _write_receipt(tmp_path, "groceries.png", b"png bytes")
    pdf = _write_receipt(tmp_path, "invoice.pdf", b"%PDF-1.4 bytes")

    result = import_receipts([png, pdf], db)

    assert result.imported == 2
    assert result.matched == 0
    rows = fetch_receipts()
    assert len(rows) == 2
    by_name = {row.file_name: row for row in rows}
    groceries = by_name["groceries.png"]
    assert groceries.status is ReceiptStatus.PENDING
    assert groceries.mime_type == "image/png"
    assert groceries.memo == "groceries"
    assert groceries.date == date.today()
    assert groceries.transaction_id is None
    invoice = by_name["invoice.pdf"]
    assert invoice.mime_type == "application/pdf"
    assert invoice.memo == "invoice"
    assert fetch_pending_receipt_count() == 2


def test_import_receipts_stores_file_content(tmp_path):
    db = _make_db(tmp_path)
    payload = b"\x89PNG\r\n\x1a\n fake png bytes"
    path = _write_receipt(tmp_path, "photo.png", payload)
    import_receipts([path], db)

    receipt = fetch_receipts()[0]
    content = fetch_receipt_content(receipt.id)
    assert content is not None
    assert content.file_name == "photo.png"
    assert content.mime_type == "image/png"
    assert content.content == payload
    # The attachment is unowned while the receipt is pending.
    with db.session_scope() as session:
        attachment = session.scalars(select(Attachment)).one()
        assert attachment.owner_id is None
        assert attachment.owner_type is None


def test_import_receipts_allows_duplicates(tmp_path):
    db = _make_db(tmp_path)
    path = _write_receipt(tmp_path, "receipt.png")

    import_receipts([path], db)
    result = import_receipts([path], db)

    assert result.imported == 1
    assert len(fetch_receipts()) == 2


def test_import_receipts_rejects_unsupported_file(tmp_path):
    db = _make_db(tmp_path)
    path = _write_receipt(tmp_path, "notes.txt", b"hello")

    with pytest.raises(ValueError, match="Unsupported receipt file type"):
        import_receipts([path], db)

    assert fetch_receipts() == []


def test_import_receipts_rejects_empty_file(tmp_path):
    db = _make_db(tmp_path)
    path = _write_receipt(tmp_path, "empty.png", b"")

    with pytest.raises(ValueError, match="Receipt file is empty"):
        import_receipts([path], db)

    assert fetch_receipts() == []


def test_import_receipts_is_atomic(tmp_path):
    db = _make_db(tmp_path)
    good = _write_receipt(tmp_path, "good.png")
    bad = _write_receipt(tmp_path, "bad.txt")

    with pytest.raises(ValueError):
        import_receipts([good, bad], db)

    # The first file's receipt is rolled back with the failed import.
    assert fetch_receipts() == []


def test_book_receipt_creates_balanced_transaction_and_attaches_file(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path, "supplies.png")
    expense_id = _account_id(db, "Supplies Expense")
    cash_id = _account_id(db, "Cash")

    txn_id = book_receipt(
        receipt_id,
        date(2026, 3, 1),
        [
            SplitLeg(
                account_id=expense_id,
                amount=Decimal("12.50"),
                name="Paper Co",
                memo="supplies",
            ),
            SplitLeg(
                account_id=cash_id,
                amount=Decimal("-12.50"),
                name="Paper Co",
                memo="supplies",
            ),
        ],
    )

    with db.session_scope() as session:
        txn = session.get(Transaction, txn_id)
        assert txn is not None
        assert txn.date == date(2026, 3, 1)
        assert txn.is_balanced
        assert len(txn.entries) == 2
        expense_leg = session.scalars(
            select(Entry).where(Entry.account_id == expense_id)
        ).one()
        cash_leg = session.scalars(
            select(Entry).where(Entry.account_id == cash_id)
        ).one()
        assert expense_leg.amount == Decimal("12.50")
        assert cash_leg.amount == Decimal("-12.50")
        assert expense_leg.name == "Paper Co"
        assert expense_leg.memo == "supplies"

    booked = fetch_receipt(receipt_id)
    assert booked is not None
    assert booked.status is ReceiptStatus.BOOKED
    assert booked.transaction_id == txn_id
    assert fetch_pending_receipt_count() == 0
    assert fetch_transaction_ids_with_attachments() == {txn_id}
    with db.session_scope() as session:
        attachment = session.scalars(select(Attachment)).one()
        assert attachment.owner_type == "Transaction"
        assert attachment.owner_id == txn_id


def test_book_receipt_flips_sign_for_credit_side_account(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path, "lunch.png")
    expense_id = _account_id(db, "Supplies Expense")
    card_id = _account_id(db, "Credit Card")

    txn_id = book_receipt(
        receipt_id,
        date(2026, 3, 2),
        [
            SplitLeg(account_id=expense_id, amount=Decimal("20.00")),
            SplitLeg(account_id=card_id, amount=Decimal("-20.00")),
        ],
    )

    with db.session_scope() as session:
        card_leg = session.scalars(
            select(Entry).where(Entry.account_id == card_id)
        ).one()
        # Credit-side account: the ledger-scale -20.00 stores flipped.
        assert card_leg.amount == Decimal("20.00")
        txn = session.get(Transaction, txn_id)
        assert txn is not None
        assert txn.is_balanced


def test_book_receipt_rejects_locked_account(tmp_path):
    db = _make_db(tmp_path)
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        cash.locked = True
    receipt_id = _import_one(db, tmp_path)
    expense_id = _account_id(db, "Supplies Expense")
    cash_id = _account_id(db, "Cash")

    with pytest.raises(ValueError):
        book_receipt(
            receipt_id,
            date(2026, 3, 1),
            [
                SplitLeg(account_id=expense_id, amount=Decimal("10.00")),
                SplitLeg(account_id=cash_id, amount=Decimal("-10.00")),
            ],
        )

    # The whole booking rolls back: the receipt stays pending and no
    # transaction is left behind.
    receipt = fetch_receipt(receipt_id)
    assert receipt is not None
    assert receipt.status is ReceiptStatus.PENDING
    with db.session_scope() as session:
        assert session.scalars(select(Transaction)).all() == []


def test_book_receipt_requires_legs(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path)

    with pytest.raises(ValueError, match="at least one leg"):
        book_receipt(receipt_id, date(2026, 3, 1), [])

    receipt = fetch_receipt(receipt_id)
    assert receipt is not None
    assert receipt.status is ReceiptStatus.PENDING


def test_book_receipt_rejects_unknown_receipt(tmp_path):
    _make_db(tmp_path)

    with pytest.raises(ValueError, match="was not found"):
        book_receipt(999, date(2026, 3, 1), [SplitLeg(1, Decimal("1.00"))])


def test_book_receipt_rejects_already_booked_receipt(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path)
    expense_id = _account_id(db, "Supplies Expense")
    cash_id = _account_id(db, "Cash")
    legs = [
        SplitLeg(account_id=expense_id, amount=Decimal("10.00")),
        SplitLeg(account_id=cash_id, amount=Decimal("-10.00")),
    ]
    book_receipt(receipt_id, date(2026, 3, 1), legs)

    with pytest.raises(ValueError, match="already booked"):
        book_receipt(receipt_id, date(2026, 3, 2), legs)


def test_discard_receipt_removes_receipt_and_attachment(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path)

    discard_receipt(receipt_id)

    assert fetch_receipt(receipt_id) is None
    assert fetch_receipts() == []
    with db.session_scope() as session:
        assert session.scalars(select(Receipt)).all() == []
        assert session.scalars(select(Attachment)).all() == []


def test_discard_booked_receipt_is_rejected(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path)
    expense_id = _account_id(db, "Supplies Expense")
    cash_id = _account_id(db, "Cash")
    book_receipt(
        receipt_id,
        date(2026, 3, 1),
        [
            SplitLeg(account_id=expense_id, amount=Decimal("10.00")),
            SplitLeg(account_id=cash_id, amount=Decimal("-10.00")),
        ],
    )

    with pytest.raises(ValueError, match="cannot be discarded"):
        discard_receipt(receipt_id)

    receipt = fetch_receipt(receipt_id)
    assert receipt is not None
    assert receipt.status is ReceiptStatus.BOOKED


def test_deleting_transaction_returns_receipt_to_pending(tmp_path):
    db = _make_db(tmp_path)
    path = _write_receipt(tmp_path, "receipt.png", b"receipt bytes")
    import_receipts([path], db)
    receipt_id = fetch_receipts()[0].id
    expense_id = _account_id(db, "Supplies Expense")
    cash_id = _account_id(db, "Cash")
    txn_id = book_receipt(
        receipt_id,
        date(2026, 3, 1),
        [
            SplitLeg(account_id=expense_id, amount=Decimal("10.00")),
            SplitLeg(account_id=cash_id, amount=Decimal("-10.00")),
        ],
    )

    delete_transaction(txn_id)

    returned = fetch_receipt(receipt_id)
    assert returned is not None
    assert returned.status is ReceiptStatus.PENDING
    assert returned.transaction_id is None
    assert fetch_pending_receipt_count() == 1
    # The attachment survives, unlinked, and the receipt can still be
    # previewed and booked again.
    content = fetch_receipt_content(receipt_id)
    assert content is not None
    assert content.content == b"receipt bytes"
    with db.session_scope() as session:
        attachment = session.scalars(select(Attachment)).one()
        assert attachment.owner_id is None
        assert attachment.owner_type is None


def test_fetch_receipts_filters_by_status_and_search(tmp_path):
    db = _make_db(tmp_path)
    first = _write_receipt(tmp_path, "groceries.png")
    second = _write_receipt(tmp_path, "taxi.pdf", b"%PDF-1.4")
    import_receipts([first, second], db)
    by_name = {row.file_name: row for row in fetch_receipts()}
    expense_id = _account_id(db, "Supplies Expense")
    cash_id = _account_id(db, "Cash")
    book_receipt(
        by_name["groceries.png"].id,
        date(2026, 3, 1),
        [
            SplitLeg(account_id=expense_id, amount=Decimal("10.00")),
            SplitLeg(account_id=cash_id, amount=Decimal("-10.00")),
        ],
    )

    pending = fetch_receipts(status=ReceiptStatus.PENDING)
    assert [row.file_name for row in pending] == ["taxi.pdf"]
    booked = fetch_receipts(status=ReceiptStatus.BOOKED)
    assert [row.file_name for row in booked] == ["groceries.png"]
    assert [row.file_name for row in fetch_receipts(search="grocer")] == [
        "groceries.png"
    ]
    assert [row.file_name for row in fetch_receipts(search="taxi")] == [
        "taxi.pdf"
    ]
