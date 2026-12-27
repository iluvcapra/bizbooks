from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, QPoint, Qt
from PySide6.QtGui import QColor, QResizeEvent
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QMenu,
    QMessageBox,
    QPushButton,
    QStyle,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.fetch import (
    fetch_account,
    fetch_account_rows,
    fetch_deletable_account_ids,
)
from app.core.modify.accounts import (
    create_account,
    delete_account,
    update_account,
)
from app.core.types import AccountSide
from app.errors import describe_error
from app.gui.views.source_item import SourceItem
from app.gui.windows.account_dialog import AccountDialog
from app.i18n import format_placeholders

# Marker glyph and color shown per account side.
_SIDE_MARKERS: dict[AccountSide, tuple[str, QColor]] = {
    AccountSide.DEBIT: ("D", QColor("green")),
    AccountSide.CREDIT: ("C", QColor("red")),
}


class ChartOfAccountsTree(QTreeWidget):
    """Tree view with a narrow debit/credit marker column and a Balance
    column capped at 20% of the view width."""

    _MAX_BALANCE_FRACTION = 0.2
    _SIDE_COLUMN = 1
    _BALANCE_COLUMN = 2

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        header = self.header()
        # The last section stretches to fill the viewport by default,
        # which would always blow past the 20% cap.
        header.setStretchLastSection(False)
        # Let the Account column absorb leftover width instead.
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        # Keep the debit/credit marker column narrow and fixed. The width
        # is applied on first layout; resizeSection before that is ignored.
        header.setSectionResizeMode(self._SIDE_COLUMN, QHeaderView.ResizeMode.Fixed)
        fm = self.fontMetrics()
        marker_width = max(
            fm.horizontalAdvance(marker) for marker, _ in _SIDE_MARKERS.values()
        )
        self._side_width = max(marker_width + 14, 24)
        header.sectionResized.connect(lambda *_: self._enforce_column_layout())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._enforce_column_layout()

    def _enforce_column_layout(self) -> None:
        header = self.header()
        if header.sectionSize(self._SIDE_COLUMN) != self._side_width:
            header.blockSignals(True)
            header.resizeSection(self._SIDE_COLUMN, self._side_width)
            header.blockSignals(False)

        max_width = int(self.viewport().width() * self._MAX_BALANCE_FRACTION)
        if max_width > 0 and header.sectionSize(self._BALANCE_COLUMN) > max_width:
            # Block signals so the resize below can't re-trigger this clamp.
            header.blockSignals(True)
            header.resizeSection(self._BALANCE_COLUMN, max_width)
            header.blockSignals(False)


