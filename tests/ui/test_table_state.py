#pyright: reportOptionalMemberAccess=false
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTableWidget, QTableWidgetItem

from app.core.database import initialize
from app.core.settings import get_setting
from app.gui.views.table_state import TableStateMixin

# Settings keys TableStateMixin writes for SortTable, qualified by the
# table's class name.
_SORT_KEY = "SortTable.sort"
_WIDTHS_KEY = "SortTable.column_widths"


class SortTable(TableStateMixin, QTableWidget):
    """A small sortable table exercising the mixin.

    Wires the mixin the documented way: restore the saved state once
    the table is set up, then save every later sort change.
    """

    def __init__(self, rows: list[tuple[str, str]], parent=None) -> None:
        super().__init__(parent)
        self.setSortingEnabled(True)
        self.setRowCount(len(rows))
        self.setColumnCount(2)
        self.setHorizontalHeaderLabels(["A", "B"])
        for i, (a, b) in enumerate(rows):
            self.setItem(i, 0, QTableWidgetItem(a))
            self.setItem(i, 1, QTableWidgetItem(b))
        self._restore_table_state()
        self.horizontalHeader().sortIndicatorChanged.connect(self._save_sort)


def test_sort_persists_and_restores(qtbot, tmp_path):
    initialize(tmp_path / "test.books")
    rows = [("b", "2"), ("a", "1"), ("c", "3")]

    first = SortTable(rows)
    qtbot.addWidget(first)
    # Sort by column B descending; the indicator change is saved.
    first.sortByColumn(1, Qt.SortOrder.DescendingOrder)

    assert get_setting(_SORT_KEY) == {"column": 1, "order": 1}

    # A fresh table restores the sort: rows come back ordered by B
    # descending, not in their original order.
    second = SortTable(rows)
    qtbot.addWidget(second)
    assert [second.item(i, 1).text() for i in range(3)] == ["3", "2", "1"]


def test_column_widths_persist_and_restore(qtbot, tmp_path):
    initialize(tmp_path / "test.books")
    rows = [("a", "1")]

    first = SortTable(rows)
    qtbot.addWidget(first)
    first.setColumnWidth(0, 137)
    first._save_column_widths()

    saved = get_setting(_WIDTHS_KEY)
    assert saved is not None
    assert saved["widths"][0] == 137
    assert len(saved["widths"]) == 2

    second = SortTable(rows)
    qtbot.addWidget(second)
    assert second.columnWidth(0) == 137


def test_without_database_persistence_is_skipped(qtbot):
    # No initialize(): persistence is disabled, so saving and restoring
    # must not raise or touch a database.
    table = SortTable([("a", "1")])
    qtbot.addWidget(table)
    table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
    table._save_column_widths()
    table._restore_table_state()