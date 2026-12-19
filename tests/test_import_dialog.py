from __future__ import annotations

from typing import cast

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import QDialogButtonBox
from sqlalchemy import select

from app.core.database import initialize, session_scope
from app.core.schema import Account
from app.core.types import LOCK_SYMBOL, AccountSide
from app.windows.import_dialog import ImportDialog


@pytest.fixture
def chart_db(tmp_path):
    """A default database with a small two-branch chart."""
    return initialize(
        tmp_path / "test.books",
        seed_roots=[
            Account(
                name="Assets",
                side=AccountSide.DEBIT,
                children=[Account(name="Cash", side=AccountSide.DEBIT)],
            ),
            Account(
                name="Revenue",
                side=AccountSide.CREDIT,
                children=[
                    Account(name="Sales Revenue", side=AccountSide.CREDIT)
                ],
            ),
        ],
    )


def _account_id(name: str) -> int:
    with session_scope() as session:
        return session.scalars(
            select(Account).where(Account.name == name)
        ).one().id


def _item_enabled(dialog: ImportDialog, account_id: int) -> bool:
    """Whether the combo's entry for *account_id* can be picked."""
    combo = dialog.account_combo
    index = combo.findData(account_id)
    assert index >= 0
    model = cast(QStandardItemModel, combo.model())
    flags = model.flags(model.index(index, 0))
    return bool(flags & Qt.ItemFlag.ItemIsEnabled)


def test_dialog_lists_the_chart(qtbot, chart_db):
    dialog = ImportDialog(file_path="/somewhere/statement.qfx")
    qtbot.addWidget(dialog)

    assert dialog.windowTitle() == "Import Transactions"
    combo = dialog.account_combo
    assert [combo.itemData(i) for i in range(combo.count())] == [
        _account_id(name)
        for name in ("Assets", "Cash", "Revenue", "Sales Revenue")
    ]
    # With nothing else to go on, the first account is the selection.
    assert dialog.account_id() == _account_id("Assets")


def test_dialog_default_account_preselects(qtbot, chart_db):
    cash_id = _account_id("Cash")
    dialog = ImportDialog(default_account_id=cash_id)
    qtbot.addWidget(dialog)

    assert dialog.account_id() == cash_id


def test_dialog_unknown_default_falls_back(qtbot, chart_db):
    dialog = ImportDialog(default_account_id=999)
    qtbot.addWidget(dialog)

    # An id the chart doesn't hold leaves the first account selected.
    assert dialog.account_id() == _account_id("Assets")


def test_dialog_locked_account_is_disabled(qtbot, chart_db):
    with chart_db.session_scope() as session:
        cash = session.scalars(
            select(Account).where(Account.name == "Cash")
        ).one()
        cash.locked = True

    dialog = ImportDialog()
    qtbot.addWidget(dialog)

    assert not _item_enabled(dialog, _account_id("Cash"))
    # The other accounts stay pickable.
    assert _item_enabled(dialog, _account_id("Assets"))
    assert _item_enabled(dialog, _account_id("Sales Revenue"))
    # The locked entry carries the lock marker; open ones do not.
    combo = dialog.account_combo
    assert LOCK_SYMBOL in combo.itemText(combo.findData(_account_id("Cash")))
    assert LOCK_SYMBOL not in combo.itemText(combo.findData(_account_id("Assets")))


def test_dialog_locked_default_falls_back(qtbot, chart_db):
    with chart_db.session_scope() as session:
        assets = session.scalars(
            select(Account).where(Account.name == "Assets")
        ).one()
        assets.locked = True

    # The first account is locked, so the default can't land on it.
    dialog = ImportDialog(default_account_id=_account_id("Assets"))
    qtbot.addWidget(dialog)

    assert dialog.account_id() != _account_id("Assets")


def test_dialog_ok_needs_an_account(qtbot, chart_db):
    dialog = ImportDialog()
    qtbot.addWidget(dialog)

    ok_button = dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert ok_button is not None
    assert ok_button.isEnabled()


def test_dialog_all_locked_disables_ok(qtbot, chart_db):
    """A chart whose every account is locked leaves nothing to pick."""
    with chart_db.session_scope() as session:
        for account in session.scalars(select(Account)):
            account.locked = True

    dialog = ImportDialog()
    qtbot.addWidget(dialog)

    ok_button = dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert ok_button is not None
    assert not ok_button.isEnabled()