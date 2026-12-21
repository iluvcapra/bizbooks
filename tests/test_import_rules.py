from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.database import initialize
from app.core.fetch import (
    fetch_deletable_account_ids,
    fetch_import_rules,
    fetch_rule_candidates,
)
from app.core.modify.accounts import delete_account
from app.core.modify.import_rules import (
    ImportRuleData,
    RuleDecision,
    apply_import_rules,
    apply_rule_decisions,
    create_import_rule,
    delete_import_rule,
    preview_import_rules,
    reorder_import_rules,
    update_import_rule,
)
from app.core.schema import Account, ImportedTransaction, ImportRun
from app.core.types import AccountSide, ImportStatus
from app.ingest.qif import import_qif
from app.ingest.rules import (
    RuleSpec,
    RuleTarget,
    rule_label,
    rule_matches,
    select_rule,
    validate_pattern,
)

TEST_FILES = Path(__file__).parent / "test_files"
BANK_QIF = TEST_FILES / "sample-bank-statement.qif"


def _db(tmp_path):
    return initialize(
        tmp_path / "test.books",
        [Account(name="Cash", side=AccountSide.DEBIT)],
    )


def _account_id(db, name: str) -> int:
    with db.session_scope() as session:
        return session.scalars(
            select(Account).where(Account.name == name)
        ).one().id


def _add_account(
    db, name: str, side: AccountSide = AccountSide.DEBIT, locked: bool = False
) -> int:
    with db.session_scope() as session:
        account = Account(name=name, side=side, locked=locked)
        session.add(account)
        session.flush()
        return account.id


def _add_imported(
    db,
    account_id: int,
    txn_date: date,
    amount: Decimal,
    name: str | None = None,
    memo: str | None = None,
    status: ImportStatus = ImportStatus.UNMATCHED,
    booked_entry: bool = False,
    import_id: int | None = None,
) -> int:
    with db.session_scope() as session:
        record = ImportedTransaction(
            account_id=account_id,
            source="QIF",
            source_key=uuid.uuid4().hex,
            date=txn_date,
            amount=amount,
            name=name,
            memo=memo,
            status=status,
            booked_entry=booked_entry,
            import_id=import_id,
        )
        session.add(record)
        session.flush()
        return record.id


def _add_run(db, account_id: int) -> int:
    with db.session_scope() as session:
        run = ImportRun(file_name="test.qif", account_id=account_id)
        session.add(run)
        session.flush()
        return run.id


def _rule_data(balancing_account_id: int, **overrides) -> ImportRuleData:
    values = {
        "enabled": True,
        "name_pattern": None,
        "memo_pattern": None,
        "amount_min": None,
        "amount_max": None,
        "account_id": None,
        "balancing_account_id": balancing_account_id,
    }
    values.update(overrides)
    return ImportRuleData(**values)


def _record(db, record_id: int) -> ImportedTransaction:
    with db.session_scope() as session:
        return session.get(ImportedTransaction, record_id)


# --- Pure matching ---


def _spec(**overrides) -> RuleSpec:
    values = {
        "id": 1,
        "enabled": True,
        "priority": 0,
        "name_pattern": None,
        "memo_pattern": None,
        "amount_min": None,
        "amount_max": None,
        "account_id": None,
        "balancing_account_id": 2,
    }
    values.update(overrides)
    return RuleSpec(**values)


def _target(**overrides) -> RuleTarget:
    values = {
        "id": 1,
        "account_id": 1,
        "amount": Decimal("-45.50"),
        "name": "Coffee Shop",
        "memo": "Morning fuel",
    }
    values.update(overrides)
    return RuleTarget(**values)


def test_name_pattern_is_case_insensitive_substring():
    rule = _spec(name_pattern="coffee")
    assert rule_matches(rule, _target(name="My COFFEE SHOP"))
    assert not rule_matches(rule, _target(name="Tea House"))


def test_memo_pattern_matches():
    rule = _spec(memo_pattern="fuel")
    assert rule_matches(rule, _target(memo="Morning FUEL"))
    assert not rule_matches(rule, _target(memo="Lunch"))


