from __future__ import annotations

from datetime import date
from typing import Any, NamedTuple

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDateEdit,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QWidget,
)

from app.util import qdate_to_date


class DateFilterSettings(NamedTuple):
    """The date filter's state, worth restoring on the next rebuild."""

    start: QDate
    end: QDate
    start_active: bool
    end_active: bool


def date_filter_to_json(settings: DateFilterSettings) -> dict[str, Any]:
    """Convert the filter's settings to their JSON-storable form.

    Dates are stored as ISO strings (``yyyy-MM-dd``), the form QDate
    round-trips through JSON without losing precision.
    """
    return {
        "start": settings.start.toString(Qt.DateFormat.ISODate),
        "end": settings.end.toString(Qt.DateFormat.ISODate),
        "start_active": settings.start_active,
        "end_active": settings.end_active,
    }


def date_filter_from_json(value: dict[str, Any]) -> DateFilterSettings:
    """Rebuild the filter's settings from their JSON-storable form."""
    return DateFilterSettings(
        start=QDate.fromString(value["start"], Qt.DateFormat.ISODate),
        end=QDate.fromString(value["end"], Qt.DateFormat.ISODate),
        start_active=bool(value["start_active"]),
        end_active=bool(value["end_active"]),
    )


class DateFilter(QWidget):
    """A date range filter: a Range menu plus From/To date edits.

    Each date edit carries a checkbox activating it; an inactive edit
    is ignored by ``start_date()`` / ``end_date()``. The Range menu
    applies common presets in one step. The host connects
    ``filter_changed`` — emitted whenever a control changes — to reload
    its data, and reads ``settings()`` / ``restore()`` to persist the
    controls across rebuilds and sessions.
    """

    filter_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.range_button = QPushButton(self.tr("Range"))
        self.range_button.setObjectName("range_button")
        range_menu = QMenu(self.range_button)
        self.range_button.setMenu(range_menu)
        layout.addWidget(self.range_button)
        layout.addWidget(QLabel(self.tr("From:")))
        self.start_edit = QDateEdit()
        self.start_edit.setCalendarPopup(True)
        self.start_edit.setDisplayFormat("yyyy-MM-dd")
        layout.addWidget(self.start_edit)
        self.start_check = QCheckBox()
        layout.addWidget(self.start_check)
        layout.addStretch(1)
        layout.addWidget(QLabel(self.tr("To:")))
        self.end_edit = QDateEdit()
        self.end_edit.setCalendarPopup(True)
        self.end_edit.setDisplayFormat("yyyy-MM-dd")
        layout.addWidget(self.end_edit)
        self.end_check = QCheckBox()
        layout.addWidget(self.end_check)

        today = QDate.currentDate()
        first_of_month = QDate(today.year(), today.month(), 1)
        last_of_month = first_of_month.addMonths(1).addDays(-1)
        all_entries_action = range_menu.addAction(
            self.tr("All Entries"), lambda: self.apply_range(None, None)
        )
        all_entries_action.setObjectName("all_entries_action")
        this_month_action = range_menu.addAction(
            self.tr("This Month"),
            lambda: self.apply_range(first_of_month, last_of_month),
        )
        this_month_action.setObjectName("this_month_action")
        this_month_to_date_action = range_menu.addAction(
            self.tr("This Month to Date"),
            lambda: self.apply_range(first_of_month, today),
        )
        this_month_to_date_action.setObjectName("this_month_to_date_action")
        this_year_action = range_menu.addAction(
            self.tr("This Year"),
            lambda: self.apply_range(
                QDate(today.year(), 1, 1), QDate(today.year(), 12, 31)
            ),
        )
        this_year_action.setObjectName("this_year_action")
        this_year_to_date_action = range_menu.addAction(
            self.tr("This Year to Date"),
            lambda: self.apply_range(QDate(today.year(), 1, 1), today),
        )
        this_year_to_date_action.setObjectName("this_year_to_date_action")
        custom_range_action = range_menu.addAction(
            self.tr("Custom"), lambda: self.apply_range(None, None)
        )
        custom_range_action.setObjectName("custom_range_action")

        self.start_edit.dateChanged.connect(self._on_control_changed)
        self.end_edit.dateChanged.connect(self._on_control_changed)
        self.start_check.toggled.connect(self._on_control_changed)
        self.end_check.toggled.connect(self._on_control_changed)

    def _on_control_changed(self, _value: object) -> None:
        self.filter_changed.emit()

    def start_date(self) -> date | None:
        """The active start bound, or None while the filter is inactive."""
        if self.start_check.isChecked():
            return qdate_to_date(self.start_edit.date())
        return None

    def end_date(self) -> date | None:
        """The active end bound, or None while the filter is inactive."""
        if self.end_check.isChecked():
            return qdate_to_date(self.end_edit.date())
        return None

    def settings(self) -> DateFilterSettings:
        """The controls' current state, for persistence."""
        return DateFilterSettings(
            start=self.start_edit.date(),
            end=self.end_edit.date(),
            start_active=self.start_check.isChecked(),
            end_active=self.end_check.isChecked(),
        )

    def restore(self, settings: DateFilterSettings) -> None:
        """Apply persisted settings without emitting filter_changed.

        The host reloads its data explicitly after restoring.
        """
        self.start_edit.blockSignals(True)
        self.end_edit.blockSignals(True)
        self.start_check.blockSignals(True)
        self.end_check.blockSignals(True)
        self.start_edit.setDate(settings.start)
        self.end_edit.setDate(settings.end)
        self.start_check.setChecked(settings.start_active)
        self.end_check.setChecked(settings.end_active)
        self.start_edit.blockSignals(False)
        self.end_edit.blockSignals(False)
        self.start_check.blockSignals(False)
        self.end_check.blockSignals(False)

    def apply_range(self, start: QDate | None, end: QDate | None) -> None:
        """Set both date fields and activate the filters in one step.

        Signals stay blocked while the controls move, so the host
        reloads once, via the single filter_changed emitted at the end.
        """
        self.start_edit.blockSignals(True)
        self.end_edit.blockSignals(True)
        self.start_check.blockSignals(True)
        self.end_check.blockSignals(True)
        if start:
            self.start_edit.setDate(start)
            self.start_check.setChecked(True)
        else:
            self.start_check.setChecked(False)

        if end:
            self.end_edit.setDate(end)
            self.end_check.setChecked(True)
        else:
            self.end_check.setChecked(False)

        self.start_edit.blockSignals(False)
        self.end_edit.blockSignals(False)
        self.start_check.blockSignals(False)
        self.end_check.blockSignals(False)
        self.filter_changed.emit()