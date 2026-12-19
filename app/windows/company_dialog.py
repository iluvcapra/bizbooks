"""The company profile dialog.

``CompanyDialog`` collects the two values every report needs — the
company name and the fiscal year-end. The new-document wizard shows it
to collect them before the document is created (the caller writes them
to the new document's settings); the settings dialog shows it with the
current profile to edit them.
"""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.core.reports.profile import CompanyProfile

# Minimum width of the form's fields, so they start out roomy rather
# than hugging their (short) content.
_FIELD_MIN_WIDTH = 300


class CompanyDialog(QDialog):
    """Form collecting the company profile.

    The new-document wizard shows it with no ``profile`` to collect the
    values from scratch; the settings dialog shows it with the current
    ``profile`` to edit them. The company name is the only required field
    — the OK button stays disabled until one is typed. The fiscal
    year-end is a date edit with a calendar popup, defaulting to the end
    of the current calendar year when no profile is given.
    ``company_profile()`` returns the form's contents as plain values.

    Unlike the account and contact dialogs this one does not persist its
    geometry.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        profile: CompanyProfile | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Company Information"))

        self.name_edit = QLineEdit()
        self.fy_end_edit = QDateEdit()
        self.fy_end_edit.setCalendarPopup(True)
        self.fy_end_edit.setDisplayFormat("yyyy-MM-dd")
        if profile is not None:
            # Editing an existing profile: pre-fill the form with it.
            self.name_edit.setText(profile.name)
            fy = profile.fiscal_year_end
            self.fy_end_edit.setDate(QDate(fy.year, fy.month, fy.day))
        else:
            # Collecting from scratch: default the fiscal year-end to the
            # end of the current calendar year.
            today = QDate.currentDate()
            self.fy_end_edit.setDate(QDate(today.year(), 12, 31))

        # Make the fields roomy and let them grow with the dialog, as the
        # other dialogs do.
        for widget in (self.name_edit, self.fy_end_edit):
            widget.setMinimumWidth(_FIELD_MIN_WIDTH)
            policy = widget.sizePolicy()
            policy.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
            widget.setSizePolicy(policy)

        form = QFormLayout()
        # Let the field column absorb extra width when the dialog grows.
        form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
        )
        form.addRow(self.tr("Company name"), self.name_edit)
        form.addRow(self.tr("Fiscal year-end"), self.fy_end_edit)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.buttons)

        # The name is required: OK stays disabled until one is typed.
        self.name_edit.textChanged.connect(self._update_ok_enabled)
        self._update_ok_enabled()

    def _update_ok_enabled(self) -> None:
        """Enable OK only while the name field holds something."""
        ok_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setEnabled(bool(self.name_edit.text().strip()))

    def company_profile(self) -> CompanyProfile:
        """The form's contents as a CompanyProfile."""
        qdate = self.fy_end_edit.date()
        return CompanyProfile(
            name=self.name_edit.text().strip(),
            fiscal_year_end=date(qdate.year(), qdate.month(), qdate.day()),
        )


def prompt_for_company_profile(
    parent: QWidget | None = None,
) -> CompanyProfile | None:
    """Show the company profile wizard; None if the user cancelled."""
    dialog = CompanyDialog(parent)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return dialog.company_profile()
    return None