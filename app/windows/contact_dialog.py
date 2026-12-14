from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.core.mutate import ContactData
from app.core.types import ContactKind


class ContactDialog(QDialog):
    """Form for creating a contact in the address book.

    The name is the only required field; the OK button stays disabled
    until one is typed. contact_data() returns the form's contents as
    plain values, with blank optional fields as None.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("New Contact")

        self.name_edit = QLineEdit()
        self.kind_combo = QComboBox()
        self.kind_combo.addItem("Client", ContactKind.CLIENT)
        self.kind_combo.addItem("Vendor", ContactKind.VENDOR)
        self.kind_combo.addItem("Both", ContactKind.BOTH)
        self.email_edit = QLineEdit()
        self.website_edit = QLineEdit()
        self.main_phone_edit = QLineEdit()
        self.mobile_phone_edit = QLineEdit()
        self.address_line_1_edit = QLineEdit()
        self.address_line_2_edit = QLineEdit()
        self.city_edit = QLineEdit()
        self.region_edit = QLineEdit()
        self.postal_code_edit = QLineEdit()
        self.country_edit = QLineEdit()
        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setFixedHeight(72)

        form = QFormLayout()
        form.addRow("Name", self.name_edit)
        form.addRow("Kind", self.kind_combo)
        form.addRow("Email", self.email_edit)
        form.addRow("Website", self.website_edit)
        form.addRow("Main phone", self.main_phone_edit)
        form.addRow("Mobile phone", self.mobile_phone_edit)
        form.addRow("Address", self.address_line_1_edit)
        form.addRow("", self.address_line_2_edit)
        form.addRow("City", self.city_edit)
        form.addRow("Region", self.region_edit)
        form.addRow("Postal code", self.postal_code_edit)
        form.addRow("Country", self.country_edit)
        form.addRow("Notes", self.notes_edit)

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

    def contact_data(self) -> ContactData:
        """The form's contents as plain values; blank fields become None."""

        def text(widget: QLineEdit) -> str | None:
            value = widget.text().strip()
            return value or None

        notes = self.notes_edit.toPlainText().strip()
        return ContactData(
            name=self.name_edit.text().strip(),
            kind=self.kind_combo.currentData(),
            email=text(self.email_edit),
            website=text(self.website_edit),
            main_phone=text(self.main_phone_edit),
            mobile_phone=text(self.mobile_phone_edit),
            address_line_1=text(self.address_line_1_edit),
            address_line_2=text(self.address_line_2_edit),
            city=text(self.city_edit),
            region=text(self.region_edit),
            postal_code=text(self.postal_code_edit),
            country=text(self.country_edit),
            notes=notes or None,
        )