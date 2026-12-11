from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.database import Database, initialize
from app.core.fetch import fetch_account_rows
from app.core.schema import Account
from app.core.types import AccountSide


def test_account_name_with_colon_is_rejected(tmp_path):
    db = Database.create(tmp_path / "test.books")
    with pytest.raises(IntegrityError), db.session_scope() as session:
        session.add(Account(name="Bad:Name", side=AccountSide.DEBIT))
        session.flush()


def test_fetch_account_rows_orders_by_name_path(tmp_path):
    roots = [
        Account(
            name="Beta",
            side=AccountSide.DEBIT,
            children=[
                Account(name="beta two", side=AccountSide.DEBIT),
                Account(name="beta one", side=AccountSide.DEBIT),
            ],
        ),
        Account(name="Alpha", side=AccountSide.DEBIT),
    ]
    initialize(tmp_path / "test.books", seed_roots=roots)
    rows = fetch_account_rows()
    assert [(row.name, row.full_name) for row in rows] == [
        ("Alpha", "Alpha"),
        ("Beta", "Beta"),
        ("beta one", "Beta:beta one"),
        ("beta two", "Beta:beta two"),
    ]