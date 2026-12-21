from __future__ import annotations

from collections.abc import Sequence
from typing import cast

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core import database as database_module
from app.core.fetch import (
    AccountMenuItem,
    ImportRuleRow,
    fetch_accounts,
    fetch_import_rules,
)
from app.core.modify.import_rules import (
    RuleApplicationResult,
    RuleDecision,
    RuleProposal,
    apply_rule_decisions,
)
from app.i18n import format_placeholders
from app.util import money_item
from app.windows.ui_state import UiStateMixin

# Table columns of the rule-match review table.
_COL_APPLY = 0
_COL_DATE = 1
_COL_AMOUNT = 2
_COL_NAME = 3
_COL_MEMO = 4
_COL_SOURCE = 5
_COL_RULE = 6
_COL_BALANCING = 7
_COL_NOTE = 8
_COLUMN_COUNT = 9


class _RowState:
    """The widgets and decision state for one proposal row."""

    def __init__(
        self,
        proposal: RuleProposal,
        apply_item: QTableWidgetItem,
        combo: QComboBox,
        note_item: QTableWidgetItem,
    ) -> None:
        self.proposal = proposal
        self.apply_item = apply_item
        self.combo = combo
        self.note_item = note_item
        self.rejected = False


def _rule_tooltip(rule: ImportRuleRow | None) -> str:
    """A readable summary of a rule's conditions for the Rule cell."""
    if rule is None:
        return ""
    parts: list[str] = []
    if rule.name_pattern is not None:
        parts.append(
            format_placeholders(
                QCoreApplication.translate(
                    "ApplyRulesDialog", "Name matches /%1/"
                ),
                rule.name_pattern,
            )
        )
    if rule.memo_pattern is not None:
        parts.append(
            format_placeholders(
                QCoreApplication.translate(
                    "ApplyRulesDialog", "Memo matches /%1/"
                ),
                rule.memo_pattern,
            )
        )
    if rule.amount_min is not None or rule.amount_max is not None:
        low = f"{rule.amount_min:,.2f}" if rule.amount_min is not None else "…"
        high = f"{rule.amount_max:,.2f}" if rule.amount_max is not None else "…"
        parts.append(
            format_placeholders(
                QCoreApplication.translate(
                    "ApplyRulesDialog", "Amount between %1 and %2"
                ),
                low,
                high,
            )
        )
    if rule.account_name is not None:
        parts.append(
            format_placeholders(
                QCoreApplication.translate(
                    "ApplyRulesDialog", "Source account %1"
                ),
                rule.account_name,
            )
        )
    return "\n".join(parts)


