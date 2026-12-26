from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from PySide6.QtCore import QCoreApplication
from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    case,
    delete,
    event,
    func,
    select,
    update,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
)

from app.core.types import (
    CONFIRMED_STATUSES,
    AccountClass,
    AccountSide,
    Amount,
    Cents,
    ContactKind,
    GzipStorage,
    ImportStatus,
    Json,
    ReceiptStatus,
    ReconciliationStatus,
)
from app.i18n import format_placeholders

# Deterministic names for constraints and indexes keep schema comparison
# and SQLite batch table rebuilds predictable across migrations.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Declarative base for the app's schema."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def _account_balance_sql(cls):
    """SQL expression for Account.balance.

    Sums the raw stored hundredths, then re-tags with Cents so query
    results arrive as Decimal base units, matching the Python side.
    References Entry, which is defined below this function.
    """
    return (
        select(func.coalesce(func.sum(Entry.amount), 0))
        .where(Entry.account_id == cls.id)
        .scalar_subquery()
        .cast(Cents())
    )


class Account(Base):
    """One account in the chart of accounts.

    Branch accounts carry children; leaf accounts carry a balance. Every
    account declares its own side — a leaf's side need not match its
    parent's, as with contra accounts. ``is_cash`` marks the accounts
    usable as the payment side of a receipt: cash, bank, and credit card
    accounts.
    """

    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))

    side: Mapped[AccountSide] = mapped_column(SAEnum(AccountSide, name="account_side"))

    # The reporting classification of a root account. Non-root accounts
    # never carry it — the root's classification governs its whole branch
    # — so the column is nullable; validation in app.core.modify.accounts requires
    # every root to carry one.
    account_class: Mapped[AccountClass | None] = mapped_column(
        SAEnum(AccountClass, name="account_class")
    )
    
    # A locked account refuses new transactions: the booking paths in
    # app.core.modify.accounts and the importers reject anything landing on it,
    # and the account pickers disable it. Existing entries are untouched.
    locked: Mapped[bool] = mapped_column(default=False)

    # Marks an account usable as the payment side of a receipt: cash,
    # bank, and credit card accounts. The receipt dialog offers only
    # these for purchases and refunds.
    is_cash: Mapped[bool] = mapped_column(default=False)
    
    # The bank identifiers a QFX statement carries — BANKID and ACCTID
    # in its account block. Recorded when a QFX is imported into the
    # account; a later import whose identifiers match the recorded pair
    # preselects the account in the import dialog.
    bank_id: Mapped[str | None] = mapped_column(String(255))
    acct_id: Mapped[str | None] = mapped_column(String(255))

    parent_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    parent: Mapped[Account | None] = relationship(
        back_populates="children", remote_side="Account.id"
    )
    children: Mapped[list[Account]] = relationship(
        back_populates="parent", cascade="all, delete-orphan"
    )
    entries: Mapped[list[Entry]] = relationship(
        back_populates="account", cascade="all, delete-orphan"
    )
    imports: Mapped[list[ImportedTransaction]] = relationship(
        back_populates="account", cascade="all, delete-orphan"
    )
    import_runs: Mapped[list[ImportRun]] = relationship(
        back_populates="account", cascade="all, delete-orphan"
    )
    reconciliations: Mapped[list[Reconciliation]] = relationship(
        back_populates="account", cascade="all, delete-orphan"
    )

    # Account names double as colon-delimited path segments in the sort
    # key built by fetch_account_rows, so the database itself rejects
    # names containing a colon.
    __table_args__ = (
        CheckConstraint(~name.contains(":"), name="name_has_no_colon"),
    )

    @hybrid_property
    def balance(self) -> Amount:
        """Sum of this account's entry amounts; zero when it has none."""
        return sum((entry.amount for entry in self.entries), Decimal(0))

    # Attach the SQL expression to the hybrid. Equivalent to decorating a
    # second ``def balance(cls)`` with @balance.expression, but avoiding
    # the duplicate name that trips type checkers.
    balance = balance.expression(_account_balance_sql)


