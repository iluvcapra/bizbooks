from __future__ import annotations

from pathlib import Path

import pytest

from app.core.database import initialize
from app.core.sample_data import SAMPLE_ACCOUNTS


@pytest.fixture
def initialized_db(tmp_path: Path):
    """A fresh database seeded with the sample accounts (no entries)."""
    db_path = tmp_path / "test.books"
    initialize(db_path, SAMPLE_ACCOUNTS)
    return db_path