"""The Reports view: report templates and report generation.

The detail view lists the document's report templates, offers an in-app
editor for their Typst source, and generates a PDF from the selected
template and the report's data. Built-in templates can be reset to their
factory source; user-created templates can be renamed, edited, or deleted.
"""

from __future__ import annotations

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QCheckBox,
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
from app.core.mutate import (
    create_report_template,
    delete_report_template,
    reset_report_template,
    update_report_template,
)
from app.core.reports.render import RenderError, render_report
from app.core.reports.trial_balance import collect_trial_balance
from app.util import qdate_to_date
from app.views.report_preview import ReportPreview
from app.views.source_item import SourceItem
from app.windows.report_template_dialog import ReportTemplateDialog


class ReportsItem(SourceItem):
    """The Reports view.

    Lists the document's report templates. New Template opens the editor
    for a new template, Edit opens it on the selected template, Reset
    restores a built-in template's factory source, and Delete removes a
    user-created template. Generate compiles the selected template with
    the trial balance data as of the chosen date, optionally leaving out
    unbalanced transactions, and shows the resulting PDF in the preview.
    """

    def __init__(self) -> None:
        super().__init__("Reports", QStyle.StandardPixmap.SP_FileDialogDetailedView)
        # Widgets built by the last detail() call; the action handlers
        # read and reload them in place.
        self._list: QListWidget | None = None
        self._preview: ReportPreview | None = None
        self._as_of_edit: QDateEdit | None = None
        self._exclude_unbalanced_check: QCheckBox | None = None
        self._edit_button: QPushButton | None = None
        self._reset_button: QPushButton | None = None
        self._delete_button: QPushButton | None = None
        self._generate_button: QPushButton | None = None
        # Ids of the built-in templates currently listed.
        self._built_in_ids: set[int] = set()
        # The most recently generated PDF, kept for callers and tests.
        self._last_pdf: bytes | None = None

    def detail(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)

        template_list = QListWidget()
        self._list = template_list
        layout.addWidget(template_list, 1)

        new_button = QPushButton("New Template...")
        edit_button = QPushButton("Edit...")
        reset_button = QPushButton("Reset")
        delete_button = QPushButton("Delete...")
        self._edit_button = edit_button
        self._reset_button = reset_button
        self._delete_button = delete_button
        button_row = QHBoxLayout()
        button_row.addWidget(new_button)
        button_row.addStretch()
        button_row.addWidget(edit_button)
        button_row.addWidget(reset_button)
        button_row.addWidget(delete_button)
        layout.addLayout(button_row)

        as_of_edit = QDateEdit()
        as_of_edit.setCalendarPopup(True)
        as_of_edit.setDisplayFormat("yyyy-MM-dd")
        as_of_edit.setDate(QDate.currentDate())
        self._as_of_edit = as_of_edit
        exclude_check = QCheckBox("Exclude unbalanced transactions")
        self._exclude_unbalanced_check = exclude_check
        generate_button = QPushButton("Generate...")
        self._generate_button = generate_button
        generate_row = QHBoxLayout()
        generate_row.addWidget(QLabel("As of:"))
        generate_row.addWidget(as_of_edit)
        generate_row.addWidget(exclude_check)
        generate_row.addStretch()
        generate_row.addWidget(generate_button)
        layout.addLayout(generate_row)

        preview = ReportPreview()
        self._preview = preview
        layout.addWidget(preview, 2)

        new_button.clicked.connect(self._new_template)
        edit_button.clicked.connect(self._edit_selected)
        reset_button.clicked.connect(self._reset_selected)
        delete_button.clicked.connect(self._delete_selected)
        generate_button.clicked.connect(self._generate_selected)
        template_list.currentRowChanged.connect(
            lambda _row: self._update_actions_enabled()
        )

        self._reload_templates()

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

    def _new_template(self) -> None:
        """Open the editor for a new template; saving adds it to the list."""
        dialog = ReportTemplateDialog(self._list)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            template_id = create_report_template(dialog.template_data())
        except ValueError as exc:
            QMessageBox.warning(self._list, "New Report Template", str(exc))
            return
        self._reload_templates(select_id=template_id)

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
            QMessageBox.warning(self._list, "Edit Report Template", str(exc))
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
            QMessageBox.warning(self._list, "Reset Report Template", str(exc))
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
            QMessageBox.warning(self._list, "Delete Report Template", str(exc))
            return
        self._reload_templates()

    def _generate_selected(self) -> None:
        template_id = self._selected_template_id()
        if template_id is not None:
            self._generate_report(template_id)

    def _generate_report(self, template_id: int) -> None:
        """Compile the selected template with trial balance data.

        The as-of date and the unbalanced-transaction option come from the
        detail view's controls. A Typst compile error is reported to the
        user; a successful PDF is shown in the preview.
        """
        template = fetch_report_template(template_id)
        if template is None:
            return
        as_of = (
            qdate_to_date(self._as_of_edit.date())
            if self._as_of_edit is not None
            else qdate_to_date(QDate.currentDate())
        )
        exclude_unbalanced = (
            self._exclude_unbalanced_check.isChecked()
            if self._exclude_unbalanced_check is not None
            else False
        )
        with session_scope() as session:
            data = collect_trial_balance(
                session, as_of, exclude_unbalanced=exclude_unbalanced
            )
        try:
            pdf = render_report(template.source, data)
        except RenderError as exc:
            QMessageBox.warning(self._list, "Generate Report", str(exc))
            return
        self._last_pdf = pdf
        if self._preview is not None:
            self._preview.set_pdf(pdf)
