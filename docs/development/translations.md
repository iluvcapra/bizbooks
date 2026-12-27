# Translations

User-visible strings are translated with Qt's translation system. The
source catalogs live in `translations/*.ts`; compiled catalogs live in
`app/translations/*.qm` and are loaded at startup for the system locale.
The core layer (`app/core/`, including `app/core/ingest/`) is Qt-free
and holds no translatable text: it raises symbolic `CoreError` codes
that `app.errors` renders in the active catalog.

```sh
uv run python scripts/translations.py update   # merge source strings into .ts
uv run python scripts/translations.py compile  # build app/translations/*.qm
```

Run `compile` before launching with a translation or before `uv build`.
See `translations/README.md` for details.