def test_amount_range_is_inclusive():
    rule = _spec(amount_min=Decimal(-50), amount_max=Decimal(-10))
    assert rule_matches(rule, _target(amount=Decimal(-50)))
    assert rule_matches(rule, _target(amount=Decimal(-10)))
    assert not rule_matches(rule, _target(amount=Decimal("-50.01")))
    assert not rule_matches(rule, _target(amount=Decimal("-9.99")))


def test_source_account_condition():
    rule = _spec(account_id=7)
    assert rule_matches(rule, _target(account_id=7))
    assert not rule_matches(rule, _target(account_id=8))


def test_all_conditions_must_hold():
    rule = _spec(
        name_pattern="coffee",
        memo_pattern="fuel",
        amount_min=Decimal(-50),
        amount_max=Decimal(-10),
        account_id=1,
    )
    assert rule_matches(rule, _target())
    assert not rule_matches(rule, _target(name="Tea"))
    assert not rule_matches(rule, _target(memo="Lunch"))
    assert not rule_matches(rule, _target(amount=Decimal(-5)))
    assert not rule_matches(rule, _target(account_id=2))


def test_select_rule_uses_priority_then_id():
    low = _spec(id=1, priority=1, name_pattern="coffee")
    high = _spec(id=2, priority=0, name_pattern="coffee")
    assert select_rule([low, high], _target()).id == 2
    assert select_rule([high, low], _target()).id == 2


def test_select_rule_skips_disabled():
    disabled = _spec(id=1, priority=0, enabled=False, name_pattern="coffee")
    enabled = _spec(id=2, priority=1, name_pattern="coffee")
    assert select_rule([disabled, enabled], _target()).id == 2


def test_validate_pattern_rejects_invalid_regex():
    assert validate_pattern("(") is not None


def test_validate_pattern_rejects_catch_all():
    assert validate_pattern(".*") is not None
    assert validate_pattern("^.*$") is not None
    assert validate_pattern(".+") is not None


def test_validate_pattern_rejects_negation():
    assert validate_pattern("^(?!.*amazon).*") is not None
    assert validate_pattern("(?<!x)coffee") is not None


def test_validate_pattern_accepts_normal_pattern():
    assert validate_pattern("coffee") is None
    assert validate_pattern(r"^AMZN\s+\d+") is None


# --- Generated rule labels ---


def test_rule_label_name_pattern():
    assert (
        rule_label(
            name_pattern="Rent",
            memo_pattern=None,
            amount_min=None,
            amount_max=None,
            account_name=None,
            balancing_account_name="Rent Expense",
        )
        == "Name matches 'Rent' → Rent Expense"
    )


def test_rule_label_combines_conditions():
    label = rule_label(
        name_pattern="AMZN",
        memo_pattern="order",
        amount_min=Decimal(-100),
        amount_max=Decimal(-10),
        account_name="Cash",
        balancing_account_name="Office Expense",
    )
    assert label == (
        "Name matches 'AMZN', Memo matches 'order', "
        "Amount between -100.00 and -10.00, Source account Cash "
        "→ Office Expense"
    )


def test_rule_label_amount_bounds():
    base = {
        "name_pattern": "x",
        "memo_pattern": None,
        "account_name": None,
        "balancing_account_name": "Expenses",
    }
    assert "Amount is -45.50" in rule_label(
        **base,
        amount_min=Decimal("-45.50"),
        amount_max=Decimal("-45.50"),
    )
    assert "Amount at least -50.00" in rule_label(
        **base, amount_min=Decimal("-50.00"), amount_max=None
    )
    assert "Amount at most -10.00" in rule_label(
        **base, amount_min=None, amount_max=Decimal("-10.00")
    )


def test_fetched_rule_label_uses_account_names(tmp_path):
    db = _db(tmp_path)
    expenses = _add_account(db, "Expenses")
    create_import_rule(_rule_data(expenses, name_pattern="coffee"))
    rule = fetch_import_rules()[0]
    assert rule.label == "Name matches 'coffee' → Expenses"


# --- Rule CRUD and validation ---


def test_create_rule_assigns_priorities(tmp_path):
    db = _db(tmp_path)
    expenses = _add_account(db, "Expenses")
    first = create_import_rule(
        _rule_data(expenses, name_pattern="coffee")
    )
    second = create_import_rule(
        _rule_data(expenses, name_pattern="tea")
    )
    rules = fetch_import_rules()
    assert [(rule.id, rule.priority) for rule in rules] == [
        (first, 0),
        (second, 1),
    ]