class Entry(Base):
    """One leg of a transaction, booked against a single account.

    An Entry changes the balance of its account: a positive amount
    increases it, a negative amount decreases it. The date belongs to the
    parent Transaction, not to the entry.
    """

    __tablename__ = "entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Convention: the sign is relative to the account's natural balance
    # (positive increases it), not to debit/credit status. A positive
    # amount is a debit on a DEBIT-side account but a credit on a
    # CREDIT-side one; flip credit-side signs before summing amounts
    # across accounts (see Transaction.is_balanced).
    amount: Mapped[Amount] = mapped_column(Cents(), default=Decimal(0))
    name: Mapped[str | None] = mapped_column(String(255))
    memo: Mapped[str | None] = mapped_column(Text)
    fitid: Mapped[str | None] = mapped_column(String(255))
    reference: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(1), default=" ")

    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    account: Mapped[Account] = relationship(back_populates="entries")

    transaction_id: Mapped[int] = mapped_column(ForeignKey("transactions.id"))
    transaction: Mapped[Transaction] = relationship(back_populates="entries")

    __table_args__ = (
        CheckConstraint(
            status.in_([" ", "C", "R"]), name="status_is_valid"
        ),
    )


@event.listens_for(Entry, "before_delete")
def _block_deletion_of_confirmed_entries(mapper, connection, target):
    """Cleared and reconciled entries are confirmed bank records.

    Deleting one would desync the account from the bank, so the mapper
    refuses — cascades included.
    """
    if target.status in CONFIRMED_STATUSES:
        raise ValueError(
            format_placeholders(
                QCoreApplication.translate(
                    "entries", "Entry %1 is %2 and may not be deleted"
                ),
                repr(target.id),
                target.status,
            )
        )


class ImportRun(Base):
    """One import operation: a statement file booked into an account.

    Every record an import creates belongs to the run it came from, so a
    whole import can be undone at once — the entries it booked are
    removed, the backfills it wrote are reverted, and the records go —
    instead of reversing it line by line.
    """

    __tablename__ = "imports"

    id: Mapped[int] = mapped_column(primary_key=True)
    # The statement file's name, for the undo confirmation to show.
    file_name: Mapped[str] = mapped_column(String(255))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    account: Mapped[Account] = relationship(back_populates="import_runs")
    imported_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(UTC)
    )


class ImportedTransaction(Base):
    """Permanent record of one line parsed from a QFX or QIF import.

    The record outlives the ledger: it remembers the bank's side of a
    transaction even after the entry it matched or was booked to is
    edited, moved, or unlinked, so re-importing a file can never process
    the same line twice and the app can offer to undo what an import did.
    ``source_key`` is the identity the line is tracked by — the bank's
    FITID on a QFX line that carries one, a hash of the file's fields
    otherwise — unique per account. A new line starts life awaiting the
    user's decision: as a TENTATIVE_MATCH pointing at the one entry the
    import found as its counterpart, or as UNMATCHED, parked for a
    decision. ``booked_entry`` marks a line whose counterpart entry was
    booked from the record itself by a later booking of it — the review
    UI's Book action — as opposed to one linked to a pre-existing entry;
    unmatching tells the two apart.
    """

    __tablename__ = "imported_transactions"

    id: Mapped[int] = mapped_column(primary_key=True)

    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    account: Mapped[Account] = relationship(back_populates="imports")

    # "QFX" or "QIF": the file kind the line came from.
    source: Mapped[str] = mapped_column(String(16))
    source_key: Mapped[str] = mapped_column(String(255))
    fitid: Mapped[str | None] = mapped_column(String(255))
    date: Mapped[date]
    amount: Mapped[Amount] = mapped_column(Cents(), default=Decimal(0))
    name: Mapped[str | None] = mapped_column(String(255))
    memo: Mapped[str | None] = mapped_column(Text)
    reference: Mapped[str | None] = mapped_column(String(255))

    status: Mapped[ImportStatus] = mapped_column(
        SAEnum(ImportStatus, name="import_status")
    )
    entry_id: Mapped[int | None] = mapped_column(ForeignKey("entries.id"))
    entry: Mapped[Entry | None] = relationship()
    booked_entry: Mapped[bool] = mapped_column(default=False)

    # The import run this record came from. Undoing a run removes the
    # records it grouped together along with the entries they booked.
    # Nullable: records made before runs were tracked have no run.
    import_id: Mapped[int | None] = mapped_column(ForeignKey("imports.id"))

    imported_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(UTC)
    )

    # Re-importing a file can never book the same line twice: the pair is
    # unique per account, mirroring the per-account scope of a FITID.
    __table_args__ = (
        UniqueConstraint(
            "account_id", "source_key", name="uq_imported_account_source_key"
        ),
        Index("ix_imported_account_status", "account_id", "status"),
    )


