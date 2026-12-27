"""Persistence of a table's sort and column widths in the active document.

The mixin saves and restores a QTableWidget subclass's active sort and
column widths, so both survive rebuilding the view and reopening the
document. The state lives in the document's settings, so it follows the
document across sessions. Keys are qualified with the table's class
name, so tables of different classes can persist state side by side.

Mixed in as the first base of a QTableWidget subclass. The mixin holds
the persistence logic only; the host wires its own save and restore
moments, since a table has no natural commit of its own.
"""

from __future__ import annotations

from typing import cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTableWidget

from app.core.database import default_database
from app.core.settings import get_setting, set_setting

# Settings key suffixes written by the mixin, appended to the table's
# class name (see TableStateMixin._state_key). Sort stores the sort
# indicator's column and order; column widths stores one width per
# column under "widths", indexed by column number.
_KEY_SORT = "sort"
_KEY_COLUMN_WIDTHS = "column_widths"


class TableStateMixin:
    """Save and restore a table's active sort and column widths.

    Mixed in as the first base of a QTableWidget subclass; the host is
    a table at runtime, so the table API is reached through a cast,
    mirroring the other mixins. Persistence is tied to an open database
    (a table has no document path of its own); override
    ``_persist_enabled`` to change that.

    Settings keys are qualified with the table's class name, or with
    ``_state_namespace`` when the host sets one — several views sharing
    a table class each pick their own namespace so their state stays
    separate.

    The host wires both ends, in this order:

    - Call ``_restore_table_state()`` once the table is set up, before
      wiring the sort save — a table's fresh initial sort indicator
      would otherwise clobber the saved one.
    - Connect the header's ``sortIndicatorChanged`` signal to
      ``_save_sort``; its arguments match the signal, and every sort
      change is a discrete event saved immediately. Tables that sort
      their rows themselves override ``_restore_sort`` to apply the
      saved sort to their own rows.
    - Save widths at moments when they're settled. A table with
      user-resizable columns wires the header's sectionResized signal
      and saves when one of those columns changes; the other columns
      may resize programmatically — a repaint, a mode change — so
      their changes don't save.
    """

    # Settings keys are qualified with this namespace when set; the
    # None default falls back to the table's class name. Hosts sharing
    # a table class across views set it per table (see _state_key).
    _state_identifier: str | None = None

    def _state_key(self, suffix: str) -> str:
        """Settings key for *suffix*, qualified by namespace or class name.

        Qualifying keeps tables' saved state separate: normally by the
        table's class name, or by ``_state_namespace`` when a host sets
        one. A renamed qualifier starts fresh: its previously saved keys
        are orphaned.
        """
        qualifier = self._state_identifier or type(self).__name__
        return f"{qualifier}.{suffix}"

    def _persist_enabled(self) -> bool:
        """Whether this table persists its state to a document.

        A table has no document path of its own, so persistence is tied
        to an open database.
        """
        return default_database() is not None

    def _save_sort(self, column: int, order: Qt.SortOrder) -> None:
        """Save the sort indicated by *column* and *order*.

        Intended to be wired to the header's sortIndicatorChanged
        signal, whose arguments match this signature. A no-op when
        persistence is disabled.
        """
        if not self._persist_enabled():
            return
        set_setting(
            self._state_key(_KEY_SORT),
            {"column": column, "order": order.value},
        )

    def _save_column_widths(self) -> None:
        """Save every column's current width, indexed by column number.

        Call at moments when widths are settled; a no-op when
        persistence is disabled.
        """
        if not self._persist_enabled():
            return
        # The mixin is mixed into a QTableWidget, so self is a table at
        # runtime; the cast lets the type checker see that here.
        table = cast(QTableWidget, self)
        widths = [
            table.columnWidth(column) for column in range(table.columnCount())
        ]
        set_setting(self._state_key(_KEY_COLUMN_WIDTHS), {"widths": widths})

    def _restore_sort(self, column: int, order: Qt.SortOrder) -> None:
        """Apply the sort *column*/*order* to the table.

        The default sorts via sortByColumn, which sorts the items even
        when the table's native sorting is off. Tables that sort their
        rows themselves should override this to apply the sort to their
        own rows.
        """
        table = cast(QTableWidget, self)
        table.sortByColumn(column, order)

    def _restore_column_widths(self) -> None:
        """Apply the persisted widths, if any.

        Widths are applied to the columns they were saved for; a table
        whose columns have changed since the save ignores the extra
        ones.
        """
        value = get_setting(self._state_key(_KEY_COLUMN_WIDTHS))
        if value is None:
            return
        widths = value["widths"]
        table = cast(QTableWidget, self)
        for column, width in enumerate(widths):
            if column < table.columnCount():
                table.setColumnWidth(column, width)

    def _restore_table_state(self) -> None:
        """Apply the persisted sort and column widths.

        Call once the table is set up and before wiring the sort save.
        A no-op when persistence is disabled.
        """
        if not self._persist_enabled():
            return
        value = get_setting(self._state_key(_KEY_SORT))
        if value is not None:
            self._restore_sort(value["column"], Qt.SortOrder(value["order"]))
        self._restore_column_widths()