def test_create_rule_requires_a_condition(tmp_path):
    db = _db(tmp_path)
    expenses = _add_account(db, "Expenses")
    with pytest.raises(ValueError, match="at least one condition"):
        create_import_rule(_rule_data(expenses))


def test_create_rule_rejects_reversed_amounts(tmp_path):
    db = _db(tmp_path)
    expenses = _add_account(db, "Expenses")
    with pytest.raises(ValueError, match="minimum amount"):
        create_import_rule(
            _rule_data(
                expenses,
                amount_min=Decimal(10),
                amount_max=Decimal(5),
            )
        )


def test_create_rule_rejects_locked_balancing_account(tmp_path):
    db = _db(tmp_path)
    locked = _add_account(db, "Locked", locked=True)
    with pytest.raises(ValueError, match="locked"):
        create_import_rule(_rule_data(locked, name_pattern="coffee"))


def test_create_rule_rejects_same_source_and_balancing(tmp_path):
    db = _db(tmp_path)
    cash = _account_id(db, "Cash")
    with pytest.raises(ValueError, match="source account"):
        create_import_rule(
            _rule_data(cash, name_pattern="coffee", account_id=cash)
        )


def test_update_rule_preserves_priority(tmp_path):
    db = _db(tmp_path)
    expenses = _add_account(db, "Expenses")
    first = create_import_rule(
        _rule_data(expenses, name_pattern="coffee")
    )
    create_import_rule(_rule_data(expenses, name_pattern="tea"))
    update_import_rule(
        first, _rule_data(expenses, name_pattern="cafe")
    )
    rule = next(rule for rule in fetch_import_rules() if rule.id == first)
    assert rule.name_pattern == "cafe"
    assert rule.priority == 0


def test_reorder_rules(tmp_path):
    db = _db(tmp_path)
    expenses = _add_account(db, "Expenses")
    first = create_import_rule(
        _rule_data(expenses, name_pattern="coffee")
    )
    second = create_import_rule(
        _rule_data(expenses, name_pattern="tea")
    )
    reorder_import_rules([second, first])
    assert [rule.id for rule in fetch_import_rules()] == [second, first]
    assert [rule.priority for rule in fetch_import_rules()] == [0, 1]


def test_delete_rule(tmp_path):
    db = _db(tmp_path)
    expenses = _add_account(db, "Expenses")
    rule_id = create_import_rule(
        _rule_data(expenses, name_pattern="coffee")
    )
    delete_import_rule(rule_id)
    assert fetch_import_rules() == []


def test_delete_account_blocked_by_rule(tmp_path):
    db = _db(tmp_path)
    expenses = _add_account(db, "Expenses")
    create_import_rule(_rule_data(expenses, name_pattern="coffee"))
    assert expenses not in fetch_deletable_account_ids()
    with pytest.raises(ValueError, match="import rule"):
        delete_account(expenses)


# --- Preview and application ---


def test_preview_returns_matching_proposal(tmp_path):
    db = _db(tmp_path)
    cash = _account_id(db, "Cash")
    expenses = _add_account(db, "Expenses")
    record_id = _add_imported(
        db, cash, date(2025, 1, 15), Decimal("-45.50"), name="Coffee Shop"
    )
    rule_id = create_import_rule(
        _rule_data(expenses, name_pattern="coffee")
    )
    proposals = preview_import_rules()
    assert len(proposals) == 1
    proposal = proposals[0]
    assert proposal.import_id == record_id
    assert proposal.rule_id == rule_id
    assert proposal.balancing_account_id == expenses
    assert proposal.blocked_reason is None
    # Preview writes nothing.
    assert _record(db, record_id).status is ImportStatus.UNMATCHED


def test_preview_skips_ineligible_records(tmp_path):
    db = _db(tmp_path)
    cash = _account_id(db, "Cash")
    expenses = _add_account(db, "Expenses")
    create_import_rule(_rule_data(expenses, name_pattern="coffee"))
    _add_imported(
        db, cash, date(2025, 1, 1), Decimal(-1), name="coffee",
        status=ImportStatus.TENTATIVE_MATCH,
    )
    _add_imported(
        db, cash, date(2025, 1, 2), Decimal(-2), name="coffee",
        status=ImportStatus.MATCHED,
    )
    _add_imported(
        db, cash, date(2025, 1, 3), Decimal(-3), name="coffee",
        status=ImportStatus.EXCLUDED,
    )
    _add_imported(
        db, cash, date(2025, 1, 4), Decimal(-4), name="coffee",
        booked_entry=True,
    )
    assert preview_import_rules() == []


