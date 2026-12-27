"""Tests for the Reports source and its detail view."""

from __future__ import annotations

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QListWidget,
    QMessageBox,
    QPushButton,
    QWidget,
)

from app.core.fetch import fetch_report_template
from app.core.modify.report_templates import (
    ReportTemplateData,
    create_report_template,
    update_report_template,
)
from app.gui.sections.reports import ReportsItem, print_pdf
from app.gui.windows.report_template_dialog import ReportTemplateDialog
from app.reports.render import RenderError
from app.reports.templates import BUILT_IN_TEMPLATES


def _detail(item: ReportsItem):
    """Build the detail view and return it with its template list."""
    detail = item.detail()
    template_list = detail.findChild(QListWidget)
    assert template_list is not None
    return detail, template_list


def _button(detail: QWidget, name: str) -> QPushButton:
    """The QPushButton in *detail* with the given object name."""
    button = detail.findChild(QPushButton, name)
    assert button is not None
    return button


def _names(template_list: QListWidget) -> list[str]:
    return [template_list.item(i).text() for i in range(template_list.count())]


def _select(template_list: QListWidget, name: str) -> int:
    """Select the row named *name* and return its template id."""
    for index in range(template_list.count()):
        item = template_list.item(index)
        if item.text() == name:
            template_list.setCurrentRow(index)
            template_id = item.data(Qt.ItemDataRole.UserRole)
            assert isinstance(template_id, int)
            return template_id
    raise AssertionError(f"no template named {name!r}")


def test_reports_detail_lists_templates(qtbot, initialized_db):
    reports = ReportsItem()
    _, template_list = _detail(reports)

    names = _names(template_list)
    assert "Trial Balance" in names
    assert "Income Statement" in names
    assert "Balance Sheet" in names


def test_report_type_follows_selected_template(qtbot, initialized_db):
    reports = ReportsItem()
    _, template_list = _detail(reports)

    _select(template_list, "Income Statement")
    assert reports._report_combo is not None
    assert reports._report_combo.currentData() == "income_statement"
    assert reports._start_edit is not None
    assert reports._end_edit is not None
    assert reports._as_of_edit is not None
    assert not reports._start_edit.isHidden()
    assert not reports._end_edit.isHidden()
    assert reports._as_of_edit.isHidden()

    _select(template_list, "Balance Sheet")
    assert reports._report_combo.currentData() == "balance_sheet"
    assert not reports._as_of_edit.isHidden()
    assert reports._start_edit.isHidden()
    assert reports._end_edit.isHidden()


def test_report_type_inferred_for_user_template(qtbot, initialized_db):
    create_report_template(ReportTemplateData(name="My P&L", source=""))
    reports = ReportsItem()
    _, template_list = _detail(reports)

    _select(template_list, "My P&L")
    assert reports._report_combo is not None
    assert reports._report_combo.currentData() == "income_statement"


def test_edit_template_updates_source(qtbot, initialized_db, monkeypatch):
    opened: list[int | None] = []

    class _FakeDialog:
        def __init__(self, parent=None, template_id=None):
            opened.append(template_id)

        def exec(self):
            return QDialog.DialogCode.Accepted

        def template_data(self):
            return ReportTemplateData(
                name="Trial Balance", source="// edited"
            )

    monkeypatch.setattr(
        "app.gui.sections.reports.ReportTemplateDialog", _FakeDialog
    )

    reports = ReportsItem()
    detail, template_list = _detail(reports)
    template_id = _select(template_list, "Trial Balance")
    _button(detail, "edit_template_button").click()

    assert opened == [template_id]
    row = fetch_report_template(template_id)
    assert row is not None
    assert row.source == "// edited"


def test_reset_template_restores_factory_source(
    qtbot, initialized_db, monkeypatch
):
    class _FakeMessageBox:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(*args):
            return QMessageBox.StandardButton.Yes

        @staticmethod
        def warning(*args):
            raise AssertionError("no warning expected on reset")

    monkeypatch.setattr("app.gui.sections.reports.QMessageBox", _FakeMessageBox)

    reports = ReportsItem()
    detail, template_list = _detail(reports)
    template_id = _select(template_list, "Trial Balance")
    update_report_template(
        template_id, ReportTemplateData(name="Trial Balance", source="// edited")
    )
    _button(detail, "reset_template_button").click()

    row = fetch_report_template(template_id)
    assert row is not None
    factory = next(t for t in BUILT_IN_TEMPLATES if t.name == "Trial Balance")
    assert row.source == factory.source


def test_delete_template_removes_user_template(
    qtbot, initialized_db, monkeypatch
):
    class _FakeMessageBox:
        StandardButton = QMessageBox.StandardButton

        @staticmethod
        def question(*args):
            return QMessageBox.StandardButton.Yes

        @staticmethod
        def warning(*args):
            raise AssertionError("no warning expected on delete")

    monkeypatch.setattr("app.gui.sections.reports.QMessageBox", _FakeMessageBox)

    template_id = create_report_template(
        ReportTemplateData(name="Mine", source="")
    )
    reports = ReportsItem()
    detail, template_list = _detail(reports)
    _select(template_list, "Mine")
    _button(detail, "delete_template_button").click()

    assert fetch_report_template(template_id) is None
    assert "Mine" not in _names(template_list)


def test_generate_report_produces_pdf(qtbot, initialized_db):
    reports = ReportsItem()
    detail, template_list = _detail(reports)
    _select(template_list, "Trial Balance")
    _button(detail, "generate_report_button").click()

    assert reports._last_pdf is not None
    assert reports._last_pdf.startswith(b"%PDF-")
    assert reports._preview is not None
    assert reports._preview.pdf() == reports._last_pdf