class ImportRule(Base):
    """One rule for auto-balancing imported statement lines.

    A rule matches an UNMATCHED ImportedTransaction when every condition
    it sets holds: an optional source account (the account the line was
    imported into), a name regex, a memo regex, and an inclusive amount
    range. When it matches, the line is proposed for booking and
    balancing against ``balancing_account``. Rules are evaluated in
    ascending ``priority`` order; the first enabled matching rule wins.
    A rule must set at least one positive condition — catch-all and
    negation rules are not allowed. Rules carry no user-authored name:
    they are identified by a label generated from their conditions and
    balancing account.
    """

    __tablename__ = "import_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    enabled: Mapped[bool] = mapped_column(default=True)
    priority: Mapped[int] = mapped_column(default=0)

    name_pattern: Mapped[str | None] = mapped_column(Text)
    memo_pattern: Mapped[str | None] = mapped_column(Text)
    amount_min: Mapped[Amount | None] = mapped_column(Cents())
    amount_max: Mapped[Amount | None] = mapped_column(Cents())

    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    account: Mapped[Account | None] = relationship(foreign_keys=[account_id])

    balancing_account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    balancing_account: Mapped[Account] = relationship(
        foreign_keys=[balancing_account_id]
    )


@event.listens_for(Entry, "before_delete")
def _unlink_deleted_entries(mapper, connection, target):
    """Deleting an entry returns the imported record that matched it.

    The record is the bank's permanent history, so it survives the entry's
    deletion and simply goes back to UNMATCHED. (Confirmed entries are
    blocked from deletion outright by the guard above; this covers the
    deletable ones.)
    """
    connection.execute(
        update(ImportedTransaction)
        .where(ImportedTransaction.entry_id == target.id)
        .values(entry_id=None, status=ImportStatus.UNMATCHED)
    )


def _transaction_is_balanced_sql(cls):
    """SQL expression for Transaction.is_balanced.

    Puts every leg on one scale before summing: an entry's amount is
    signed relative to its account's natural balance, so amounts on
    credit-side accounts are flipped. The transaction is balanced when
    the signed total cancels to zero. References Entry and Account,
    defined above.
    """
    signed_amount = case(
        (Account.side == AccountSide.DEBIT, Entry.amount),
        else_=-Entry.amount,
    )
    return (
        select(func.coalesce(func.sum(signed_amount), 0))
        .select_from(
            Entry.__table__.join(
                Account.__table__, Entry.account_id == Account.id
            )
        )
        .where(Entry.transaction_id == cls.id)
        .scalar_subquery()
        == Decimal(0)
    )


class Transaction(Base):
    """A dated group of entries.

    The date is a property of the transaction: booking a line — the
    review UI's Book action on an imported line, or a manual entry —
    creates one transaction for it, and the split dialog can add
    counterpart legs to it.
    """

    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(primary_key=True)
    date: Mapped[date]
    entries: Mapped[list[Entry]] = relationship(
        back_populates="transaction", cascade="all, delete-orphan"
    )

    @hybrid_property
    def is_balanced(self) -> bool:
        """True when the transaction's debits and credits are equal.

        An entry's amount is signed relative to its account's natural
        balance, so amounts on credit-side accounts are flipped to put
        every leg on one scale (debits positive, credits negative).
        The transaction is balanced when those cancel out.
        """
        total = sum(
            (
                entry.amount
                if entry.account.side == AccountSide.DEBIT
                else -entry.amount
                for entry in self.entries
            ),
            Decimal(0),
        )
        return total == Decimal(0)

    # Attach the SQL expression to the hybrid, mirroring Account.balance.
    is_balanced = is_balanced.expression(_transaction_is_balanced_sql)


