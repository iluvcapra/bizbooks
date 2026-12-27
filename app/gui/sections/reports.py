"""The Reports view: report templates and report generation.

The detail view lists the document's report templates, offers an in-app
editor for their Typst source, and generates a PDF from the selected
template and the report's data. Built-in templates can be reset to their
factory source; user-created templates can be renamed, edited, or deleted.
"""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QDate, Qt
from PySide6.QtGui import QPageLayout
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from app.core.database import session_scope
from app.core.fetch import fetch_report_template, fetch_report_templates
from app.core.modify.report_templates import (
    delete_report_template,
    reset_report_template,
    update_report_template,
)
from app.errors import describe_error
from app.gui.views.report_preview import ReportPreview, _paint_pdf, pdf_page_size
from app.gui.views.source_item import SourceItem
from app.gui.windows.report_template_dialog import ReportTemplateDialog
from app.reports.registry import report_class
from app.reports.render import RenderError, render_report
from app.reports.report_types import (
    REPORT_TYPE_LABELS,
    collect_report,
    report_type_for_template_name,
)
from app.util import qdate_to_date


def print_pdf(parent: QWidget | None, pdf: bytes) -> bool:
    """Send *pdf* to the OS print dialog and print it.

    Returns True when the document was sent to the printer and False when
    the user cancelled the print dialog.
    """
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    page_size = pdf_page_size(pdf)
    if page_size is not None:
        orientation = (
            QPageLayout.Orientation.Landscape
            if page_size.width() > page_size.height()
            else QPageLayout.Orientation.Portrait
        )
        printer.setPageOrientation(orientation)
    dialog = QPrintDialog(printer, parent)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return False
    return _paint_pdf(printer, pdf)


