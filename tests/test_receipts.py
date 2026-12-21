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
    fetch_receipt_match_candidates,
    fetch_receipts,
    fetch_transaction_ids_with_attachments,
)
from app.core.modify.receipts import (
    ReceiptDetails,
    book_receipt,
    discard_receipt,
    match_receipt,
    save_receipt_details,
    unmatch_receipt,
)
from app.core.modify.transactions import delete_transaction
from app.core.schema import Account, Attachment, Entry, Receipt, Transaction
from app.core.types import AccountSide, EntryStatus, ReceiptStatus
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


def _details(
    account_id: int,
    amount: str = "-12.50",
    *,
    name: str | None = "Paper Co",
    memo: str | None = "supplies",
    txn_date: date = date(2026, 3, 1),
) -> ReceiptDetails:
    return ReceiptDetails(
        date=txn_date,
        account_id=account_id,
        amount=Decimal(amount),
        name=name,
        memo=memo,
    )


def _add_entry(
    db: Database,
    account_id: int,
    amount: str = "-12.50",
    *,
    name: str = "Existing",
    memo: str = "existing",
    txn_date: date = date(2026, 3, 1),
) -> tuple[int, int]:
    with db.session_scope() as session:
        txn = Transaction(date=txn_date)
        entry = Entry(
            amount=Decimal(amount),
            name=name,
            memo=memo,
            account_id=account_id,
            transaction=txn,
        )
        session.add(txn)
        session.flush()
        return txn.id, entry.id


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
    assert groceries.account_id is None
    assert groceries.account_name is None
    assert groceries.amount is None
    assert groceries.name is None
    assert groceries.entry_id is None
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


def test_book_receipt_creates_entry_on_debit_account(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path, "supplies.png")
    cash_id = _account_id(db, "Cash")

    txn_id = book_receipt(receipt_id, _details(cash_id, "-12.50"))

    with db.session_scope() as session:
        txn = session.get(Transaction, txn_id)
        assert txn is not None
        assert txn.date == date(2026, 3, 1)
        assert len(txn.entries) == 1
        entry = txn.entries[0]
        # Money out decreases a debit-side account.
        assert entry.amount == Decimal("-12.50")
        assert entry.name == "Paper Co"
        assert entry.memo == "supplies"
        assert entry.account_id == cash_id
        assert entry.status == EntryStatus.UNSET
        entry_id = entry.id

    booked = fetch_receipt(receipt_id)
    assert booked is not None
    assert booked.status is ReceiptStatus.BOOKED
    assert booked.entry_id == entry_id
    assert booked.transaction_id == txn_id
    assert booked.account_id == cash_id
    assert booked.account_name == "Cash"
    assert booked.amount == Decimal("-12.50")
    assert booked.name == "Paper Co"
    assert booked.memo == "supplies"
    assert booked.date == date(2026, 3, 1)
    assert fetch_pending_receipt_count() == 0
    assert fetch_transaction_ids_with_attachments() == {txn_id}
    with db.session_scope() as session:
        attachment = session.scalars(select(Attachment)).one()
        assert attachment.owner_type == "Entry"
        assert attachment.owner_id == entry_id


def test_book_receipt_uses_natural_balance_amount_for_credit_account(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path, "lunch.png")
    card_id = _account_id(db, "Credit Card")

    txn_id = book_receipt(receipt_id, _details(card_id, "20.00"))

    with db.session_scope() as session:
        entry = session.scalars(
            select(Entry).where(Entry.account_id == card_id)
        ).one()
        # Money out increases a credit-side account.
        assert entry.amount == Decimal("20.00")
        txn = session.get(Transaction, txn_id)
        assert txn is not None
        assert len(txn.entries) == 1
    booked = fetch_receipt(receipt_id)
    assert booked is not None
    assert booked.amount == Decimal("20.00")


def test_book_receipt_rejects_locked_account(tmp_path):
    db = _make_db(tmp_path)
    with db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        cash.locked = True
    receipt_id = _import_one(db, tmp_path)
    cash_id = _account_id(db, "Cash")

    with pytest.raises(ValueError, match="locked"):
        book_receipt(receipt_id, _details(cash_id))

    # The whole booking rolls back: the receipt stays pending and no
    # transaction is left behind.
    receipt = fetch_receipt(receipt_id)
    assert receipt is not None
    assert receipt.status is ReceiptStatus.PENDING
    with db.session_scope() as session:
        assert session.scalars(select(Transaction)).all() == []


def test_book_receipt_rejects_unknown_account(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path)

    with pytest.raises(ValueError, match="was not found"):
        book_receipt(receipt_id, _details(999))


def test_book_receipt_rejects_zero_amount(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path)
    cash_id = _account_id(db, "Cash")

    with pytest.raises(ValueError, match="non-zero amount"):
        book_receipt(receipt_id, _details(cash_id, "0"))

    receipt = fetch_receipt(receipt_id)
    assert receipt is not None
    assert receipt.status is ReceiptStatus.PENDING


def test_book_receipt_rejects_unknown_receipt(tmp_path):
    db = _make_db(tmp_path)
    cash_id = _account_id(db, "Cash")

    with pytest.raises(ValueError, match="was not found"):
        book_receipt(999, _details(cash_id))