class Reconciliation(Base):
    """One account reconciliation against a statement.

    An IN_PROGRESS reconciliation holds the user's draft selection of
    entries in ReconciliationEntry rows; the entries' own statuses are
    untouched until the reconciliation is completed. A COMPLETED
    reconciliation records the statement date and closing balance, the
    beginning and cleared balances at completion, and the entries it
    locked as RECONCILED. Deleting a completed reconciliation restores
    each entry to the status it held before reconciliation.
    """

    __tablename__ = "reconciliations"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    account: Mapped[Account] = relationship(back_populates="reconciliations")
    statement_date: Mapped[date]
    statement_balance: Mapped[Amount] = mapped_column(Cents(), default=Decimal(0))
    status: Mapped[ReconciliationStatus] = mapped_column(
        SAEnum(ReconciliationStatus, name="reconciliation_status")
    )
    # Snapshots written when the reconciliation completes; None while it
    # is still in progress.
    beginning_balance: Mapped[Amount | None] = mapped_column(Cents())
    cleared_balance: Mapped[Amount | None] = mapped_column(Cents())
    created_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(UTC)
    )
    completed_at: Mapped[datetime | None] = mapped_column()

    entries: Mapped[list[ReconciliationEntry]] = relationship(
        back_populates="reconciliation", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_reconciliations_account_status", "account_id", "status"),
    )


class ReconciliationEntry(Base):
    """One entry selected in a reconciliation.

    While the reconciliation is in progress the row is the user's draft
    selection. When it completes, ``previous_status`` records the
    entry's status before it became RECONCILED, so deleting the
    reconciliation can restore it. An entry belongs to at most one
    reconciliation.
    """

    __tablename__ = "reconciliation_entries"

    reconciliation_id: Mapped[int] = mapped_column(
        ForeignKey("reconciliations.id"), primary_key=True
    )
    entry_id: Mapped[int] = mapped_column(
        ForeignKey("entries.id"), primary_key=True
    )
    previous_status: Mapped[str | None] = mapped_column(String(1))

    reconciliation: Mapped[Reconciliation] = relationship(
        back_populates="entries"
    )
    entry: Mapped[Entry] = relationship()

    __table_args__ = (
        UniqueConstraint(
            "entry_id", name="uq_reconciliation_entries_entry_id"
        ),
    )


@event.listens_for(Entry, "before_delete")
def _unlink_deleted_entry_reconciliations(mapper, connection, target):
    """Deleting an entry removes it from any reconciliation draft.

    Completed reconciliations lock their entries against deletion, so
    this covers entries selected in an in-progress reconciliation.
    """
    connection.execute(
        delete(ReconciliationEntry).where(
            ReconciliationEntry.entry_id == target.id
        )
    )


class Attachment(Base):
    """Binary content attached to another entity.

    One row per attachment. The title is a human-readable label. The
    content lives in a BLOB column and is stored gzipped (see
    the Gzip type), so application code reads and writes plain bytes
    while the database holds the compressed form. The mime type records
    what the bytes are (e.g. ``application/pdf``, ``image/png``,
    ``text/plain``) and created_at records when the attachment was added.

    Attachments link to their owner through the generic owner_id /
    owner_type pair rather than a concrete foreign key, so any entity —
    an Account, a Transaction, an Entry — can carry attachments without
    the schema needing a relationship per owner.
    """

    __tablename__ = "attachments"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    content: Mapped[bytes] = mapped_column(GzipStorage())
    mime_type: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(UTC)
    )

    # Generic (polymorphic) owner reference: owner_type names the owning
    # entity's class (e.g. "Account") and owner_id is its primary key.
    # There is no foreign key, so the application resolves the owner.
    # Both are nullable: deleting an owner unlinks its attachments by
    # clearing them, leaving the content in the database.
    owner_id: Mapped[int | None] = mapped_column()
    owner_type: Mapped[str | None] = mapped_column(String(255))

    # Non-unique index: speeds up "all attachments for this owner" lookups
    # while still allowing any number of attachments per owner.
    __table_args__ = (Index("ix_attachments_owner", "owner_type", "owner_id"),)


