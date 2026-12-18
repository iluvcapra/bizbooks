"""The app's built-in (factory) report templates.

These are seeded into a document's ``report_templates`` table on first open
(see ``app.core.database.seed_report_templates``). Each carries the default
name and Typst source the Reports view offers; the user can edit a seeded
template or reset it to its factory source. New report types add their
factory template here as their data contract is defined.
"""

from __future__ import annotations

from typing import NamedTuple


class BuiltInTemplate(NamedTuple):
    """A factory report template: its default name and Typst source."""

    name: str
    source: str


# Broken snippets shipped in earlier factory templates, paired with their
# corrected form. Built-in templates still carrying one are repaired when a
# document is opened (see ``app.core.database.refresh_report_templates``);
# edits elsewhere in the template are preserved.
_STALE_SNIPPETS: list[tuple[str, str]] = [
    (
        (
            "..data.lines.map(line => [\n"
            "    [#h(line.depth * 1.2em)#line.name],\n"
            "    [#if line.debit != none [#line.debit]],\n"
            "    [#if line.credit != none [#line.credit]],\n"
            "  ]).flatten(),"
        ),
        (
            "..data.lines.map(line => (\n"
            "    [#h(line.depth * 1.2em)#line.name],\n"
            "    [#if line.debit != none [#line.debit]],\n"
            "    [#if line.credit != none [#line.credit]],\n"
            "  )).flatten(),"
        ),
    ),
]


def repair_stale_source(source: str) -> str:
    """Replace known broken factory snippets in *source* with their fixes."""
    for stale, fixed in _STALE_SNIPPETS:
        source = source.replace(stale, fixed)
    return source


# The built-in templates for the report types whose data contracts are
# defined in app.core.reports.contract and REPORTS_PLAN.md ("Report types").
# The general ledger template joins this list as that report type is built.
BUILT_IN_TEMPLATES: list[BuiltInTemplate] = [
    BuiltInTemplate(
        name="Trial Balance",
        source="""
// Trial Balance - a BizBooks built-in template.
//
// The reporting engine compiles this template with a `data` binding built
// from the report's JSON. For the trial balance, `data` has this shape:
//
//   data.report         "trial_balance"
//   data.company.name   the company's name
//   data.as_of          the as-of date, e.g. "2026-03-31"
//   data.lines          a list of rows, each { name, depth, side, debit, credit }
//   data.totals         { debits, credits, balanced }
//
// `debit` and `credit` are pre-formatted amount strings, or none when the
// balance is not in that column. Every amount, subtotal, and total is
// computed by the app before it reaches this template - templates lay out,
// they do not calculate. Edit this template to restyle the report; keep the
// `data` fields you reference and add your own layout around them.

#set page(margin: 2.5cm)
#set text(size: 11pt)

#align(center)[
  #text(size: 17pt, weight: "bold")[#data.company.name]

  Trial Balance

  As of #data.as_of
]

#v(1.5em)

#table(
  columns: (1fr, auto, auto),
  align: (left, right, right),
  stroke: 0.5pt + gray,
  inset: 6pt,
  table.header([*Account*], [*Debit*], [*Credit*]),
  ..data.lines.map(line => (
    [#h(line.depth * 1.2em)#line.name],
    [#if line.debit != none [#line.debit]],
    [#if line.credit != none [#line.credit]],
  )).flatten(),
  [],
  [*#data.totals.debits*],
  [*#data.totals.credits*],
)
""",
    ),
    BuiltInTemplate(
        name="Income Statement",
        source="""
// Income Statement - a BizBooks built-in template.
//
// The reporting engine compiles this template with a `data` binding built
// from the report's JSON. For the income statement, `data` has this shape:
//
//   data.report             "income_statement"
//   data.company.name       the company's name
//   data.start / data.end   the period's ISO dates
//   data.operating          { lines, total }
//   data.non_recurring      { lines, total }
//   data.net_income         the period's net income
//
// Each line is { name, depth, amount }. Amounts are pre-formatted strings
// in each account's natural balance sign (positive on its natural side).
// Section totals and net income are computed by the app in the statement's
// accounting sign (revenue positive, expenses negative) before they reach
// this template - templates lay out, they do not calculate.

#set page(margin: 2.5cm)
#set text(size: 11pt)

#align(center)[
  #text(size: 17pt, weight: "bold")[#data.company.name]

  Income Statement

  #data.start to #data.end
]

#v(1.5em)

#let statement_section(title, body) = {
  [*#title*]
  v(0.5em)
  table(
    columns: (1fr, auto),
    align: (left, right),
    stroke: 0.5pt + gray,
    inset: 6pt,
    ..body.lines.map(line => (
      [#h(line.depth * 1.2em)#line.name],
      [#line.amount],
    )).flatten(),
    [*Total*],
    [*#body.total*],
  )
  v(1em)
}

#statement_section("Operating (EBITDA)", data.operating)
#statement_section("Non-recurring (post-EBITDA)", data.non_recurring)

#align(right)[
  *Net Income: #data.net_income*
]
""",
    ),
    BuiltInTemplate(
        name="Balance Sheet",
        source="""
// Balance Sheet - a BizBooks built-in template.
//
// The reporting engine compiles this template with a `data` binding built
// from the report's JSON. For the balance sheet, `data` has this shape:
//
//   data.report                 "balance_sheet"
//   data.company.name           the company's name
//   data.as_of                  the as-of date, e.g. "2026-03-31"
//   data.assets                 { current, non_current, total }
//   data.liabilities            { current, non_current, total }
//   data.equity                 { lines, total }
//   data.totals                 { assets, liabilities, equity,
//                                 liabilities_and_equity, balanced }
//
// Each section is { lines, total }, and each line is { name, depth, amount }.
// Line amounts are pre-formatted strings in each account's natural balance
// sign (positive on its natural side). Section totals are computed in the
// section's accounting sign (assets debit-positive, liabilities and equity
// credit-positive), so contra accounts reduce the total. Every total and
// the balance check is computed by the app before it reaches this template
// - templates lay out, they do not calculate.

#set page(margin: 2.5cm)
#set text(size: 11pt)

#align(center)[
  #text(size: 17pt, weight: "bold")[#data.company.name]

  Balance Sheet

  As of #data.as_of
]

#v(1.5em)

#let statement_section(title, body) = {
  [*#title*]
  v(0.5em)
  table(
    columns: (1fr, auto),
    align: (left, right),
    stroke: 0.5pt + gray,
    inset: 6pt,
    ..body.lines.map(line => (
      [#h(line.depth * 1.2em)#line.name],
      [#line.amount],
    )).flatten(),
    [*Total*],
    [*#body.total*],
  )
  v(1em)
}

#statement_section("Current Assets", data.assets.current)
#statement_section("Non-current Assets", data.assets.non_current)
#align(right)[*Total Assets: #data.assets.total*]
#v(1em)

#statement_section("Current Liabilities", data.liabilities.current)
#statement_section("Non-current Liabilities", data.liabilities.non_current)
#align(right)[*Total Liabilities: #data.liabilities.total*]
#v(1em)

#statement_section("Equity", data.equity)
#align(right)[*Total Equity: #data.equity.total*]
#v(1em)

#align(right)[
  *Total Liabilities and Equity: #data.totals.liabilities_and_equity*
]
""",
    ),
]