from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QMenu,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from app.core.fetch import fetch_account_rows
from app.core.modify.accounts import (
    AccountData,
    create_account,
)
from app.core.sample_data import SAMPLE_ACCOUNTS
from app.core.schema import Account
from app.core.types import AccountClass, AccountSide
from app.gui.sections.chart_of_accounts import ChartOfAccountsItem
from app.gui.windows.account_dialog import AccountDialog


def _account_id(name: str) -> int:
    """The id of the sample account called *name*."""
    for row in fetch_account_rows():
        if row.name == name:
            return row.id
    raise AssertionError(f"no account named {name!r}")


def _ok_button(dialog: AccountDialog) -> QPushButton:
    button = dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert button is not None
    return button


def _count_tree(accounts: Sequence[Account]) -> int:
    """Count *accounts* and every account beneath them."""
    return sum(1 + _count_tree(account.children) for account in accounts)


# --- The dialog ---


def test_account_dialog_account_data(qtbot, initialized_db):
    dialog = AccountDialog()
    qtbot.addWidget(dialog)

    dialog.name_edit.setText("  Accounts Payable  ")
    dialog.credit_radio.setChecked(True)  # Credit
    # Pick the "Current Liabilities" entry in the parent combo.
    liabilities_id = _account_id("Current Liabilities")
    for index in range(dialog.parent_combo.count()):
        if dialog.parent_combo.itemData(index) == liabilities_id:
            dialog.parent_combo.setCurrentIndex(index)

    data = dialog.account_data()
    assert data.name == "Accounts Payable"
    assert data.side is AccountSide.CREDIT
    assert data.parent_id == liabilities_id


def test_account_dialog_default_parent_preselects(qtbot, initialized_db):
    """A default_parent_id pre-selects that account as the new parent."""
    assets_id = _account_id("Current Assets")
    dialog = AccountDialog(default_parent_id=assets_id)
    qtbot.addWidget(dialog)

    assert dialog.parent_combo.currentData() == assets_id
    assert dialog.account_data().parent_id == assets_id


def test_account_dialog_default_side_preselects(qtbot, initialized_db):
    """A default_side pre-selects that side on the new-account form."""
    dialog = AccountDialog(default_side=AccountSide.CREDIT)
    qtbot.addWidget(dialog)

    assert dialog.credit_radio.isChecked()
    assert dialog.account_data().side is AccountSide.CREDIT


def _parent_index(dialog: AccountDialog, account_id: int) -> int:
    """The parent combo's index for *account_id*."""
    return next(
        i
        for i in range(dialog.parent_combo.count())
        if dialog.parent_combo.itemData(i) == account_id
    )


def test_account_dialog_side_follows_parent(qtbot, initialized_db):
    """Picking a parent for a new account fills in that parent's side."""
    dialog = AccountDialog()
    qtbot.addWidget(dialog)

    # Current Liabilities is a credit-side account.
    dialog.parent_combo.setCurrentIndex(_parent_index(dialog, _account_id("Current Liabilities")))
    assert dialog.credit_radio.isChecked()
    assert dialog.account_data().side is AccountSide.CREDIT

    # Current Assets is debit-side; re-pointing the parent follows it.
    dialog.parent_combo.setCurrentIndex(_parent_index(dialog, _account_id("Current Assets")))
    assert dialog.debit_radio.isChecked()
    assert dialog.account_data().side is AccountSide.DEBIT


def test_account_dialog_top_level_parent_leaves_side(qtbot, initialized_db):
    """(Top level) has no side, so selecting it leaves the side alone."""
    dialog = AccountDialog()
    qtbot.addWidget(dialog)

    dialog.parent_combo.setCurrentIndex(_parent_index(dialog, _account_id("Current Liabilities")))
    assert dialog.credit_radio.isChecked()

    # Back to (Top level): the side stays where the parent left it.
    dialog.parent_combo.setCurrentIndex(0)
    assert dialog.credit_radio.isChecked()


def test_account_dialog_editing_keeps_its_own_side(qtbot, initialized_db):
    """Editing keeps the account's own side when its parent changes."""
    dialog = AccountDialog(account_id=_account_id("Cash"))
    qtbot.addWidget(dialog)

    # Cash is a debit-side account.
    assert dialog.debit_radio.isChecked()

    # Re-point its parent at a credit-side account: the side stays.
    dialog.parent_combo.setCurrentIndex(_parent_index(dialog, _account_id("Current Liabilities")))
    assert dialog.debit_radio.isChecked()


