from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, String, Text, case, func, select
from sqlalchemy import Enum as SAEnum
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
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
    amount: Mapped[Decimal] = mapped_column(Cents(), default=Decimal(0))
    name: Mapped[str | None] = mapped_column(String(255))
    memo: Mapped[str | None] = mapped_column(Text)
    fitid: Mapped[str | None] = mapped_column(String(255))
    reference: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(1), default=" ")

    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    account: Mapped[Account] = relationship(back_populates="entries")

    transaction_id: Mapped[int] = mapped_column(ForeignKey("transactions.id"))
    transaction: Mapped[Transaction] = relationship(back_populates="entries")

    __table_args__ = (CheckConstraint(status.in_([" ", "C", "R"])),)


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

    The date is a property of the transaction: imports create one
    transaction per imported item and attach its entries to it.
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
