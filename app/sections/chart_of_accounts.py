from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import NamedTuple

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QResizeEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QMenu,
    QPushButton,
    QStyle,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import String, cast, column, func, literal, select, table

from app.core.database import session_scope
from app.core.schema import Account
from app.core.types import AccountSide
from app.source_item import SourceItem
from app.util import show_wip_dialog


class AccountRow(NamedTuple):
    """One account plus its entry-derived balance, as fetched for display."""

    id: int
    name: str
    side: AccountSide
    parent_id: int | None
    balance: Decimal


def _fetch_account_rows() -> list[AccountRow]:
    """All accounts with their current balances, in depth-first order.

    The hierarchy traversal lives in a recursive CTE: every row carries a
    zero-padded path of its ancestor ids, and ordering by that path
    yields depth-first order with each parent ahead of its children.
    Balances come from the SQL-side Account.balance hybrid (the sum of
    each account's own entries).
    """
    padded_id = func.substr(literal("0000000000") + cast(Account.id, String), -10)
    base = (
        select(
            Account.id,
            Account.name,
            Account.side,
            Account.parent_id,
            Account.balance,
            padded_id.label("sort_path"),
        )
        .where(Account.parent_id.is_(None))
    )
    # The recursive branch references the CTE through a plain table — a
    # bare name in the SQL text. A second CTE object with the same name
    # would collide at compile time.
    tree_ref = table(
        "tree",
        column("id"),
        column("name"),
        column("side"),
        column("parent_id"),
        column("balance"),
        column("sort_path", String),
    )
    recursive = (
        select(
            Account.id,
            Account.name,
            Account.side,
            Account.parent_id,
            Account.balance,
            (tree_ref.c.sort_path + "." + padded_id).label("sort_path"),
        )
        .join_from(Account, tree_ref, Account.parent_id == tree_ref.c.id)
    )
    account_tree = base.union_all(recursive).cte("tree", recursive=True)
    stmt = select(
        account_tree.c.id,
        account_tree.c.name,
        account_tree.c.side,
        account_tree.c.parent_id,
        account_tree.c.balance,
    ).order_by(account_tree.c.sort_path)
    with session_scope() as session:
        rows = session.execute(stmt).all()
    return [AccountRow(*row) for row in rows]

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
    def __init__(self) -> None:
        super().__init__("Chart of Accounts", QStyle.StandardPixmap.SP_FileIcon)
        # Set by the host window to route "View statement" requests.
        self.on_view_statement: Callable[[int], None] | None = None

    def detail(self) -> QWidget:
        """Creates and returns the main detail widget for the Chart of Accounts.

        This method sets up a tree view to display the chart of accounts,
        populates it with data, and adds a button to create new accounts.
        It also enables a context menu for account-specific actions.
        """
        # Initialize the tree widget which will display the accounts.
        tree = ChartOfAccountsTree()
        # Set the labels for the columns in the tree view.
        # The second column is for the debit/credit marker and has no header text.
        tree.setHeaderLabels(["Account", "", "Balance"])

        # Populate the tree from the database.
        self._populate_tree(tree)

        # Ensure all top-level items in the tree are expanded by default.
        tree.expandAll()

        # Configure the tree to show a custom context menu on right-click.
        tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        # Connect the signal for when a context menu is requested to the handler method.
        tree.customContextMenuRequested.connect(
            lambda pos: self._show_context_menu(tree, pos)
        )

        # Create a main container widget to hold the tree and the button.
        container = QWidget()
        # Use a vertical layout for the container.
        layout = QVBoxLayout(container)

        # Add the tree view to the main layout.
        layout.addWidget(tree)

        # Create a button for adding new accounts.
        new_account_button = QPushButton("New Account...")
        # Connect the button's click signal to show a "work in progress" dialog.
        new_account_button.clicked.connect(
            lambda: show_wip_dialog(container, "New Account")
        )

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

        
    def _show_context_menu(self, tree: ChartOfAccountsTree, pos: QPoint) -> None:
        """Show the per-account context menu at a viewport position."""
        item = tree.itemAt(pos)
        if item is None:
            return
        # QTreeWidgetItem.data needs (column, role) in this PySide6 build.
        account_id = int(item.data(0, Qt.ItemDataRole.UserRole))

        menu = QMenu(tree)
        properties_action = menu.addAction("Properties...")
        statement_action = menu.addAction("View statement")
        menu.addSeparator()
        delete_action = menu.addAction("Delete...")
        properties_action.triggered.connect(
            lambda: show_wip_dialog(tree, "Properties")
        )
        statement_action.triggered.connect(
            lambda: self._request_statement(account_id)
        )
        delete_action.triggered.connect(
            lambda: show_wip_dialog(tree, "Delete")
        )
        menu.exec(tree.viewport().mapToGlobal(pos))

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
        for row in _fetch_account_rows():
            # Each account shows only its own balance; sub-account
            # balances are deliberately not rolled into parents.
            item = self._make_row(row.name, row.side, f"{row.balance:,.2f}")
            item.setData(0, Qt.ItemDataRole.UserRole, row.id)
            if row.parent_id is None:
                tree.addTopLevelItem(item)
            else:
                items[row.parent_id].addChild(item)
            items[row.id] = item