def test_account_dialog_editing_locks_side(qtbot, initialized_db):
    """An existing account's side cannot be changed."""
    dialog = AccountDialog(account_id=_account_id("Cash"))
    qtbot.addWidget(dialog)

    assert not dialog.debit_radio.isEnabled()
    assert not dialog.credit_radio.isEnabled()
    # A new account's side stays editable.
    new_dialog = AccountDialog()
    qtbot.addWidget(new_dialog)
    assert new_dialog.debit_radio.isEnabled()
    assert new_dialog.credit_radio.isEnabled()


def test_account_dialog_allow_lock_false_omits_locked(qtbot, initialized_db):
    """allow_lock=False leaves the Locked checkbox out; the account stays open."""
    dialog = AccountDialog(allow_lock=False)
    qtbot.addWidget(dialog)

    # The checkbox is not part of the form, so it stays unchecked.
    assert dialog.locked_check.parent() is None
    assert dialog.account_data().locked is False


def test_account_dialog_shows_locked_by_default(qtbot, initialized_db):
    dialog = AccountDialog()
    qtbot.addWidget(dialog)

    assert dialog.locked_check.parent() is not None


def test_account_dialog_new_is_top_level_by_default(qtbot, initialized_db):
    dialog = AccountDialog()
    qtbot.addWidget(dialog)

    assert dialog.name_edit.text() == ""
    assert dialog.debit_radio.isChecked()
    assert dialog.parent_combo.currentData() is None
    assert dialog.parent_combo.itemData(0) is None


def test_account_dialog_ok_disabled_until_usable_name(qtbot, initialized_db):
    dialog = AccountDialog()
    qtbot.addWidget(dialog)

    ok_button = _ok_button(dialog)
    assert not ok_button.isEnabled()

    # A top-level account also needs a class; choose one so the name is
    # the only thing standing between the form and an enabled OK.
    dialog.class_combo.setCurrentIndex(1)

    dialog.name_edit.setText("Cash")
    assert ok_button.isEnabled()

    # Whitespace alone doesn't count as a name...
    dialog.name_edit.setText("   ")
    assert not ok_button.isEnabled()

    # ...and neither does a name holding a colon, which the tree's sort
    # key forbids.
    dialog.name_edit.setText("Bad:Name")
    assert not ok_button.isEnabled()


def test_account_dialog_populates_for_editing(qtbot, initialized_db):
    cash_id = _account_id("Cash")
    dialog = AccountDialog(account_id=cash_id)
    qtbot.addWidget(dialog)

    assert dialog.name_edit.text() == "Cash"
    assert dialog.debit_radio.isChecked()
    assert dialog.parent_combo.currentData() == _account_id("Current Assets")

    # The loaded values round-trip back out unchanged.
    data = dialog.account_data()
    assert data.name == "Cash"
    assert data.side is AccountSide.DEBIT
    assert data.parent_id == _account_id("Current Assets")


def test_account_dialog_parent_list_excludes_own_subtree(qtbot, initialized_db):
    """Editing an account keeps it and its sub-accounts out of the picker."""
    current_assets_id = _account_id("Current Assets")
    dialog = AccountDialog(account_id=current_assets_id)
    qtbot.addWidget(dialog)

    offered = {
        dialog.parent_combo.itemData(index)
        for index in range(dialog.parent_combo.count())
    }
    # None for "(Top level)", plus every account outside Current Assets'
    # subtree.
    assert None in offered
    subtree = {
        _account_id(name)
        for name in (
            "Current Assets",
            "Cash",
            "Accounts Receivable",
            "Inventory",
        )
    }
    assert offered.isdisjoint(subtree)
    # Accounts elsewhere in the chart stay offered.
    assert _account_id("Fixed Assets") in offered


