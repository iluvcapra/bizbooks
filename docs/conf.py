"""Sphinx configuration for BizBooks documentation."""

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
with (ROOT / "pyproject.toml").open("rb") as f:
    pyproject = tomllib.load(f)

project = "BizBooks"
author = "BizBooks contributors"
copyright = "2026, BizBooks contributors"
version = pyproject["project"]["version"]
release = version

extensions = ["myst_parser"]

source_suffix = {
    ".rst": "restructuredtext",
    ".md": "markdown",
}

myst_enable_extensions = ["colon_fence", "deflist", "tasklist"]
myst_heading_anchors = 3

root_doc = "index"
exclude_patterns = ["_build", "screenshots/README.md", "Thumbs.db", ".DS_Store"]
templates_path = ["_templates"]

html_theme = "sphinx_rtd_theme"
html_static_path = ["_static"]
html_theme_options = {
    "collapse_navigation": False,
    "sticky_navigation": True,
    "navigation_depth": 4,
    "includehidden": True,
    "titles_only": False,
}
