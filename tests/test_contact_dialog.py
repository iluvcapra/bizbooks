# pyright: reportOptionalMemberAccess=false
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QWidget,
)
from sqlalchemy import select

from app.core.database import session_scope
from app.core.modify.contacts import ContactData
from app.core.schema import Contact
from app.core.settings import get_setting
from app.core.types import ContactKind
from app.sections.contacts import (
    _COL_MAIN_PHONE,
    _COL_MOBILE_PHONE,
    _PHONE_COLUMN_WIDTH,
    ContactsItem,
)
from app.windows.contact_dialog import ContactDialog

SAMPLE_VCF = Path(__file__).parent / "test_files" / "sample-contacts.vcf"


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


def test_contact_dialog_new_is_empty(qtbot):
    dialog = ContactDialog()
    qtbot.addWidget(dialog)
    assert dialog.windowTitle() == "New Contact"
    assert dialog.name_edit.text() == ""


def test_contact_dialog_populates_for_editing(qtbot, initialized_db):
    with session_scope() as session:
        session.add(
            Contact(
                name="Acme Consulting",
                kind=ContactKind.VENDOR,
                email="billing@acme.example",
                city="Springfield",
            )
        )
    with session_scope() as session:
        contact_id = session.scalars(select(Contact)).one().id

    dialog = ContactDialog(contact_id=contact_id)
    qtbot.addWidget(dialog)

    assert dialog.windowTitle() == "Edit Contact"
    assert dialog.name_edit.text() == "Acme Consulting"
    assert dialog.kind_combo.currentData() is ContactKind.VENDOR
    assert dialog.email_edit.text() == "billing@acme.example"
    assert dialog.city_edit.text() == "Springfield"

    # The loaded values round-trip back out unchanged.
    data = dialog.contact_data()
    assert data.name == "Acme Consulting"
    assert data.kind is ContactKind.VENDOR
    assert data.email == "billing@acme.example"
    assert data.city == "Springfield"


def test_contact_dialog_fields_are_roomy_and_grow_with_window(qtbot):
    dialog = ContactDialog()
    qtbot.addWidget(dialog)
    dialog.show()

    # The fields start out wide rather than hugging their content.
    initial_width = dialog.name_edit.width()
    assert initial_width >= 280

    # Widening the window widens the fields too.
    dialog.resize(900, 600)
    qtbot.waitExposed(dialog)
    assert dialog.name_edit.width() > initial_width


def test_contact_dialog_height_is_locked(qtbot):
    dialog = ContactDialog()
    qtbot.addWidget(dialog)
    dialog.show()

    # The height is fixed: minimum and maximum agree.
    assert dialog.minimumHeight() == dialog.maximumHeight()
    locked_height = dialog.height()
    assert locked_height > 0

    # Resizing changes the width but never the height.
    dialog.resize(900, 200)
    assert dialog.height() == locked_height
    dialog.resize(900, 1400)
    assert dialog.height() == locked_height
    assert dialog.width() == 900


def test_contact_dialog_size_persists(qtbot, initialized_db):
    """The dialog's window size survives a close-and-reopen cycle."""
    first = ContactDialog()
    qtbot.addWidget(first)
    first.show()
    first.resize(800, first.height())
    first.accept()  # fires finished, which saves the geometry

    # The geometry was written to the document's settings.
    saved = get_setting("ContactDialog.geometry")
    assert saved is not None
    assert saved["width"] == 800

    # A new dialog restores the saved width.
    second = ContactDialog()
    qtbot.addWidget(second)
    second.show()
    assert second.width() == 800


# --- The section's detail view ---


def _detail(item: ContactsItem):
    """Build the detail view and return it with its table and search box."""
    detail = item.detail()
    table = detail.findChild(QTableWidget)
    search = detail.findChild(QLineEdit)
    assert table is not None
    assert search is not None
    return detail, table, search


def _button(detail: QWidget, text: str) -> QPushButton:
    """The QPushButton in *detail* whose label is *text*.

    The detail view has more than one button, so findChild alone is
    ambiguous; matching on the label picks the right one.
    """
    for button in detail.findChildren(QPushButton):
        if button.text() == text:
            return button
    raise AssertionError(f"no button labelled {text!r}")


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

    _button(detail, "New Contact...").click()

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
    _button(detail, "New Contact...").click()

    assert table.rowCount() == 0
    with session_scope() as session:
        assert session.scalars(select(Contact)).all() == []


def test_double_click_opens_editor_and_updates(qtbot, initialized_db, monkeypatch):
    with session_scope() as session:
        session.add(Contact(name="Acme Consulting", kind=ContactKind.CLIENT))
    with session_scope() as session:
        contact_id = session.scalars(select(Contact)).one().id

    opened: list[int | None] = []

    class _FakeDialog:
        def __init__(self, parent=None, contact_id=None):
            opened.append(contact_id)

        def exec(self):
            return QDialog.DialogCode.Accepted

        def contact_data(self):
            return ContactData(name="Acme Consulting LLC", kind=ContactKind.BOTH)

    monkeypatch.setattr("app.sections.contacts.ContactDialog", _FakeDialog)

    _, table, _ = _detail(ContactsItem())
    table.cellDoubleClicked.emit(0, 0)

    # The dialog opened on the row's contact, and saving rewrote it.
    assert opened == [contact_id]
    with session_scope() as session:
        contact = session.get(Contact, contact_id)
        assert contact.name == "Acme Consulting LLC"
        assert contact.kind is ContactKind.BOTH
    # The table reloaded with the edited contact.
    assert table.item(0, 0).text() == "Acme Consulting LLC"


def test_double_click_cancel_leaves_contact_unchanged(
    qtbot, initialized_db, monkeypatch
):
    with session_scope() as session:
        session.add(Contact(name="Acme Consulting", kind=ContactKind.CLIENT))

    class _FakeDialog:
        def __init__(self, parent=None, contact_id=None):
            pass

        def exec(self):
            return QDialog.DialogCode.Rejected

        def contact_data(self):
            raise AssertionError("contact_data must not be read on cancel")

    monkeypatch.setattr("app.sections.contacts.ContactDialog", _FakeDialog)

    _, table, _ = _detail(ContactsItem())
    table.cellDoubleClicked.emit(0, 0)

    with session_scope() as session:
        contact = session.scalars(select(Contact)).one()
        assert contact.name == "Acme Consulting"
        assert contact.kind is ContactKind.CLIENT


def test_import_button_imports_vcf(qtbot, initialized_db, monkeypatch):
    shown = []

    class _FakeFileDialog:
        @staticmethod
        def getOpenFileName(*args, **kwargs):
            return (str(SAMPLE_VCF), "")

    class _FakeMessageBox:
        @staticmethod
        def information(*args):
            shown.append(args)

        @staticmethod
        def warning(*args):
            shown.append(args)

        @staticmethod
        def critical(*args):
            shown.append(args)

    monkeypatch.setattr("app.sections.contacts.QFileDialog", _FakeFileDialog)
    monkeypatch.setattr("app.sections.contacts.QMessageBox", _FakeMessageBox)

    detail, table, _ = _detail(ContactsItem())
    assert table.rowCount() == 0

    _button(detail, "Import...").click()

    # The three named cards imported; the nameless one was skipped.
    assert table.rowCount() == 3
    assert shown