from __future__ import annotations

from typing import NamedTuple


class ImportResult(NamedTuple):
    """The outcome of importing one file.

    ``imported`` counts the transactions added to the database;
    ``skipped`` counts those deliberately left out, such as duplicates
    matched by FITID.
    """

    imported: int
    skipped: int