"""The JSON data contract handed to Typst templates.

Before compiling, the render pipeline serializes a report's payload to
JSON and prepends it to the template source as a ``#let data = ...``
binding, so templates read everything through ``data`` and never touch
the filesystem. This module defines the shape of that payload for each
report type; the TypedDicts are the contract data-collection functions
must produce and templates may rely on.

Conventions every payload follows:

- ``report`` names the report type, so one template family can tell
  what it was handed.
- ``common`` carries the elements shared by all reports (see
  app.core.reports.common), serialized as plain values.
- Amounts are decimal strings with exactly two decimal places
  (e.g. ``"5000.00"``), pre-formatted in the application layer from
  the database's integer cents. Zero amounts serialize as the empty
  string, so templates print blanks where a report shows none.
  Templates never compute money: totals and column placement are done
  in SQL or in the application layer, and Typst arithmetic is a last
  resort.
- Dates are ISO-8601 strings (``YYYY-MM-DD``).

Note for the render pipeline: JSON object syntax does not parse as
Typst, so the generated binding must convert the payload into Typst
dictionary syntax ``(key: value, ...)`` rather than embedding the JSON
text itself.
"""

from __future__ import annotations

from typing import Literal, TypedDict


class CommonSection(TypedDict):
    """The elements every report shares (app.core.reports.common)."""

    company_name: str


class DateRangeSection(TypedDict):
    """The inclusive date range the report covers, ISO-8601 dates."""

    start: str
    end: str


class TrialBalanceRow(TypedDict):
    """One account's line on the trial balance.

    ``name`` is the account's own name (not its full path); ``level``
    is its depth in the chart (roots are 0) and ``parent_id`` its
    place in the tree, so templates can indent or group. ``side`` is
    the account's natural side. Exactly one of ``debit`` and
    ``credit`` holds the account's balance for the period, placed by
    the application layer from the balance's sign; both are empty for
    an account with no movement.
    """

    account_id: int
    name: str
    side: Literal["DEBIT", "CREDIT"]
    parent_id: int | None
    level: int
    debit: str
    credit: str


class TrialBalanceTotals(TypedDict):
    """Column totals; equal on balanced books."""

    debit: str
    credit: str


class TrialBalancePayload(TypedDict):
    """The trial balance payload: every account's period movement,
    split into debit and credit columns, with column totals."""

    report: Literal["trial_balance"]
    common: CommonSection
    date_range: DateRangeSection
    rows: list[TrialBalanceRow]
    totals: TrialBalanceTotals
