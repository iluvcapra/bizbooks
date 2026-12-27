from __future__ import annotations

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QRadioButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.core import database as database_module
from app.core.fetch import fetch_account, fetch_account_rows
from app.core.modify.accounts import AccountData
from app.core.types import AccountClass, AccountSide
from app.gui.windows.ui_state import UiStateMixin

# Minimum width of the form's fields, so they start out roomy rather
# than hugging their (short) content.
_FIELD_MIN_WIDTH = 300

def _class_label(account_class: AccountClass) -> str:
    """The friendly label for an account class."""
    if account_class is AccountClass.CURRENT_ASSET:
        return QCoreApplication.translate("AccountDialog", "Current asset")
    if account_class is AccountClass.FIXED_ASSET:
        return QCoreApplication.translate("AccountDialog", "Fixed asset")
    if account_class is AccountClass.CURRENT_LIABILITY:
        return QCoreApplication.translate("AccountDialog", "Current liability")
    if account_class is AccountClass.LONG_TERM_LIABILITY:
        return QCoreApplication.translate("AccountDialog", "Long-term liability")
    if account_class is AccountClass.EQUITY:
        return QCoreApplication.translate("AccountDialog", "Equity")
    if account_class is AccountClass.OPERATING:
        return QCoreApplication.translate("AccountDialog", "Operating")
    return QCoreApplication.translate("AccountDialog", "Non-recurring")


def _subtree_ids(root_id: int) -> set[int]:
    """The ids of *root_id* and every account beneath it.

    Used to keep an account out of its own parent picker: moving an
    account under itself (directly or through its subtree) would cut
    it out of the chart.
    """
    children: dict[int | None, list[int]] = {}
    for row in fetch_account_rows():
        children.setdefault(row.parent_id, []).append(row.id)
    excluded: set[int] = set()
    stack = [root_id]
    while stack:
        current = stack.pop()
        if current in excluded:
            continue
        excluded.add(current)
        stack.extend(children.get(current, []))
    return excluded


