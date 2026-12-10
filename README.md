# qt-test

Skeleton Qt application built with [PySide6](https://doc.qt.io/qtforpython-6/).

## Structure

```
main.py             # Entry point: picks the database file, initializes/seeds it, starts the app
app/
  __init__.py
  core/
    database.py     # Engine/session lifecycle: init_db, session_scope, seeding helpers
    sample_data.py  # Placeholder Account/Entry data used to seed new databases
    schema.py       # SQLAlchemy schema: Account/Entry models
    types.py        # Shared core types: AccountSide enum, Cents decorator
  detail_pane.py    # DetailPane widget hosting the selected source's detail view
  main_window.py    # QMainWindow subclass (menu bar, sources/detail splitter)
  sections/
    __init__.py
    chart_of_accounts.py  # Chart-of-accounts source: tree with debit/credit markers
    statements.py     # Statements source: account selector + sortable entry table
  source_item.py    # SourceItem abstract base + sample source subclasses
  util.py           # Shared helpers (work-in-progress dialog)
```

## Run

```sh
uv sync
uv run main.py
```

On launch a prompt asks whether to open an existing document or create a
new one; cancelling exits the app. Documents use the .books extension
(appended automatically when omitted). File ▸ New... creates a document
and File ▸ Open... switches to an existing one. An empty database is
seeded with the sample chart of accounts automatically.