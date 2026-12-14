from __future__ import annotations

from pathlib import Path
from typing import cast

from PySide6.QtCore import Qt
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.core import database as database_module
from app.core.fetch import fetch_accounts, fetch_locked_account_ids
from app.windows.ui_state import UiStateMixin

# Minimum width of the form's fields, so they start out roomy rather
# than hugging their (short) content.
_FIELD_MIN_WIDTH = 300


class ImportDialog(UiStateMixin, QDialog):
    """Asks which account a statement file is imported into.

    The file has already been picked; the dialog shows its name and a
    chart-of-accounts picker. *default_account_id* preselects an
    account — from the file's bank identifiers on a QFX, or the account
    the last import used — and falls back to the first account when
    that one is unknown or locked. Locked accounts appear but stay
    disabled, since they refuse new transactions. account_id() returns
    the picked account. The window's geometry persists in the document's
    settings, like the other dialogs'.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        file_path: str = "",
        default_account_id: int | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Import Transactions")

        self.account_combo = QComboBox()
        locked = fetch_locked_account_ids()
        default_index = -1
        for index, (account_id, display_name) in enumerate(fetch_accounts()):
            self.account_combo.addItem(display_name, account_id)
            if account_id in locked:
                # A locked account refuses new transactions, so it
                # cannot be picked here.
                model = cast(QStandardItemModel, self.account_combo.model())
                item = model.item(index)
                if item is not None:
                    item.setFlags(Qt.ItemFlag.NoItemFlags)
            if account_id == default_account_id and account_id not in locked:
                default_index = index
        if default_index >= 0:
            self.account_combo.setCurrentIndex(default_index)
        else:
            # Fall back to the first account that can actually be
            # picked; a locked one must not end up selected.
            for index in range(self.account_combo.count()):
                if self.account_combo.itemData(index) not in locked:
                    self.account_combo.setCurrentIndex(index)
                    break

        policy = self.account_combo.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
        self.account_combo.setSizePolicy(policy)
        self.account_combo.setMinimumWidth(_FIELD_MIN_WIDTH)

        form = QFormLayout()
        form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
        )
        form.addRow("File", QLabel(Path(file_path).name if file_path else ""))
        form.addRow("Account", self.account_combo)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        # An empty chart — or one whose every account is locked — leaves
        # nothing to import into.
        ok_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setEnabled(
                any(
                    self.account_combo.itemData(index) not in locked
                    for index in range(self.account_combo.count())
                )
            )

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.buttons)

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
        database is the signal to persist against.
        """
        return database_module.default_database() is not None

    def account_id(self) -> int:
        """The account the picker currently holds."""
        account_id = self.account_combo.currentData()
        if account_id is None:
            raise ValueError("No account is selected")
        return int(account_id)