def test_preview_filters_by_import_run_and_record_ids(tmp_path):
    db = _db(tmp_path)
    cash = _account_id(db, "Cash")
    expenses = _add_account(db, "Expenses")
    create_import_rule(_rule_data(expenses, name_pattern="coffee"))
    run_a = _add_run(db, cash)
    run_b = _add_run(db, cash)
    first = _add_imported(
        db, cash, date(2025, 1, 1), Decimal(-1), name="coffee",
        import_id=run_a,
    )
    second = _add_imported(
        db, cash, date(2025, 1, 2), Decimal(-2), name="coffee",
        import_id=run_b,
    )
    assert [
        p.import_id for p in preview_import_rules(import_run_id=run_a)
    ] == [first]
    assert [
        p.import_id for p in preview_import_rules(record_ids=[second])
    ] == [second]


def test_preview_blocked_reasons(tmp_path):
    db = _db(tmp_path)
    cash = _account_id(db, "Cash")
    expenses = _add_account(db, "Expenses")
    to_lock = _add_account(db, "To Lock")
    locked_source = _add_account(db, "Locked Source")
    create_import_rule(_rule_data(expenses, name_pattern="zero-line"))
    create_import_rule(_rule_data(expenses, name_pattern="locked-source"))
    create_import_rule(_rule_data(to_lock, name_pattern="locked-balance"))
    create_import_rule(_rule_data(cash, name_pattern="same-account"))
    _add_imported(db, cash, date(2025, 1, 1), Decimal(0), name="zero-line")
    _add_imported(
        db,
        locked_source,
        date(2025, 1, 2),
        Decimal(-1),
        name="locked-source",
    )
    _add_imported(
        db, cash, date(2025, 1, 3), Decimal(-2), name="locked-balance"
    )
    _add_imported(
        db, cash, date(2025, 1, 4), Decimal(-3), name="same-account"
    )
    # Lock the accounts after the rules and records were created.
    with db.session_scope() as session:
        session.get(Account, locked_source).locked = True
        session.get(Account, to_lock).locked = True
    proposals = {p.name: p for p in preview_import_rules()}
    assert proposals["zero-line"].blocked_reason is not None
    assert proposals["zero-line"].account_fixable is False
    assert proposals["locked-source"].blocked_reason is not None
    assert proposals["locked-source"].account_fixable is False
    assert proposals["locked-balance"].blocked_reason is not None
    assert proposals["locked-balance"].account_fixable is True
    assert proposals["same-account"].blocked_reason is not None
    assert proposals["same-account"].account_fixable is True


def test_apply_decision_books_and_balances(tmp_path):
    db = _db(tmp_path)
    cash = _account_id(db, "Cash")
    expenses = _add_account(db, "Expenses")
    record_id = _add_imported(
        db, cash, date(2025, 1, 15), Decimal("-45.50"), name="Coffee Shop"
    )
    create_import_rule(_rule_data(expenses, name_pattern="coffee"))
    result = apply_rule_decisions([RuleDecision(record_id, expenses)])
    assert result.applied == 1
    assert result.left_unmatched == 0
    assert result.failed == []
    with db.session_scope() as session:
        record = session.get(ImportedTransaction, record_id)
        assert record.status is ImportStatus.MATCHED
        assert record.booked_entry is True
        entry = record.entry
        assert entry is not None
        txn = entry.transaction
        assert txn.is_balanced
        assert len(txn.entries) == 2
        counterpart = next(
            leg for leg in txn.entries if leg.account_id == expenses
        )
        assert counterpart.amount == Decimal("45.50")


