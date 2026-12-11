from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, String, Text, event, func, select
from sqlalchemy import Enum as SAEnum
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
)

from app.core.types import AccountSide, Cents


class Base(DeclarativeBase):
    """Declarative base for the app's schema."""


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
    parent's, as with contra accounts.
    """

    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    side: Mapped[AccountSide] = mapped_column(SAEnum(AccountSide, name="account_side"))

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

    # Account names double as colon-delimited path segments in the sort
    # key built by fetch_account_rows, so the database itself rejects
    # names containing a colon.
    __table_args__ = (CheckConstraint(~name.contains(":")),)

    @hybrid_property
    def balance(self) -> Decimal:
        """Sum of this account's entry amounts; zero when it has none."""
        return sum((entry.amount for entry in self.entries), Decimal(0))

    # Attach the SQL expression to the hybrid. Equivalent to decorating a
    # second ``def balance(cls)`` with @balance.expression, but avoiding
    # the duplicate name that trips type checkers.
    balance = balance.expression(_account_balance_sql)


class Entry(Base):
    """An entry represents one transaction in an account.

    An Entry changes the balance of the account on a given date. A
    positive amount increases the account's balance; a negative amount
    decreases it.
    """

    __tablename__ = "entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    date: Mapped[date]
    amount: Mapped[Decimal] = mapped_column(Cents(), default=Decimal(0))
    name: Mapped[str | None] = mapped_column(String(255))
    memo: Mapped[str | None] = mapped_column(Text)
    fitid: Mapped[str | None] = mapped_column(String(255))
    reference: Mapped[str | None] = mapped_column(String(255))

    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    account: Mapped[Account] = relationship(back_populates="entries")

    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id"))
    transaction: Mapped[Transaction | None] = relationship(back_populates="entries")


class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(primary_key=True)

    entries: Mapped[list[Entry]] = relationship(
        back_populates="transaction", cascade="all, delete-orphan"
    )


@event.listens_for(Session, "before_flush")
def _enforce_transaction_balance(session, flush_context, instances):
    """Reject any transaction whose entries do not sum to zero.

    A balanced transaction is the core double-entry invariant: debits
    and credits must cancel out. SQLite has no deferred constraint
    triggers, so this cannot be a DDL CHECK — a per-row trigger would
    reject the first entry of a balanced transaction, whose running
    total is nonzero until the last entry lands. Instead the check runs
    here, at flush time, before any SQL is emitted, so every path that
    writes a transaction passes through it.

    Transactions being deleted are exempt: removing an unbalanced
    transaction (e.g. during exit cleanup) must not be blocked by the
    very invariant it violates.
    """
    candidates: set[Transaction] = set()
    for obj in session.new:
        if isinstance(obj, Transaction):
            candidates.add(obj)
        elif isinstance(obj, Entry) and obj.transaction is not None:
            candidates.add(obj.transaction)
    for obj in session.dirty:
        if isinstance(obj, Transaction):
            candidates.add(obj)
        elif isinstance(obj, Entry) and obj.transaction is not None:
            candidates.add(obj.transaction)
    for obj in session.deleted:
        if isinstance(obj, Entry) and obj.transaction is not None:
            candidates.add(obj.transaction)
    for txn in candidates:
        if txn in session.deleted:
            continue
        total = sum((entry.amount for entry in txn.entries), Decimal(0))
        if total != Decimal(0):
            raise IntegrityError(
                "transaction balance check",
                {},
                ValueError(
                    f"transaction is unbalanced: entries sum to {total}"
                ),
            )