class ChartOfAccountsItem(SourceItem):
    """The Chart of Accounts view: the account hierarchy with balances.

    The tree shows every account with its debit/credit marker and
    balance. The New Account button opens a dialog that creates an
    account — pre-filling the selected tree account as its parent and
    side; the context menu creates a sub-account under the clicked
    account, edits one ("Properties..."), opens its statement ("View
    statement"), or deletes an unused one.
    """

    def __init__(self) -> None:
        super().__init__(QStyle.StandardPixmap.SP_FileIcon)
        # Set by the host window to route "View statement" requests.
        self.on_view_statement: Callable[[int], None] | None = None
        # The tree built by the last detail() call; the create, edit, and
        # delete handlers reload it in place after a database change.
        self._tree: ChartOfAccountsTree

    @property
    def name(self) -> str:
        return QCoreApplication.translate("sources", "Chart of Accounts")

    def detail(self) -> QWidget:
        """Build the Chart of Accounts detail view.

        A tree of the account hierarchy from the database, a context menu
        for per-account actions, and a button to create new accounts.
        """
        # Initialize the tree widget which will display the accounts.
        tree = ChartOfAccountsTree()
        # Set the labels for the columns in the tree view.
        # The second column is for the debit/credit marker and has no header text.
        tree.setHeaderLabels(
            [
                QCoreApplication.translate("ChartOfAccountsItem", "Account"),
                "",
                QCoreApplication.translate("ChartOfAccountsItem", "Balance"),
            ]
        )
        self._tree = tree

        # Populate the tree from the database.
        self._reload()

        # Configure the tree to show a custom context menu on right-click.
        tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        # Connect the signal for when a context menu is requested to the handler method.
        tree.customContextMenuRequested.connect(
            lambda pos: self._show_context_menu(tree, pos)
        )

        # Double-clicking an account opens its statement, matching the
        # "View statement" context-menu action.
        tree.itemDoubleClicked.connect(self._on_item_double_clicked)

        # Create a main container widget to hold the tree and the button.
        container = QWidget()
        # Use a vertical layout for the container.
        layout = QVBoxLayout(container)

        # Add the tree view to the main layout.
        layout.addWidget(tree)

        # Create a button for adding new accounts.
        new_account_button = QPushButton(
            QCoreApplication.translate("ChartOfAccountsItem", "New Account...")
        )
        new_account_button.setObjectName("new_account_button")
        # Connect the button's click signal to the create handler.
        new_account_button.clicked.connect(self._new_account)

        # Create a horizontal layout for the button row.
        button_row = QHBoxLayout()
        # Add a stretch to push the button to the right side of the layout.
        button_row.addStretch()
        # Add the "New Account" button to the button row.
        button_row.addWidget(new_account_button)

        # Add the button row to the main vertical layout.
        layout.addLayout(button_row)

        # Return the fully configured container widget.
        return container

    def _reload(self) -> None:
        """Rebuild the tree from the database, expanded."""
        self._tree.clear()
        self._populate_tree(self._tree)
        self._tree.expandAll()

    def _new_account(self) -> None:
        """Open the dialog to create an account; saving adds it to the tree.

        When an account is selected in the tree, it pre-populates the
        dialog's Parent and Side fields, so the new account lands under
        it on the same side.
        """
        self._create_account(self._selected_account_id())

    def _create_account(self, parent_id: int | None) -> None:
        """Open the create dialog, pre-filling Parent and Side from parent_id."""
        default_side: AccountSide | None = None
        if parent_id is not None:
            account = fetch_account(parent_id)
            if account is not None:
                default_side = account.side
        dialog = AccountDialog(
            self._tree,
            default_parent_id=parent_id,
            default_side=default_side,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            create_account(dialog.account_data())
        except ValueError as exc:
            QMessageBox.warning(
                self._tree,
                QCoreApplication.translate("ChartOfAccountsItem", "New Account"),
                describe_error(exc),
            )
            return
        self._reload()

    def _selected_account_id(self) -> int | None:
        """The account selected in the tree, or None when nothing is."""
        item = self._tree.currentItem()
        if item is None:
            return None
        account_id = item.data(0, Qt.ItemDataRole.UserRole)
        return account_id if isinstance(account_id, int) else None

    def _edit_account(self, account_id: int) -> None:
        """Open the dialog on an existing account; saving rewrites it."""
        dialog = AccountDialog(self._tree, account_id=account_id)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            update_account(account_id, dialog.account_data())
        except ValueError as exc:
            QMessageBox.warning(
                self._tree,
                QCoreApplication.translate("ChartOfAccountsItem", "Properties"),
                describe_error(exc),
            )
            return
        self._reload()

    def _delete_account(self, account_id: int, name: str) -> None:
        """Delete an unused account after confirming.

        The context menu disables this for accounts still in use; the
        refusal guard in delete_account remains as a safety net.
        """
        answer = QMessageBox.question(
            self._tree,
            QCoreApplication.translate("ChartOfAccountsItem", "Delete Account"),
            format_placeholders(
                QCoreApplication.translate(
                    "ChartOfAccountsItem",
                    "Delete account %1?\n\n"
                    "Accounts holding entries or sub-accounts cannot be deleted.",
                ),
                repr(name),
            ),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_account(account_id)
        except ValueError as exc:
            QMessageBox.warning(
                self._tree,
                QCoreApplication.translate("ChartOfAccountsItem", "Delete Account"),
                describe_error(exc),
            )
            return
        self._reload()

    def _on_item_double_clicked(
        self, item: QTreeWidgetItem, _column: int
    ) -> None:
        """Treat a double-click on an account row as "View statement"."""
        account_id = int(item.data(0, Qt.ItemDataRole.UserRole))
        self._request_statement(account_id)

    def _show_context_menu(self, tree: ChartOfAccountsTree, pos: QPoint) -> None:
        """Show the per-account context menu at a viewport position."""
        item = tree.itemAt(pos)
        if item is None:
            return
        menu = self._build_context_menu(tree, item)
        menu.exec(tree.viewport().mapToGlobal(pos))

    def _build_context_menu(
        self, tree: ChartOfAccountsTree, item: QTreeWidgetItem
    ) -> QMenu:
        """The per-account context menu.

        Delete is disabled for accounts still in use — those holding
        sub-accounts or entries — since delete_account would refuse
        them anyway.
        """
        # QTreeWidgetItem.data needs (column, role) in this PySide6 build.
        account_id = int(item.data(0, Qt.ItemDataRole.UserRole))
        name = item.text(0)

        menu = QMenu(tree)
        new_sub_account_action = menu.addAction(
            QCoreApplication.translate("ChartOfAccountsItem", "New sub-account...")
        )
        new_sub_account_action.setObjectName("new_sub_account_action")
        properties_action = menu.addAction(
            QCoreApplication.translate("ChartOfAccountsItem", "Properties...")
        )
        properties_action.setObjectName("properties_action")
        statement_action = menu.addAction(
            QCoreApplication.translate("ChartOfAccountsItem", "View statement")
        )
        statement_action.setObjectName("view_statement_action")
        menu.addSeparator()
        delete_action = menu.addAction(
            QCoreApplication.translate("ChartOfAccountsItem", "Delete...")
        )
        delete_action.setObjectName("delete_account_action")
        delete_action.setEnabled(account_id in fetch_deletable_account_ids())
        new_sub_account_action.triggered.connect(
            lambda: self._create_account(account_id)
        )
        properties_action.triggered.connect(
            lambda: self._edit_account(account_id)
        )
        statement_action.triggered.connect(
            lambda: self._request_statement(account_id)
        )
        delete_action.triggered.connect(
            lambda: self._delete_account(account_id, name)
        )
        return menu

    def _request_statement(self, account_id: int) -> None:
        """Hand a statement request to the host window, if one is listening."""
        if self.on_view_statement is not None:
            self.on_view_statement(account_id)

    def _make_row(
        self, name: str, side: AccountSide, balance_text: str
    ) -> QTreeWidgetItem:
        marker, color = _SIDE_MARKERS[side]
        item = QTreeWidgetItem([name, marker, balance_text])
        item.setData(
            ChartOfAccountsTree._SIDE_COLUMN,
            Qt.ItemDataRole.TextAlignmentRole,
            int(Qt.AlignmentFlag.AlignCenter),
        )
        item.setData(
            ChartOfAccountsTree._SIDE_COLUMN, Qt.ItemDataRole.ForegroundRole, color
        )
        item.setData(
            ChartOfAccountsTree._BALANCE_COLUMN,
            Qt.ItemDataRole.TextAlignmentRole,
            int(Qt.AlignmentFlag.AlignRight),
        )
        return item

    def _populate_tree(self, tree: QTreeWidget) -> None:
        # Rows arrive depth-first from the CTE, so each account's parent
        # item is always built before the account itself.
        items: dict[int, QTreeWidgetItem] = {}
        for row in fetch_account_rows():
            # Each account shows only its own balance; sub-account
            # balances are deliberately not rolled into parents.
            assert row.balance is not None, "fetch_account_rows populates balance"
            item = self._make_row(row.name, row.side, f"{row.balance:,.2f}")
            item.setData(0, Qt.ItemDataRole.UserRole, row.id)
            # Surface the full colon-delimited path as a hover tooltip,
            # on every column so the whole row responds.
            for column in range(tree.columnCount()):
                item.setToolTip(column, row.full_name)
            if row.parent_id is None:
                tree.addTopLevelItem(item)
            else:
                items[row.parent_id].addChild(item)
            items[row.id] = item