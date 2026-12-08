from __future__ import annotations

from decimal import Decimal

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QResizeEvent
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QStyle,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core import Account, AccountSide
from app.sections.sample_accounts import SAMPLE_ACCOUNTS
from app.source_item import SourceItem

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

    def detail(self) -> QWidget:
        tree = ChartOfAccountsTree()
        tree.setHeaderLabels(["Account", "", "Balance"])
        self._populate_tree(tree)
        tree.expandAll()
        tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tree.customContextMenuRequested.connect(
            lambda pos: self._show_context_menu(tree, pos)
        )

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.addWidget(tree)

        new_account_button = QPushButton("New Account...")
        new_account_button.clicked.connect(
            lambda: self._show_wip_dialog(container, "New Account")
        )
        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(new_account_button)
        layout.addLayout(button_row)

        return container

    def _show_context_menu(self, tree: ChartOfAccountsTree, pos: QPoint) -> None:
        """Show the per-account context menu at a viewport position."""
        item = tree.itemAt(pos)
        if item is None:
            return

        menu = QMenu(tree)
        properties_action = menu.addAction("Properties...")
        statement_action = menu.addAction("View statement")
        delete_action = menu.addAction("Delete...")
        properties_action.triggered.connect(
            lambda: self._show_wip_dialog(tree, "Properties")
        )
        statement_action.triggered.connect(
            lambda: self._show_wip_dialog(tree, "View statement")
        )
        delete_action.triggered.connect(
            lambda: self._show_wip_dialog(tree, "Delete")
        )
        menu.exec(tree.viewport().mapToGlobal(pos))

    def _show_wip_dialog(self, parent: QWidget, title: str) -> None:
        # Built from QDialog rather than QMessageBox because QMessageBox
        # window titles don't round-trip in this PySide6 build.
        dialog = QDialog(parent)
        dialog.setWindowTitle(title)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("This feature is a work in progress."))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(dialog.accept)
        layout.addWidget(buttons)
        dialog.exec()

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
        for entry in SAMPLE_ACCOUNTS:
            top_item, _ = self._add_entry(entry)
            tree.addTopLevelItem(top_item)

    def _add_entry(self, entry: Account) -> tuple[QTreeWidgetItem, Decimal]:
        """Build the item for one account; return it with its balance total."""
        balance_col = ChartOfAccountsTree._BALANCE_COLUMN
        if entry.children:
            item = self._make_row(entry.name, entry.side, "")
            total = Decimal(0)
            for child in entry.children:
                child_item, child_total = self._add_entry(child)
                item.addChild(child_item)
                total += child_total
            item.setText(balance_col, f"{total:,.2f}")
            return item, total
        item = self._make_row(entry.name, entry.side, f"{entry.balance:,.2f}")
        return item, entry.balance