def test_apply_decision_credit_side_signs(tmp_path):
    db = _db(tmp_path)
    card = _add_account(db, "Card", side=AccountSide.CREDIT)
    expenses = _add_account(db, "Expenses")
    record_id = _add_imported(
        db, card, date(2025, 1, 15), Decimal("45.50"), name="Coffee Shop"
    )
    result = apply_rule_decisions([RuleDecision(record_id, expenses)])
    assert result.applied == 1
    with db.session_scope() as session:
        record = session.get(ImportedTransaction, record_id)
        txn = record.entry.transaction
        assert txn.is_balanced
        counterpart = next(
            leg for leg in txn.entries if leg.account_id == expenses
        )
        assert counterpart.amount == Decimal("45.50")


def test_apply_decision_modify_uses_chosen_account(tmp_path):
    db = _db(tmp_path)
    cash = _account_id(db, "Cash")
    expenses = _add_account(db, "Expenses")
    other = _add_account(db, "Other")
    record_id = _add_imported(
        db, cash, date(2025, 1, 15), Decimal("-45.50"), name="Coffee Shop"
    )
    create_import_rule(_rule_data(expenses, name_pattern="coffee"))
    result = apply_rule_decisions([RuleDecision(record_id, other)])
    assert result.applied == 1
    with db.session_scope() as session:
        record = session.get(ImportedTransaction, record_id)
        txn = record.entry.transaction
        assert any(leg.account_id == other for leg in txn.entries)
        assert not any(leg.account_id == expenses for leg in txn.entries)


def test_apply_decision_reject_leaves_unmatched(tmp_path):
    db = _db(tmp_path)
    cash = _account_id(db, "Cash")
    expenses = _add_account(db, "Expenses")
    record_id = _add_imported(
        db, cash, date(2025, 1, 15), Decimal("-45.50"), name="Coffee Shop"
    )
    create_import_rule(_rule_data(expenses, name_pattern="coffee"))
    result = apply_rule_decisions([RuleDecision(record_id, None)])
    assert result.applied == 0
    assert result.left_unmatched == 1
    assert _record(db, record_id).status is ImportStatus.UNMATCHED


def test_apply_decisions_isolates_failures(tmp_path):
    db = _db(tmp_path)
    cash = _account_id(db, "Cash")
    expenses = _add_account(db, "Expenses")
    good = _add_imported(
        db, cash, date(2025, 1, 15), Decimal("-45.50"), name="Coffee Shop"
    )
    zero = _add_imported(
        db, cash, date(2025, 1, 16), Decimal(0), name="Coffee Shop"
    )
    result = apply_rule_decisions(
        [RuleDecision(good, expenses), RuleDecision(zero, expenses)]
    )
    assert result.applied == 1
    assert len(result.failed) == 1
    assert result.failed[0][0] == zero
    assert _record(db, good).status is ImportStatus.MATCHED
    assert _record(db, zero).status is ImportStatus.UNMATCHED


def test_apply_import_rules_wrapper(tmp_path):
    db = _db(tmp_path)
    cash = _account_id(db, "Cash")
    expenses = _add_account(db, "Expenses")
    create_import_rule(_rule_data(expenses, name_pattern="coffee"))
    good = _add_imported(
        db, cash, date(2025, 1, 15), Decimal("-45.50"), name="Coffee Shop"
    )
    zero = _add_imported(
        db, cash, date(2025, 1, 16), Decimal(0), name="Coffee Shop"
    )
    result = apply_import_rules()
    assert result.applied == 1
    assert result.left_unmatched == 1
    assert result.failed == []
    assert _record(db, good).status is ImportStatus.MATCHED
    assert _record(db, zero).status is ImportStatus.UNMATCHED


def test_import_qif_returns_run_id(tmp_path):
    db = _db(tmp_path)
    cash = _account_id(db, "Cash")
    result = import_qif(BANK_QIF, Account(id=cash), db)
    assert result.imported == 20
    assert result.run_id is not None
    # Re-importing skips every line and creates no run.
    again = import_qif(BANK_QIF, Account(id=cash), db)
    assert again.imported == 0
    assert again.run_id is None


def test_fetch_rule_candidates_orders_by_date_then_id(tmp_path):
    db = _db(tmp_path)
    cash = _account_id(db, "Cash")
    later = _add_imported(
        db, cash, date(2025, 1, 20), Decimal(-2), name="later"
    )
    earlier = _add_imported(
        db, cash, date(2025, 1, 10), Decimal(-1), name="earlier"
    )
    assert [row.id for row in fetch_rule_candidates()] == [earlier, later]
