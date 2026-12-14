from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLineEdit,
    QPushButton,
    QTableWidget,
)
from sqlalchemy import select

from app.core.database import session_scope
from app.core.mutate import ContactData
from app.core.schema import Contact
from app.core.types import ContactKind
from app.sections.contacts import (
    _COL_MAIN_PHONE,
    _COL_MOBILE_PHONE,
    _PHONE_COLUMN_WIDTH,
    ContactsItem,
)
from app.windows.contact_dialog import ContactDialog


def _ok_button(dialog: ContactDialog) -> QPushButton:
    button = dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert button is not None
    return button


# --- The dialog ---


def test_contact_dialog_contact_data(qtbot):
    dialog = ContactDialog()
    qtbot.addWidget(dialog)

    dialog.name_edit.setText("Acme Consulting")
    dialog.kind_combo.setCurrentIndex(2)  # Both
    dialog.email_edit.setText("billing@acme.example")
    dialog.city_edit.setText("Springfield")
    dialog.notes_edit.setPlainText("Net-30 terms")

    data = dialog.contact_data()
    assert data.name == "Acme Consulting"
    assert data.kind is ContactKind.BOTH
    assert data.email == "billing@acme.example"
    assert data.city == "Springfield"
    assert data.notes == "Net-30 terms"
    # Fields left untouched come back as None.
    assert data.website is None
    assert data.main_phone is None


def test_contact_dialog_blank_fields_become_none(qtbot):
    dialog = ContactDialog()
    qtbot.addWidget(dialog)

    dialog.name_edit.setText("Acme")
    dialog.email_edit.setText("   ")
    dialog.notes_edit.setPlainText("  \n ")

    data = dialog.contact_data()
    assert data.email is None
    assert data.notes is None


def test_contact_dialog_ok_disabled_until_name(qtbot):
    dialog = ContactDialog()
    qtbot.addWidget(dialog)

    ok_button = _ok_button(dialog)
    assert not ok_button.isEnabled()

    dialog.name_edit.setText("Acme")
    assert ok_button.isEnabled()

    # Whitespace alone doesn't count as a name.
    dialog.name_edit.setText("   ")
    assert not ok_button.isEnabled()


# --- The section's detail view ---


def _detail(item: ContactsItem):
    """Build the detail view and return it with its table and search box."""
    detail = item.detail()
    table = detail.findChild(QTableWidget)
    search = detail.findChild(QLineEdit)
    assert table is not None
    assert search is not None
    return detail, table, search


def test_contacts_detail_lists_contacts(qtbot, initialized_db):
    with session_scope() as session:
        session.add_all(
            [
                Contact(name="Beta Supplies", kind=ContactKind.VENDOR),
                Contact(name="Acme Consulting", kind=ContactKind.CLIENT),
            ]
        )

    _, table, _ = _detail(ContactsItem())
    assert table.rowCount() == 2
    # Ordered by name, with the kind spelled out.
    assert table.item(0, 0).text() == "Acme Consulting"
    assert table.item(0, 1).text() == "Client"
    assert table.item(1, 0).text() == "Beta Supplies"
    assert table.item(1, 1).text() == "Vendor"


def test_contacts_detail_search_filters(qtbot, initialized_db):
    with session_scope() as session:
        session.add_all(
            [
                Contact(name="Acme Consulting", kind=ContactKind.CLIENT),
                Contact(name="Beta Supplies", kind=ContactKind.VENDOR),
            ]
        )

    _, table, search = _detail(ContactsItem())
    assert table.rowCount() == 2

    search.setText("beta")
    assert table.rowCount() == 1
    assert table.item(0, 0).text() == "Beta Supplies"

    search.setText("")
    assert table.rowCount() == 2


def test_contacts_detail_kind_filter(qtbot, initialized_db):
    with session_scope() as session:
        session.add_all(
            [
                Contact(name="Client Only", kind=ContactKind.CLIENT),
                Contact(name="Vendor Only", kind=ContactKind.VENDOR),
                Contact(name="Dual Role", kind=ContactKind.BOTH),
            ]
        )

    detail, table, _ = _detail(ContactsItem())
    combo = detail.findChild(QComboBox)
    assert combo is not None

    # "Clients" also matches the BOTH contact.
    combo.setCurrentIndex(1)
    assert {table.item(row, 0).text() for row in range(table.rowCount())} == {
        "Client Only",
        "Dual Role",
    }

    combo.setCurrentIndex(3)
    assert {table.item(row, 0).text() for row in range(table.rowCount())} == {
        "Dual Role"
    }


def test_contacts_table_phone_columns_have_a_wide_default(qtbot, initialized_db):
    detail = ContactsItem().detail()
    table = detail.findChild(QTableWidget)
    assert table is not None
    assert table.columnWidth(_COL_MAIN_PHONE) == _PHONE_COLUMN_WIDTH
    assert table.columnWidth(_COL_MOBILE_PHONE) == _PHONE_COLUMN_WIDTH


def test_new_contact_button_creates_contact(qtbot, initialized_db, monkeypatch):
    class _FakeDialog:
        def __init__(self, parent=None):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        def contact_data(self):
            return ContactData(name="Acme Consulting", kind=ContactKind.CLIENT)

    monkeypatch.setattr("app.sections.contacts.ContactDialog", _FakeDialog)

    detail, table, _ = _detail(ContactsItem())
    assert table.rowCount() == 0

    button = detail.findChild(QPushButton)
    assert button is not None
    button.click()

    assert table.rowCount() == 1
    assert table.item(0, 0).text() == "Acme Consulting"
    with session_scope() as session:
        contact = session.scalars(select(Contact)).one()
        assert contact.name == "Acme Consulting"
        assert contact.kind is ContactKind.CLIENT


def test_new_contact_button_cancel_creates_nothing(qtbot, initialized_db, monkeypatch):
    class _FakeDialog:
        def __init__(self, parent=None):
            pass

        def exec(self):
            return QDialog.DialogCode.Rejected

        def contact_data(self):
            raise AssertionError("contact_data must not be read on cancel")

    monkeypatch.setattr("app.sections.contacts.ContactDialog", _FakeDialog)

    detail, table, _ = _detail(ContactsItem())
    button = detail.findChild(QPushButton)
    assert button is not None
    button.click()

    assert table.rowCount() == 0
    with session_scope() as session:
        assert session.scalars(select(Contact)).all() == []