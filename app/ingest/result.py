from __future__ import annotations

from typing import NamedTuple


class ImportResult(NamedTuple):
    """The outcome of importing one file.

    ``imported`` counts the records added to the database; ``matched``
    counts those left out because they matched an existing record, such
    as duplicates by FITID or by email.
    """

    imported: int
    matched: int