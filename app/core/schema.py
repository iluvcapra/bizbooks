from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum, auto

from sqlalchemy import Enum as SAEnum
from sqlalchemy import ForeignKey, Integer, String, func, select
from sqlalchemy.engine import Dialect
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


class AccountSide(Enum):
    """Which side of the ledger an account's natural balance sits on."""

    DEBIT = auto()
    CREDIT = auto()


class Base(DeclarativeBase):
    """Declarative base for the app's schema."""


class Cents(TypeDecorator):
    """Stores Decimal amounts as integer hundredths of the base unit.

    Application code sees and sets Decimal values (e.g., ``Decimal("12.50")``);
    the database stores the equivalent integer count of hundredths
    (e.g., ``1250``), avoiding floating-point storage entirely.
    """

    impl = Integer
    cache_ok = True

    def process_bind_param(
        self, value: Decimal | None, dialect: Dialect
    ) -> int | None:
        if value is None:
            return None
        return int((value * 100).to_integral_value(rounding=ROUND_HALF_UP))

    def process_result_value(
        self, value: int | None, dialect: Dialect
    ) -> Decimal | None:
        if value is None:
            return None
        return Decimal(value).scaleb(-2)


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
    side: Mapped[AccountSide] = mapped_column(
        SAEnum(AccountSide, name="account_side")
    )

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

    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    account: Mapped[Account] = relationship(back_populates="entries")