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
- Templates are stored in the database and editable in-app, and persist with
  the database.
- Ship sensible built-in templates that users can edit or replace.
- Reports render real data: accounts, entries, transactions, dates.
- Root accounts are identified as position accounts (balance sheet: assets,
  liabilities, equity) or performance accounts (income statement: revenue,
  expenses), so reports route them to the right statement.
- Performance roots can be classified as operating (EBITDA) or non-recurring
  (post-EBITDA), so the income statement can split them accordingly.
- Position roots are further classified by term — assets are current or fixed,
  liabilities are current or long-term — so the balance sheet can present
  current and non-current sections.

## Non-goals

- No printing directly to a printer; produce PDF and
  let the user print/save from a viewer or the OS.
- No scheduled/automatic report generation.

## Current state

Relevant facts about the existing codebase:

- **Stack**: Python 3.12, PySide6, SQLAlchemy 2.x over SQLite. A "book" is a
  `.books` SQLite file. Dependencies today: `pyside6`, `sqlalchemy`,
  `beautifulsoup4` — no Typst tooling yet.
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

- Add the `typst` Python package (typst-py) as a dependency: it compiles
  Typst source to PDF in-process, no external CLI required.
- A new module (e.g. `app/core/reports/`) owns:
  - **Data collection**: pure functions that turn a `Session` into the
    structured data a report needs (balances, income-statement lines, etc.),
    reusing `app/core/fetch` where possible.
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

### Database

- New table `report_templates`:
  - `id`, `name` (unique per document), `source` (Typst text),
    `built_in` (bool — seeded templates the user can edit or reset),
    `created_at` / `updated_at`.
- Seeded on first open with the built-in templates, mirroring how
  `SAMPLE_ACCOUNTS` seeds new documents.
- `create_all` on open means existing `.books` files pick up the table with
  no migration work.

### Root account classification

Two properties live on **root** accounts (those with no parent); the hierarchy
beneath a root suggests subtotals and summations, so a root's classification
governs its whole branch.

Roots must be classified according to necessary reporting categories, and a 
failure to do this is a database inconsistency.

- **Statement role** (`statement_role`): identifies whether a root represents
  position accounts (balance sheet: assets, liabilities, equity) or
  performance accounts (income statement: revenue, expenses). Enum `POSITION`
  / `PERFORMANCE` — named for what each statement shows, financial position
  vs. financial performance. Every root carries one; reports use it to route
  a root's subtotal to the right statement. Equity is a 'POSITION' role.
- **Sub-classification** (`operating_class`): a further classification within
  the statement role, carried by every root. Performance roots split into
  `OPERATING` (EBITDA) and `NON_RECURRING` (post-EBITDA) — the
  non-operating items. Position roots split by term: assets are **current**
  or **fixed**, liabilities are
  **current** or **long-term**; equity has no term split. The exact enum shape
  is an open question below — position roots must also be distinguishable as
  assets, liabilities, or equity, which `statement_role` alone does not
  capture.
- **Schema**: both are enum columns on `accounts`, with the enums defined in
  `app/core/types.py` alongside `AccountSide`. They are nullable at the DB
  level only because non-root accounts never carry them; every root carries a
  `statement_role` and an `operating_class` appropriate to its role. Pre-alpha
  software: the columns are simply added to the schema; existing documents
  can be recreated.
- **Validation** (`app/core/mutate.py`): `AccountData` gains both fields;
  `create_account`/`update_account` reject values on non-root accounts, reject
  an `operating_class` value that does not match the root's `statement_role`,
  and reject a root missing its required `statement_role` or `operating_class`.
- **UI** (`app/windows/account_dialog.py`): the dialog shows the statement
  role control while the parent picker is "(Top level)", and an operating
  class control whose options depend on the chosen role (operating /
  non-recurring for performance roots, the term classes for position roots);
  choosing a parent hides and clears both, and switching the role resets the
  operating class. A top-level account cannot be saved without a statement
  role and a matching operating class.
- **Reports**: the balance sheet collects POSITION roots and groups them by
  operating class into current and non-current sections (assets and
  liabilities); the income statement collects PERFORMANCE roots and groups
  them by operating class into an operating (EBITDA) section and a
  non-recurring (post-EBITDA) section.

### UI

- New **Reports** source in the sources list (`SourceItem` subclass), with a
  detail view offering:
  - A list of report templates in this document.
  - **Edit**: an in-app text editor for the Typst source, saved back to the
    database (with a "reset to built-in" action for built-ins).
  - **Generate**: pick a template, choose parameters (e.g. date range),
    compile, and view the PDF.
- PDF viewing: QtPdf (`QPdfDocument`/`QPdfView`, available in PySide6 ≥ 6.4)
  for an in-app preview, plus "Save as…" to write the PDF to disk and "Open
  in..." to open in the host OS's PDF preview app.

### Report types

- Trial balance
- Income statement (profit & loss): performance roots, split into operating
  (EBITDA) and non-recurring (post-EBITDA) sections by operating class
- Balance sheet: position roots
- General ledger / transaction listing

All reports must accept a date range.

Reports are identified by a default, or user-given name.

## Implementation steps

- [x] Add `typst` dependency; verify compile-to-PDF works in this environment.
      (typst-py 0.15.2. Two API facts for the render pipeline: source must
      be passed as `bytes` — a `str` argument is treated as a file path —
      and JSON object syntax does not parse as Typst, so the generated
      `#let data = ...` binding must serialize the payload into Typst
      dictionary syntax `(key: value, ...)`, not JSON.)
- [x] Establish common elements to all reports, such as company name, etc.
      using the `settings` mechanism.
      (`app/core/reports/common.py`: `ReportCommon` + get/set helpers,
      stored under the `reports.common` settings key.)
- [x] Define the data contract (JSON shape) for the first report type.
      (Trial balance, in `app/core/reports/contract.py` as TypedDicts:
      `report` discriminator, shared `common` section, ISO `date_range`,
      rows with pre-formatted two-decimal amount strings — empty string
      for zero — and column totals computed upstream.)
- [ ] `report_templates` table + seeding of built-in templates.
- [ ] Add `statement_role` and `operating_class` columns to the `accounts`
      schema.
- [ ] Validate both classifications in `AccountData`/`create_account`/
      `update_account` (root accounts only; operating class must match the
      statement role).
- [ ] Classify the sample chart's roots (`SAMPLE_ACCOUNTS`) so seeded
      documents start consistent.
- [ ] Account dialog: statement role and operating class controls for root
      accounts.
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
- Validation tests: classifications rejected on non-root accounts; operating
  class rejected when it does not match the statement role; roots rejected
  when missing a required statement_role or operating_class.
- Report tests: balance sheet collects position roots; income statement
  splits performance roots by operating class.
- pytest-qt smoke tests for the Reports view (headless, like the rest).