class ApplyRulesDialog(UiStateMixin, QDialog):
    """Reviews the lines rules propose to book and balance.

    Each row shows the imported line, the rule that matched it, and the
    proposed balancing account. The user can accept the proposal, change
    the balancing account (the only modification offered here), or
    reject it — leaving the record UNMATCHED. Accepting books the line
    and creates its counterpart leg, exactly as the manual Balance With
    action does. The dialog never offers matching or split booking;
    those remain separate manual actions in the Import view.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        proposals: Sequence[RuleProposal] = (),
        header_text: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Rule Matches"))
        self._proposals = list(proposals)
        self._result: RuleApplicationResult | None = None
        self._updating = False
        self._accounts = fetch_accounts()
        self._accounts_by_id: dict[int, AccountMenuItem] = {
            account.id: account for account in self._accounts
        }
        self._rules_by_id = {
            rule.id: rule for rule in fetch_import_rules()
        }
        self._rows: list[_RowState] = []

        if header_text is None:
            header_text = format_placeholders(
                self.tr(
                    "%1 imported lines match rules. Review and apply, "
                    "modify, or reject each."
                ),
                len(self._proposals),
            )
        header = QLabel(header_text)
        header.setWordWrap(True)
        hint = QLabel(
            self.tr(
                "Accept books the line and balances it against the chosen "
                "account. Modify changes the balancing account. Reject "
                "leaves the line unmatched."
            )
        )
        hint.setWordWrap(True)

        self._table = QTableWidget(0, _COLUMN_COUNT)
        self._table.setHorizontalHeaderLabels(
            [
                self.tr("Apply"),
                self.tr("Date"),
                self.tr("Amount"),
                self.tr("Name"),
                self.tr("Memo"),
                self.tr("Source account"),
                self.tr("Rule"),
                self.tr("Balancing account"),
                self.tr("Note"),
            ]
        )
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._table.verticalHeader().setVisible(False)
        header_view = self._table.horizontalHeader()
        header_view.setSectionResizeMode(
            _COL_NAME, QHeaderView.ResizeMode.Stretch
        )
        header_view.setSectionResizeMode(
            _COL_BALANCING, QHeaderView.ResizeMode.ResizeToContents
        )
        header_view.setSectionResizeMode(
            _COL_NOTE, QHeaderView.ResizeMode.ResizeToContents
        )

        self._table.setRowCount(len(self._proposals))
        for row, proposal in enumerate(self._proposals):
            self._fill_row(row, proposal)

        self._table.itemChanged.connect(self._on_item_changed)

        self._summary_label = QLabel()
        accept_all_button = QPushButton(self.tr("Accept All"))
        reject_all_button = QPushButton(self.tr("Reject All"))
        accept_all_button.clicked.connect(self._accept_all)
        reject_all_button.clicked.connect(self._reject_all)

        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Ok
        )
        ok_button = self._buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setText(self.tr("Apply"))
        self._buttons.accepted.connect(self._apply)
        self._buttons.rejected.connect(self.reject)

        button_row = QHBoxLayout()
        button_row.addWidget(accept_all_button)
        button_row.addWidget(reject_all_button)
        button_row.addStretch()
        button_row.addWidget(self._buttons)

        layout = QVBoxLayout(self)
        layout.addWidget(header)
        layout.addWidget(hint)
        layout.addWidget(self._table, 1)
        layout.addWidget(self._summary_label)
        layout.addLayout(button_row)

        for row in range(len(self._rows)):
            self._refresh_row(row)
        self.finished.connect(self._save_ui_state)
        self._restore_ui_state()

    def _persist_enabled(self) -> bool:
        return database_module.default_database() is not None

    def _fill_row(self, row: int, proposal: RuleProposal) -> None:
        apply_item = QTableWidgetItem()
        date_item = QTableWidgetItem(proposal.date.isoformat())
        date_item.setData(Qt.ItemDataRole.UserRole, proposal)
        amount_item = money_item(proposal.amount)
        name_item = QTableWidgetItem(proposal.name or "")
        memo_item = QTableWidgetItem(proposal.memo or "")
        source_item = QTableWidgetItem(proposal.source_account_name)
        rule_item = QTableWidgetItem(
            proposal.rule_name
            or format_placeholders(self.tr("Rule %1"), proposal.rule_id)
        )
        rule_item.setToolTip(
            _rule_tooltip(self._rules_by_id.get(proposal.rule_id))
        )
        note_item = QTableWidgetItem()

        for column, item in (
            (_COL_APPLY, apply_item),
            (_COL_DATE, date_item),
            (_COL_AMOUNT, amount_item),
            (_COL_NAME, name_item),
            (_COL_MEMO, memo_item),
            (_COL_SOURCE, source_item),
            (_COL_RULE, rule_item),
            (_COL_NOTE, note_item),
        ):
            self._table.setItem(row, column, item)

        combo = QComboBox()
        combo.addItem(self.tr("(Select account)"), None)
        for account in self._accounts:
            combo.addItem(account.label, account.id)
            if account.locked:
                model = cast(QStandardItemModel, combo.model())
                item = model.item(combo.count() - 1)
                if item is not None:
                    item.setFlags(Qt.ItemFlag.NoItemFlags)
        if not proposal.balancing_locked:
            index = combo.findData(proposal.balancing_account_id)
            if index >= 0:
                combo.setCurrentIndex(index)
        combo.currentIndexChanged.connect(
            lambda _index, r=row: self._on_combo_changed(r)
        )
        self._table.setCellWidget(row, _COL_BALANCING, combo)

        self._rows.append(
            _RowState(proposal, apply_item, combo, note_item)
        )

    def _row_valid(self, state: _RowState) -> tuple[bool, str | None]:
        """Whether the row can be applied as currently configured."""
        proposal = state.proposal
        if proposal.amount == 0:
            return (
                False,
                self.tr("The line is zero and needs no counterpart"),
            )
        if proposal.source_locked:
            return (
                False,
                format_placeholders(
                    self.tr("Source account %1 is locked"),
                    repr(proposal.source_account_name),
                ),
            )
        selected_id = state.combo.currentData()
        if selected_id is None:
            if proposal.blocked_reason is not None:
                return False, proposal.blocked_reason
            return False, self.tr("Select a balancing account")
        account = self._accounts_by_id.get(int(selected_id))
        if account is None:
            return False, self.tr("The balancing account was not found")
        if account.locked:
            return (
                False,
                format_placeholders(
                    self.tr("Balancing account %1 is locked"),
                    repr(account.indented_display_name.strip()),
                ),
            )
        if int(selected_id) == proposal.source_account_id:
            return (
                False,
                self.tr("The balancing account is the source account"),
            )
        return True, None

    def _refresh_row(self, row: int) -> None:
        state = self._rows[row]
        valid, reason = self._row_valid(state)
        self._updating = True
        if valid:
            state.apply_item.setFlags(
                Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
            )
            state.apply_item.setCheckState(
                Qt.CheckState.Unchecked
                if state.rejected
                else Qt.CheckState.Checked
            )
            if state.rejected:
                note = self.tr("Rejected")
            elif (
                state.combo.currentData() is not None
                and int(state.combo.currentData())
                != state.proposal.balancing_account_id
            ):
                note = self.tr("Modified")
            else:
                note = self.tr("Ready")
            state.note_item.setText(note)
        else:
            state.apply_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            state.apply_item.setCheckState(Qt.CheckState.Unchecked)
            state.note_item.setText(
                format_placeholders(self.tr("Blocked: %1"), reason)
            )
        self._updating = False
        self._update_summary()

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._updating or item.column() != _COL_APPLY:
            return
        row = item.row()
        if row < 0 or row >= len(self._rows):
            return
        state = self._rows[row]
        state.rejected = item.checkState() != Qt.CheckState.Checked
        self._refresh_row(row)

    def _on_combo_changed(self, row: int) -> None:
        if self._updating:
            return
        state = self._rows[row]
        valid, _reason = self._row_valid(state)
        if valid:
            # Actively choosing an account accepts the row again.
            state.rejected = False
        self._refresh_row(row)

    def _update_summary(self) -> None:
        to_apply = 0
        rejected = 0
        blocked = 0
        for state in self._rows:
            valid, _reason = self._row_valid(state)
            if not valid:
                blocked += 1
            elif state.apply_item.checkState() == Qt.CheckState.Checked:
                to_apply += 1
            else:
                rejected += 1
        self._summary_label.setText(
            format_placeholders(
                self.tr("%1 to apply, %2 rejected, %3 blocked."),
                to_apply,
                rejected,
                blocked,
            )
        )

    def _accept_all(self) -> None:
        for state in self._rows:
            valid, _reason = self._row_valid(state)
            if valid:
                state.rejected = False
        for row in range(len(self._rows)):
            self._refresh_row(row)

    def _reject_all(self) -> None:
        for state in self._rows:
            state.rejected = True
        for row in range(len(self._rows)):
            self._refresh_row(row)

    def _apply(self) -> None:
        decisions: list[RuleDecision] = []
        for state in self._rows:
            valid, _reason = self._row_valid(state)
            if (
                valid
                and state.apply_item.checkState() == Qt.CheckState.Checked
            ):
                decisions.append(
                    RuleDecision(
                        state.proposal.import_id,
                        int(state.combo.currentData()),
                    )
                )
            else:
                decisions.append(
                    RuleDecision(state.proposal.import_id, None)
                )
        self._result = apply_rule_decisions(decisions)
        self.accept()

    def application_result(self) -> RuleApplicationResult | None:
        """What applying the decisions did; None if the dialog was cancelled."""
        return self._result