class Receipt(Base):
    """An imported receipt file awaiting or linked to an entry.

    The file bytes live in an Attachment (gzipped by its column type),
    which the receipt points at. While the receipt is PENDING the
    attachment has no owner; booking the receipt re-owns the attachment
    to the entry it evidences, so the ledger's paperclip and attachment
    viewer pick it up. Deleting that entry unlinks the attachment and
    returns the receipt to PENDING.

    ``date`` and ``memo`` are the defaults taken from the file at import
    time — its creation date and its name. ``account_id``, ``amount``,
    and ``name`` are the receipt's own details, filled in by the user
    when booking: the account that paid, the receipt total signed
    relative to the account's natural balance (money out is negative on
    a debit-side account and positive on a credit-side one), and the
    payee. ``imported_at`` records when the receipt was added.

    ``entry_id`` is unique: an entry carries at most one receipt. Extra
    evidence for the same entry goes through the Attachment workflow.
    """

    __tablename__ = "receipts"

    id: Mapped[int] = mapped_column(primary_key=True)
    attachment_id: Mapped[int] = mapped_column(
        ForeignKey("attachments.id"), unique=True
    )
    attachment: Mapped[Attachment] = relationship()
    status: Mapped[ReceiptStatus] = mapped_column(
        SAEnum(ReceiptStatus, name="receipt_status")
    )
    entry_id: Mapped[int | None] = mapped_column(
        ForeignKey("entries.id"), unique=True
    )
    entry: Mapped[Entry | None] = relationship()
    date: Mapped[date]
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    account: Mapped[Account | None] = relationship()
    amount: Mapped[Amount | None] = mapped_column(Cents())
    name: Mapped[str | None] = mapped_column(String(255))
    memo: Mapped[str | None] = mapped_column(Text)
    imported_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(UTC)
    )

    __table_args__ = (Index("ix_receipts_status", "status"),)


@event.listens_for(Entry, "before_delete")
def _unlink_deleted_entry_receipts(mapper, connection, target):
    """Deleting an entry returns its receipts to pending.

    A receipt is evidence of the entry it was booked against, so it
    survives the entry's deletion and goes back to PENDING with its
    attachment unlinked, ready to be booked again.
    """
    connection.execute(
        update(Receipt)
        .where(Receipt.entry_id == target.id)
        .values(entry_id=None, status=ReceiptStatus.PENDING)
    )
    connection.execute(
        update(Attachment)
        .where(
            Attachment.owner_type == "Entry",
            Attachment.owner_id == target.id,
        )
        .values(owner_id=None, owner_type=None)
    )


@event.listens_for(Account, "before_delete")
def _unlink_deleted_account_receipts(mapper, connection, target):
    """Deleting an account clears it from receipts that named it."""
    connection.execute(
        update(Receipt)
        .where(Receipt.account_id == target.id)
        .values(account_id=None)
    )


class Contact(Base):
    """A person or organization in the address book.

    One row per client, vendor, or both; the kind records which roles
    the contact plays. The address fields are flat columns so they can
    be queried and sorted directly. Attachments link to a contact
    through the same generic owner pair every other entity uses.
    """

    __tablename__ = "contacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    kind: Mapped[ContactKind] = mapped_column(
        SAEnum(ContactKind, name="contact_kind")
    )

    email: Mapped[str | None] = mapped_column(String(255))
    website: Mapped[str | None] = mapped_column(String(1024))
    main_phone: Mapped[str | None] = mapped_column(String(64))
    mobile_phone: Mapped[str | None] = mapped_column(String(64))

    address_line_1: Mapped[str | None] = mapped_column(String(255))
    address_line_2: Mapped[str | None] = mapped_column(String(255))
    city: Mapped[str | None] = mapped_column(String(255))
    region: Mapped[str | None] = mapped_column(String(255))
    postal_code: Mapped[str | None] = mapped_column(String(32))
    country: Mapped[str | None] = mapped_column(String(255))

    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(UTC)
    )

    # Lookup index: the address book is searched and sorted by name.
    __table_args__ = (Index("ix_contacts_name", "name"),)


class Settings(Base):
    """Persistent user settings, UI state, window sizes.

    Settings are stored as JSON objects retrieved by key.
    """

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(Json())


class ReportTemplate(Base):
    """A printable report's Typst template, stored with the document.

    Templates travel with the ``.books`` file. Built-in templates are seeded
    on first open (``built_in`` is True); the user can edit their source or
    reset it to the factory version. Templates are identified by name, which
    is unique within a document.
    """

    __tablename__ = "report_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True)
    source: Mapped[str] = mapped_column(Text)
    # Built-in templates are seeded from the app's factory set; the user can
    # edit them or reset them to factory. User-created templates are not
    # built-in.
    built_in: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )