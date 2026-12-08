from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum, auto


class AccountSide(Enum):
    """Which side of the ledger an account's natural balance sits on."""

    DEBIT = auto()
    CREDIT = auto()


@dataclass
class Account:
    """One account in the chart of accounts.

    Branch accounts carry children; leaf accounts carry a balance. Every
    account declares its own side — a leaf's side need not match its
    parent's, as with contra accounts.
    """

    name: str
    side: AccountSide
    balance: Decimal = Decimal(0)
    children: list[Account] = field(default_factory=list)