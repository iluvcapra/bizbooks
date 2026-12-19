"""Write operations on accounts, entries, transactions, and contacts."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import NamedTuple

from sqlalchemy import func, select

from app.core.database import session_scope
from app.core.reports.templates import BUILT_IN_TEMPLATES
from app.core.schema import (
    Account,
    Contact,
    Entry,
    ImportedTransaction,
    ImportRun,
    ReportTemplate,
    Transaction,
)
from app.core.types import (
    AccountClass,
    AccountSide,
    Amount,
    ContactKind,
    Debit,
    EntryStatus,
    ImportStatus,
)


class AccountData(NamedTuple):
    """An account's fields as plain values, for creation or update.

    ``parent_id`` is None for a top-level account. The name doubles as a
    colon-delimited path segment in the tree's sort key, so it may hold
    no colon (the schema rejects one). ``locked`` marks the account as
    closed to new transactions. ``account_class`` is the reporting
    classification of a top-level account; it is None for every other
    account (see ``_validate_account_class``).
    """

    name: str
    side: AccountSide
    parent_id: int | None = None
    locked: bool = False
    account_class: AccountClass | None = None


# The refusal the booking paths raise for a locked account: new
# transactions are disallowed, existing ones are untouched.
_LOCKED_MESSAGE = (
    "Account {name!r} is locked and cannot take new transactions"
)


def _clean_account_name(name: str) -> str:
    """Validate and normalize an account name; raises ValueError if unusable."""
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("An account needs a name")
    if ":" in cleaned:
        raise ValueError("An account name cannot contain a colon")
    return cleaned


def _validate_account_class(
    parent_id: int | None, account_class: AccountClass | None
) -> None:
    """Reject an account_class that doesn't match the account's position.

    A top-level account (no parent) must carry a classification: it
    governs its whole branch, so reports route the branch by it. A
    non-root account must not carry one — the root's classification
    already governs it.
    """
    if parent_id is None:
        if account_class is None:
            raise ValueError("A top-level account must have an account class")
    elif account_class is not None:
        raise ValueError("Only top-level accounts can have an account class")


def create_account(data: AccountData) -> int:
    """Persist a new account and return its id.

    Raises ValueError if the name is blank or holds a colon, or if
    *data.parent_id* names an unknown account.
    """
    name = _clean_account_name(data.name)
    _validate_account_class(data.parent_id, data.account_class)
    with session_scope() as session:
        parent = None
        if data.parent_id is not None:
            parent = session.get(Account, data.parent_id)
            if parent is None:
                raise ValueError(f"Account {data.parent_id!r} was not found")
        account = Account(
            name=name,
            side=data.side,
            parent=parent,
            locked=data.locked,
            account_class=data.account_class,
        )
        session.add(account)
        # Assign the id before the scope commits, so it can be returned.
        session.flush()
        return account.id


def _walks_up_to(account: Account, candidate_id: int) -> bool:
    """True when *candidate_id* names *account* or one of its descendants.

    Walks down from the candidate; finding the account on the way means
    the candidate sits inside the account's own subtree.
    """
    stack = [account]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if current.id in seen:
            continue
        seen.add(current.id)
        if current.id == candidate_id:
            return True
        stack.extend(current.children)
    return False


def update_account(account_id: int, data: AccountData) -> None:
    """Rewrite an existing account's fields from *data*.

    Every field is replaced. Raises ValueError if the account id is
    unknown, the name is unusable, the new parent is unknown, or the
    account would be moved under itself (directly or through its own
    subtree).
    """
    name = _clean_account_name(data.name)
    _validate_account_class(data.parent_id, data.account_class)
    with session_scope() as session:
        account = session.get(Account, account_id)
        if account is None:
            raise ValueError(f"Account {account_id!r} was not found")
        parent = None
        if data.parent_id is not None:
            if data.parent_id == account_id:
                raise ValueError("An account cannot be its own parent")
            parent = session.get(Account, data.parent_id)
            if parent is None:
                raise ValueError(f"Account {data.parent_id!r} was not found")
            if _walks_up_to(account, data.parent_id):
                raise ValueError(
                    "An account cannot be moved under one of its own sub-accounts"
                )
        account.name = name
        account.side = data.side
        account.parent = parent
        account.locked = data.locked
        account.account_class = data.account_class


def delete_account(account_id: int) -> None:
    """Delete an unused account: one with no sub-accounts and no entries.

    Deleting a booked or branching account would lose history or orphan
    children, so both are refused. Raises ValueError if the account id
    is unknown or the account is still in use.
    """
    with session_scope() as session:
        account = session.get(Account, account_id)
        if account is None:
            raise ValueError(f"Account {account_id!r} was not found")
        child_count = session.scalar(
            select(func.count())
            .select_from(Account)
            .where(Account.parent_id == account_id)
        )
        if child_count:
            raise ValueError(
                f"Account {account.name!r} still has sub-accounts; "
                "delete them first"
            )
        entry_count = session.scalar(
            select(func.count())
            .select_from(Entry)
            .where(Entry.account_id == account_id)
        )
        if entry_count:
            raise ValueError(
                f"Account {account.name!r} still holds entries and "
                "cannot be deleted"
            )
        session.delete(account)


def set_account_bank_ids(
    account_id: int, bank_id: str | None, acct_id: str | None
) -> None:
    """Record the bank identifiers a QFX import carried on an account.

    A later import whose identifiers match the recorded pair preselects
    the account in the import dialog. Raises ValueError if the account
    id is unknown.
    """
    with session_scope() as session:
        account = session.get(Account, account_id)
        if account is None:
            raise ValueError(f"Account {account_id!r} was not found")
        account.bank_id = bank_id
        account.acct_id = acct_id


class SplitLeg(NamedTuple):
    """One manually-entered counterpart leg, as plain values.

    The amount rides the debit-positive scale used by
    Transaction.is_balanced; add_split_entries converts it to the
    per-account natural-balance sign before storing.
    """

    account_id: int
    amount: Debit
    name: str | None = None
    memo: str | None = None
    reference: str | None = None


def can_counter(transaction_id: int) -> bool:
    """True when *transaction_id* can take exactly one counterpart entry.

    The precondition add_counterpart_entry checks: the transaction must
    exist, hold exactly one entry, and that entry must be non-zero — an
    empty, multi-entry, or already-balanced transaction has nothing for
    a new leg to cancel. The target account is deliberately not checked
    here: menu callers have no account picked yet (and list only
    existing ones), so add_counterpart_entry keeps the account lookup as
    a precondition of the specific call.
    """
    with session_scope() as session:
        txn = session.get(Transaction, transaction_id)
        if txn is None or len(txn.entries) != 1:
            return False
        # The single entry's signed amount on the debit-positive scale
        # is zero exactly when the entry's own amount is zero.
        return txn.entries[0].amount != 0


def add_counterpart_entry(transaction_id: int, account_id: int) -> Amount:
    """Book the counterpart entry that balances a one-entry transaction.

    *transaction_id* must hold exactly one entry, and exactly one new leg
    is booked against *account_id* to cancel it. The new leg copies the
    base entry's name and memo. The single entry's signed amount on the debit-positive scale
    used by Transaction.is_balanced is the whole imbalance; amounts on
    credit-side accounts run opposite to debits, so their sign flips.
    Returns the amount written. Raises ValueError if can_counter rejects
    *transaction_id*, if *account_id* is unknown, or if *account_id* is
    locked.
    """
    if not can_counter(transaction_id):
        raise ValueError(
            f"Transaction {transaction_id!r} cannot be countered: it must "
            "hold exactly one non-zero entry"
        )
    with session_scope() as session:
        account = session.get(Account, account_id)
        if account is None:
            raise ValueError(f"Account {account_id!r} was not found")
        if account.locked:
            raise ValueError(_LOCKED_MESSAGE.format(name=account.name))
        txn = session.get(Transaction, transaction_id)
        if txn is None:
            # can_counter passed a moment ago in its own session; only a
            # concurrent deletion between the two could trip this.
            raise ValueError(f"Transaction {transaction_id!r} was not found")
        entry = txn.entries[0]
        # The single entry's signed amount on the debit-positive scale.
        imbalance: Debit = (
            entry.amount
            if entry.account.side == AccountSide.DEBIT
            else -entry.amount
        )
        # The new leg must contribute -imbalance; credit-side accounts
        # store the opposite sign, so the raw amount flips with the side.
        amount: Amount = (
            -imbalance if account.side == AccountSide.DEBIT else imbalance
        )
        session.add(
            Entry(
                amount=amount,
                name=entry.name,
                memo=entry.memo,
                account=account,
                transaction=txn,
            )
        )
    return amount


def add_split_entries(transaction_id: int, legs: Sequence[SplitLeg]) -> None:
    """Book *legs* as new entries on *transaction_id*.

    Each leg's amount is given on the debit-positive scale used by
    Transaction.is_balanced: amounts on credit-side accounts run opposite
    to debits, so their stored sign flips. Raises ValueError if the
    transaction or any account is unknown, or if any leg's account is
    locked.
    """
    with session_scope() as session:
        txn = session.get(Transaction, transaction_id)
        if txn is None:
            raise ValueError(f"Transaction {transaction_id!r} was not found")
        for leg in legs:
            account = session.get(Account, leg.account_id)
            if account is None:
                raise ValueError(f"Account {leg.account_id!r} was not found")
            if account.locked:
                raise ValueError(_LOCKED_MESSAGE.format(name=account.name))
            # The stored amount must contribute leg.amount on the
            # debit-positive scale; credit-side accounts store the
            # opposite sign.
            amount: Amount = (
                leg.amount
                if account.side == AccountSide.DEBIT
                else -leg.amount
            )
            session.add(
                Entry(
                    amount=amount,
                    name=leg.name,
                    memo=leg.memo,
                    reference=leg.reference,
                    account=account,
                    transaction=txn,
                )
            )


def create_transaction(date: date, legs: Sequence[SplitLeg]) -> int:
    """Create a new transaction carrying *legs*; returns its id.

    Each leg's amount is given on the debit-positive scale used by
    Transaction.is_balanced: amounts on credit-side accounts run opposite
    to debits, so their stored sign flips. Raises ValueError if any
    account is unknown or locked; the whole creation rolls back in that
    case, so no partial transaction is left behind.
    """
    with session_scope() as session:
        txn = Transaction(date=date)
        session.add(txn)
        for leg in legs:
            account = session.get(Account, leg.account_id)
            if account is None:
                raise ValueError(f"Account {leg.account_id!r} was not found")
            if account.locked:
                raise ValueError(_LOCKED_MESSAGE.format(name=account.name))
            # The stored amount must contribute leg.amount on the
            # debit-positive scale; credit-side accounts store the
            # opposite sign.
            amount: Amount = (
                leg.amount
                if account.side == AccountSide.DEBIT
                else -leg.amount
            )
            session.add(
                Entry(
                    amount=amount,
                    name=leg.name,
                    memo=leg.memo,
                    reference=leg.reference,
                    account=account,
                    transaction=txn,
                )
            )
        # Assign the transaction's id so it can be returned.
        session.flush()
        return txn.id


class EntryUpdate(NamedTuple):
    """One entry's rewritten fields, as plain values.

    ``amount`` rides the stored natural-balance scale, like every other
    stored amount; the fields replace whatever the entry held, so a
    cleared field is written as None.
    """

    entry_id: int
    account_id: int
    name: str | None
    memo: str | None
    reference: str | None
    amount: Amount


def update_transaction_entries(updates: Sequence[EntryUpdate]) -> None:
    """Rewrite the listed entries' fields in one session.

    Raises ValueError if any entry id or account id is unknown, or if an
    update moves its entry onto a locked account.
    """
    with session_scope() as session:
        for update in updates:
            entry = session.get(Entry, update.entry_id)
            if entry is None:
                raise ValueError(f"Entry {update.entry_id!r} was not found")
            account = session.get(Account, update.account_id)
            if account is None:
                raise ValueError(
                    f"Account {update.account_id!r} was not found"
                )
            # Moving an entry onto a locked account books it there; an
            # entry already on the locked account is merely rewritten.
            if entry.account_id != update.account_id and account.locked:
                raise ValueError(_LOCKED_MESSAGE.format(name=account.name))
            entry.account = account
            entry.name = update.name
            entry.memo = update.memo
            entry.reference = update.reference
            entry.amount = update.amount


def delete_entries(entry_ids: Sequence[int]) -> None:
    """Delete the listed entries in one session.

    Raises ValueError if any entry id is unknown, or if any entry is a
    confirmed bank record: the Entry mapper refuses to delete cleared or
    reconciled entries, and the whole session rolls back.
    """
    with session_scope() as session:
        for entry_id in entry_ids:
            entry = session.get(Entry, entry_id)
            if entry is None:
                raise ValueError(f"Entry {entry_id!r} was not found")
            session.delete(entry)


def delete_transaction(transaction_id: int) -> None:
    """Delete the transaction, cascading its entries away with it.

    Raises ValueError if the transaction id is unknown. The cascade
    deletes the entries with the transaction, and confirmed entries
    (cleared or reconciled) block it — the Entry mapper refuses to
    delete them — so a transaction still holding any also raises.
    """
    with session_scope() as session:
        txn = session.get(Transaction, transaction_id)
        if txn is None:
            raise ValueError(f"Transaction {transaction_id!r} was not found")
        session.delete(txn)


def update_transaction_date(transaction_id: int, new_date: date) -> None:
    """Rewrite the transaction's own date.

    The date belongs to the transaction, not its entries, so moving it
    leaves every leg in place. Raises ValueError if the transaction id
    is unknown.
    """
    with session_scope() as session:
        txn = session.get(Transaction, transaction_id)
        if txn is None:
            raise ValueError(f"Transaction {transaction_id!r} was not found")
        txn.date = new_date


def set_entry_status(entry_id: int, status: EntryStatus) -> None:
    """Set an entry's status flag.

    The status is an EntryStatus: UNSET, CLEARED, or RECONCILED. Raises
    ValueError if the entry id is unknown.
    """
    with session_scope() as session:
        entry = session.get(Entry, entry_id)
        if entry is None:
            raise ValueError(f"Entry {entry_id!r} was not found")
        entry.status = status


def unmatch_import(import_id: int) -> None:
    """Unlink an imported record from its counterpart entry.

    Unmatching only unlinks: both the record and the entry survive. The
    record returns to UNMATCHED, so the review UI can match it again,
    book it again, or ignore it; re-importing the file skips the line,
    record and all. A match's backfill is reverted on the entry it wrote
    — status demoted past CLEARED, and the FITID/reference/name/memo
    filled only where the entry held none — leaving the user's own edits
    alone; an entry booked from the record is left entirely alone, as it
    carries the line's fields of its own. Raises ValueError if the id is
    unknown or the record is not MATCHED.
    """
    with session_scope() as session:
        record = session.get(ImportedTransaction, import_id)
        if record is None:
            raise ValueError(
                f"Imported transaction {import_id!r} was not found"
            )
        if record.status is not ImportStatus.MATCHED or record.entry_id is None:
            raise ValueError(
                f"Imported transaction {import_id!r} is not matched to an entry"
            )
        if not record.booked_entry and record.entry is not None:
            # Revert what the match wrote, leaving user changes alone.
            # A booked entry carries the line's fields of its own and is
            # left alone.
            entry = record.entry
            # Entry.status holds the enum's character, not the member;
            # compare by equality, as the deletion guard does.
            if entry.status == EntryStatus.CLEARED:
                entry.status = EntryStatus.UNSET
            if record.fitid is not None and entry.fitid == record.fitid:
                entry.fitid = None
            if (
                record.reference is not None
                and entry.reference == record.reference
            ):
                entry.reference = None
            if record.name is not None and entry.name == record.name:
                entry.name = None
            if record.memo is not None and entry.memo == record.memo:
                entry.memo = None
        record.entry = None
        record.status = ImportStatus.UNMATCHED


def _backfill_confirmed_entry(
    entry: Entry,
    fitid: str | None,
    reference: str | None,
    name: str | None,
    memo: str | None,
) -> None:
    """Mark an entry as confirmed by the bank line it matches.

    The entry becomes CLEARED — unless reconciled, which is locked — and
    picks up the line's FITID, reference, name, and memo where it holds
    none. The user's own text stays theirs; unmatching reverts what this
    writes. Entry.status holds the enum's character, not the member, so
    the comparison uses equality, as the deletion guard does.
    """
    if entry.status != EntryStatus.RECONCILED:
        entry.status = EntryStatus.CLEARED
    if fitid is not None and entry.fitid is None:
        entry.fitid = fitid
    if reference is not None and entry.reference is None:
        entry.reference = reference
    if name is not None and entry.name is None:
        entry.name = name
    if memo is not None and entry.memo is None:
        entry.memo = memo


def approve_tentative_match(import_id: int) -> None:
    """Approve a tentative match, confirming the entry the import found.

    The suggested entry is backfilled as the line's confirmation —
    cleared unless reconciled, taking the line's FITID and reference
    where empty — and the record becomes MATCHED. The approval is refused
    if the entry has since been claimed by another matched line: one
    entry stands for at most one bank line. Raises ValueError if the id
    is unknown, the record is not a tentative match, or its suggested
    entry is gone or already claimed.
    """
    with session_scope() as session:
        record = session.get(ImportedTransaction, import_id)
        if record is None:
            raise ValueError(
                f"Imported transaction {import_id!r} was not found"
            )
        if record.status is not ImportStatus.TENTATIVE_MATCH:
            raise ValueError(
                f"Imported transaction {import_id!r} is not a tentative match"
            )
        entry = record.entry
        if entry is None:
            raise ValueError(
                f"Imported transaction {import_id!r} has no suggested entry"
            )
        # One entry stands for at most one bank line: refuse if another
        # matched line already claims it.
        claimed = session.scalar(
            select(func.count())
            .select_from(ImportedTransaction)
            .where(
                ImportedTransaction.entry_id == entry.id,
                ImportedTransaction.status == ImportStatus.MATCHED,
            )
        )
        if claimed:
            raise ValueError(
                f"Entry {entry.id!r} already stands for another imported line"
            )
        _backfill_confirmed_entry(
            entry, record.fitid, record.reference, record.name, record.memo
        )
        record.status = ImportStatus.MATCHED


def book_import(import_id: int) -> int:
    """Book an awaiting-review line as a fresh entry and link it.

    The entry carries the line's own fields — date, amount, name, memo,
    reference, and FITID — cleared as an import would book it, and the
    account's locked guard applies here as everywhere new transactions
    land. A tentative match is released first: booking decides the line
    needs a fresh entry, so the suggested counterpart is let go — it was
    never modified, so there is nothing to revert. Returns the id of the
    new transaction, so a caller can open it (e.g. in the split dialog)
    to add counterpart legs. Raises ValueError if the id is unknown or
    the record is not awaiting review.
    """
    with session_scope() as session:
        record = session.get(ImportedTransaction, import_id)
        if record is None:
            raise ValueError(
                f"Imported transaction {import_id!r} was not found"
            )
        if record.status not in (
            ImportStatus.UNMATCHED,
            ImportStatus.TENTATIVE_MATCH,
        ):
            raise ValueError(
                f"Imported transaction {import_id!r} is not awaiting review"
            )
        account = record.account
        if account.locked:
            raise ValueError(_LOCKED_MESSAGE.format(name=account.name))
        # Release a tentative match: booking decides the line needs a
        # fresh entry, so the suggested counterpart is let go.
        record.entry = None
        txn = Transaction(date=record.date)
        entry = Entry(
            amount=record.amount,
            name=record.name,
            memo=record.memo,
            fitid=record.fitid,
            reference=record.reference,
            status=EntryStatus.CLEARED,
        )
        entry.transaction = txn
        account.entries.append(entry)
        record.entry = entry
        record.status = ImportStatus.MATCHED
        record.booked_entry = True
        # Assign the transaction's id so it can be returned.
        session.flush()
        return txn.id


def ignore_import(import_id: int) -> None:
    """Mark an awaiting-review line as ignored; no counterpart entry.

    A tentative match is released first: ignoring decides the line needs
    no counterpart, so the suggested entry is let go — it was never
    modified. Raises ValueError if the id is unknown or the record is
    not awaiting review — a matched line must be unmatched first.
    """
    with session_scope() as session:
        record = session.get(ImportedTransaction, import_id)
        if record is None:
            raise ValueError(
                f"Imported transaction {import_id!r} was not found"
            )
        if record.status not in (
            ImportStatus.UNMATCHED,
            ImportStatus.TENTATIVE_MATCH,
        ):
            raise ValueError(
                f"Imported transaction {import_id!r} is not awaiting review"
            )
        record.entry = None
        record.status = ImportStatus.IGNORED


def restore_import(import_id: int) -> None:
    """Return an ignored line to awaiting review.

    Raises ValueError if the id is unknown or the record is not ignored.
    """
    with session_scope() as session:
        record = session.get(ImportedTransaction, import_id)
        if record is None:
            raise ValueError(
                f"Imported transaction {import_id!r} was not found"
            )
        if record.status is not ImportStatus.IGNORED:
            raise ValueError(
                f"Imported transaction {import_id!r} is not ignored"
            )
        record.status = ImportStatus.UNMATCHED


def match_import(import_id: int, entry_id: int) -> None:
    """Link an awaiting-review line to an existing entry.

    The entry must sit on the line's account and not already stand for
    another matched imported line: one entry is at most one bank line.
    A tentative match is replaced — the suggested entry is let go, it was
    never modified, and the newly picked one takes its place. The entry
    is backfilled as the line's confirmation — cleared unless reconciled,
    taking the line's FITID and reference where empty — and the record
    becomes MATCHED without booking anything new. Raises ValueError if
    the record is not awaiting review, the entry is unknown or sits on
    another account, or it is already claimed by another matched line.
    """
    with session_scope() as session:
        record = session.get(ImportedTransaction, import_id)
        if record is None:
            raise ValueError(
                f"Imported transaction {import_id!r} was not found"
            )
        if record.status not in (
            ImportStatus.UNMATCHED,
            ImportStatus.TENTATIVE_MATCH,
        ):
            raise ValueError(
                f"Imported transaction {import_id!r} is not awaiting review"
            )
        entry = session.get(Entry, entry_id)
        if entry is None:
            raise ValueError(f"Entry {entry_id!r} was not found")
        if entry.account_id != record.account_id:
            raise ValueError(
                f"Entry {entry_id!r} must sit on the line's account"
            )
        # One entry stands for at most one bank line: refuse if another
        # matched line already claims it. Tentative matches do not claim
        # an entry, so they never block a match.
        claimed = session.scalar(
            select(func.count())
            .select_from(ImportedTransaction)
            .where(
                ImportedTransaction.entry_id == entry_id,
                ImportedTransaction.status == ImportStatus.MATCHED,
            )
        )
        if claimed:
            raise ValueError(
                f"Entry {entry_id!r} already stands for another imported line"
            )
        _backfill_confirmed_entry(
            entry, record.fitid, record.reference, record.name, record.memo
        )
        record.entry = entry
        record.status = ImportStatus.MATCHED


def undo_import(import_id: int) -> int:
    """Undo a whole import run: remove the records it created.

    This is the deliberate reversal of an import — distinct from Unmatch,
    which is a per-line review action that keeps both sides alive. Every
    record the run created is removed, whatever its state, and the run
    itself goes too, so re-importing the file can recreate them. Entries
    are never touched: an import books nothing, and a tentative match
    leaves its suggested entry unmodified, so there is nothing to undo on
    the ledger side. Returns the number of records undone.

    Raises ValueError if the id is unknown.
    """
    with session_scope() as session:
        run = session.get(ImportRun, import_id)
        if run is None:
            raise ValueError(f"Import run {import_id!r} was not found")
        records = session.scalars(
            select(ImportedTransaction).where(
                ImportedTransaction.import_id == import_id
            )
        ).all()
        removed = 0
        for record in records:
            session.delete(record)
            removed += 1
        session.delete(run)
        return removed


class ContactData(NamedTuple):
    """A contact's fields as plain values, for creation.

    Optional fields are None when the contact has no value for them;
    the caller decides what counts as blank (the contact dialog strips
    whitespace before building one).
    """

    name: str
    kind: ContactKind
    email: str | None = None
    website: str | None = None
    main_phone: str | None = None
    mobile_phone: str | None = None
    address_line_1: str | None = None
    address_line_2: str | None = None
    city: str | None = None
    region: str | None = None
    postal_code: str | None = None
    country: str | None = None
    notes: str | None = None


def create_contact(data: ContactData) -> int:
    """Persist a new contact and return its id.

    Raises ValueError if the name is blank: a contact without a name
    cannot be found in the address book.
    """
    name = data.name.strip()
    if not name:
        raise ValueError("A contact needs a name")
    with session_scope() as session:
        contact = Contact(
            name=name,
            kind=data.kind,
            email=data.email,
            website=data.website,
            main_phone=data.main_phone,
            mobile_phone=data.mobile_phone,
            address_line_1=data.address_line_1,
            address_line_2=data.address_line_2,
            city=data.city,
            region=data.region,
            postal_code=data.postal_code,
            country=data.country,
            notes=data.notes,
        )
        session.add(contact)
        # Assign the id before the scope commits, so it can be returned.
        session.flush()
        return contact.id


def update_contact(contact_id: int, data: ContactData) -> None:
    """Rewrite an existing contact's fields from *data*.

    Every field is replaced, so a field left blank in *data* clears the
    contact's value for it. Raises ValueError if the contact id is
    unknown or the name is blank.
    """
    name = data.name.strip()
    if not name:
        raise ValueError("A contact needs a name")
    with session_scope() as session:
        contact = session.get(Contact, contact_id)
        if contact is None:
            raise ValueError(f"Contact {contact_id!r} was not found")
        contact.name = name
        contact.kind = data.kind
        contact.email = data.email
        contact.website = data.website
        contact.main_phone = data.main_phone
        contact.mobile_phone = data.mobile_phone
        contact.address_line_1 = data.address_line_1
        contact.address_line_2 = data.address_line_2
        contact.city = data.city
        contact.region = data.region
        contact.postal_code = data.postal_code
        contact.country = data.country
        contact.notes = data.notes


class ReportTemplateData(NamedTuple):
    """A report template's fields as plain values, for creation or update."""

    name: str
    source: str = ""


