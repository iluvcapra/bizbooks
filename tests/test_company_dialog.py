# pyright: reportOptionalMemberAccess=false
from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QPushButton

from app.core.reports.profile import CompanyProfile
from app.windows.company_dialog import CompanyDialog, prompt_for_company_profile


def _ok_button(dialog: CompanyDialog) -> QPushButton:
    button = dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)
    assert button is not None
    return button


# --- The dialog ---


def test_company_dialog_company_profile(qtbot):
    dialog = CompanyDialog()
    qtbot.addWidget(dialog)

    dialog.name_edit.setText("Acme Co")
    dialog.fy_end_edit.setDate(QDate(2025, 12, 31))

    profile = dialog.company_profile()
    assert profile.name == "Acme Co"
    assert profile.fiscal_year_end == date(2025, 12, 31)


def test_company_dialog_name_is_stripped(qtbot):
    dialog = CompanyDialog()
    qtbot.addWidget(dialog)

    dialog.name_edit.setText("  Acme Co  ")
    assert dialog.company_profile().name == "Acme Co"


def test_company_dialog_ok_disabled_until_name_typed(qtbot):
    dialog = CompanyDialog()
    qtbot.addWidget(dialog)

    # The name starts blank, so OK is disabled.
    assert not _ok_button(dialog).isEnabled()

    dialog.name_edit.setText("Acme Co")
    assert _ok_button(dialog).isEnabled()


def test_company_dialog_default_fiscal_year_end(qtbot):
    dialog = CompanyDialog()
    qtbot.addWidget(dialog)

    today = QDate.currentDate()
    assert dialog.fy_end_edit.date() == QDate(today.year(), 12, 31)


def test_company_dialog_prefills_from_profile(qtbot):
    """A profile pre-fills the form — the settings-dialog use."""
    dialog = CompanyDialog(
        profile=CompanyProfile(name="Acme Co", fiscal_year_end=date(2025, 6, 30))
    )
    qtbot.addWidget(dialog)

    assert dialog.name_edit.text() == "Acme Co"
    assert dialog.fy_end_edit.date() == QDate(2025, 6, 30)
    assert dialog.company_profile() == CompanyProfile(
        name="Acme Co", fiscal_year_end=date(2025, 6, 30)
    )


# --- The prompt helper ---


def test_prompt_for_company_profile_cancelled(qtbot, monkeypatch):
    monkeypatch.setattr(
        CompanyDialog, "exec", lambda self: QDialog.DialogCode.Rejected
    )
    assert prompt_for_company_profile() is None


def test_prompt_for_company_profile_accepted(qtbot, monkeypatch):
    def fake_exec(self):
        self.name_edit.setText("Acme Co")
        self.fy_end_edit.setDate(QDate(2025, 12, 31))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(CompanyDialog, "exec", fake_exec)
    profile = prompt_for_company_profile()
    assert profile is not None
    assert profile.name == "Acme Co"
    assert profile.fiscal_year_end == date(2025, 12, 31)