class ReportsItem(SourceItem):
    """The Reports view.

    Lists the document's report templates. Edit opens the editor on the
    selected template, Reset restores a built-in template's factory
    source, and Delete removes a user-created template. Generate compiles
    the selected template with the chosen report's data — an as-of date
    for the trial balance and balance sheet, or a date range for the
    income statement — optionally leaving out unbalanced transactions,
    and shows the resulting PDF in the preview. Print sends the generated
    PDF to the OS print dialog.
    """

    def __init__(self) -> None:
        super().__init__(QStyle.StandardPixmap.SP_FileDialogDetailedView)
        # Widgets built by the last detail() call; the action handlers
        # read and reload them in place.
        self._list: QListWidget | None = None
        self._preview: ReportPreview | None = None
        self._report_combo: QComboBox | None = None
        self._as_of_label: QLabel | None = None
        self._as_of_edit: QDateEdit | None = None
        self._start_label: QLabel | None = None
        self._start_edit: QDateEdit | None = None
        self._end_label: QLabel | None = None
        self._end_edit: QDateEdit | None = None
        self._exclude_unbalanced_check: QCheckBox | None = None
        self._edit_button: QPushButton | None = None
        self._reset_button: QPushButton | None = None
        self._delete_button: QPushButton | None = None
        self._generate_button: QPushButton | None = None
        self._print_button: QPushButton | None = None
        # Ids of the built-in templates currently listed.
        self._built_in_ids: set[int] = set()
        # The most recently generated PDF, kept for callers and tests.
        self._last_pdf: bytes | None = None

    @property
    def name(self) -> str:
        return QCoreApplication.translate("sources", "Reports")

    def detail(self) -> QWidget:
        container = QWidget()
        # The generate row packs its controls onto a single line, so the
        # container's natural minimum width is large (~680px). QSplitter
        # treats that as a hard floor for the detail pane, which squeezes
        # the sources pane when Reports is selected and locks the splitter
        # handle. An explicit, smaller minimum — comparable to the other
        # views' footprints — keeps the pane resizable; the row compresses
        # at narrower widths, as it already does at the default window size.
        container.setMinimumWidth(440)
        layout = QVBoxLayout(container)

        template_list = QListWidget()
        self._list = template_list
        layout.addWidget(template_list, 1)

        edit_button = QPushButton("Edit...")
        edit_button.setObjectName("edit_template_button")
        reset_button = QPushButton("Reset")
        reset_button.setObjectName("reset_template_button")
        delete_button = QPushButton("Delete...")
        delete_button.setObjectName("delete_template_button")
        self._edit_button = edit_button
        self._reset_button = reset_button
        self._delete_button = delete_button
        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(edit_button)
        button_row.addWidget(reset_button)
        button_row.addWidget(delete_button)
        layout.addLayout(button_row)

        report_combo = QComboBox()
        for report_type, label in REPORT_TYPE_LABELS.items():
            report_combo.addItem(label, report_type)
        self._report_combo = report_combo

        today = QDate.currentDate()
        as_of_label = QLabel("As of:")
        as_of_edit = QDateEdit()
        as_of_edit.setCalendarPopup(True)
        as_of_edit.setDisplayFormat("yyyy-MM-dd")
        as_of_edit.setDate(today)
        self._as_of_label = as_of_label
        self._as_of_edit = as_of_edit

        start_label = QLabel("From:")
        start_edit = QDateEdit()
        start_edit.setCalendarPopup(True)
        start_edit.setDisplayFormat("yyyy-MM-dd")
        start_edit.setDate(QDate(today.year(), 1, 1))
        self._start_label = start_label
        self._start_edit = start_edit

        end_label = QLabel("To:")
        end_edit = QDateEdit()
        end_edit.setCalendarPopup(True)
        end_edit.setDisplayFormat("yyyy-MM-dd")
        end_edit.setDate(today)
        self._end_label = end_label
        self._end_edit = end_edit

        exclude_check = QCheckBox("Exclude unbalanced transactions")
        self._exclude_unbalanced_check = exclude_check
        generate_button = QPushButton("Generate...")
        generate_button.setObjectName("generate_report_button")
        self._generate_button = generate_button
        generate_row = QHBoxLayout()
        generate_row.addWidget(QLabel("Report:"))
        generate_row.addWidget(report_combo)
        generate_row.addWidget(as_of_label)
        generate_row.addWidget(as_of_edit)
        generate_row.addWidget(start_label)
        generate_row.addWidget(start_edit)
        generate_row.addWidget(end_label)
        generate_row.addWidget(end_edit)
        generate_row.addWidget(exclude_check)
        generate_row.addStretch()
        generate_row.addWidget(generate_button)
        layout.addLayout(generate_row)

        preview = ReportPreview()
        self._preview = preview
        layout.addWidget(preview, 2)

        print_button = QPushButton("Print...")
        print_button.setObjectName("print_report_button")
        print_button.setEnabled(False)
        self._print_button = print_button
        print_row = QHBoxLayout()
        print_row.addStretch()
        print_row.addWidget(print_button)
        layout.addLayout(print_row)

        edit_button.clicked.connect(self._edit_selected)
        reset_button.clicked.connect(self._reset_selected)
        delete_button.clicked.connect(self._delete_selected)
        generate_button.clicked.connect(self._generate_selected)
        print_button.clicked.connect(self._print_report)
        report_combo.currentIndexChanged.connect(
            lambda _index: self._update_date_controls()
        )
        template_list.currentRowChanged.connect(self._on_template_selected)

        self._reload_templates()
        self._update_date_controls()

        return container

    def _reload_templates(self, select_id: int | None = None) -> None:
        """Rebuild the template list from the database.

        When *select_id* is given, that template is selected afterwards;
        otherwise the previously selected template stays selected, falling
        back to the first row.
        """
        if self._list is None:
            return
        if select_id is None:
            select_id = self._selected_template_id()
        self._list.blockSignals(True)
        self._list.clear()
        self._built_in_ids = set()
        for row in fetch_report_templates():
            item = QListWidgetItem(row.name)
            item.setData(Qt.ItemDataRole.UserRole, row.id)
            if row.built_in:
                item.setToolTip("Built-in template")
                self._built_in_ids.add(row.id)
            self._list.addItem(item)
        if select_id is not None:
            for index in range(self._list.count()):
                if self._list.item(index).data(Qt.ItemDataRole.UserRole) == select_id:
                    self._list.setCurrentRow(index)
                    break
        elif self._list.count() > 0:
            self._list.setCurrentRow(0)
        self._list.blockSignals(False)
        self._sync_report_type()
        self._update_actions_enabled()

    def _selected_template_id(self) -> int | None:
        """The selected template's id, or None when nothing is selected."""
        if self._list is None:
            return None
        item = self._list.currentItem()
        if item is None:
            return None
        template_id = item.data(Qt.ItemDataRole.UserRole)
        return template_id if isinstance(template_id, int) else None

    def _selected_template_name(self) -> str | None:
        """The selected template's name, or None when nothing is selected."""
        if self._list is None:
            return None
        item = self._list.currentItem()
        return item.text() if item is not None else None

    def _on_template_selected(self, _row: int) -> None:
        """Sync the report type to the selected template and refresh actions."""
        self._sync_report_type()
        self._update_actions_enabled()

    def _sync_report_type(self) -> None:
        """Select the report type inferred from the selected template's name."""
        if self._report_combo is None:
            return
        name = self._selected_template_name()
        if name is not None:
            report_type = report_type_for_template_name(name)
            index = self._report_combo.findData(report_type)
            if index >= 0:
                self._report_combo.blockSignals(True)
                self._report_combo.setCurrentIndex(index)
                self._report_combo.blockSignals(False)
        self._update_date_controls()

    def _update_date_controls(self) -> None:
        """Show the as-of date or the date range for the chosen report type."""
        if self._report_combo is None:
            return
        uses_date_range = report_class(
            self._report_combo.currentData()
        ).uses_date_range
        for widget in (self._as_of_label, self._as_of_edit):
            if widget is not None:
                widget.setVisible(not uses_date_range)
        for widget in (
            self._start_label,
            self._start_edit,
            self._end_label,
            self._end_edit,
        ):
            if widget is not None:
                widget.setVisible(uses_date_range)

    def _update_actions_enabled(self) -> None:
        """Enable template actions only when a template is selected.

        Reset applies only to built-in templates and Delete only to
        user-created ones, mirroring the guards in the mutation layer.
        """
        template_id = self._selected_template_id()
        has_selection = template_id is not None
        is_built_in = template_id in self._built_in_ids if has_selection else False
        if self._edit_button is not None:
            self._edit_button.setEnabled(has_selection)
        if self._reset_button is not None:
            self._reset_button.setEnabled(is_built_in)
        if self._delete_button is not None:
            self._delete_button.setEnabled(has_selection and not is_built_in)
        if self._generate_button is not None:
            self._generate_button.setEnabled(has_selection)
        if self._print_button is not None:
            self._print_button.setEnabled(self._last_pdf is not None)

    def _edit_selected(self) -> None:
        template_id = self._selected_template_id()
        if template_id is not None:
            self._edit_template(template_id)

    def _edit_template(self, template_id: int) -> None:
        """Open the editor on an existing template; saving rewrites it."""
        dialog = ReportTemplateDialog(self._list, template_id=template_id)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            update_report_template(template_id, dialog.template_data())
        except ValueError as exc:
            QMessageBox.warning(
                self._list, "Edit Report Template", describe_error(exc)
            )
            return
        self._reload_templates(select_id=template_id)

    def _reset_selected(self) -> None:
        template_id = self._selected_template_id()
        if template_id is not None:
            self._reset_template(template_id)

    def _reset_template(self, template_id: int) -> None:
        """Restore a built-in template's factory source."""
        try:
            reset_report_template(template_id)
        except ValueError as exc:
            QMessageBox.warning(
                self._list, "Reset Report Template", describe_error(exc)
            )
            return
        self._reload_templates(select_id=template_id)

    def _delete_selected(self) -> None:
        template_id = self._selected_template_id()
        if template_id is not None:
            self._delete_template(template_id, self._selected_template_name() or "")

    def _delete_template(self, template_id: int, name: str) -> None:
        """Delete a user-created template after confirming."""
        answer = QMessageBox.question(
            self._list,
            "Delete Report Template",
            f"Delete report template {name!r}?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_report_template(template_id)
        except ValueError as exc:
            QMessageBox.warning(
                self._list, "Delete Report Template", describe_error(exc)
            )
            return
        self._reload_templates()

    def _generate_selected(self) -> None:
        template_id = self._selected_template_id()
        if template_id is not None:
            self._generate_report(template_id)

    def _generate_report(self, template_id: int) -> None:
        """Compile the selected template with the chosen report's data.

        The report type, date controls, and unbalanced-transaction option
        come from the detail view. A collection or Typst compile error is
        reported to the user; a successful PDF is shown in the preview.
        """
        template = fetch_report_template(template_id)
        if template is None:
            return
        report_type = (
            self._report_combo.currentData()
            if self._report_combo is not None
            else report_type_for_template_name(template.name)
        )
        today = QDate.currentDate()
        as_of = (
            qdate_to_date(self._as_of_edit.date())
            if self._as_of_edit is not None
            else qdate_to_date(today)
        )
        start = (
            qdate_to_date(self._start_edit.date())
            if self._start_edit is not None
            else qdate_to_date(QDate(today.year(), 1, 1))
        )
        end = (
            qdate_to_date(self._end_edit.date())
            if self._end_edit is not None
            else qdate_to_date(today)
        )
        exclude_unbalanced = (
            self._exclude_unbalanced_check.isChecked()
            if self._exclude_unbalanced_check is not None
            else False
        )
        if report_class(report_type).uses_date_range and start > end:
            QMessageBox.warning(
                self._list,
                "Generate Report",
                "The start date must be on or before the end date.",
            )
            return
        try:
            with session_scope() as session:
                data = collect_report(
                    report_type,
                    session,
                    as_of=as_of,
                    start=start,
                    end=end,
                    exclude_unbalanced=exclude_unbalanced,
                )
        except ValueError as exc:
            QMessageBox.warning(
                self._list, "Generate Report", describe_error(exc)
            )
            return
        try:
            pdf = render_report(template.source, data)
        except RenderError as exc:
            QMessageBox.warning(self._list, "Generate Report", str(exc))
            return
        self._last_pdf = pdf
        if self._preview is not None:
            self._preview.set_pdf(pdf)
        if self._print_button is not None:
            self._print_button.setEnabled(True)

    def _print_report(self) -> None:
        """Send the generated PDF to the OS print dialog."""
        if self._last_pdf is None:
            return
        print_pdf(self._list, self._last_pdf)