def test_book_receipt_rejects_already_booked_receipt(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path)
    cash_id = _account_id(db, "Cash")
    book_receipt(receipt_id, _details(cash_id))

    with pytest.raises(ValueError, match="already booked"):
        book_receipt(receipt_id, _details(cash_id, "-5.00"))


def test_book_receipt_requires_account(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path)

    with pytest.raises(ValueError, match="needs an account"):
        book_receipt(
            receipt_id,
            ReceiptDetails(date=date(2026, 3, 1), amount=Decimal("-12.50")),
        )


def test_book_receipt_requires_amount(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path)
    cash_id = _account_id(db, "Cash")

    with pytest.raises(ValueError, match="non-zero amount"):
        book_receipt(
            receipt_id,
            ReceiptDetails(date=date(2026, 3, 1), account_id=cash_id),
        )


def test_save_receipt_details_keeps_receipt_pending(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path, "supplies.png")
    cash_id = _account_id(db, "Cash")

    save_receipt_details(
        receipt_id,
        ReceiptDetails(
            date=date(2026, 3, 1),
            account_id=cash_id,
            amount=Decimal("-12.50"),
            name="Paper Co",
            memo="supplies",
        ),
    )

    saved = fetch_receipt(receipt_id)
    assert saved is not None
    assert saved.status is ReceiptStatus.PENDING
    assert saved.entry_id is None
    assert saved.transaction_id is None
    assert saved.date == date(2026, 3, 1)
    assert saved.account_id == cash_id
    assert saved.account_name == "Cash"
    assert saved.amount == Decimal("-12.50")
    assert saved.name == "Paper Co"
    assert saved.memo == "supplies"
    assert fetch_pending_receipt_count() == 1
    with db.session_scope() as session:
        attachment = session.scalars(select(Attachment)).one()
        assert attachment.owner_type is None
        assert attachment.owner_id is None


def test_save_receipt_details_allows_blank_account_and_amount(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path, "supplies.png")

    save_receipt_details(
        receipt_id,
        ReceiptDetails(
            date=date(2026, 3, 1),
            name="Paper Co",
            memo="supplies",
        ),
    )

    saved = fetch_receipt(receipt_id)
    assert saved is not None
    assert saved.status is ReceiptStatus.PENDING
    assert saved.account_id is None
    assert saved.amount is None
    assert saved.name == "Paper Co"
    assert saved.memo == "supplies"


def test_save_receipt_details_rejects_booked_receipt(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path)
    cash_id = _account_id(db, "Cash")
    book_receipt(receipt_id, _details(cash_id))

    with pytest.raises(ValueError, match="already booked"):
        save_receipt_details(receipt_id, _details(cash_id))


def test_save_receipt_details_rejects_unknown_account(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path)

    with pytest.raises(ValueError, match="was not found"):
        save_receipt_details(
            receipt_id,
            ReceiptDetails(
                date=date(2026, 3, 1),
                account_id=999,
                amount=Decimal("-12.50"),
            ),
        )


def test_save_receipt_details_rejects_zero_amount(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path)
    cash_id = _account_id(db, "Cash")

    with pytest.raises(ValueError, match="non-zero amount"):
        save_receipt_details(
            receipt_id,
            ReceiptDetails(
                date=date(2026, 3, 1),
                account_id=cash_id,
                amount=Decimal(0),
            ),
        )


def test_match_receipt_links_existing_entry_without_modifying_it(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path, "supplies.png")
    cash_id = _account_id(db, "Cash")
    txn_id, entry_id = _add_entry(db, cash_id)

    match_receipt(receipt_id, entry_id, _details(cash_id))

    with db.session_scope() as session:
        entry = session.get(Entry, entry_id)
        assert entry is not None
        assert entry.amount == Decimal("-12.50")
        assert entry.name == "Existing"
        assert entry.memo == "existing"
        assert entry.status == EntryStatus.UNSET

    matched = fetch_receipt(receipt_id)
    assert matched is not None
    assert matched.status is ReceiptStatus.BOOKED
    assert matched.entry_id == entry_id
    assert matched.transaction_id == txn_id
    assert matched.account_id == cash_id
    assert matched.amount == Decimal("-12.50")
    assert matched.name == "Paper Co"
    assert matched.memo == "supplies"
    assert fetch_pending_receipt_count() == 0
    assert fetch_transaction_ids_with_attachments() == {txn_id}
    with db.session_scope() as session:
        attachment = session.scalars(select(Attachment)).one()
        assert attachment.owner_type == "Entry"
        assert attachment.owner_id == entry_id


def test_match_receipt_rejects_entry_on_another_account(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path)
    cash_id = _account_id(db, "Cash")
    card_id = _account_id(db, "Credit Card")
    _, entry_id = _add_entry(db, card_id, "12.50")

    with pytest.raises(ValueError, match="receipt's account"):
        match_receipt(receipt_id, entry_id, _details(cash_id))

    receipt = fetch_receipt(receipt_id)
    assert receipt is not None
    assert receipt.status is ReceiptStatus.PENDING


