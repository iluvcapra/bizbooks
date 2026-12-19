from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.database import default_database
from app.core.fetch import ContactRow, fetch_contacts
from app.core.modify.contacts import (
    create_contact,
    update_contact,
)
from app.core.types import ContactKind
from app.ingest.vcf import import_vcf
from app.views.source_item import SourceItem
from app.windows.contact_dialog import ContactDialog

# Table columns.
_COL_NAME = 0
_COL_KIND = 1
_COL_EMAIL = 2
_COL_MAIN_PHONE = 3
_COL_MOBILE_PHONE = 4
_COL_CITY = 5
_COL_REGION = 6
_COLUMN_COUNT = 7

# Default width of the phone columns: wider than Qt's 100px default so
# full numbers fit without dragging. The name column stretches to absorb
# the leftover width, so the wider phones keep it from dominating.
_PHONE_COLUMN_WIDTH = 140

# The kind filter combo's entries: a label and the kind it selects.
# The first entry clears the filter.
_KIND_FILTERS: list[tuple[str, ContactKind | None]] = [
    ("All kinds", None),
    ("Clients", ContactKind.CLIENT),
    ("Vendors", ContactKind.VENDOR),
    ("Both", ContactKind.BOTH),
]

# How each kind is spelled in the table's Kind column.
_KIND_LABELS = {
    ContactKind.CLIENT: "Client",
    ContactKind.VENDOR: "Vendor",
    ContactKind.BOTH: "Both",
}


class ContactsItem(SourceItem):
    """The Contacts view: an address book of clients and vendors.

    A search box and a kind filter narrow the list; the table shows
    each contact's name, kind, email, phones, and city. The New
    Contact button opens a dialog that creates a contact, double-clicking
    a row opens the same dialog to edit it, and the Import button loads
    contacts from a vCard file.
    """

    def __init__(self) -> None:
        super().__init__("Contacts", QStyle.StandardPixmap.SP_FileDialogListView)

    def detail(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)

        search_edit = QLineEdit()
        search_edit.setPlaceholderText("Search contacts...")
        search_edit.setClearButtonEnabled(True)

        kind_combo = QComboBox()
        for label, kind in _KIND_FILTERS:
            kind_combo.addItem(label, kind)

        filter_row = QHBoxLayout()
        filter_row.addWidget(search_edit, 1)
        filter_row.addWidget(kind_combo)
        layout.addLayout(filter_row)

        table = QTableWidget(0, _COLUMN_COUNT)
        table.setHorizontalHeaderLabels(
            ["Name", "Kind", "Email", "Main phone", "Mobile phone", "City", "Region"]
        )
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(_COL_NAME, QHeaderView.ResizeMode.Stretch)
        for column in (_COL_MAIN_PHONE, _COL_MOBILE_PHONE):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
            table.setColumnWidth(column, _PHONE_COLUMN_WIDTH)
        layout.addWidget(table, 1)

        def reload_contacts() -> None:
            search = search_edit.text().strip() or None
            kind = kind_combo.currentData()
            contacts = fetch_contacts(search=search, kind=kind)
            table.setRowCount(len(contacts))
            for row, contact in enumerate(contacts):
                self._fill_row(table, row, contact)

        def new_contact() -> None:
            dialog = ContactDialog(container)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                create_contact(dialog.contact_data())
                reload_contacts()

        def edit_contact(contact_id: int) -> None:
            """Open the dialog on an existing contact; saving rewrites it."""
            dialog = ContactDialog(container, contact_id=contact_id)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                update_contact(contact_id, dialog.contact_data())
                reload_contacts()

        def on_row_double_clicked(row: int, _column: int) -> None:
            """Treat a double-click on a contact row as 'edit this contact'."""
            item = table.item(row, _COL_NAME)
            if item is None:
                return
            contact_id = item.data(Qt.ItemDataRole.UserRole)
            if not isinstance(contact_id, int):
                return
            edit_contact(contact_id)

        def run_import() -> None:
            """Import contacts from a vCard file."""
            path, _ = QFileDialog.getOpenFileName(
                container,
                "Import contacts",
                "",
                "vCard files (*.vcf);;All files (*)",
            )
            if not path:
                return
            db = default_database()
            if db is None:
                QMessageBox.warning(container, "Import", "No database is open.")
                return
            try:
                result = import_vcf(path, db)
            except (OSError, ValueError) as exc:
                QMessageBox.critical(container, "Import", f"Import failed:\n{exc}")
                return
            reload_contacts()
            message = (
                f"Imported {result.imported}"
                f" contact{'' if result.imported == 1 else 's'}"
            )
            if result.matched:
                message += (
                    f", matched {result.matched}"
                    f" duplicate{'' if result.matched == 1 else 's'}"
                )
            QMessageBox.information(container, "Import", message + ".")

        new_button = QPushButton("New Contact...")
        new_button.clicked.connect(new_contact)
        import_button = QPushButton("Import...")
        import_button.clicked.connect(run_import)
        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(import_button)
        button_row.addWidget(new_button)
        layout.addLayout(button_row)

        search_edit.textChanged.connect(lambda _text: reload_contacts())
        kind_combo.currentIndexChanged.connect(lambda _index: reload_contacts())
        table.cellDoubleClicked.connect(on_row_double_clicked)

        reload_contacts()

        return container

    def _fill_row(self, table: QTableWidget, row: int, contact: ContactRow) -> None:
        """Write one contact into the table's *row*."""
        values = [
            contact.name,
            _KIND_LABELS[contact.kind],
            contact.email or "",
            contact.main_phone or "",
            contact.mobile_phone or "",
            contact.city or "",
            contact.region or "",
        ]
        for column, value in enumerate(values):
            table.setItem(row, column, QTableWidgetItem(value))
        # Carry the contact id on the name cell so a double-click can
        # open the row for editing.
        table.item(row, _COL_NAME).setData(Qt.ItemDataRole.UserRole, contact.id)  # pyright: ignore[reportOptionalMemberAccess]