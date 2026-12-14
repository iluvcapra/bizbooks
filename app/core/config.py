"""Read and write app-level configuration stored as an INI file.

Where the document settings (app.core.settings) live inside each
document's database, this configuration follows the user across
documents: it records things like the last opened document, so the
startup dialog can offer to reopen it. The file is INI-formatted and
lives under the user's .config directory — $XDG_CONFIG_HOME when set
(the Linux convention), ~/.config otherwise — so the same code and
format work on every platform.
"""

from __future__ import annotations

import configparser
import os
from pathlib import Path

_SECTION = "Main"
_KEY_LAST_DOCUMENT = "last_document"


def config_path() -> Path:
    """The path of the app's INI config file."""
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / "BizBooks" / "config.ini"


def _read_parser() -> configparser.ConfigParser:
    """The current config, or a fresh empty one when unreadable.

    A malformed file must not keep the app from starting; it is treated
    as if there were no configuration at all.
    """
    parser = configparser.ConfigParser()
    try:
        parser.read(config_path(), encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError):
        return configparser.ConfigParser()
    return parser


def last_document() -> str | None:
    """The path of the most recently opened document, or None."""
    value = _read_parser().get(_SECTION, _KEY_LAST_DOCUMENT, fallback=None)
    return value or None


def set_last_document(path: str | Path) -> None:
    """Record *path* as the most recently opened document.

    The path is stored resolved and absolute, so a document opened via
    a relative path or a ~/ shortcut is remembered in canonical form.
    """
    target = config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    parser = _read_parser()
    if not parser.has_section(_SECTION):
        parser.add_section(_SECTION)
    parser.set(
        _SECTION, _KEY_LAST_DOCUMENT, str(Path(path).expanduser().resolve())
    )
    with target.open("w", encoding="utf-8") as handle:
        parser.write(handle)