def test_match_receipt_rejects_entry_that_already_has_a_receipt(tmp_path):
    db = _make_db(tmp_path)
    first_id = _import_one(db, tmp_path, "first.png")
    second_id = _import_one(db, tmp_path, "second.png")
    cash_id = _account_id(db, "Cash")
    _, entry_id = _add_entry(db, cash_id)
    match_receipt(first_id, entry_id, _details(cash_id))

    with pytest.raises(ValueError, match="already has a receipt"):
        match_receipt(second_id, entry_id, _details(cash_id))

    second = fetch_receipt(second_id)
    assert second is not None
    assert second.status is ReceiptStatus.PENDING


def test_match_receipt_rejects_unknown_entry(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path)
    cash_id = _account_id(db, "Cash")

    with pytest.raises(ValueError, match="was not found"):
        match_receipt(receipt_id, 999, _details(cash_id))


def test_unmatch_receipt_returns_it_to_pending(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path, "supplies.png")
    cash_id = _account_id(db, "Cash")
    _, entry_id = _add_entry(db, cash_id)
    match_receipt(receipt_id, entry_id, _details(cash_id))

    unmatch_receipt(receipt_id)

    receipt = fetch_receipt(receipt_id)
    assert receipt is not None
    assert receipt.status is ReceiptStatus.PENDING
    assert receipt.entry_id is None
    assert receipt.transaction_id is None
    # The entered details are kept for the next booking.
    assert receipt.account_id == cash_id
    assert receipt.amount == Decimal("-12.50")
    assert receipt.name == "Paper Co"
    assert receipt.memo == "supplies"
    assert fetch_pending_receipt_count() == 1
    assert fetch_transaction_ids_with_attachments() == set()
    with db.session_scope() as session:
        attachment = session.scalars(select(Attachment)).one()
        assert attachment.owner_type is None
        assert attachment.owner_id is None
        # The entry survives untouched.
        assert session.get(Entry, entry_id) is not None


def test_unmatch_receipt_rejects_pending_receipt(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path)

    with pytest.raises(ValueError, match="not booked"):
        unmatch_receipt(receipt_id)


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
    cash_id = _account_id(db, "Cash")
    book_receipt(receipt_id, _details(cash_id))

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
    cash_id = _account_id(db, "Cash")
    txn_id = book_receipt(receipt_id, _details(cash_id))

    delete_transaction(txn_id)

    returned = fetch_receipt(receipt_id)
    assert returned is not None
    assert returned.status is ReceiptStatus.PENDING
    assert returned.entry_id is None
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


def test_deleting_matched_entry_returns_receipt_to_pending(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path)
    cash_id = _account_id(db, "Cash")
    txn_id, entry_id = _add_entry(db, cash_id)
    match_receipt(receipt_id, entry_id, _details(cash_id))

    delete_transaction(txn_id)

    returned = fetch_receipt(receipt_id)
    assert returned is not None
    assert returned.status is ReceiptStatus.PENDING
    assert returned.entry_id is None
    assert returned.transaction_id is None


def test_fetch_receipts_filters_by_status_and_search(tmp_path):
    db = _make_db(tmp_path)
    first = _write_receipt(tmp_path, "groceries.png")
    second = _write_receipt(tmp_path, "taxi.pdf", b"%PDF-1.4")
    import_receipts([first, second], db)
    by_name = {row.file_name: row for row in fetch_receipts()}
    cash_id = _account_id(db, "Cash")
    book_receipt(
        by_name["groceries.png"].id,
        _details(cash_id, name="Corner Store", memo="weekly shop"),
    )

    pending = fetch_receipts(status=ReceiptStatus.PENDING)
    assert [row.file_name for row in pending] == ["taxi.pdf"]
    booked = fetch_receipts(status=ReceiptStatus.BOOKED)
    assert [row.file_name for row in booked] == ["groceries.png"]
    assert [row.file_name for row in fetch_receipts(search="grocer")] == [
        "groceries.png"
    ]
    assert [row.file_name for row in fetch_receipts(search="corner")] == [
        "groceries.png"
    ]
    assert [row.file_name for row in fetch_receipts(search="cash")] == [
        "groceries.png"
    ]
    assert [row.file_name for row in fetch_receipts(search="taxi")] == [
        "taxi.pdf"
    ]


def test_fetch_receipt_match_candidates_marks_entries_with_receipts(tmp_path):
    db = _make_db(tmp_path)
    receipt_id = _import_one(db, tmp_path)
    cash_id = _account_id(db, "Cash")
    card_id = _account_id(db, "Credit Card")
    _, claimed_entry_id = _add_entry(db, cash_id, name="Claimed")
    _, free_entry_id = _add_entry(db, cash_id, name="Free")
    _, card_entry_id = _add_entry(db, card_id, "12.50")
    match_receipt(receipt_id, claimed_entry_id, _details(cash_id))

    candidates = fetch_receipt_match_candidates(cash_id)
    by_id = {candidate.entry_id: candidate for candidate in candidates}
    assert by_id[claimed_entry_id].claimed
    assert not by_id[free_entry_id].claimed
    assert card_entry_id not in by_id
