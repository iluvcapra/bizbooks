from __future__ import annotations

from typing import NamedTuple


class ImportResult(NamedTuple):
    """The outcome of importing one file.

    ``imported`` counts the transactions added to the database;
    ``matched`` counts those left out because they matched an existing
    transaction, such as duplicates by FITID.
    """

    imported: int
    matched: int