from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QMessageBox
from sqlalchemy import select
from sqlalchemy.orm import joinedload

import app.windows.import_rules_dialog as rules_dialog_mod
from app.core.database import initialize
from app.core.fetch import fetch_import_rules
from app.core.modify.import_rules import (
    ImportRuleData,
    create_import_rule,
    preview_import_rules,
)
from app.core.schema import Account, Entry, ImportedTransaction, Transaction
from app.core.types import AccountSide, ImportStatus
from app.windows.apply_rules_dialog import ApplyRulesDialog
from app.windows.import_rules_dialog import (
    ImportRuleDialog,
    ImportRulesDialog,
)


def _db(tmp_path):
    return initialize(
        tmp_path / "test.books",
        [
            Account(name="Cash", side=AccountSide.DEBIT),
            Account(name="Expenses", side=AccountSide.DEBIT),
            Account(name="Other", side=AccountSide.DEBIT),
        ],
    )


def _account_id(db, name: str) -> int:
    with db.session_scope() as session:
        return session.scalars(
            select(Account).where(Account.name == name)
        ).one().id


def _add_imported(
    db,
    account_id: int,
    amount: Decimal,
    name: str | None = "Coffee Shop",
    memo: str | None = None,
) -> int:
    with db.session_scope() as session:
        record = ImportedTransaction(
            account_id=account_id,
            source="QIF",
            source_key=uuid.uuid4().hex,
            date=date(2025, 1, 15),
            amount=amount,
            name=name,
            memo=memo,
            status=ImportStatus.UNMATCHED,
        )
        session.add(record)
        session.flush()
        return record.id


def _rule_data(balancing_account_id: int, **overrides) -> ImportRuleData:
    values = {
        "enabled": True,
        "name_pattern": "coffee",
        "memo_pattern": None,
        "amount_min": None,
        "amount_max": None,
        "account_id": None,
        "balancing_account_id": balancing_account_id,
    }
    values.update(overrides)
    return ImportRuleData(**values)


# --- ImportRuleDialog ---


def test_rule_dialog_requires_a_condition(qtbot, tmp_path):
    _db(tmp_path)
    dialog = ImportRuleDialog()
    qtbot.addWidget(dialog)

    assert not dialog._ok_button.isEnabled()
    dialog._name_pattern_edit.setText("coffee")
    assert dialog._ok_button.isEnabled()
    # No user-authored name field remains.
    assert not hasattr(dialog, "_name_edit")


def test_rule_dialog_rejects_catch_all_and_negation(qtbot, tmp_path):
    _db(tmp_path)
    dialog = ImportRuleDialog()
    qtbot.addWidget(dialog)

    dialog._name_pattern_edit.setText(".*")
    assert not dialog._ok_button.isEnabled()
    assert dialog._error_label.text()

    dialog._name_pattern_edit.setText("^(?!.*amazon).*")
    assert not dialog._ok_button.isEnabled()

    dialog._name_pattern_edit.setText("coffee")
    assert dialog._ok_button.isEnabled()


def test_rule_dialog_rejects_reversed_amounts(qtbot, tmp_path):
    _db(tmp_path)
    dialog = ImportRuleDialog()
    qtbot.addWidget(dialog)

    dialog._name_pattern_edit.setText("coffee")
    dialog._amount_min_edit.setText("10")
    dialog._amount_max_edit.setText("5")
    assert not dialog._ok_button.isEnabled()

    dialog._amount_max_edit.setText("15")
    assert dialog._ok_button.isEnabled()


def test_rule_dialog_rejects_same_source_and_balancing(qtbot, tmp_path):
    db = _db(tmp_path)
    cash = _account_id(db, "Cash")
    dialog = ImportRuleDialog()
    qtbot.addWidget(dialog)

    dialog._name_pattern_edit.setText("coffee")
    dialog._account_combo.setCurrentIndex(dialog._account_combo.findData(cash))
    dialog._balancing_combo.setCurrentIndex(
        dialog._balancing_combo.findData(cash)
    )
    assert not dialog._ok_button.isEnabled()

    expenses = _account_id(db, "Expenses")
    dialog._balancing_combo.setCurrentIndex(
        dialog._balancing_combo.findData(expenses)
    )
    assert dialog._ok_button.isEnabled()


def test_rule_dialog_returns_rule_data(qtbot, tmp_path):
    db = _db(tmp_path)
    expenses = _account_id(db, "Expenses")
    dialog = ImportRuleDialog()
    qtbot.addWidget(dialog)

    dialog._name_pattern_edit.setText("coffee")
    dialog._memo_pattern_edit.setText("fuel")
    dialog._amount_min_edit.setText("-50")
    dialog._amount_max_edit.setText("-10")
    dialog._balancing_combo.setCurrentIndex(
        dialog._balancing_combo.findData(expenses)
    )
    data = dialog.rule_data()
    assert data.name_pattern == "coffee"
    assert data.memo_pattern == "fuel"
    assert data.amount_min == Decimal(-50)
    assert data.amount_max == Decimal(-10)
    assert data.account_id is None
    assert data.balancing_account_id == expenses


