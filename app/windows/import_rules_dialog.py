from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import NamedTuple, cast

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core import database as database_module
from app.core.fetch import (
    ImportRuleRow,
    fetch_accounts,
    fetch_import_rule,
    fetch_import_rules,
)
from app.core.modify.import_rules import (
    ImportRuleData,
    create_import_rule,
    delete_import_rule,
    reorder_import_rules,
    update_import_rule,
)
from app.core.types import LOCK_SYMBOL, Amount
from app.i18n import format_placeholders
from app.ingest.rules import validate_pattern
from app.windows.ui_state import UiStateMixin

_FIELD_MIN_WIDTH = 300

# Table columns of the rules list.
_COL_PRIORITY = 0
_COL_ENABLED = 1
_COL_NAME = 2
_COL_NAME_PATTERN = 3
_COL_MEMO_PATTERN = 4
_COL_MIN = 5
_COL_MAX = 6
_COL_SOURCE = 7
_COL_BALANCING = 8
_COLUMN_COUNT = 9


class ImportRuleDefaults(NamedTuple):
    """Prefill values for a new rule (e.g. from an imported line)."""

    name: str = ""
    enabled: bool = True
    name_pattern: str | None = None
    memo_pattern: str | None = None
    amount_min: Amount | None = None
    amount_max: Amount | None = None
    account_id: int | None = None


def _parse_money(text: str) -> Decimal | None:
    """Parse a signed amount; None when blank or invalid."""
    cleaned = text.strip().replace(",", "").lstrip("$")
    if not cleaned:
        return None
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _populate_account_combo(
    combo: QComboBox,
    accounts,
    *,
    include_any: bool,
    selected_id: int | None,
    disable_locked: bool,
) -> None:
    """Fill *combo* with the chart, optionally disabling locked accounts."""
    combo.clear()
    if include_any:
        combo.addItem(
            QCoreApplication.translate("ImportRuleDialog", "Any account"),
            None,
        )
    for account in accounts:
        combo.addItem(account.label, account.id)
        if disable_locked and account.locked:
            model = cast(QStandardItemModel, combo.model())
            item = model.item(combo.count() - 1)
            if item is not None:
                item.setFlags(Qt.ItemFlag.NoItemFlags)
    if selected_id is not None:
        index = combo.findData(selected_id)
        if index >= 0:
            combo.setCurrentIndex(index)


