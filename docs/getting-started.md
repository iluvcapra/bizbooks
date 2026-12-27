# Getting Started

TODO: installation instructions.

## Requirements

- Python 3.12 or newer
- [uv](https://docs.astral.sh/uv/) (or plain `pip`)

## Installation

TODO: document `uv sync`, `uv tool install .`, and `pip install .`.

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
