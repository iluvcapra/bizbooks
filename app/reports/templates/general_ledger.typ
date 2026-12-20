// General Ledger - a BizBooks built-in template.
//
// The reporting engine compiles this template with a `data` binding built
// from the report's JSON. For the general ledger, `data` has this shape:
//
//   data.report         "general_ledger"
//   data.company.name   the company's name
//   data.start / data.end   the period's ISO dates
//   data.transactions   a list of { date, is_balanced, entries }
//   data.totals         { debits, credits, balanced }
//
// Each transaction's entries are lines in the same debit/credit format as
// the Ledger view: { account, name, memo, debit, credit }. `debit` and
// `credit` are pre-formatted amount strings, or none when the amount is
// not in that column. The date appears on the transaction's first line, so
// a two-leg transaction prints as two lines. Every amount and total is
// computed by the app before it reaches this template - templates lay out,
// they do not calculate.

#set page(margin: 2.5cm, flipped: true)
#set text(size: 11pt)

#align(center)[
  #text(size: 17pt, weight: "bold")[#data.company.name]

  General Ledger

  #data.start to #data.end
]

#v(1.5em)

#let ledger_rows = data.transactions.map(txn => {
  txn.entries.enumerate().map(((index, entry)) => (
    [#if index == 0 [#txn.date]],
    [#entry.account],
    [#entry.name],
    [#entry.memo],
    [#if entry.debit != none [#entry.debit]],
    [#if entry.credit != none [#entry.credit]],
  )).flatten()
}).flatten()

#table(
  columns: (auto, 1fr, 1fr, 1fr, auto, auto),
  align: (left, left, left, left, right, right),
  stroke: 0.5pt + gray,
  inset: 6pt,
  table.header(
    [*Date*],
    [*Account*],
    [*Name*],
    [*Memo*],
    [*Debit*],
    [*Credit*],
  ),
  ..ledger_rows,
  [*Total*],
  [],
  [],
  [],
  [*#data.totals.debits*],
  [*#data.totals.credits*],
)
