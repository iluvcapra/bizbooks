from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import NamedTuple

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import func, select

from app.core.database import session_scope
from app.core.schema import Account, Entry
from app.core.types import Cents
from app.source_item import SourceItem


class EntryRow(NamedTuple):
    """One entry as plain display values, safe outside a session."""

    date: date
    name: str | None
    memo: str | None
    amount: Decimal
    balance: Decimal  # running balance as of this entry, over full history


def _to_date(qdate: QDate) -> date:
    """Convert a QDate to a datetime.date.

    Built from components because this PySide6 build's QDate.toPython()
    is untyped (returns object) and toPyDate() does not exist.
    """
    return date(qdate.year(), qdate.month(), qdate.day())


def _fetch_accounts() -> list[tuple[int, str]]:
    """All accounts in chart order (depth-first), indented by depth."""
    with session_scope() as session:
        rows = session.execute(
            select(Account.id, Account.name, Account.parent_id)
        ).all()

    by_parent: dict[int | None, list[tuple[int, str, int | None]]] = {}
    for account_id, name, parent_id in rows:
        by_parent.setdefault(parent_id, []).append((account_id, name, parent_id))

    ordered: list[tuple[int, str]] = []

    def walk(parent_id: int | None, depth: int) -> None:
        siblings = sorted(by_parent.get(parent_id, []), key=lambda item: item[1])
        for account_id, name, _ in siblings:
            ordered.append((account_id, "  " * depth + name))
            walk(account_id, depth + 1)

    walk(None, 0)
    return ordered


def _fetch_entries(
    account_id: int,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[EntryRow]:
    """Entries for one account within the date range, oldest first.

    The running balance is computed in SQL with a window function over
    the account's full history; the date range then brackets which of
    those rows are visible. Each row therefore carries the balance as of
    its own date, including entries hidden by the filter.
    """
    windowed = (
        select(
            Entry.id,
            Entry.date,
            Entry.name,
            Entry.memo,
            Entry.amount,
            func.sum(Entry.amount)
            .over(order_by=[Entry.date, Entry.id])
            .cast(Cents())
            .label("running_balance"),
        )
        .where(Entry.account_id == account_id)
        .subquery()
    )
    query = select(
        windowed.c.date,
        windowed.c.name,
        windowed.c.memo,
        windowed.c.amount,
        windowed.c.running_balance,
    )
    if start_date is not None:
        query = query.where(windowed.c.date >= start_date)
    if end_date is not None:
        query = query.where(windowed.c.date <= end_date)
    with session_scope() as session:
        rows = session.execute(
            query.order_by(windowed.c.date, windowed.c.id)
        ).all()
    return [
        EntryRow(date=d, name=n, memo=m, amount=a, balance=b)
        for d, n, m, a, b in rows
    ]


class EntryTable(QTableWidget):
    """Sortable table of account entries.

    Sorting is manual rather than built-in so the Balance column can
    track date order: it appears only while the table is sorted by date
    ascending. Balances come precomputed from a SQL window function over
    the account's full history, so entries hidden by a date filter still
    count.
    """

    COL_DATE = 0
    COL_NAME = 1
    COL_MEMO = 2
    COL_AMOUNT = 3
    COL_BALANCE = 4

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setColumnCount(5)
        self.setHorizontalHeaderLabels(
            ["Date", "Name", "Memo", "Amount", "Balance"]
        )
        self.setSortingEnabled(False)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)

        header = self.horizontalHeader()
        for column in (self.COL_DATE, self.COL_AMOUNT, self.COL_BALANCE):
            header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        for column in (self.COL_NAME, self.COL_MEMO):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        header.sectionClicked.connect(self._on_section_clicked)
        self._header = header

        self._rows: list[EntryRow] = []
        self._sort_column = self.COL_DATE
        self._sort_ascending = True
        header.setSortIndicatorShown(True)
        header.setSortIndicator(self._sort_column, Qt.SortOrder.AscendingOrder)

    def load_entries(self, rows: Sequence[EntryRow]) -> None:
        self._rows = list(rows)
        self._repaint()

    def _on_section_clicked(self, column: int) -> None:
        if column == self.COL_BALANCE:
            return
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

    def _sort_key(self, row: EntryRow) -> date | Decimal | str:
        if self._sort_column == self.COL_DATE:
            return row.date
        if self._sort_column == self.COL_AMOUNT:
            return row.amount
        if self._sort_column == self.COL_NAME:
            return (row.name or "").casefold()
        return (row.memo or "").casefold()

    def _repaint(self) -> None:
        rows = sorted(self._rows, key=self._sort_key, reverse=not self._sort_ascending)
        show_totals = self._sort_column == self.COL_DATE and self._sort_ascending
        self.verticalHeader().setVisible(False)
        self.setColumnHidden(self.COL_BALANCE, not show_totals)
        self.setRowCount(len(rows))
        for i, row in enumerate(rows):
            self.setItem(i, self.COL_DATE, QTableWidgetItem(row.date.isoformat()))
            self.setItem(i, self.COL_NAME, QTableWidgetItem(row.name or ""))
            self.setItem(i, self.COL_MEMO, QTableWidgetItem(row.memo or ""))
            self.setItem(i, self.COL_AMOUNT, self._money_item(row.amount))
            if show_totals:
                self.setItem(i, self.COL_BALANCE, self._money_item(row.balance))

    @staticmethod
    def _money_item(amount: Decimal) -> QTableWidgetItem:
        item = QTableWidgetItem(f"{amount:,.2f}")
        item.setData(
            Qt.ItemDataRole.TextAlignmentRole, int(Qt.AlignmentFlag.AlignRight)
        )
        return item


