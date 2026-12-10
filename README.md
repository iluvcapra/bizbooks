# qt-test

Skeleton Qt application built with [PySide6](https://doc.qt.io/qtforpython-6/).

## Structure

```
main.py             # Entry point: creates QApplication and shows MainWindow
app/
  __init__.py
  core/
    schema.py       # SQLAlchemy schema: Account/Entry models, AccountSide enum
    types.py        # Cents type decorator (Decimal <-> integer hundredths)
  detail_pane.py    # DetailPane widget hosting the selected source's detail view
  main_window.py    # QMainWindow subclass (menu bar, sources/detail splitter)
  sections/
    __init__.py
    chart_of_accounts.py  # Chart-of-accounts source: tree with debit/credit markers
    sample_accounts.py    # Placeholder Account data for the chart of accounts
  source_item.py    # SourceItem abstract base + sample source subclasses
  util.py           # Shared helpers (work-in-progress dialog)
```

## Run

```sh
uv sync
uv run main.py
```