def test_generate_income_statement(qtbot, initialized_db):
    reports = ReportsItem()
    detail, template_list = _detail(reports)
    _select(template_list, "Income Statement")
    assert reports._start_edit is not None
    assert reports._end_edit is not None
    reports._start_edit.setDate(QDate(2026, 1, 1))
    reports._end_edit.setDate(QDate(2026, 3, 31))
    _button(detail, "generate_report_button").click()

    assert reports._last_pdf is not None
    assert reports._last_pdf.startswith(b"%PDF-")


def test_generate_balance_sheet(qtbot, initialized_db):
    reports = ReportsItem()
    detail, template_list = _detail(reports)
    _select(template_list, "Balance Sheet")
    _button(detail, "generate_report_button").click()

    assert reports._last_pdf is not None
    assert reports._last_pdf.startswith(b"%PDF-")


def test_generate_income_statement_rejects_inverted_range(
    qtbot, initialized_db, monkeypatch
):
    shown: list = []

    class _FakeMessageBox:
        @staticmethod
        def warning(*args):
            shown.append(args)

    monkeypatch.setattr("app.gui.sections.reports.QMessageBox", _FakeMessageBox)

    reports = ReportsItem()
    detail, template_list = _detail(reports)
    _select(template_list, "Income Statement")
    assert reports._start_edit is not None
    assert reports._end_edit is not None
    reports._start_edit.setDate(QDate(2026, 4, 1))
    reports._end_edit.setDate(QDate(2026, 3, 31))
    _button(detail, "generate_report_button").click()

    assert shown
    assert reports._last_pdf is None


def test_print_button_disabled_until_report_generated(qtbot, initialized_db):
    reports = ReportsItem()
    detail, template_list = _detail(reports)
    print_button = _button(detail, "print_report_button")
    assert not print_button.isEnabled()

    _select(template_list, "Trial Balance")
    _button(detail, "generate_report_button").click()

    assert print_button.isEnabled()


def test_print_button_sends_generated_pdf(
    qtbot, initialized_db, monkeypatch
):
    printed: list[bytes] = []

    def fake_print(parent, pdf):
        printed.append(pdf)
        return True

    monkeypatch.setattr("app.gui.sections.reports.print_pdf", fake_print)

    reports = ReportsItem()
    detail, template_list = _detail(reports)
    _select(template_list, "Trial Balance")
    _button(detail, "generate_report_button").click()
    _button(detail, "print_report_button").click()

    assert printed == [reports._last_pdf]


def test_print_without_generated_pdf_does_nothing(
    qtbot, initialized_db, monkeypatch
):
    printed: list = []

    def fake_print(parent, pdf):
        printed.append(pdf)
        return True

    monkeypatch.setattr("app.gui.sections.reports.print_pdf", fake_print)

    reports = ReportsItem()
    _detail(reports)
    reports._print_report()

    assert printed == []


def test_print_pdf_sets_landscape_orientation(qtbot, monkeypatch):
    from PySide6.QtGui import QPageLayout
    from PySide6.QtPrintSupport import QPrinter

    from app.reports.render import render_report

    orientations: list = []

    class _FakePrinter:
        PrinterMode = QPrinter.PrinterMode

        def __init__(self, *args, **kwargs):
            pass

        def setPageOrientation(self, orientation):
            orientations.append(orientation)

    class _FakeDialog:
        def __init__(self, printer, parent=None):
            pass

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr("app.gui.sections.reports.QPrinter", _FakePrinter)
    monkeypatch.setattr("app.gui.sections.reports.QPrintDialog", _FakeDialog)

    pdf = render_report("#set page(width: 297mm, height: 210mm)\nHello", {})
    assert print_pdf(None, pdf) is False
    assert orientations == [QPageLayout.Orientation.Landscape]


def test_paint_pdf_writes_pages_to_printer(qtbot, tmp_path):
    from PySide6.QtPrintSupport import QPrinter

    from app.gui.views.report_preview import _paint_pdf
    from app.reports.render import render_report

    pdf = render_report("#set page(margin: 2cm)\nHello world", {})
    output = tmp_path / "printed.pdf"
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(str(output))

    assert _paint_pdf(printer, pdf) is True
    assert output.read_bytes().startswith(b"%PDF-")


def test_generate_report_shows_compile_error(
    qtbot, initialized_db, monkeypatch
):
    shown: list = []

    class _FakeMessageBox:
        @staticmethod
        def warning(*args):
            shown.append(args)

    monkeypatch.setattr("app.gui.sections.reports.QMessageBox", _FakeMessageBox)

    def _fail(source, data):
        raise RenderError("bad template")

    monkeypatch.setattr("app.gui.sections.reports.render_report", _fail)

    reports = ReportsItem()
    detail, template_list = _detail(reports)
    _select(template_list, "Trial Balance")
    _button(detail, "generate_report_button").click()

    assert shown
    assert reports._last_pdf is None


# --- The editor dialog ---


def test_report_template_dialog_new(qtbot, initialized_db):
    dialog = ReportTemplateDialog()
    qtbot.addWidget(dialog)

    ok_button = dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert ok_button is not None
    assert not ok_button.isEnabled()

    dialog.name_edit.setText("  My Report  ")
    assert ok_button.isEnabled()
    dialog.source_edit.setPlainText("Hello")

    data = dialog.template_data()
    assert data.name == "My Report"
    assert data.source == "Hello"


def test_report_template_dialog_editing_populates(qtbot, initialized_db):
    template_id = create_report_template(
        ReportTemplateData(name="Mine", source="// src")
    )
    dialog = ReportTemplateDialog(template_id=template_id)
    qtbot.addWidget(dialog)

    assert dialog.name_edit.text() == "Mine"
    assert dialog.source_edit.toPlainText() == "// src"
