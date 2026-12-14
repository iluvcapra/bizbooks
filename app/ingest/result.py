from __future__ import annotations

from typing import NamedTuple


class ImportResult(NamedTuple):
    """The outcome of importing one file.

    ``imported`` counts the records added to the database; ``matched``
    counts those left out because they matched an existing record, such
    as duplicates by FITID or by email. ``linked`` counts statement lines
    that matched a pre-existing entry — typically one entered by hand —
    instead of booking a new one, and ``review`` counts lines left
    parked because several entries could have been their counterpart.
    Both default to zero for importers that don't resolve lines against
    entries, such as the vCard import.
    """

    imported: int
    matched: int
    linked: int = 0
    review: int = 0