class ImportRuleDialog(UiStateMixin, QDialog):
    """Form for creating or editing an import rule.

    With no *rule_id* the form starts from *defaults* (or empty) and
    accepting creates a new rule; given a *rule_id* it loads that rule
    and edits it. A rule needs at least one positive condition — a name
    or memo pattern, an amount bound, or a source account — and a
    balancing account that is not locked and not the source account.
    Catch-all and negation patterns are rejected. The OK button stays
    disabled until the form is valid, with the reason shown below the
    fields. rule_data() returns the form's contents as plain values.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        rule_id: int | None = None,
        defaults: ImportRuleDefaults | None = None,
    ) -> None:
        super().__init__(parent)
        self._accounts = fetch_accounts()
        self._accounts_by_id = {account.id: account for account in self._accounts}
        self._rule_id = rule_id

        if rule_id is not None:
            row = fetch_import_rule(rule_id)
            if row is None:
                raise ValueError(
                    format_placeholders(
                        self.tr("Import rule %1 was not found"), repr(rule_id)
                    )
                )
            self.setWindowTitle(self.tr("Edit Import Rule"))
            initial = ImportRuleDefaults(
                name=row.name,
                enabled=row.enabled,
                name_pattern=row.name_pattern,
                memo_pattern=row.memo_pattern,
                amount_min=row.amount_min,
                amount_max=row.amount_max,
                account_id=row.account_id,
            )
            balancing_id: int | None = row.balancing_account_id
        else:
            self.setWindowTitle(self.tr("New Import Rule"))
            initial = defaults or ImportRuleDefaults()
            balancing_id = None

        self._name_edit = QLineEdit(initial.name)
        self._enabled_check = QCheckBox(self.tr("Enabled"))
        self._enabled_check.setChecked(initial.enabled)
        self._name_pattern_edit = QLineEdit(initial.name_pattern or "")
        self._name_pattern_edit.setPlaceholderText(self.tr("Regular expression"))
        self._memo_pattern_edit = QLineEdit(initial.memo_pattern or "")
        self._memo_pattern_edit.setPlaceholderText(self.tr("Regular expression"))
        self._amount_min_edit = QLineEdit(
            f"{initial.amount_min:,.2f}"
            if initial.amount_min is not None
            else ""
        )
        self._amount_min_edit.setPlaceholderText(self.tr("No minimum"))
        self._amount_max_edit = QLineEdit(
            f"{initial.amount_max:,.2f}"
            if initial.amount_max is not None
            else ""
        )
        self._amount_max_edit.setPlaceholderText(self.tr("No maximum"))

        self._account_combo = QComboBox()
        _populate_account_combo(
            self._account_combo,
            self._accounts,
            include_any=True,
            selected_id=initial.account_id,
            disable_locked=False,
        )
        self._balancing_combo = QComboBox()
        _populate_account_combo(
            self._balancing_combo,
            self._accounts,
            include_any=False,
            selected_id=balancing_id,
            disable_locked=True,
        )

        for combo in (self._account_combo, self._balancing_combo):
            policy = combo.sizePolicy()
            policy.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
            combo.setSizePolicy(policy)
            combo.setMinimumWidth(_FIELD_MIN_WIDTH)

        form = QFormLayout()
        form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
        )
        form.addRow(self.tr("Name"), self._name_edit)
        form.addRow("", self._enabled_check)
        form.addRow(self.tr("Name pattern"), self._name_pattern_edit)
        form.addRow(self.tr("Memo pattern"), self._memo_pattern_edit)
        form.addRow(self.tr("Minimum amount"), self._amount_min_edit)
        form.addRow(self.tr("Maximum amount"), self._amount_max_edit)
        form.addRow(self.tr("Source account"), self._account_combo)
        form.addRow(self.tr("Balancing account"), self._balancing_combo)

        self._error_label = QLabel()
        self._error_label.setWordWrap(True)
        self._error_label.setStyleSheet("color: #b00020;")

        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        self._ok_button = self._buttons.button(
            QDialogButtonBox.StandardButton.Ok
        )

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self._error_label)
        layout.addWidget(self._buttons)

        for edit in (
            self._name_pattern_edit,
            self._memo_pattern_edit,
            self._amount_min_edit,
            self._amount_max_edit,
        ):
            edit.textChanged.connect(lambda _text: self._validate())
        self._account_combo.currentIndexChanged.connect(
            lambda _index: self._validate()
        )
        self._balancing_combo.currentIndexChanged.connect(
            lambda _index: self._validate()
        )

        self._validate()
        self.finished.connect(self._save_ui_state)
        self._restore_ui_state()

    def _persist_enabled(self) -> bool:
        return database_module.default_database() is not None

    def _validate(self) -> str | None:
        """Validate the form, update the error label and OK button."""
        error = self._validation_error()
        self._error_label.setText(error or "")
        if self._ok_button is not None:
            self._ok_button.setEnabled(error is None)
        return error

    def _validation_error(self) -> str | None:
        name_pattern = self._name_pattern_edit.text().strip() or None
        memo_pattern = self._memo_pattern_edit.text().strip() or None
        if name_pattern is not None:
            error = validate_pattern(name_pattern)
            if error is not None:
                return error
        if memo_pattern is not None:
            error = validate_pattern(memo_pattern)
            if error is not None:
                return error

        min_text = self._amount_min_edit.text().strip()
        max_text = self._amount_max_edit.text().strip()
        amount_min = _parse_money(min_text)
        amount_max = _parse_money(max_text)
        if min_text and amount_min is None:
            return self.tr("Invalid minimum amount")
        if max_text and amount_max is None:
            return self.tr("Invalid maximum amount")
        if (
            amount_min is not None
            and amount_max is not None
            and amount_min > amount_max
        ):
            return self.tr("The minimum amount cannot exceed the maximum amount")

        account_id = self._account_combo.currentData()
        if (
            name_pattern is None
            and memo_pattern is None
            and amount_min is None
            and amount_max is None
            and account_id is None
        ):
            return self.tr(
                "A rule needs at least one condition: a name or memo pattern, "
                "an amount bound, or a source account"
            )

        balancing_id = self._balancing_combo.currentData()
        if balancing_id is None:
            return self.tr("Select a balancing account")
        balancing = self._accounts_by_id.get(int(balancing_id))
        if balancing is None:
            return self.tr("The balancing account was not found")
        if balancing.locked:
            return format_placeholders(
                self.tr("Account %1 is locked and cannot take new transactions"),
                repr(balancing.indented_display_name.strip()),
            )
        if account_id is not None and int(account_id) == int(balancing_id):
            return self.tr("The balancing account cannot be the source account")
        return None

    def rule_data(self) -> ImportRuleData:
        """The form's contents as plain values."""
        account_id = self._account_combo.currentData()
        balancing_id = self._balancing_combo.currentData()
        if balancing_id is None:
            raise ValueError(self.tr("Select a balancing account"))
        return ImportRuleData(
            name=self._name_edit.text().strip(),
            enabled=self._enabled_check.isChecked(),
            name_pattern=self._name_pattern_edit.text().strip() or None,
            memo_pattern=self._memo_pattern_edit.text().strip() or None,
            amount_min=_parse_money(self._amount_min_edit.text()),
            amount_max=_parse_money(self._amount_max_edit.text()),
            account_id=int(account_id) if account_id is not None else None,
            balancing_account_id=int(balancing_id),
        )