class StatementsSourceItem(SourceItem):
    def __init__(self) -> None:
        super().__init__("Statements", QStyle.StandardPixmap.SP_DirIcon)
        # Account to preselect in the next detail view, if requested.
        self._pending_account_id: int | None = None

    def request_account(self, account_id: int) -> None:
        """Ask the next detail view to preselect this account."""
        self._pending_account_id = account_id

    def detail(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)

        selector_row = QHBoxLayout()
        selector_row.addWidget(QLabel("Account:"))
        account_combo = QComboBox()
        selector_row.addWidget(account_combo, 1)
        layout.addLayout(selector_row)

        filter_row = QHBoxLayout()
        range_button = QPushButton("Range")
        range_menu = QMenu(range_button)
        range_button.setMenu(range_menu)
        filter_row.addWidget(range_button)
        filter_row.addWidget(QLabel("From:"))
        start_edit = QDateEdit()
        start_edit.setCalendarPopup(True)
        start_edit.setDisplayFormat("yyyy-MM-dd")
        filter_row.addWidget(start_edit)
        start_check = QCheckBox()
        filter_row.addWidget(start_check)
        filter_row.addStretch(1)
        filter_row.addWidget(QLabel("To:"))
        end_edit = QDateEdit()
        end_edit.setCalendarPopup(True)
        end_edit.setDisplayFormat("yyyy-MM-dd")
        filter_row.addWidget(end_edit)
        end_check = QCheckBox()
        filter_row.addWidget(end_check)
        layout.addLayout(filter_row)

        table = EntryTable()
        layout.addWidget(table, 1)

        accounts = _fetch_accounts()
        for account_id, display_name in accounts:
            account_combo.addItem(display_name, account_id)

        def reload_entries() -> None:
            index = account_combo.currentIndex()
            if index < 0:
                return
            account_id = int(account_combo.itemData(index))
            start = (
                _to_date(start_edit.date()) if start_check.isChecked() else None
            )
            end = _to_date(end_edit.date()) if end_check.isChecked() else None
            table.load_entries(_fetch_entries(account_id, start, end))

        def on_start_date_changed(_value: QDate) -> None:
            if start_check.isChecked():
                reload_entries()

        def on_end_date_changed(_value: QDate) -> None:
            if end_check.isChecked():
                reload_entries()

        def apply_range(start: QDate | None, end: QDate | None) -> None:
            """Set both date fields and activate the filters in one reload."""
            start_edit.blockSignals(True)
            end_edit.blockSignals(True)
            start_check.blockSignals(True)
            end_check.blockSignals(True)
            if start:
                start_edit.setDate(start)
                start_check.setChecked(True)
            else:
                start_check.setChecked(False)

            if end:
                end_edit.setDate(end)
                end_check.setChecked(True)
            else:
                end_check.setChecked(False)
                
            start_edit.blockSignals(False)
            end_edit.blockSignals(False)
            start_check.blockSignals(False)
            end_check.blockSignals(False)
            reload_entries()

        # Default filter: this month to date, active.
        today = QDate.currentDate()
        first_of_month = QDate(today.year(), today.month(), 1)
        last_of_month = first_of_month.addMonths(1).addDays(-1)
        start_edit.setDate(first_of_month)
        end_edit.setDate(today)
        start_check.setChecked(True)
        end_check.setChecked(True)

        range_menu.addAction(
            "This Month", lambda: apply_range(first_of_month, last_of_month)
        )
        range_menu.addAction(
            "This Month to Date", lambda: apply_range(first_of_month, today)
        )
        range_menu.addAction("This Year",
            lambda: apply_range(QDate(today.year(), 1, 1), QDate(today.year(), 12, 31))
        )
        range_menu.addAction(
            "This Year to Date",
            lambda: apply_range(QDate(today.year(), 1, 1), today),
        )
        range_menu.addAction("Custom",
            lambda: apply_range(None, None)
        )
        account_combo.currentIndexChanged.connect(reload_entries)
        start_edit.dateChanged.connect(on_start_date_changed)
        end_edit.dateChanged.connect(on_end_date_changed)
        start_check.toggled.connect(reload_entries)
        end_check.toggled.connect(reload_entries)

        pending = self._pending_account_id
        self._pending_account_id = None
        if pending is not None:
            index = account_combo.findData(pending)
            if index >= 0:
                account_combo.setCurrentIndex(index)

        reload_entries()

        return container