class AccountDialog(UiStateMixin, QDialog):
    """Form for creating or editing an account in the chart of accounts.

    With no account_id the form starts empty and accepting creates a
    new account; given an account_id it loads that account and edits
    it. The name is the only required field — it may hold no colon,
    since account names double as path segments in the tree — and the
    OK button stays disabled until a usable one is typed. A top-level
    account must also carry an account class: the Class control shows
    while the parent picker is "(Top level)" and OK stays disabled
    until a class is chosen; picking a parent hides and clears it,
    since only a root carries a classification. The parent
    picker offers every account except the one being edited and its
    sub-accounts. For a new account, ``default_parent_id`` and
    ``default_side`` pre-select its parent and side — the chart passes
    the account selected in its tree — and picking a parent also fills
    in that parent's side. The Locked checkbox marks the
    account as closed to new transactions, and the Cash checkbox marks
    it usable for receipt purchases and refunds; ``allow_lock=False`` leaves
    it out for an account being created to take a transaction, which a
    locked account refuses. When editing an existing account the side
    radios are disabled, since an account's side is fixed at creation.
    account_data() returns the form's contents as plain values. The
    window's geometry persists in the document's settings, like the main
    window's and the contact dialog's.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        account_id: int | None = None,
        default_parent_id: int | None = None,
        default_side: AccountSide | None = None,
        allow_lock: bool = True,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(
            self.tr("Edit Account")
            if account_id is not None
            else self.tr("New Account")
        )

        self.name_edit = QLineEdit()
        # Side is a pair of radio buttons — two mutually exclusive
        # choices read more clearly than a combo for exactly two options.
        self.debit_radio = QRadioButton(self.tr("Debit"))
        self.credit_radio = QRadioButton(self.tr("Credit"))
        self.debit_radio.setChecked(True)
        side_widget = QWidget()
        side_layout = QHBoxLayout(side_widget)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.addWidget(self.debit_radio)
        side_layout.addWidget(self.credit_radio)
        side_layout.addStretch()
        self.parent_combo = QComboBox()
        # The account class, chosen only for a top-level account; the
        # placeholder entry means "no class chosen yet".
        self.class_combo = QComboBox()
        self.class_combo.addItem(self.tr("(choose a class)"), None)
        for account_class in AccountClass:
            self.class_combo.addItem(
                _class_label(account_class), account_class
            )
        self.locked_check = QCheckBox(
            self.tr("Locked — no new transactions")
        )
        self.cash_check = QCheckBox(
            self.tr("Cash account — usable for purchases and refunds")
        )

        # Make the fields roomy and let them grow with the dialog: each
        # field has a minimum width and an expanding horizontal policy,
        # so widening the window widens the fields too.
        for widget in (
            self.name_edit,
            side_widget,
            self.parent_combo,
            self.class_combo,
        ):
            widget.setMinimumWidth(_FIELD_MIN_WIDTH)
            policy = widget.sizePolicy()
            policy.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
            widget.setSizePolicy(policy)

        form = QFormLayout()
        self._form = form
        # Let the field column absorb extra width when the dialog grows.
        form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
        )
        form.addRow(self.tr("Name"), self.name_edit)
        form.addRow(self.tr("Side"), side_widget)
        form.addRow(self.tr("Parent"), self.parent_combo)
        form.addRow(self.tr("Class"), self.class_combo)
        form.addRow("", self.cash_check)
        # The Locked option only suits an account that may take
        # transactions; a caller creating one to be balanced against
        # passes allow_lock=False, leaving it out (and unchecked).
        if allow_lock:
            form.addRow("", self.locked_check)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.buttons)

        self._fill_parents(exclude_id=account_id)

        if account_id is not None:
            account = fetch_account(account_id)
            if account is not None:
                self._populate(account)
            # An account's side is fixed at creation: flipping it would
            # reverse the sign of every balance already booked to it.
            self.debit_radio.setEnabled(False)
            self.credit_radio.setEnabled(False)
            side_tip = self.tr("Side cannot be changed after creation")
            self.debit_radio.setToolTip(side_tip)
            self.credit_radio.setToolTip(side_tip)
        else:
            # Creating a new account: pre-select what the chart hands
            # over — the selected account as its parent, and the side
            # to start it on.
            if default_parent_id is not None:
                self._set_parent(default_parent_id)
            if default_side is not None:
                self._set_side(default_side)

        # For a new account the side follows whichever parent is picked;
        # wired here, after the defaults above, so it doesn't fire during
        # setup. Editing keeps the account's own side.
        if account_id is None:
            self.parent_combo.currentIndexChanged.connect(
                self._on_parent_changed
            )

        # The class control's visibility follows the parent picker, for
        # new and editing alike; wired after the defaults so it doesn't
        # fire during setup, then applied once to set the initial state.
        self.parent_combo.currentIndexChanged.connect(
            self._update_class_visibility
        )
        self._update_class_visibility()

        # The name is required and must hold no colon, and a top-level
        # account must also carry a class: OK stays disabled until both
        # hold.
        self.name_edit.textChanged.connect(self._update_ok_enabled)
        self.class_combo.currentIndexChanged.connect(self._update_ok_enabled)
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
        database is the signal to persist against.
        """
        return database_module.default_database() is not None

    def _fill_parents(self, exclude_id: int | None) -> None:
        """Populate the parent picker; editing keeps the account's own
        subtree out of it."""
        self.parent_combo.clear()
        self.parent_combo.addItem(self.tr("(Top level)"), None)
        self._parent_sides: dict[int, AccountSide] = {}
        excluded = _subtree_ids(exclude_id) if exclude_id is not None else set()
        for row in fetch_account_rows():
            if row.id in excluded:
                continue
            # The full path labels the entry unambiguously, since plain
            # names can repeat under different parents.
            self.parent_combo.addItem(row.full_name, row.id)
            self._parent_sides[row.id] = row.side

    def _on_parent_changed(self, _index: int) -> None:
        """Fill the side with the selected parent's side.

        A new account under a parent usually shares that parent's side,
        so picking the parent fills the side in; the user can still
        override it afterwards. "(Top level)" has no side, so it leaves
        the side untouched.
        """
        parent_id = self.parent_combo.currentData()
        if isinstance(parent_id, int):
            side = self._parent_sides.get(parent_id)
            if side is not None:
                self._set_side(side)

    def _populate(self, account: AccountData) -> None:
        """Fill the form from an existing account."""
        self.name_edit.setText(account.name)
        self._set_side(account.side)
        self._set_parent(account.parent_id)
        self.locked_check.setChecked(account.locked)
        self.cash_check.setChecked(account.is_cash)
        self._set_class(account.account_class)

    def _set_side(self, side: AccountSide) -> None:
        """Check the radio button for *side*."""
        if side is AccountSide.CREDIT:
            self.credit_radio.setChecked(True)
        else:
            self.debit_radio.setChecked(True)

    def _set_parent(self, parent_id: int | None) -> None:
        """Select the parent combo entry carrying *parent_id*."""
        for index in range(self.parent_combo.count()):
            if self.parent_combo.itemData(index) == parent_id:
                self.parent_combo.setCurrentIndex(index)
                return

    def _update_class_visibility(self) -> None:
        """Show the class control only for a top-level account.

        A root account carries the reporting classification that governs
        its whole branch; a non-root account never does, so picking a
        parent hides the control and clears any chosen class.
        """
        is_top_level = self.parent_combo.currentData() is None
        self.class_combo.setVisible(is_top_level)
        label = self._form.labelForField(self.class_combo)
        if label is not None:
            label.setVisible(is_top_level)
        if not is_top_level:
            self._set_class(None)
        # The dialog's height is locked to its content's natural size;
        # recompute it so showing or hiding the control doesn't leave a
        # gap or clip the form.
        self.setFixedHeight(self.sizeHint().height())

    def _set_class(self, account_class: AccountClass | None) -> None:
        """Select the class combo entry for *account_class*.

        None selects the placeholder, meaning no class is chosen.
        """
        if account_class is None:
            self.class_combo.setCurrentIndex(0)
            return
        for index in range(self.class_combo.count()):
            if self.class_combo.itemData(index) == account_class:
                self.class_combo.setCurrentIndex(index)
                return

    def _update_ok_enabled(self) -> None:
        """Enable OK only while the form holds a usable account.

        The name must be usable; a top-level account must also carry a
        chosen class. A non-root account has no class control, so the
        name alone decides.
        """
        name = self.name_edit.text().strip()
        name_ok = bool(name) and ":" not in name
        if self.parent_combo.currentData() is None:
            class_ok = self.class_combo.currentData() is not None
        else:
            class_ok = True
        ok_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setEnabled(name_ok and class_ok)

    def account_data(self) -> AccountData:
        """The form's contents as plain values."""
        side = (
            AccountSide.CREDIT
            if self.credit_radio.isChecked()
            else AccountSide.DEBIT
        )
        parent_id = self.parent_combo.currentData()
        # A top-level account carries its chosen class; a non-root
        # account carries none.
        account_class = (
            self.class_combo.currentData() if parent_id is None else None
        )
        return AccountData(
            name=self.name_edit.text().strip(),
            side=side,
            parent_id=parent_id,
            locked=self.locked_check.isChecked(),
            is_cash=self.cash_check.isChecked(),
            account_class=account_class,
        )