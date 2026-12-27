from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QPlainTextEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.core import database as database_module
from app.core.fetch import fetch_contact
from app.core.modify.contacts import ContactData
from app.core.types import ContactKind
from app.gui.windows.ui_state import UiStateMixin

# Minimum width of the form's fields, so they start out roomy rather
# than hugging their (short) content.
_FIELD_MIN_WIDTH = 300


class ContactDialog(UiStateMixin, QDialog):
    """Form for creating or editing a contact in the address book.

    With no contact_id the form starts empty and accepting creates a
    new contact; given a contact_id it loads that contact and edits it.
    The name is the only required field; the OK button stays disabled
    until one is typed. contact_data() returns the form's contents as
    plain values, with blank optional fields as None. The window's
    geometry persists in the document's settings, like the main window's
    and the split dialog's.
    """

    def __init__(
        self, parent: QWidget | None = None, contact_id: int | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(
            self.tr("Edit Contact")
            if contact_id is not None
            else self.tr("New Contact")
        )

        self.name_edit = QLineEdit()
        self.kind_combo = QComboBox()
        self.kind_combo.addItem(self.tr("Client"), ContactKind.CLIENT)
        self.kind_combo.addItem(self.tr("Vendor"), ContactKind.VENDOR)
        self.kind_combo.addItem(self.tr("Both"), ContactKind.BOTH)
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

        # Make the fields roomy and let them grow with the dialog: each
        # field has a minimum width and an expanding horizontal policy,
        # so widening the window widens the fields too.
        for widget in (
            self.name_edit,
            self.email_edit,
            self.website_edit,
            self.main_phone_edit,
            self.mobile_phone_edit,
            self.address_line_1_edit,
            self.address_line_2_edit,
            self.city_edit,
            self.region_edit,
            self.postal_code_edit,
            self.country_edit,
            self.notes_edit,
        ):
            widget.setMinimumWidth(_FIELD_MIN_WIDTH)
            policy = widget.sizePolicy()
            policy.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
            widget.setSizePolicy(policy)
        kind_policy = self.kind_combo.sizePolicy()
        kind_policy.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
        self.kind_combo.setSizePolicy(kind_policy)

        form = QFormLayout()
        # Let the field column absorb extra width when the dialog grows.
        form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
        )
        form.addRow(self.tr("Name"), self.name_edit)
        form.addRow(self.tr("Kind"), self.kind_combo)
        form.addRow(self.tr("Email"), self.email_edit)
        form.addRow(self.tr("Website"), self.website_edit)
        form.addRow(self.tr("Main phone"), self.main_phone_edit)
        form.addRow(self.tr("Mobile phone"), self.mobile_phone_edit)
        form.addRow(self.tr("Address"), self.address_line_1_edit)
        form.addRow("", self.address_line_2_edit)
        form.addRow(self.tr("City"), self.city_edit)
        form.addRow(self.tr("Region"), self.region_edit)
        form.addRow(self.tr("Postal code"), self.postal_code_edit)
        form.addRow(self.tr("Country"), self.country_edit)
        form.addRow(self.tr("Notes"), self.notes_edit)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.buttons)

        if contact_id is not None:
            contact = fetch_contact(contact_id)
            if contact is not None:
                self._populate(contact)

        # The name is required: OK stays disabled until one is typed.
        self.name_edit.textChanged.connect(self._update_ok_enabled)
        self._update_ok_enabled()

        # Lock the height to the content's natural size so the dialog can
        # only be resized by width; the width stays free (floored by the
        # fields' minimum width, with no ceiling).
        self.setFixedHeight(self.sizeHint().height())

        # Saving is wired to the finished signal, which fires on every
        # exit path: accept(), reject(), and window close alike.
        self.finished.connect(self._save_ui_state)
        self._restore_ui_state()

    def _persist_enabled(self) -> bool:
        """The dialog persists while any database is open.

        Unlike the main window, the dialog has no document path of its
        own — it is always opened over the active document — so an open
        database is the signal to persist against. The check goes
        through the database module itself, not the dialog-level name,
        so it reflects the real database state.
        """
        return database_module.default_database() is not None

    def _update_ok_enabled(self) -> None:
        """Enable OK only while the name field holds something."""
        ok_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setEnabled(bool(self.name_edit.text().strip()))

    def _populate(self, contact: ContactData) -> None:
        """Fill the form from an existing contact."""
        self.name_edit.setText(contact.name)
        self._set_kind(contact.kind)
        self.email_edit.setText(contact.email or "")
        self.website_edit.setText(contact.website or "")
        self.main_phone_edit.setText(contact.main_phone or "")
        self.mobile_phone_edit.setText(contact.mobile_phone or "")
        self.address_line_1_edit.setText(contact.address_line_1 or "")
        self.address_line_2_edit.setText(contact.address_line_2 or "")
        self.city_edit.setText(contact.city or "")
        self.region_edit.setText(contact.region or "")
        self.postal_code_edit.setText(contact.postal_code or "")
        self.country_edit.setText(contact.country or "")
        self.notes_edit.setPlainText(contact.notes or "")

    def _set_kind(self, kind: ContactKind) -> None:
        """Select the kind combo entry carrying *kind*."""
        for index in range(self.kind_combo.count()):
            if self.kind_combo.itemData(index) == kind:
                self.kind_combo.setCurrentIndex(index)
                return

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