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
