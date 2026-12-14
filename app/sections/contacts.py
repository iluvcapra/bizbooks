from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPushButton,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.fetch import ContactRow, fetch_contacts
from app.core.mutate import create_contact
from app.core.types import ContactKind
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
    Contact button opens a dialog that creates a contact.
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

        new_button = QPushButton("New Contact...")
        new_button.clicked.connect(new_contact)
        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(new_button)
        layout.addLayout(button_row)

        search_edit.textChanged.connect(lambda _text: reload_contacts())
        kind_combo.currentIndexChanged.connect(lambda _index: reload_contacts())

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