def test_account_dialog_locked_round_trips(qtbot, initialized_db):
    """The Locked checkbox feeds the data and is reflected back on edit."""
    dialog = AccountDialog()
    qtbot.addWidget(dialog)

    dialog.name_edit.setText("Closed Account")
    dialog.locked_check.setChecked(True)
    assert dialog.account_data().locked is True

    # An account stored locked comes back checked.
    account_id = create_account(
        AccountData(
            name="Closed Account",
            side=AccountSide.DEBIT,
            locked=True,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    editor = AccountDialog(account_id=account_id)
    qtbot.addWidget(editor)

    assert editor.locked_check.isChecked()
    assert editor.account_data().locked is True

    # Unlocked accounts come back unchecked.
    open_id = create_account(
        AccountData(
            name="Open Account",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    plain = AccountDialog(account_id=open_id)
    qtbot.addWidget(plain)
    assert not plain.locked_check.isChecked()


def test_account_dialog_class_for_top_level(qtbot, initialized_db):
    """A top-level account carries its chosen class."""
    dialog = AccountDialog()
    qtbot.addWidget(dialog)

    # The class combo offers the placeholder plus every account class.
    assert dialog.class_combo.count() == len(AccountClass) + 1
    assert dialog.class_combo.itemData(0) is None

    dialog.name_edit.setText("Cash")
    dialog.class_combo.setCurrentIndex(1)

    data = dialog.account_data()
    assert data.parent_id is None
    assert data.account_class is AccountClass.CURRENT_ASSET


def test_account_dialog_picking_parent_clears_class(qtbot, initialized_db):
    """Choosing a parent clears the class; only a root carries one."""
    dialog = AccountDialog()
    qtbot.addWidget(dialog)

    dialog.name_edit.setText("Cash")
    dialog.class_combo.setCurrentIndex(1)
    assert dialog.class_combo.currentData() is not None

    dialog.parent_combo.setCurrentIndex(
        _parent_index(dialog, _account_id("Current Assets"))
    )

    assert dialog.class_combo.currentData() is None
    assert dialog.account_data().account_class is None


def test_account_dialog_editing_root_shows_class(qtbot, initialized_db):
    """Editing a top-level account loads its class."""
    account_id = create_account(
        AccountData(
            name="Misc Root",
            side=AccountSide.DEBIT,
            account_class=AccountClass.OPERATING,
        )
    )
    dialog = AccountDialog(account_id=account_id)
    qtbot.addWidget(dialog)

    assert dialog.class_combo.currentData() is AccountClass.OPERATING
    assert dialog.account_data().account_class is AccountClass.OPERATING


# --- The section's detail view ---


def _detail(item: ChartOfAccountsItem):
    """Build the detail view and return it with its tree."""
    detail = item.detail()
    tree = detail.findChild(QTreeWidget)
    assert tree is not None
    return detail, tree


def _names(tree: QTreeWidget) -> list[str]:
    """Every account name in the tree, depth-first."""
    names: list[str] = []

    def walk(item) -> None:
        names.append(item.text(0))
        for index in range(item.childCount()):
            walk(item.child(index))

    for index in range(tree.topLevelItemCount()):
        walk(tree.topLevelItem(index))
    return names


def _button(detail: QWidget, name: str) -> QPushButton:
    """The QPushButton in *detail* with the given object name."""
    button = detail.findChild(QPushButton, name)
    assert button is not None
    return button


def test_new_account_button_creates_account(qtbot, initialized_db, monkeypatch):
    class _FakeDialog:
        def __init__(
            self,
            parent=None,
            account_id=None,
            default_parent_id=None,
            default_side=None,
        ):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        def account_data(self):
            return AccountData(
                name="Petty Cash",
                side=AccountSide.DEBIT,
                account_class=AccountClass.CURRENT_ASSET,
            )

    monkeypatch.setattr(
        "app.gui.sections.chart_of_accounts.AccountDialog", _FakeDialog
    )

    chart = ChartOfAccountsItem()
    detail, tree = _detail(chart)
    assert "Petty Cash" not in _names(tree)

    _button(detail, "new_account_button").click()

    assert "Petty Cash" in _names(tree)
    assert any(row.name == "Petty Cash" for row in fetch_account_rows())


def test_new_account_button_cancel_creates_nothing(
    qtbot, initialized_db, monkeypatch
):
    class _FakeDialog:
        def __init__(
            self,
            parent=None,
            account_id=None,
            default_parent_id=None,
            default_side=None,
        ):
            pass

        def exec(self):
            return QDialog.DialogCode.Rejected

        def account_data(self):
            raise AssertionError("account_data must not be read on cancel")

    monkeypatch.setattr(
        "app.gui.sections.chart_of_accounts.AccountDialog", _FakeDialog
    )

    chart = ChartOfAccountsItem()
    detail, tree = _detail(chart)
    _button(detail, "new_account_button").click()

    assert "Petty Cash" not in _names(tree)
    assert len(fetch_account_rows()) == _count_tree(SAMPLE_ACCOUNTS)


def test_new_account_prefills_selected_tree_account(
    qtbot, initialized_db, monkeypatch
):
    """Clicking New Account with a tree account selected pre-fills its parent and side."""
    opened: list[tuple[int | None, AccountSide | None]] = []

    class _FakeDialog:
        def __init__(
            self,
            parent=None,
            account_id=None,
            default_parent_id=None,
            default_side=None,
        ):
            opened.append((default_parent_id, default_side))

        def exec(self):
            return QDialog.DialogCode.Rejected

        def account_data(self):
            raise AssertionError("account_data must not be read on cancel")

    monkeypatch.setattr(
        "app.gui.sections.chart_of_accounts.AccountDialog", _FakeDialog
    )

    chart = ChartOfAccountsItem()
    detail, tree = _detail(chart)
    current_assets_id = _account_id("Current Assets")
    current_assets_item = next(
        tree.topLevelItem(i)
        for i in range(tree.topLevelItemCount())
        if tree.topLevelItem(i).text(0) == "Current Assets"
    )
    tree.setCurrentItem(current_assets_item)

    _button(detail, "new_account_button").click()

    # Current Assets is a debit-side account, so the dialog inherits both.
    assert opened == [(current_assets_id, AccountSide.DEBIT)]


def test_new_account_without_selection_has_no_default_parent(
    qtbot, initialized_db, monkeypatch
):
    """With nothing selected, the dialog opens with no pre-filled parent or side."""
    opened: list[tuple[int | None, AccountSide | None]] = []

    class _FakeDialog:
        def __init__(
            self,
            parent=None,
            account_id=None,
            default_parent_id=None,
            default_side=None,
        ):
            opened.append((default_parent_id, default_side))

        def exec(self):
            return QDialog.DialogCode.Rejected

        def account_data(self):
            raise AssertionError("account_data must not be read on cancel")

    monkeypatch.setattr(
        "app.gui.sections.chart_of_accounts.AccountDialog", _FakeDialog
    )

    chart = ChartOfAccountsItem()
    detail, _ = _detail(chart)
    _button(detail, "new_account_button").click()

    assert opened == [(None, None)]


def test_edit_account_updates_and_reloads(qtbot, initialized_db, monkeypatch):
    opened: list[int | None] = []

    class _FakeDialog:
        def __init__(self, parent=None, account_id=None):
            opened.append(account_id)
            self._account_id = account_id

        def exec(self):
            return QDialog.DialogCode.Accepted

        def account_data(self):
            # Preserve the account's current parent so the edit stays a
            # valid non-root account.
            parent_id = next(
                row.parent_id
                for row in fetch_account_rows()
                if row.id == self._account_id
            )
            return AccountData(
                name="Cash on Hand",
                side=AccountSide.DEBIT,
                parent_id=parent_id,
            )

    monkeypatch.setattr(
        "app.gui.sections.chart_of_accounts.AccountDialog", _FakeDialog
    )

    cash_id = _account_id("Cash")
    chart = ChartOfAccountsItem()
    _, tree = _detail(chart)
    chart._edit_account(cash_id)

    # The dialog opened on the row's account, and saving rewrote it.
    assert opened == [cash_id]
    assert "Cash on Hand" in _names(tree)
    assert "Cash" not in _names(tree)


def _item(tree: QTreeWidget, name: str) -> QTreeWidgetItem:
    """The tree item whose account column reads *name*."""

    def walk(item: QTreeWidgetItem) -> QTreeWidgetItem | None:
        if item.text(0) == name:
            return item
        for index in range(item.childCount()):
            i = item.child(index)
            assert i
            found = walk(i)
            if found is not None:
                return found
        return None

    for index in range(tree.topLevelItemCount()):
        t = tree.topLevelItem(index)
        assert t
        found = walk(t)
        if found is not None:
            return found
    raise AssertionError(f"no account named {name!r}")


def _action(menu: QMenu, name: str):
    """The menu action with the given object name."""
    for action in menu.actions():
        if action.objectName() == name:
            return action
    raise AssertionError(f"no action named {name!r}")


def test_context_menu_delete_disabled_for_used_account(
    qtbot, initialized_db
):
    """Current Assets still branches, so its Delete action is disabled."""
    chart = ChartOfAccountsItem()
    _, tree = _detail(chart)

    menu = chart._build_context_menu(tree, _item(tree, "Current Assets"))  # pyright: ignore[reportArgumentType]

    assert not _action(menu, "delete_account_action").isEnabled()
    # The other actions stay available.
    assert _action(menu, "properties_action").isEnabled()
    assert _action(menu, "view_statement_action").isEnabled()


def test_context_menu_delete_enabled_for_unused_account(
    qtbot, initialized_db
):
    create_account(
        AccountData(
            name="Petty Cash",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    chart = ChartOfAccountsItem()
    _, tree = _detail(chart)

    menu = chart._build_context_menu(tree, _item(tree, "Petty Cash"))  # pyright: ignore[reportArgumentType]

    assert _action(menu, "delete_account_action").isEnabled()


def test_context_menu_new_sub_account_uses_clicked_account(
    qtbot, initialized_db, monkeypatch
):
    """New sub-account... pre-fills the clicked account as parent and side."""
    opened: list[tuple[int | None, AccountSide | None]] = []

    class _FakeDialog:
        def __init__(
            self,
            parent=None,
            account_id=None,
            default_parent_id=None,
            default_side=None,
        ):
            opened.append((default_parent_id, default_side))

        def exec(self):
            return QDialog.DialogCode.Accepted

        def account_data(self):
            return AccountData(
                name="Petty Cash",
                side=AccountSide.DEBIT,
                parent_id=opened[-1][0],
            )

    monkeypatch.setattr(
        "app.gui.sections.chart_of_accounts.AccountDialog", _FakeDialog
    )

    chart = ChartOfAccountsItem()
    _, tree = _detail(chart)
    current_assets_id = _account_id("Current Assets")

    menu = chart._build_context_menu(tree, _item(tree, "Current Assets"))  # pyright: ignore[reportArgumentType]
    _action(menu, "new_sub_account_action").trigger()

    assert opened == [(current_assets_id, AccountSide.DEBIT)]
    created = _item(tree, "Petty Cash")
    parent = created.parent()
    assert parent is not None
    assert parent.text(0) == "Current Assets"


def test_delete_account_removes_unused(qtbot, initialized_db, monkeypatch):
    petty_id = create_account(
        AccountData(
            name="Petty Cash",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )

    class _FakeMessageBox:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(*args):
            return QMessageBox.StandardButton.Yes

        @staticmethod
        def warning(*args):
            raise AssertionError("no warning expected on a successful delete")

    monkeypatch.setattr(
        "app.gui.sections.chart_of_accounts.QMessageBox", _FakeMessageBox
    )

    chart = ChartOfAccountsItem()
    _, tree = _detail(chart)
    assert "Petty Cash" in _names(tree)

    chart._delete_account(petty_id, "Petty Cash")

    assert "Petty Cash" not in _names(tree)


def test_delete_account_refuses_used_account(qtbot, initialized_db, monkeypatch):
    shown: list = []

    class _FakeMessageBox:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(*args):
            return QMessageBox.StandardButton.Yes

        @staticmethod
        def warning(*args):
            shown.append(args)

    monkeypatch.setattr(
        "app.gui.sections.chart_of_accounts.QMessageBox", _FakeMessageBox
    )

    # Current Assets still holds sub-accounts, so deleting it is refused.
    current_assets_id = _account_id("Current Assets")
    chart = ChartOfAccountsItem()
    _, tree = _detail(chart)
    chart._delete_account(current_assets_id, "Current Assets")

    assert shown, "the refusal should be reported"
    assert "Current Assets" in _names(tree)


def test_delete_account_cancel_keeps_account(qtbot, initialized_db, monkeypatch):
    petty_id = create_account(
        AccountData(
            name="Petty Cash",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )

    class _FakeMessageBox:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(*args):
            return QMessageBox.StandardButton.No

        @staticmethod
        def warning(*args):
            raise AssertionError("no warning expected on cancel")

    monkeypatch.setattr(
        "app.gui.sections.chart_of_accounts.QMessageBox", _FakeMessageBox
    )

    chart = ChartOfAccountsItem()
    _, tree = _detail(chart)
    chart._delete_account(petty_id, "Petty Cash")

    assert "Petty Cash" in _names(tree)


def test_account_dialog_cash_round_trips(qtbot, initialized_db):
    """The Cash checkbox feeds the data and is reflected back on edit."""
    dialog = AccountDialog()
    qtbot.addWidget(dialog)

    dialog.name_edit.setText("Checking")
    dialog.cash_check.setChecked(True)
    assert dialog.account_data().is_cash is True

    account_id = create_account(
        AccountData(
            name="Checking",
            side=AccountSide.DEBIT,
            is_cash=True,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    editor = AccountDialog(account_id=account_id)
    qtbot.addWidget(editor)

    assert editor.cash_check.isChecked()
    assert editor.account_data().is_cash is True

    plain_id = create_account(
        AccountData(
            name="Inventory",
            side=AccountSide.DEBIT,
            account_class=AccountClass.CURRENT_ASSET,
        )
    )
    plain = AccountDialog(account_id=plain_id)
    qtbot.addWidget(plain)
    assert not plain.cash_check.isChecked()
