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
