from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QMenu,
    QPushButton,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.fetch import (
    DaybookRow,
    fetch_accounts,
    fetch_unbalanced_transactions,
)
from app.core.mutate import add_balancing_entry
from app.source_item import SourceItem
from app.util import (
    GRIDLINE_COLOR,
    STATUS_COLUMN_WIDTH,
    AttachmentMixin,
    StatusToggleMixin,
    money_item,
    status_item,
)
from app.windows.new_split_dialog import NewSplitDialog


class DaybookTable(StatusToggleMixin, AttachmentMixin, QTableWidget):
    """Table of entries belonging to transactions that are not yet balanced.

    Each entry occupies two rows: the main row carries the date, name,
    memo, and amount; the row beneath shows the entry's account name
    spanning the name and memo columns. Sorting is manual so the two
    rows of an entry always move together.
    """

    COL_DATE = 0
    COL_REF = 1
    COL_NAME = 2
    COL_MEMO = 3
    COL_ATTACHMENT = 4
    COL_STATUS = 5
    COL_AMOUNT = 6

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setColumnCount(7)
        self.setHorizontalHeaderLabels(
            ["Date", "Ref", "Name", "Memo", "📎", "C", "Amount"]
        )
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # Native gridlines are off: Qt cannot recolor them or limit them
        # to vertical lines, so paintEvent draws light separators itself.
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.verticalHeader().setVisible(False)

        header = self.horizontalHeader()
        for column in (self.COL_DATE, self.COL_ATTACHMENT, self.COL_AMOUNT):
            header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        for column in (self.COL_NAME, self.COL_MEMO):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        # Ref is fixed and tracks the Date column's width.
        header.setSectionResizeMode(self.COL_REF, QHeaderView.ResizeMode.Fixed)
        # Status is a narrow fixed column.
        header.setSectionResizeMode(self.COL_STATUS, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(self.COL_STATUS, STATUS_COLUMN_WIDTH)
        header.sectionResized.connect(self._sync_ref_width)
        header.sectionClicked.connect(self._on_section_clicked)
        self._header = header

        self._rows: list[DaybookRow] = []
        self._sort_column = self.COL_DATE
        self._sort_ascending = True
        header.setSortIndicatorShown(True)
        header.setSortIndicator(self._sort_column, Qt.SortOrder.AscendingOrder)

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)
        self.cellClicked.connect(self._on_cell_clicked)
        self.cellClicked.connect(self._on_attachment_cell_clicked)

    def load_entries(self, rows: Sequence[DaybookRow]) -> None:
        self._rows = list(rows)
        self._refresh_attachment_ids()
        self._repaint()

    def selected_entries(self) -> list[DaybookRow]:
        """The entries whose main row is currently selected, in display order."""
        entries: list[DaybookRow] = []
        seen: set[int] = set()
        for item in self.selectedItems():
            entry = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(entry, DaybookRow) and id(entry) not in seen:
                seen.add(id(entry))
                entries.append(entry)
        return entries

    def _on_section_clicked(self, column: int) -> None:
        if column == self._sort_column:
            self._sort_ascending = not self._sort_ascending
        else:
            self._sort_column = column
            self._sort_ascending = True
        order = (
            Qt.SortOrder.AscendingOrder
            if self._sort_ascending
            else Qt.SortOrder.DescendingOrder
        )
        self._header.setSortIndicator(column, order)
        self._repaint()

    def _show_context_menu(self, pos: QPoint) -> None:
        """Show the per-entry context menu at a viewport position."""
        entry = self._entry_at(pos)
        if entry is None:
            return
        menu = self._context_menu_for(entry)
        menu.exec(self.viewport().mapToGlobal(pos))

    def _entry_at(self, pos: QPoint) -> DaybookRow | None:
        """The entry under a viewport position, or None if there is none."""
        row = self.rowAt(pos.y())
        if row < 0:
            return None
        # An entry spans two rows; its tag lives on the main row.
        main = row - row % 2
        item = self.item(main, self.COL_DATE)
        if item is None:
            return None
        entry = item.data(Qt.ItemDataRole.UserRole)
        return entry if isinstance(entry, DaybookRow) else None

    def _context_menu_for(self, entry: DaybookRow) -> QMenu:
        """Build the context menu offered for one daybook entry."""
        menu = QMenu(self)
        balance_menu = menu.addMenu("Balance With")
        for account_id, display_name in fetch_accounts():
            action = balance_menu.addAction(display_name)
            action.setData(account_id)
            action.triggered.connect(
                lambda checked=False, ent=entry, aid=account_id:
                self._balance_transaction_with(ent, aid)
            )
        menu.addSeparator()
        self._add_attachment_action(menu, entry.transaction_id)
        return menu

    def _balance_transaction_with(
        self, entry: DaybookRow, account_id: int
    ) -> None:
        """Book a balancing entry against *account_id*, then refresh."""
        add_balancing_entry(
            entry.transaction_id,
            account_id,
            name=entry.name,
            source_account_name=entry.account_name,
        )
        self.load_entries(fetch_unbalanced_transactions())

    def _sort_key(self, row: DaybookRow) -> date | Decimal | str:
        if self._sort_column == self.COL_DATE:
            return row.date
        if self._sort_column == self.COL_AMOUNT:
            return row.amount
        if self._sort_column == self.COL_NAME:
            return (row.name or "").casefold()
        if self._sort_column == self.COL_REF:
            return (row.reference or "").casefold()
        if self._sort_column == self.COL_STATUS:
            return row.status
        return (row.memo or "").casefold()

    def _sync_ref_width(self, logical: int, old_size: int, new_size: int) -> None:
        """Keep the Ref column as wide as the Date column."""
        if logical == self.COL_DATE:
            self.setColumnWidth(self.COL_REF, new_size)

    def _repaint(self) -> None:
        rows = sorted(self._rows, key=self._sort_key, reverse=not self._sort_ascending)
        self.setRowCount(len(rows) * 2)
        for i, row in enumerate(rows):
            main = i * 2
            sub = main + 1
            main_items = (
                QTableWidgetItem(row.date.isoformat()),
                QTableWidgetItem(row.reference or ""),
                QTableWidgetItem(row.name or ""),
                QTableWidgetItem(row.memo or ""),
                self._attachment_item(row.transaction_id),
                status_item(row.status, row.fitid),
                money_item(row.amount),
            )
            for column, item in enumerate(main_items):
                # Tag every cell of the main row with its entry so the
                # selection can be mapped back to entries later. The
                # attachment cell instead carries the transaction id so a
                # click on it can open the attachment.
                item.setData(
                    Qt.ItemDataRole.UserRole,
                    row.transaction_id if column == self.COL_ATTACHMENT else row,
                )
                self.setItem(main, column, item)

            account_item = QTableWidgetItem(row.account_name)
            account_item.setFlags(Qt.ItemFlag.NoItemFlags)
            account_item.setToolTip(row.account_full_name)
            account_item.setFont(self._subtle_font())
            account_item.setForeground(
                self.palette().color(QPalette.ColorRole.PlaceholderText)
            )
            self.setItem(sub, self.COL_NAME, account_item)
            self.setSpan(sub, self.COL_NAME, 1, 2)
            # Empty, unselectable cells so a click anywhere on the sub-row
            # — including its empty date, ref, attachment, status, and
            # amount cells — never selects it.
            for column in (
                self.COL_DATE,
                self.COL_REF,
                self.COL_ATTACHMENT,
                self.COL_STATUS,
                self.COL_AMOUNT,
            ):
                placeholder = QTableWidgetItem()
                placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
                self.setItem(sub, column, placeholder)
        self.setColumnWidth(self.COL_REF, self.sizeHintForColumn(self.COL_DATE))

    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw light vertical separators between the columns."""
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setPen(QPen(QColor(GRIDLINE_COLOR)))
        bottom = self.viewport().height()
        for column in range(1, self.columnCount()):
            if self.isColumnHidden(column):
                continue
            x = self.columnViewportPosition(column)
            painter.drawLine(x, 0, x, bottom)

    def _subtle_font(self) -> QFont:
        font = self.font()
        font.setItalic(True)
        return font


class DaybookSourceItem(SourceItem):
    """The Daybook View

    The Daybook displays all entries that are not yet a part of a balanced transaction.

    """

    def __init__(self) -> None:
        super().__init__("Daybook", QStyle.StandardPixmap.SP_FileIcon)

    def detail(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)

        table = DaybookTable()
        layout.addWidget(table)

        post_button = QPushButton("Split...")
        post_button.setEnabled(False)

        def sync_post_button() -> None:
            post_button.setEnabled(bool(table.selectedItems()))

        table.itemSelectionChanged.connect(sync_post_button)

        def open_new_post_dialog() -> None:
            NewSplitDialog(table.selected_entries(), container).exec()

        post_button.clicked.connect(open_new_post_dialog)

        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(post_button)
        layout.addLayout(button_row)

        table.load_entries(fetch_unbalanced_transactions())

        return container