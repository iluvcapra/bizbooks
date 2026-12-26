from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.database import Database, initialize
from app.core.fetch import (
    AccountMenuItem,
    AccountRow,
    fetch_account,
    fetch_account_by_bank_ids,
    fetch_account_lookup,
    fetch_account_rows,
    fetch_account_subtree_ids,
    fetch_accounts,
    fetch_deletable_account_ids,
)
from app.core.modify.accounts import (
    AccountData,
    create_account,
    delete_account,
    set_account_bank_ids,
    update_account,
)
from app.core.schema import Account, Entry, Transaction
from app.core.types import LOCK_SYMBOL, AccountClass, AccountSide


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


def test_fetch_account_lookup_carries_row_fields_without_balance(tmp_path):
    roots = [
        Account(
            name="Assets",
            side=AccountSide.DEBIT,
            children=[Account(name="Cash", side=AccountSide.CREDIT)],
        ),
    ]
    initialize(tmp_path / "test.books", seed_roots=roots)
    rows = fetch_account_rows()
    assets, cash = rows
    lookup = fetch_account_lookup()
    assert lookup == {
        assets.id: AccountRow(
            id=assets.id,
            name="Assets",
            full_name="Assets",
            side=AccountSide.DEBIT,
            parent_id=None,
        ),
        cash.id: AccountRow(
            id=cash.id,
            name="Cash",
            full_name="Assets:Cash",
            side=AccountSide.CREDIT,
            parent_id=assets.id,
        ),
    }
    assert all(row.balance is None for row in lookup.values())
    assert all(row.balance is not None for row in rows)


# --- Account creation ---


