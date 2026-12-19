"""Update and compile Qt translation catalogs.

Usage (from the repo root, with the project environment active):

    uv run python scripts/translations.py update
    uv run python scripts/translations.py compile

``update`` runs ``pyside6-lupdate`` over the ``app`` package, merging
new/changed source strings into every ``translations/*.ts`` catalog.
``compile`` runs ``pyside6-lrelease`` to turn each ``.ts`` into a
``.qm`` under ``app/translations/``, where the app loads it at startup.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "app"
SOURCE_DIR = ROOT / "translations"
OUTPUT_DIR = APP_DIR / "translations"


def _tool(name: str) -> str:
    """Locate a PySide6 translation tool, preferring the active venv."""
    candidate = Path(sys.executable).parent / name
    if candidate.exists():
        return str(candidate)
    found = shutil.which(name)
    if found is None:
        raise SystemExit(
            f"{name} was not found. Run `uv sync` to install PySide6's tools."
        )
    return found


def update() -> None:
    """Extract/merge translatable strings into the .ts catalogs."""
    catalogs = sorted(SOURCE_DIR.glob("*.ts"))
    if not catalogs:
        print(
            f"No catalogs found in {SOURCE_DIR}. Create one with "
            "`pyside6-lupdate app -extensions py -ts translations/bizbooks_<lang>.ts`.",
            file=sys.stderr,
        )
        return
    subprocess.run(
        [
            _tool("pyside6-lupdate"),
            "-extensions",
            "py",
            str(APP_DIR),
            "-ts",
            *(str(path) for path in catalogs),
        ],
        check=True,
    )


def compile_catalogs() -> None:
    """Compile every .ts catalog into a .qm under app/translations."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    catalogs = sorted(SOURCE_DIR.glob("*.ts"))
    if not catalogs:
        print(f"No catalogs found in {SOURCE_DIR}.", file=sys.stderr)
        return
    for catalog in catalogs:
        target = OUTPUT_DIR / f"{catalog.stem}.qm"
        subprocess.run(
            [_tool("pyside6-lrelease"), str(catalog), "-qm", str(target)],
            check=True,
        )


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["update"]:
        update()
    elif args == ["compile"]:
        compile_catalogs()
    else:
        print(
            "Usage: python scripts/translations.py {update|compile}",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
