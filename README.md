# BizBooks

Small-business accounting app built with Qt (PySide6). A "book" is a
SQLite document stored as a `.books` file; new documents start with a
sample chart of accounts you can build on.

## Requirements

- Python 3.12 or newer
- [uv](https://docs.astral.sh/uv/) for the workflows below (plain `pip`
  also works, see below)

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

## First run

Start the app:

```sh
bizbooks                          # or, from the repo: uv run bizbooks
```

The main window stays hidden until you choose a document. You can skip the
dialog altogether by naming a document on the command line:

```sh
bizbooks path/to/my-book.books
```

### Where the app keeps its state

The last opened document is remembered in an INI file:

- `~/.config/BizBooks/config.ini`, or
- `$XDG_CONFIG_HOME/BizBooks/config.ini` when that variable is set

The same INI format and code path is used on every platform. The file
and its directory are created automatically when you first open a
document.

## Development

```sh
uv run pytest                 # test suite (runs headless)
uv run ruff check app tests   # lint
```

### Translations

User-visible strings are translated with Qt's translation system. The
source catalogs live in `translations/*.ts`; compiled catalogs live in
`app/translations/*.qm` and are loaded at startup for the system locale.

```sh
uv run python scripts/translations.py update   # merge source strings into .ts
uv run python scripts/translations.py compile  # build app/translations/*.qm
```

Run `compile` before launching with a translation or before `uv build`.
See `translations/README.md` for details.

### Building distributions

```sh
uv build
```

Produces a wheel and a source distribution under `dist/`.