def _clean_template_name(name: str) -> str:
    """Validate and normalize a report template name."""
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("A report template needs a name")
    return cleaned


def _ensure_unique_template_name(
    session, name: str, exclude_id: int | None = None
) -> None:
    """Raise ValueError if another template already carries *name*."""
    stmt = select(ReportTemplate.id).where(ReportTemplate.name == name)
    if exclude_id is not None:
        stmt = stmt.where(ReportTemplate.id != exclude_id)
    if session.scalars(stmt).first() is not None:
        raise ValueError(f"A report template named {name!r} already exists")


def create_report_template(data: ReportTemplateData) -> int:
    """Persist a new user report template and return its id.

    Raises ValueError if the name is blank or already used by another
    template in the document.
    """
    name = _clean_template_name(data.name)
    with session_scope() as session:
        _ensure_unique_template_name(session, name)
        template = ReportTemplate(
            name=name, source=data.source, built_in=False
        )
        session.add(template)
        session.flush()
        return template.id


def update_report_template(
    template_id: int, data: ReportTemplateData
) -> None:
    """Rewrite an existing report template's name and source from *data*.

    Raises ValueError if the template id is unknown, the name is blank,
    or another template already carries the name.
    """
    name = _clean_template_name(data.name)
    with session_scope() as session:
        template = session.get(ReportTemplate, template_id)
        if template is None:
            raise ValueError(f"Report template {template_id!r} was not found")
        _ensure_unique_template_name(session, name, exclude_id=template_id)
        template.name = name
        template.source = data.source


def delete_report_template(template_id: int) -> None:
    """Delete a user report template.

    Built-in templates cannot be deleted — they can be edited or reset
    to their factory source instead. Raises ValueError if the id is
    unknown or the template is built-in.
    """
    with session_scope() as session:
        template = session.get(ReportTemplate, template_id)
        if template is None:
            raise ValueError(f"Report template {template_id!r} was not found")
        if template.built_in:
            raise ValueError("Built-in report templates cannot be deleted")
        session.delete(template)


def reset_report_template(template_id: int) -> None:
    """Restore a built-in template's factory source, keeping its name.

    Raises ValueError if the id is unknown, the template is not
    built-in, or no factory template matches its current name.
    """
    with session_scope() as session:
        template = session.get(ReportTemplate, template_id)
        if template is None:
            raise ValueError(f"Report template {template_id!r} was not found")
        if not template.built_in:
            raise ValueError("Only built-in report templates can be reset")
        factory = next(
            (t for t in BUILT_IN_TEMPLATES if t.name == template.name), None
        )
        if factory is None:
            raise ValueError(
                f"No factory template named {template.name!r}"
            )
        template.source = factory.source