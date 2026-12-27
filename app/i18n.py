"""Translation helpers and Qt translator installation.

User-visible strings are translated through Qt's translation system:
widgets call ``self.tr()``, while module-level presentation functions
call ``QCoreApplication.translate()``. The core and ingest layers are
Qt-free and raise symbolic errors (see ``app.core.errors``);
``app.errors`` renders them in the active catalog. ``pyside6-lupdate``
extracts the literals into ``translations/*.ts`` and
``pyside6-lrelease`` compiles them into ``app/translations/*.qm``.

PySide6's ``tr()`` returns a plain ``str`` (not a ``QString``), so Qt's
``%1``/``%2`` placeholders are substituted with ``format_placeholders``.
Qt's ``%n`` plural placeholder is handled by ``translate`` itself when
the ``n`` argument is supplied.
"""

from __future__ import annotations

import re
from importlib import resources

from PySide6.QtCore import (
    QCoreApplication,
    QLibraryInfo,
    QLocale,
    QTranslator,
)

# Directory inside the app package holding the compiled .qm catalogs.
_TRANSLATIONS_DIR = "translations"

# Base name of the app's own catalog (bizbooks_<locale>.qm).
_APP_CATALOG = "bizbooks"

_PLACEHOLDER_RE = re.compile(r"%(\d+)")


def format_placeholders(text: str, *args: object) -> str:
    """Substitute Qt-style %1, %2, ... placeholders in *text*.

    Unknown placeholders are left untouched, so a translation that adds
    a placeholder the caller did not supply still renders visibly rather
    than raising.
    """

    def replace(match: re.Match[str]) -> str:
        index = int(match.group(1))
        if 1 <= index <= len(args):
            return str(args[index - 1])
        return match.group(0)

    return _PLACEHOLDER_RE.sub(replace, text)


def _load_catalog(
    app: QCoreApplication,
    locale: QLocale,
    filename: str,
    directory: str,
) -> QTranslator | None:
    """Load the first catalog matching *locale*'s language fallbacks."""
    for language in locale.uiLanguages():
        translator = QTranslator(app)
        if translator.load(QLocale(language), filename, "_", directory):
            app.installTranslator(translator)
            return translator
    return None


def install_translators(
    app: QCoreApplication,
    locale: QLocale | None = None,
) -> list[QTranslator]:
    """Install Qt's and the app's translators for *locale*.

    Defaults to the system locale. Returns the installed translators;
    they are parented to *app* so they stay alive for the app's lifetime.
    """
    locale = locale or QLocale.system()
    translators: list[QTranslator] = []

    # Qt's own catalog translates standard buttons (OK/Cancel/Yes/No),
    # file dialogs, calendar widgets, and other built-in widget text.
    qt_dir = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    qt_translator = _load_catalog(app, locale, "qtbase", qt_dir)
    if qt_translator is not None:
        translators.append(qt_translator)

    # The app's catalog lives beside the package as app/translations/*.qm.
    app_dir = resources.files("app").joinpath(_TRANSLATIONS_DIR)
    if app_dir.is_dir():
        with resources.as_file(app_dir) as path:
            app_translator = _load_catalog(
                app, locale, _APP_CATALOG, str(path)
            )
            if app_translator is not None:
                translators.append(app_translator)

    return translators