def test_rule_dialog_edits_existing_rule(qtbot, tmp_path):
    db = _db(tmp_path)
    expenses = _account_id(db, "Expenses")
    rule_id = create_import_rule(
        _rule_data(expenses, name_pattern="coffee")
    )
    dialog = ImportRuleDialog(rule_id=rule_id)
    qtbot.addWidget(dialog)

    assert dialog._name_pattern_edit.text() == "coffee"
    assert dialog._balancing_combo.currentData() == expenses
    assert dialog._ok_button.isEnabled()


def test_rule_dialog_shows_locked_balancing_account(qtbot, tmp_path):
    db = _db(tmp_path)
    expenses = _account_id(db, "Expenses")
    rule_id = create_import_rule(
        _rule_data(expenses, name_pattern="coffee")
    )
    with db.session_scope() as session:
        session.get(Account, expenses).locked = True
    dialog = ImportRuleDialog(rule_id=rule_id)
    qtbot.addWidget(dialog)

    assert dialog._balancing_combo.currentData() == expenses
    assert not dialog._ok_button.isEnabled()


# --- ImportRulesDialog ---


def test_rules_dialog_lists_and_reorders(qtbot, tmp_path):
    db = _db(tmp_path)
    expenses = _account_id(db, "Expenses")
    first = create_import_rule(
        _rule_data(expenses, name_pattern="coffee")
    )
    second = create_import_rule(
        _rule_data(expenses, name_pattern="tea")
    )
    dialog = ImportRulesDialog()
    qtbot.addWidget(dialog)

    assert dialog._table.rowCount() == 2
    assert dialog._table.columnCount() == 3
    assert dialog._table.item(0, 0).text() == "1"
    assert dialog._table.item(1, 0).text() == "2"
    assert dialog._table.item(0, 2).text() == "Name matches 'coffee' → Expenses"
    assert dialog._table.item(1, 2).text() == "Name matches 'tea' → Expenses"

    dialog._table.selectRow(1)
    dialog._move(-1)
    assert [rule.id for rule in fetch_import_rules()] == [second, first]
    assert dialog._table.item(0, 0).data(Qt.ItemDataRole.UserRole) == second


