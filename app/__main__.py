"""Shell entrypoint for BizBooks.

The entrypoint is presentation-agnostic: it selects a presentation and
imports its launcher lazily, so running a non-Qt presentation (e.g. a
web server) never imports PySide6.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from importlib import import_module

type Launcher = Callable[[Sequence[str]], int]

# Presentation name -> (module, callable). Add new front ends here; the
# module is imported only when that presentation is selected.
_PRESENTATIONS: dict[str, tuple[str, str]] = {
    "gui": ("app.gui.launcher", "launch"),
}

_DEFAULT_PRESENTATION = "gui"


def _select_presentation(args: Sequence[str]) -> tuple[str, list[str]]:
    """Take the presentation name from the first positional argument.

    ``bizbooks gui [document]`` and ``bizbooks web --port 8080`` select a
    presentation. If the first argument is not a known presentation name,
    the default (``gui``) is used and every argument is passed through, so
    ``bizbooks book.books`` still opens a document in the GUI.
    """
    if args and args[0] in _PRESENTATIONS:
        return args[0], list(args[1:])
    return _DEFAULT_PRESENTATION, list(args)


def _load_launcher(name: str) -> Launcher:
    try:
        module_name, attribute = _PRESENTATIONS[name]
    except KeyError:
        choices = ", ".join(sorted(_PRESENTATIONS))
        raise SystemExit(
            f"Unknown presentation {name!r}; choose one of: {choices}"
        ) from None
    module = import_module(module_name)
    return getattr(module, attribute)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the selected presentation; *argv* excludes the program name."""
    args = list(sys.argv[1:] if argv is None else argv)
    presentation, remaining = _select_presentation(args)
    return _load_launcher(presentation)(remaining)


if __name__ == "__main__":
    raise SystemExit(main())
