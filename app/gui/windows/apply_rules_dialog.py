from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core import database as database_module
from app.core.fetch import ImportRuleRow, fetch_import_rules
from app.core.modify.import_rules import (
    RuleApplicationResult,
    RuleDecision,
    RuleProposal,
    apply_rule_decisions,
)
from app.core.types import LOCK_SYMBOL
from app.gui.rule_text import blocked_reason_text, rule_row_label
from app.gui.windows.ui_state import UiStateMixin
from app.i18n import format_placeholders
from app.util import money_item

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
    """The checkbox and note items for one proposal row."""

    def __init__(
        self,
        proposal: RuleProposal,
        apply_item: QTableWidgetItem,
        note_item: QTableWidgetItem,
    ) -> None:
        self.proposal = proposal
        self.apply_item = apply_item
        self.note_item = note_item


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
    proposed balancing account. A checkbox at the left toggles a ready
    line between applying it and leaving it unmatched; inherently
    blocked lines cannot be checked. The rest of the table is read-only.
    Applying books each checked line and balances it against the rule's
    account. The dialog never offers matching or split booking; those
    remain separate manual actions in the Import view.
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
        self._rules_by_id = {
            rule.id: rule for rule in fetch_import_rules()
        }
        self._rows: list[_RowState] = []

        if header_text is None:
            header_text = format_placeholders(
                self.tr(
                    "%1 imported lines match rules. Review the proposals "
                    "and apply them, or cancel."
                ),
                len(self._proposals),
            )
        header = QLabel(header_text)
        header.setWordWrap(True)
        hint = QLabel(
            self.tr(
                "Check a line to apply it; uncheck it to leave it unmatched. "
                "Apply books each checked line and balances it against the "
                "rule's account. Blocked lines cannot be checked. Cancel "
                "leaves everything unchanged."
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
        self._update_summary()

        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Ok
        )
        ok_button = self._buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setText(self.tr("Apply"))
        self._buttons.accepted.connect(self._apply)
        self._buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(header)
        layout.addWidget(hint)
        layout.addWidget(self._table, 1)
        layout.addWidget(self._summary_label)
        layout.addWidget(self._buttons)

        self.finished.connect(self._save_ui_state)
        self._restore_ui_state()

    def _persist_enabled(self) -> bool:
        return database_module.default_database() is not None

    def _fill_row(self, row: int, proposal: RuleProposal) -> None:
        apply_item = QTableWidgetItem()
        if proposal.blocked_reason is None:
            apply_item.setFlags(
                Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsUserCheckable
            )
            apply_item.setCheckState(Qt.CheckState.Checked)
            note = self.tr("Ready")
        else:
            apply_item.setFlags(
                Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
            )
            apply_item.setCheckState(Qt.CheckState.Unchecked)
            note = format_placeholders(
                self.tr("Blocked: %1"),
                blocked_reason_text(
                    proposal.blocked_reason,
                    source_account_name=proposal.source_account_name,
                    balancing_account_name=proposal.balancing_account_name,
                ),
            )

        rule = self._rules_by_id.get(proposal.rule_id)
        rule_item = QTableWidgetItem(rule_row_label(rule) if rule else "")
        rule_item.setToolTip(_rule_tooltip(rule))
        balancing_name = proposal.balancing_account_name
        if proposal.balancing_locked:
            balancing_name = f"{balancing_name} {LOCK_SYMBOL}"
        note_item = QTableWidgetItem(note)
        items = (
            apply_item,
            QTableWidgetItem(proposal.date.isoformat()),
            money_item(proposal.amount),
            QTableWidgetItem(proposal.name or ""),
            QTableWidgetItem(proposal.memo or ""),
            QTableWidgetItem(proposal.source_account_name),
            rule_item,
            QTableWidgetItem(balancing_name),
            note_item,
        )
        for column, item in enumerate(items):
            if column != _COL_APPLY:
                item.setFlags(
                    Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                )
            self._table.setItem(row, column, item)
        self._rows.append(_RowState(proposal, apply_item, note_item))

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != _COL_APPLY:
            return
        row = item.row()
        if row < 0 or row >= len(self._rows):
            return
        state = self._rows[row]
        if state.proposal.blocked_reason is not None:
            return
        if item.checkState() == Qt.CheckState.Checked:
            state.note_item.setText(self.tr("Ready"))
        else:
            state.note_item.setText(self.tr("Blocked"))
        self._update_summary()

    def _update_summary(self) -> None:
        ready = sum(
            1
            for state in self._rows
            if state.proposal.blocked_reason is None
            and state.apply_item.checkState() == Qt.CheckState.Checked
        )
        blocked = len(self._rows) - ready
        self._summary_label.setText(
            format_placeholders(
                self.tr("%1 ready, %2 blocked."),
                ready,
                blocked,
            )
        )

    def _apply(self) -> None:
        decisions = [
            RuleDecision(
                state.proposal.import_id,
                state.proposal.balancing_account_id
                if state.proposal.blocked_reason is None
                and state.apply_item.checkState() == Qt.CheckState.Checked
                else None,
            )
            for state in self._rows
        ]
        self._result = apply_rule_decisions(decisions)
        self.accept()

    def application_result(self) -> RuleApplicationResult | None:
        """What applying the decisions did; None if the dialog was cancelled."""
        return self._result