def test_create_account_returns_id_and_persists(tmp_path):
    initialize(tmp_path / "test.books")
    account_id = create_account(
        AccountData(
            name="Petty Cash",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    rows = fetch_account_rows()
    assert [(row.id, row.name) for row in rows] == [(account_id, "Petty Cash")]


def test_create_account_under_parent(tmp_path):
    initialize(tmp_path / "test.books")
    parent_id = create_account(
        AccountData(
            name="Assets",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    create_account(
        AccountData(name="Cash", side=AccountSide.DEBIT, parent_id=parent_id)
    )
    rows = fetch_account_rows()
    assert [(row.name, row.full_name, row.parent_id) for row in rows] == [
        ("Assets", "Assets", None),
        ("Cash", "Assets:Cash", parent_id),
    ]


def test_create_account_blank_name_is_rejected(tmp_path):
    initialize(tmp_path / "test.books")
    with pytest.raises(ValueError):
        create_account(AccountData(name="   ", side=AccountSide.DEBIT))


def test_create_account_colon_name_is_rejected(tmp_path):
    initialize(tmp_path / "test.books")
    with pytest.raises(ValueError):
        create_account(AccountData(name="Bad:Name", side=AccountSide.DEBIT))


def test_create_account_unknown_parent_is_rejected(tmp_path):
    initialize(tmp_path / "test.books")
    with pytest.raises(ValueError):
        create_account(AccountData(name="Cash", side=AccountSide.DEBIT, parent_id=999))


def test_locked_flag_round_trips(tmp_path):
    initialize(tmp_path / "test.books")
    account_id = create_account(
        AccountData(
            name="Closed Account",
            side=AccountSide.DEBIT,
            locked=True,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    fetched = fetch_account(account_id)
    assert fetched is not None
    assert fetched.locked is True
    # Unlocked accounts stay unlocked by default.
    other_id = create_account(
        AccountData(
            name="Open Account",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    assert fetch_account(other_id).locked is False  # type: ignore[union-attr]


# --- Account updates ---


def test_update_account_rewrites_fields(tmp_path):
    initialize(tmp_path / "test.books")
    account_id = create_account(
        AccountData(
            name="Cash",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    update_account(
        account_id,
        AccountData(
            name="Cash on Hand",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        ),
    )
    rows = fetch_account_rows()
    assert [(row.name, row.side) for row in rows] == [
        ("Cash on Hand", AccountSide.DEBIT)
    ]


def test_update_account_refuses_side_change(tmp_path):
    initialize(tmp_path / "test.books")
    account_id = create_account(
        AccountData(
            name="Cash",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    with pytest.raises(ValueError):
        update_account(
            account_id,
            AccountData(
                name="Cash",
                side=AccountSide.CREDIT,
                account_class=AccountClass.CURRENT_ASSET,
            ),
        )
    assert fetch_account(account_id).side is AccountSide.DEBIT  # type: ignore[union-attr]


def test_update_account_sets_locked(tmp_path):
    initialize(tmp_path / "test.books")
    account_id = create_account(
        AccountData(
            name="Cash",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    update_account(
        account_id,
        AccountData(
            name="Cash",
            side=AccountSide.DEBIT,
            locked=True,
            account_class=AccountClass.CURRENT_ASSET,
        ),
    )
    assert fetch_account(account_id).locked is True  # type: ignore[union-attr]
    # Unchecking the flag reopens the account.
    update_account(
        account_id,
        AccountData(
            name="Cash",
            side=AccountSide.DEBIT,
            locked=False,
            account_class=AccountClass.CURRENT_ASSET,
        ),
    )
    assert fetch_account(account_id).locked is False  # type: ignore[union-attr]


def test_update_account_reparents(tmp_path):
    initialize(tmp_path / "test.books")
    assets_id = create_account(
        AccountData(
            name="Assets",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    cash_id = create_account(
        AccountData(
            name="Cash",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    # Reparenting makes Cash a non-root, so its class is cleared.
    update_account(
        cash_id,
        AccountData(name="Cash", side=AccountSide.DEBIT, parent_id=assets_id),
    )
    rows = fetch_account_rows()
    assert [(row.name, row.parent_id) for row in rows] == [
        ("Assets", None),
        ("Cash", assets_id),
    ]


def test_update_account_cannot_move_under_its_own_subtree(tmp_path):
    initialize(tmp_path / "test.books")
    parent_id = create_account(
        AccountData(
            name="Assets",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    child_id = create_account(
        AccountData(name="Cash", side=AccountSide.DEBIT, parent_id=parent_id)
    )
    # Moving the parent under its own child would cut it out of the chart.
    with pytest.raises(ValueError):
        update_account(
            parent_id,
            AccountData(name="Assets", side=AccountSide.DEBIT, parent_id=child_id),
        )
    # Moving an account under itself is refused outright.
    with pytest.raises(ValueError):
        update_account(
            parent_id,
            AccountData(name="Assets", side=AccountSide.DEBIT, parent_id=parent_id),
        )


def test_update_account_unknown_id_is_rejected(tmp_path):
    initialize(tmp_path / "test.books")
    with pytest.raises(ValueError):
        update_account(
            999,
            AccountData(
                name="Cash",
                side=AccountSide.DEBIT,
                account_class=AccountClass.CURRENT_ASSET,
            ),
        )


# --- Account deletion ---


def test_delete_unused_account(tmp_path):
    initialize(tmp_path / "test.books")
    account_id = create_account(
        AccountData(
            name="Petty Cash",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    delete_account(account_id)
    assert fetch_account_rows() == []


def test_delete_account_with_children_is_rejected(tmp_path):
    initialize(tmp_path / "test.books")
    parent_id = create_account(
        AccountData(
            name="Assets",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    create_account(
        AccountData(name="Cash", side=AccountSide.DEBIT, parent_id=parent_id)
    )
    with pytest.raises(ValueError):
        delete_account(parent_id)
    # The account and its child both survive.
    assert len(fetch_account_rows()) == 2


def test_delete_account_with_entries_is_rejected(tmp_path):
    db = initialize(tmp_path / "test.books")
    with db.session_scope() as session:
        account = Account(name="Cash", side=AccountSide.DEBIT)
        session.add(account)
        session.flush()
        account_id = account.id
        session.add(
            Entry(
                amount=Decimal("5000.00"),
                account=account,
                transaction=Transaction(date=date(2026, 1, 2)),
            )
        )
    with pytest.raises(ValueError):
        delete_account(account_id)
    assert len(fetch_account_rows()) == 1


def test_delete_account_unknown_id_is_rejected(tmp_path):
    initialize(tmp_path / "test.books")
    with pytest.raises(ValueError):
        delete_account(999)


# --- Deletability ---


def test_fetch_deletable_account_ids(tmp_path):
    """Only accounts with no children and no entries are deletable."""
    db = initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(
                name="Assets",
                side=AccountSide.DEBIT,
                children=[Account(name="Cash", side=AccountSide.DEBIT)],
            ),
            Account(name="Spare", side=AccountSide.DEBIT),
        ],
    )
    _assets_id, cash_id, spare_id = (row.id for row in fetch_account_rows())
    # Book Cash so it is no longer deletable either.
    with db.session_scope() as session:
        cash = session.get(Account, cash_id)
        session.add(
            Entry(
                amount=Decimal("1.00"),
                account=cash,
                transaction=Transaction(date=date(2026, 1, 1)),
            )
        )
    assert fetch_deletable_account_ids() == {spare_id}


def test_fetch_accounts_reports_locked_state(tmp_path):
    initialize(tmp_path / "test.books")
    locked_id = create_account(
        AccountData(
            name="Closed",
            side=AccountSide.DEBIT,
            locked=True,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    open_id = create_account(
        AccountData(
            name="Open",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    states = {account.id: account.locked for account in fetch_accounts()}
    assert states == {locked_id: True, open_id: False}


def test_account_menu_item_label_marks_locked():
    assert AccountMenuItem(1, "  Cash", False).label == "  Cash"
    assert AccountMenuItem(2, "  Closed", True).label == f"  Closed {LOCK_SYMBOL}"


# --- Bank identifiers ---


def test_set_account_bank_ids_and_lookup(tmp_path):
    initialize(tmp_path / "test.books")
    account_id = create_account(
        AccountData(
            name="Cash",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    set_account_bank_ids(account_id, "021000021", "******7890")

    assert fetch_account_by_bank_ids("021000021", "******7890") == account_id
    # A file carrying only the bank id still matches.
    assert fetch_account_by_bank_ids("021000021", None) == account_id
    # Mismatched identifiers find nothing.
    assert fetch_account_by_bank_ids("999", "******7890") is None
    assert fetch_account_by_bank_ids("021000021", "******0000") is None


def test_bank_id_lookup_without_identifiers_finds_nothing(tmp_path):
    initialize(tmp_path / "test.books")
    account_id = create_account(
        AccountData(
            name="Cash",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    set_account_bank_ids(account_id, "021000021", "******7890")
    # A file carrying no identifiers matches no account.
    assert fetch_account_by_bank_ids(None, None) is None


def test_set_account_bank_ids_unknown_account_is_rejected(tmp_path):
    initialize(tmp_path / "test.books")
    with pytest.raises(ValueError):
        set_account_bank_ids(999, "021000021", "******7890")


def test_is_cash_round_trips(tmp_path):
    initialize(tmp_path / "test.books")
    account_id = create_account(
        AccountData(
            name="Checking",
            side=AccountSide.DEBIT,
            is_cash=True,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    fetched = fetch_account(account_id)
    assert fetched is not None
    assert fetched.is_cash is True
    assert {a.id: a.is_cash for a in fetch_accounts()}[account_id] is True
    assert fetch_account_lookup()[account_id].is_cash is True
    assert {r.id: r.is_cash for r in fetch_account_rows()}[account_id] is True

    update_account(
        account_id,
        AccountData(
            name="Checking",
            side=AccountSide.DEBIT,
            is_cash=False,
            account_class=AccountClass.CURRENT_ASSET,
        ),
    )
    assert (
        fetch_account(account_id).is_cash is False  # type: ignore[union-attr]
    )


def test_fetch_account_subtree_ids(tmp_path):
    initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(
                name="Liabilities",
                side=AccountSide.CREDIT,
                children=[
                    Account(
                        name="Accounts Payable",
                        side=AccountSide.CREDIT,
                        children=[
                            Account(
                                name="Vendor Payable",
                                side=AccountSide.CREDIT,
                            )
                        ],
                    ),
                    Account(name="Wages Payable", side=AccountSide.CREDIT),
                ],
            )
        ],
    )
    rows = {row.name: row.id for row in fetch_account_rows()}
    assert fetch_account_subtree_ids(rows["Accounts Payable"]) == {
        rows["Accounts Payable"],
        rows["Vendor Payable"],
    }
    assert fetch_account_subtree_ids(rows["Liabilities"]) == set(rows.values())
    assert fetch_account_subtree_ids(999) == set()