def test_rules_dialog_deletes_selected(qtbot, tmp_path, monkeypatch):
    db = _db(tmp_path)
    expenses = _account_id(db, "Expenses")
    create_import_rule(_rule_data(expenses, name_pattern="coffee"))
    dialog = ImportRulesDialog()
    qtbot.addWidget(dialog)
    dialog._table.selectRow(0)
    monkeypatch.setattr(
        rules_dialog_mod.QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    dialog._delete()
    assert fetch_import_rules() == []
    assert dialog._table.rowCount() == 0


def test_rules_dialog_adds_rule(qtbot, tmp_path, monkeypatch):
    db = _db(tmp_path)
    expenses = _account_id(db, "Expenses")

    class FakeRuleDialog:
        def __init__(self, parent=None, rule_id=None, defaults=None):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        def rule_data(self):
            return _rule_data(expenses, name_pattern="coffee")

    monkeypatch.setattr(rules_dialog_mod, "ImportRuleDialog", FakeRuleDialog)
    dialog = ImportRulesDialog()
    qtbot.addWidget(dialog)
    dialog._add()
    assert len(fetch_import_rules()) == 1
    assert dialog._table.rowCount() == 1
    assert (
        dialog._table.item(0, 2).text()
        == "Name matches 'coffee' → Expenses"
    )


# --- ApplyRulesDialog ---


def _proposal_setup(tmp_path, *, amount=Decimal("-45.50"), name="Coffee Shop"):
    db = _db(tmp_path)
    cash = _account_id(db, "Cash")
    expenses = _account_id(db, "Expenses")
    other = _account_id(db, "Other")
    record_id = _add_imported(db, cash, amount, name=name)
    create_import_rule(_rule_data(expenses, name_pattern="coffee"))
    proposals = preview_import_rules()
    return db, record_id, expenses, other, proposals


def _record(db, record_id):
    with db.session_scope() as session:
        return session.scalars(
            select(ImportedTransaction)
            .options(
                joinedload(ImportedTransaction.entry)
                .joinedload(Entry.transaction)
                .joinedload(Transaction.entries)
                .joinedload(Entry.account)
            )
            .where(ImportedTransaction.id == record_id)
        ).unique().one()


def test_apply_dialog_accept_books_and_balances(qtbot, tmp_path):
    db, record_id, expenses, _other, proposals = _proposal_setup(tmp_path)
    dialog = ApplyRulesDialog(proposals=proposals)
    qtbot.addWidget(dialog)

    assert dialog._table.rowCount() == 1
    assert dialog._table.item(0, 0).checkState() == Qt.CheckState.Checked
    assert (
        dialog._table.item(0, 6).text()
        == "Name matches 'coffee' → Expenses"
    )
    assert dialog._summary_label.text() == "1 to apply, 0 rejected, 0 blocked."

    dialog._apply()
    result = dialog.application_result()
    assert result is not None
    assert result.applied == 1
    record = _record(db, record_id)
    assert record.status is ImportStatus.MATCHED
    assert record.entry.transaction.is_balanced
    assert any(
        leg.account_id == expenses for leg in record.entry.transaction.entries
    )


def test_apply_dialog_reject_leaves_unmatched(qtbot, tmp_path):
    db, record_id, _expenses, _other, proposals = _proposal_setup(tmp_path)
    dialog = ApplyRulesDialog(proposals=proposals)
    qtbot.addWidget(dialog)

    dialog._table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert dialog._summary_label.text() == "0 to apply, 1 rejected, 0 blocked."
    dialog._apply()
    result = dialog.application_result()
    assert result is not None
    assert result.applied == 0
    assert result.left_unmatched == 1
    assert _record(db, record_id).status is ImportStatus.UNMATCHED


def test_apply_dialog_modify_uses_chosen_account(qtbot, tmp_path):
    db, record_id, _expenses, other, proposals = _proposal_setup(tmp_path)
    dialog = ApplyRulesDialog(proposals=proposals)
    qtbot.addWidget(dialog)

    combo = dialog._table.cellWidget(0, 7)
    combo.setCurrentIndex(combo.findData(other))
    assert dialog._table.item(0, 8).text() == "Modified"
    dialog._apply()
    record = _record(db, record_id)
    assert record.status is ImportStatus.MATCHED
    assert any(
        leg.account_id == other for leg in record.entry.transaction.entries
    )


def test_apply_dialog_blocked_row_can_be_fixed(qtbot, tmp_path):
    db = _db(tmp_path)
    cash = _account_id(db, "Cash")
    expenses = _account_id(db, "Expenses")
    to_lock = _account_id(db, "Other")
    record_id = _add_imported(db, cash, Decimal("-45.50"))
    create_import_rule(_rule_data(to_lock, name_pattern="coffee"))
    with db.session_scope() as session:
        session.get(Account, to_lock).locked = True
    proposals = preview_import_rules()
    dialog = ApplyRulesDialog(proposals=proposals)
    qtbot.addWidget(dialog)

    apply_item = dialog._table.item(0, 0)
    assert not (apply_item.flags() & Qt.ItemFlag.ItemIsUserCheckable)
    assert dialog._table.item(0, 8).text().startswith("Blocked:")
    assert dialog._summary_label.text() == "0 to apply, 0 rejected, 1 blocked."

    combo = dialog._table.cellWidget(0, 7)
    combo.setCurrentIndex(combo.findData(expenses))
    assert apply_item.flags() & Qt.ItemFlag.ItemIsUserCheckable
    assert apply_item.checkState() == Qt.CheckState.Checked
    assert dialog._table.item(0, 8).text() == "Modified"
    dialog._apply()
    record = _record(db, record_id)
    assert record.status is ImportStatus.MATCHED
    assert any(
        leg.account_id == expenses for leg in record.entry.transaction.entries
    )


def test_apply_dialog_accept_and_reject_all(qtbot, tmp_path):
    db = _db(tmp_path)
    cash = _account_id(db, "Cash")
    expenses = _account_id(db, "Expenses")
    _add_imported(db, cash, Decimal(-1), name="coffee one")
    _add_imported(db, cash, Decimal(-2), name="coffee two")
    create_import_rule(_rule_data(expenses, name_pattern="coffee"))
    dialog = ApplyRulesDialog(proposals=preview_import_rules())
    qtbot.addWidget(dialog)

    dialog._reject_all()
    assert dialog._summary_label.text() == "0 to apply, 2 rejected, 0 blocked."
    dialog._accept_all()
    assert dialog._summary_label.text() == "2 to apply, 0 rejected, 0 blocked."


def test_apply_dialog_cancel_changes_nothing(qtbot, tmp_path):
    db, record_id, _expenses, _other, proposals = _proposal_setup(tmp_path)
    dialog = ApplyRulesDialog(proposals=proposals)
    qtbot.addWidget(dialog)

    dialog.reject()
    assert dialog.application_result() is None
    assert _record(db, record_id).status is ImportStatus.UNMATCHED
