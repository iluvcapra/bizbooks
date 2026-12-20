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