class ImportRulesDialog(UiStateMixin, QDialog):
    """Lists the import rules and lets the user add, edit, delete, reorder.

    Rules are shown in evaluation order (ascending priority). Move Up
    and Move Down rewrite the priorities so the list order is the
    evaluation order. Double-clicking a row edits it.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Import Rules"))
        self._rules: list[ImportRuleRow] = []

        hint = QLabel(
            self.tr(
                "Rules are evaluated in priority order; lower numbers are "
                "checked first. The first matching rule wins."
            )
        )
        hint.setWordWrap(True)

        self._table = QTableWidget(0, _COLUMN_COUNT)
        self._table.setHorizontalHeaderLabels(
            [
                self.tr("Priority"),
                self.tr("Enabled"),
                self.tr("Name"),
                self.tr("Name pattern"),
                self.tr("Memo pattern"),
                self.tr("Min amount"),
                self.tr("Max amount"),
                self.tr("Source account"),
                self.tr("Balancing account"),
            ]
        )
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self._table.verticalHeader().setVisible(False)
        self._table.horizontalHeader().setSectionResizeMode(
            _COL_NAME, QHeaderView.ResizeMode.Stretch
        )
        self._table.cellDoubleClicked.connect(
            lambda _row, _column: self._edit()
        )

        add_button = QPushButton(self.tr("Add..."))
        edit_button = QPushButton(self.tr("Edit..."))
        delete_button = QPushButton(self.tr("Delete"))
        up_button = QPushButton(self.tr("Move Up"))
        down_button = QPushButton(self.tr("Move Down"))
        close_button = QPushButton(self.tr("Close"))
        add_button.clicked.connect(self._add)
        edit_button.clicked.connect(self._edit)
        delete_button.clicked.connect(self._delete)
        up_button.clicked.connect(lambda: self._move(-1))
        down_button.clicked.connect(lambda: self._move(1))
        close_button.clicked.connect(self.accept)

        button_row = QHBoxLayout()
        button_row.addWidget(add_button)
        button_row.addWidget(edit_button)
        button_row.addWidget(delete_button)
        button_row.addStretch()
        button_row.addWidget(up_button)
        button_row.addWidget(down_button)
        button_row.addWidget(close_button)

        layout = QVBoxLayout(self)
        layout.addWidget(hint)
        layout.addWidget(self._table, 1)
        layout.addLayout(button_row)

        self._reload()
        self.finished.connect(self._save_ui_state)
        self._restore_ui_state()

    def _persist_enabled(self) -> bool:
        return database_module.default_database() is not None

    def _reload(self, select_rule_id: int | None = None) -> None:
        self._rules = fetch_import_rules()
        self._table.setRowCount(len(self._rules))
        for row, rule in enumerate(self._rules):
            values = [
                str(rule.priority + 1),
                self.tr("Yes") if rule.enabled else self.tr("No"),
                rule.name,
                rule.name_pattern or "",
                rule.memo_pattern or "",
                f"{rule.amount_min:,.2f}"
                if rule.amount_min is not None
                else "",
                f"{rule.amount_max:,.2f}"
                if rule.amount_max is not None
                else "",
                rule.account_name or self.tr("Any account"),
                rule.balancing_account_name
                + (f" {LOCK_SYMBOL}" if rule.balancing_locked else ""),
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == _COL_PRIORITY:
                    item.setData(Qt.ItemDataRole.UserRole, rule.id)
                self._table.setItem(row, column, item)
        if select_rule_id is not None:
            for row, rule in enumerate(self._rules):
                if rule.id == select_rule_id:
                    self._table.selectRow(row)
                    break

    def _selected_rule_id(self) -> int | None:
        row = self._table.currentRow()
        if row < 0:
            return None
        item = self._table.item(row, _COL_PRIORITY)
        if item is None:
            return None
        rule_id = item.data(Qt.ItemDataRole.UserRole)
        return int(rule_id) if isinstance(rule_id, int) else None

    def _add(self) -> None:
        dialog = ImportRuleDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            rule_id = create_import_rule(dialog.rule_data())
        except ValueError as exc:
            QMessageBox.warning(self, self.tr("Import Rule"), str(exc))
            return
        self._reload(select_rule_id=rule_id)

    def _edit(self) -> None:
        rule_id = self._selected_rule_id()
        if rule_id is None:
            return
        dialog = ImportRuleDialog(self, rule_id=rule_id)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            update_import_rule(rule_id, dialog.rule_data())
        except ValueError as exc:
            QMessageBox.warning(self, self.tr("Import Rule"), str(exc))
            return
        self._reload(select_rule_id=rule_id)

    def _delete(self) -> None:
        rule_id = self._selected_rule_id()
        if rule_id is None:
            return
        answer = QMessageBox.question(
            self,
            self.tr("Delete Import Rule"),
            self.tr("Delete this import rule?"),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_import_rule(rule_id)
        except ValueError as exc:
            QMessageBox.warning(self, self.tr("Import Rule"), str(exc))
            return
        self._reload()

    def _move(self, delta: int) -> None:
        row = self._table.currentRow()
        if row < 0:
            return
        target = row + delta
        if target < 0 or target >= len(self._rules):
            return
        order = [rule.id for rule in self._rules]
        order[row], order[target] = order[target], order[row]
        try:
            reorder_import_rules(order)
        except ValueError as exc:
            QMessageBox.warning(self, self.tr("Import Rule"), str(exc))
            return
        moved_id = order[target]
        self._reload(select_rule_id=moved_id)
