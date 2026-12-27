"""Guards that keep the core and ingest layers free of Qt and translation."""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_core_imports_without_pyside6():
    """Every app.core module (including ingest) imports with PySide6 unavailable."""
    code = textwrap.dedent(
        """
        import importlib
        import pkgutil
        import sys

        class BlockPySide6:
            def find_spec(self, fullname, path=None, target=None):
                if fullname == "PySide6" or fullname.startswith("PySide6."):
                    raise ImportError("PySide6 is blocked")
                return None

        sys.meta_path.insert(0, BlockPySide6())

        package = importlib.import_module("app.core")
        for module in pkgutil.walk_packages(
            package.__path__, "app.core."
        ):
            importlib.import_module(module.name)

        leaked = [
            name
            for name in sys.modules
            if name == "PySide6" or name.startswith("PySide6.")
        ]
        assert not leaked, f"app.core imported PySide6: {leaked}"
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    assert result.returncode == 0, result.stderr
