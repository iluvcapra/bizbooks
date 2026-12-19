"""The report template editor dialog.

``ReportTemplateDialog`` edits a report template's name and Typst source.
With no ``template_id`` it starts empty for a new template; given one it
loads that template from the document for editing. The name is the only
required field — the OK button stays disabled until one is typed.
``template_data()`` returns the form's contents as plain values.
"""

from __future__ import annotations

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QPlainTextEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.core.fetch import fetch_report_template
from app.core.modify.report_templates import ReportTemplateData

# Minimum width of the form's fields, so they start out roomy rather
# than hugging their (short) content.
_FIELD_MIN_WIDTH = 300


class ReportTemplateDialog(QDialog):
    """Form for creating or editing a report template.

    The name field is required; the source editor holds the Typst
    template text in a fixed-width font. Editing loads the template's
    current name and source; creating starts with both blank.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        template_id: int | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(
            "Edit Report Template"
            if template_id is not None
            else "New Report Template"
        )

        self.name_edit = QLineEdit()
        self.source_edit = QPlainTextEdit()
        self.source_edit.setFont(
            QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        )
        self.source_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)

        if template_id is not None:
            template = fetch_report_template(template_id)
            if template is not None:
                self.name_edit.setText(template.name)
                self.source_edit.setPlainText(template.source)

        for widget in (self.name_edit, self.source_edit):
            widget.setMinimumWidth(_FIELD_MIN_WIDTH)
            policy = widget.sizePolicy()
            policy.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
            widget.setSizePolicy(policy)

        form = QFormLayout()
        form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
        )
        form.addRow("Name", self.name_edit)
        form.addRow("Typst source", self.source_edit)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.buttons)

        self.name_edit.textChanged.connect(self._update_ok_enabled)
        self._update_ok_enabled()
        self.resize(700, 500)

    def _update_ok_enabled(self) -> None:
        """Enable OK only while the name field holds something."""
        ok_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setEnabled(bool(self.name_edit.text().strip()))

    def template_data(self) -> ReportTemplateData:
        """The form's contents as plain values."""
        return ReportTemplateData(
            name=self.name_edit.text().strip(),
            source=self.source_edit.toPlainText(),
        )
