# BizBooks

[![Documentation Status](https://readthedocs.org/projects/bizbooks/badge/?version=latest)](https://bizbooks.readthedocs.io/en/latest/)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)](https://www.python.org/downloads/)
[![Lint and Test](https://github.com/iluvcapra/bizbooks/actions/workflows/lint-and-test.yml/badge.svg?branch=master)](https://github.com/iluvcapra/bizbooks/actions/workflows/lint-and-test.yml)

Small-business accounting app built with Qt (PySide6). A "book" is a SQLite
document stored as a `.books` file; new documents start with a sample chart of
accounts you can build on.

**BizBooks** supports double-entry accounting with QIF/QFX import, receipt
and bill import, import matching, expense tracking, statement reconciliation,
and report generation using [`typst`][typst].

Documentation is under construction but [basic installation and developer 
documentation is available][rtd].

_CAUTION:_ This project is under active development and has not had a first
release. Document structure may change without notice and migrations may or may
not be provided.

[typst]: https://typst.app
[rtd]: https://bizbooks.readthedocs.io/en/latest/

## Screenshots

| | |
| --- | --- |
| ![Chart of Accounts](docs/screenshots/01-chart-of-accounts.png) | ![Ledger](docs/screenshots/02-ledger.png) |
| **Chart of Accounts** — the account hierarchy with balances | **Ledger** — every transaction and entry, with status flags and an unbalanced badge |
| ![Reconciliation](docs/screenshots/04-reconciliation.png) | ![Match dialog](docs/screenshots/13-match-dialog.png) |
| **Reconciliation** — match the ledger to a statement and track the cleared balance | **Match dialog** — pick the existing entry an imported bank line belongs to |
| ![Import rules](docs/screenshots/14-import-rules-dialog.png) | |
| **Import rules** — automatically categorize and balance imported lines | |

More screenshots, including reports, receipts, contacts, and dialogs, are in
[`docs/screenshots/`](docs/screenshots/README.md).

## Requirements

- Python 3.12 or newer
- [uv](https://docs.astral.sh/uv/) for the workflows below (plain `pip`
  also works, see below)

## Principles of Operation

**BizBooks** maintains a table of *entries* which each represent a natural
balance change to an given *account*, *accounts* have the property of being
"Debit" or "Credit" accounts, the former being accounts where positive balance
changes represent value moving into an account, and the latter being value
moving out, consistent with accounting terminology.

Entries are bound together into *transactions*, which are "balanced" if the
debit and credit balance for all of the bound entries are equal. Entries and
transactions can be created manually or as a consequence of adding receipts or
other documents to the database, and importing QIF or QFX files can either
create entries or be matched to existing entries.

**BizBooks** is designed with the goal of never perforce deleting a user-entered
value: If a QFX is imported but its linked ledger transactions are deleted, they
remain in the system to be re-linked to new transactions, and receipts or bills
are linked and remain in the system even when their book transactions are
deleted.

**BizBooks** uses Qt for UI presentation and implementation, and the `typst`
typsetting system for printed reports, using templates that are a part of the
`.books` file. Attached receipts, images and PDF data are also stored in the
sqlite `.books` database.

## Installation

### From source (development)

```sh
uv sync          # creates .venv, installs dependencies and BizBooks (editable)
uv run bizbooks  # launch
```

The editable install means source edits take effect immediately.
`uv run python -m app` is an equivalent launch route.

### As a global command

```sh
uv tool install .
bizbooks
```

This installs BizBooks as an isolated tool and puts `bizbooks` on your
PATH (typically `~/.local/bin`).

### Into an existing virtual environment

```sh
uv pip install .     # with uv
pip install .        # or with plain pip
```

Either way, the `bizbooks` command lands in the environment's `bin`
directory.
