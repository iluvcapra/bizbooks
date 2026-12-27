# Translation catalogs

The `.ts` files here are the source catalogs extracted from the app's
`tr()` / `QCoreApplication.translate()` calls in the presentation layer.
The core layer (`app/core/`, including `app/core/ingest/`) is Qt-free
and holds no translatable text: it raises symbolic `CoreError` codes,
which `app.errors` renders in the active catalog. The compiled `.qm`
files live in `app/translations/` and are loaded at startup by
`app.i18n.install_translators`.

## Workflow

```sh
# Extract/merge source strings into every catalog
uv run python scripts/translations.py update

# Compile every .ts into app/translations/*.qm
uv run python scripts/translations.py compile
```

Edit the `.ts` files with Qt Linguist (`pyside6-linguist`) or by hand.
`bizbooks_es.ts` is a starter Spanish catalog; `update` will add any
strings it does not yet cover as unfinished entries.

To add a language, create a catalog with:

```sh
uv run pyside6-lupdate app -extensions py -ts translations/bizbooks_<lang>.ts
```

The app picks the catalog matching the system locale (or the locale
passed to `install_translators`). Untranslated strings fall back to the
English source text.
