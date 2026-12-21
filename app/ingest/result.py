from __future__ import annotations

from typing import NamedTuple


class ImportResult(NamedTuple):
    """The outcome of importing one file.

    ``imported`` counts the records added to the database; ``matched``
    counts those left out because they matched an existing record, such
    as duplicates by FITID or by email. Every imported statement line
    starts life awaiting the user's review — as a tentative match or
    parked for a decision — so there is no separate linked or parked
    count. ``matched`` defaults to zero for importers that don't resolve
    lines against entries, such as the vCard import. ``run_id`` names the
    ImportRun the records were grouped under, when the importer created
    one; it is None when nothing was imported.
    """

    imported: int
    matched: int = 0
    run_id: int | None = None