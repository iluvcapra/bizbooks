# Reports Plan

Planning document for adding printable, template-driven reports to BizBooks.

## Overview

BizBooks has no printable reports today. This change adds a Reports feature
built on [Typst](https://typst.app) templates: the app compiles a Typst
template together with the book's data into a PDF. Templates live in the
database (so they travel with each `.books` document) and are editable by
the user inside the app, letting each business customize the look of their
reports.

## Goals

- Generate printable reports (PDF) from the data in the database.
- Templates are stored in the database and editable in-app, and persist
  with the database.
- Ship sensible built-in templates that users can edit or replace.
- Reports render real data: accounts, entries, transactions, dates.
- Every root account carries a single reporting classification — current
  asset, fixed asset, current liability, long-term liability, equity,
  operating, or non-recurring — so reports route it to the right statement
  and section.

## Non-goals

- No printing directly to a printer; produce PDF and
  let the user print/save from a viewer or the OS.
- No scheduled/automatic report generation.
- No schema migrations or data back-fills. BizBooks only guarantees
  documents created by the current version of the app. `create_all` on
  open creates missing *tables* but never alters an existing table, so a
  document created before a schema change (e.g. one lacking
  `accounts.account_class`) will error when queried. Such documents are
  expected to be recreated, not upgraded.

## Current state

Relevant facts about the existing codebase:

- **Packages**: The `typst` package is installed and added as a dependency to
  the project.
- **Stack**: Python 3.12, PySide6, SQLAlchemy 2.x over SQLite. A "book" is a
  `.books` SQLite file. Dependencies today: `pyside6`, `sqlalchemy`,
  `beautifulsoup4`, and `typst`.
- **Schema** (`app/core/schema.py`): `accounts` (tree, DEBIT/CREDIT sides,
  locked flag), `entries` (amounts signed relative to the account's natural
  side), `transactions` (dated groups of entries), `contacts`, `attachments`
  (gzipped BLOBs, generic owner pair), `settings` (JSON key-value).
  `Base.metadata.create_all` runs on every open, so a new table appears in
  existing documents automatically.
- **Account hierarchy** (`app/core/schema.py`, `app/windows/account_dialog.py`):
  accounts form a tree via `parent_id`/`children`; branch accounts suggest
  subtotals and summations, and root accounts are those with no parent (the
  dialog's "(Top level)" entry). Accounts are edited through `AccountDialog`,
  whose form values travel as an `AccountData` NamedTuple through
  `create_account`/`update_account` in `app/core/mutate.py`, which do the
  validation.
- **UI pattern** (`app/windows/main_window.py`): a sources list on the left,
  a detail pane on the right. Each source is a `SourceItem` subclass
  (`app/views/source_item.py`) whose `detail()` returns a `QWidget`.
  Existing sources: Chart of Accounts, Ledger, Statements, Import Review,
  Contacts.
- **Data access**: read-only queries live in `app/core/fetch/` (accounts,
  entries, transactions, contacts, imports); mutations in `app/core/mutate.py`.
  Views never touch the ORM directly.
- **Settings**: `app/core/settings.py` stores per-document UI state as JSON
  under string keys (e.g. `statements.view`), a pattern the Reports view can
  reuse.
- **Tests**: pytest + pytest-qt, headless (`QT_QPA_PLATFORM=offscreen`),
  `initialized_db` fixture seeds the sample chart of accounts.

## Design

### Typst integration

- A new module (e.g. `app/core/reports/`) owns:
  - **Data collection**: pure functions that turn a `Session` into the
    structured data a report needs (balances, income-statement lines, etc.),
    reusing `app/core/fetch` where possible. As-of-date and date-range
    balances are new queries — the existing `Account.balance` is all-time.
  - **Rendering**: serialize the data to JSON, hand it to the template, and
    compile the result to PDF bytes.
- **How the template receives data**: the app prepends a generated
  `#let data = ...` binding (built from the report's JSON payload) to the
  user's template source before compiling. The template then references
  `data` throughout. This keeps templates pure Typst and avoids any file-system
  access at compile time. All totals and computations are performed, to the
  greatest extent possible, in SQL on the database with necessary pre-formatting
  in the application layer and computations in typst compilation only as a last
  resort.
- All money and non-JSON types must be formatted to strings before being
  passed to typst. Because amounts arrive as preformatted strings, templates
  cannot perform arithmetic on them: every subtotal, total, and percentage must
  be computed in the application layer and included in the JSON payload.
  Templates format and lay out; they do not calculate.
- **Fonts**: the render pipeline must not rely on system fonts — the default
  compile fails in environments where system-font scanning fails. Use the
  compiler's embedded fonts (or a bundled font) so reports render consistently
  across machines.
- Factory report templates should include introductory comments to help a user
  create their own reports and guide them as to the shape of the JSON the report
  will accept.

### Database

- New table `report_templates`:
  - `id`, `name` (unique per document), `source` (Typst text),
    `built_in` (bool — seeded templates the user can edit or reset to factory),
    `created_at` / `updated_at`.
- Seeded on first open with the built-in templates, mirroring how
  `SAMPLE_ACCOUNTS` seeds new documents.

### Root account classification

A single classification lives on **root** accounts (those with no parent); the
hierarchy beneath a root suggests subtotals and summations, so a root's
classification governs its whole branch.

Roots must be classified, and a failure to do this is a database inconsistency.

**Account class** (`account_class`) — one enum value per root, naming exactly
what the account is. There is no separate "role" plus "sub-classification";
each value is a complete category:

| Value                 | Statement        | Type      | Term        |
| --------------------- | ---------------- | --------- | ----------- |
| `CURRENT_ASSET`       | Balance sheet    | Asset     | Current     |
| `FIXED_ASSET`         | Balance sheet    | Asset     | Non-current |
| `CURRENT_LIABILITY`   | Balance sheet    | Liability | Current     |
| `LONG_TERM_LIABILITY` | Balance sheet    | Liability | Non-current |
| `EQUITY`              | Balance sheet    | Equity    | —           |
| `OPERATING`           | Income statement | —         | —           |
| `NON_RECURRING`       | Income statement | —         | —           |

`OPERATING` and `NON_RECURRING` are the income-statement split (EBITDA vs.
post-EBITDA); the balance-sheet values carry the asset/liability/equity type
and the current/non-current term.

Classification is purely organizational: the app never inspects account
names or amounts to judge what belongs where. Each income-account root is either
`OPERATING` or `NON_RECURRING` — as the user chooses, and reports render the
buckets as given. The EBITDA vs. post-EBITDA framing describes how the built-in
income-statement template presents the two buckets; the section headings are
part of the editable template, so each business can relabel them. A book that
wants interest, taxes, and depreciation shown below an EBITDA subtotal
classifies those roots `NON_RECURRING`; a book that doesn't want that
presentation may leave everything `OPERATING`. Net income for the balance sheet
is the total of all income-statement roots regardless of bucket; only the
retained-earnings/net-income boundary depends on the fiscal year-end date.

- **Derived groupings**: which statement a root feeds, and its type and term,
  are not stored — a small helper maps a class to them, used for report
  routing and section grouping. Storing them alongside the class would
  duplicate information and invite mismatches.
- **Schema**: `account_class` is an enum column on `accounts`, defined in
  `app/core/types.py` alongside `AccountSide`. It is nullable at the DB level
  only because non-root accounts never carry it; every root carries one.
- **Validation** (`app/core/mutate.py`): `AccountData` gains the field;
  `create_account`/`update_account` reject a value on a non-root account and
  reject a root missing its `account_class`. With a single field there is no
  role/class cross-check to perform.
- **UI** (`app/windows/account_dialog.py`): the dialog shows the account class
  control while the parent picker is "(Top level)"; choosing a parent hides and
  clears it. A top-level account cannot be saved without an account class.
- **Reports**: the balance sheet collects the balance-sheet classes, grouping
  assets and liabilities into current and non-current sections and equity
  separately; the income statement collects `OPERATING` and `NON_RECURRING`
  roots and splits them into an operating section and a non-recurring section.

### UI

- New **Reports** source in the sources list (`SourceItem` subclass), with a
  detail view offering:
  - A list of report templates in this document.
  - **Edit**: an in-app text editor for the Typst source, saved back to the
    database.
  - **Generate**: pick a template, choose parameters (e.g. date range),
    compile, and view the PDF.
  - **Reset**: restore the template's factory source (from the app's built-in
    templates) while keeping its current name.
- PDF viewing: QtPdf (`QPdfDocument`/`QPdfView`, available in PySide6 ≥ 6.4)
  for an in-app preview, plus "Save as…" to write the PDF to disk and "Open
  in..." to open in the host OS's PDF preview app.

### Report types

- Trial balance
- Income statement (profit & loss): operating and non-recurring roots, split
  into operating (EBITDA) and non-recurring (post-EBITDA) sections
- Balance sheet: asset, liability, and equity roots, grouped into current and
  non-current sections.
  - The balance sheet will have to necessarily include Net Income and retained
    earnings from the Income statement, to balance. Retained earnings are
    computed from all income prior to the last fiscal year-end, and net income
    is all income after that point. These are reported as separate line-items in
    Equity.
  - The statement reflects the data as-is: if the books contain unbalanced
    transactions it may not balance (see Open questions).
- General ledger listing analogous to the Ledger detail view.

Each report type is properly understood as a particular JSON shape which is
emitted by the reporting engine. A template must accept the JSON and then the
compiler will render it. User templates of a given report must accept the same
JSON and format it.

Balance sheets and trial balance reports must accept an as-of date; Income statements
and general ledger must accept a date range.

Report templates are identified by name — built-in templates carry default
names; user-created templates are named by the user.

For any report, the user should be given an option to filter-out unbalanced transactions in the report generation UI.

### Data contract

Each report type emits a JSON payload that becomes the `data` binding in the
Typst template (see Typst integration above). The payload has a common envelope
shared by every report, plus a report-specific body.

**Common envelope.** Every payload carries:

- `report` — the report type's identifier (e.g. `"trial_balance"`), so the
  template and the render pipeline know which shape they are receiving.
- `company` — the company profile the new-document wizard collects: `name`
  (string) and `fiscal_year_end` (ISO date string). The trial balance uses the
  name in its header; the fiscal year-end is carried for the balance sheet's
  retained-earnings split.

**Formatting rules.** Per the Typst integration design, every amount is a
pre-formatted string — thousands separators and two decimal places, matching
the Chart of Accounts view — and every subtotal, total, and percentage is
computed in the application layer and included in the payload. Templates format
and lay out; they do not calculate. Dates are ISO strings.

**First report type: trial balance.** The trial balance accepts an as-of date
and lists every account's balance as of that date, split into debit and credit
columns.

```json
{
  "report": "trial_balance",
  "company": { "name": "Acme Co", "fiscal_year_end": "2025-12-31" },
  "as_of": "2026-03-31",
  "lines": [
    { "name": "Assets", "depth": 0, "side": "DEBIT", "debit": null, "credit": null },
    { "name": "Cash", "depth": 1, "side": "DEBIT", "debit": "5,000.00", "credit": null },
    { "name": "Equity", "depth": 0, "side": "CREDIT", "debit": null, "credit": null },
    { "name": "Contributed Capital", "depth": 1, "side": "CREDIT", "debit": null, "credit": "5,000.00" }
  ],
  "totals": { "debits": "5,000.00", "credits": "5,000.00", "balanced": true }
}
```

Fields:

- `as_of` — the as-of date (ISO string), echoed so the report header can show it.
- `lines` — one entry per account, in depth-first chart order:
  - `name` — the account's own name; the hierarchy is conveyed by `depth`.
  - `depth` — the account's depth in the tree (0 for a root), so a template can
    render the chart's indentation or a flat list.
  - `side` — the account's natural side, `"DEBIT"` or `"CREDIT"`.
  - `debit` / `credit` — the balance placed in that column as a formatted
    string, or `null` when the balance is not in that column. Exactly one is
    non-null for a non-zero balance; both are `null` for a zero balance.
- `totals` — precomputed column totals: `debits` and `credits` (formatted
  strings) and `balanced` (true when the two are equal).

**Design decisions.**

- *Balances are as-of-date, not all-time.* The existing `Account.balance` is
  all-time; the trial balance sums each account's entries whose transaction is
  dated on or before `as_of`. The query is built with the data collection.
- *Each account shows its own balance, not a rolled-up subtotal.* This matches
  the Chart of Accounts view, which deliberately does not roll sub-account
  balances into parents. Branch accounts therefore usually show a zero balance
  (entries are booked to leaves); a template may hide zero-balance rows.
- *The debit/credit column follows the balance's direction, not the account's
  natural side.* A balance is signed relative to its account's natural side, so
  a positive balance on a DEBIT-side account is a debit balance, and a negative
  balance on a CREDIT-side account is also a debit balance. The column shows the
  absolute amount; `side` records the natural side for context.
- *The full chart is included, roots first.* The payload mirrors the chart's
  tree so a template can group by section. The trial balance does not use
  `account_class` — it lists every account regardless of classification.
- *Filtering unbalanced transactions is a generation option.* When the user
  opts to filter them out, the as-of balances exclude those transactions; the
  payload's shape is unchanged.


## Implementation steps

- [x] Establish common elements to all reports, such as company name and fiscal
      year-end using the `settings` mechanism. A new creation wizard obtains a
      company name and FY end from the user as part of the New Document step and
      writes them to the new document's settings.
- [x] Remove the "Retained Earnings" account from the sample accounts.
- [x] Define the data contract (JSON shape) for the first report type.
- [ ] `report_templates` table + seeding of built-in templates.
- [ ] Add the `account_class` column to the `accounts` schema.
- [ ] Validate `account_class` in `AccountData`/`create_account`/
      `update_account` (root accounts only; required).
- [ ] Reorganize the sample chart (`SAMPLE_ACCOUNTS`) so seeded
      documents start consistent. Present root accounts may need to be
      reclassified, and the seeding and account-prefill paths must carry the
      new field.
- [ ] Settings dialog: control of company name and FY end.
- [ ] Account dialog: account class control for root accounts.
- [ ] Data-collection functions for the first report type.
- [ ] Render pipeline: template + data → PDF bytes, with error reporting for
      invalid Typst source.
- [ ] Reports source + detail view (template list, editor, generate).
- [ ] PDF preview + save-to-file.
- [ ] Tests: data collection, rendering, template CRUD, UI smoke tests.
- [ ] README section on reports and template authoring.

## Testing plan

- Unit tests for the data-collection functions against seeded sample data
  (amounts, sign conventions per account side).
- Render tests: compile a small template and assert PDF output; assert
  compile errors surface as user-facing messages rather than crashes.
- Template CRUD tests against a temp database.
- Validation tests: account_class rejected on non-root accounts; roots
  rejected when missing account_class.
- Report tests: balance sheet collects balance-sheet classes and groups them
  by term; income statement splits operating vs. non-recurring roots.
- pytest-qt smoke tests for the Reports view (headless, like the rest).
