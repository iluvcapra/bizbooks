"""Import receipt files as pending receipts."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from app.core.database import Database
from app.core.schema import Attachment, Receipt
from app.core.types import ReceiptStatus
from app.i18n import format_placeholders
from app.ingest.result import ImportResult

# Supported receipt file extensions and the MIME type stored with each.
# The mapping is explicit rather than relying on mimetypes.guess_type,
# whose HEIC support varies between platforms.
_RECEIPT_MIME_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".pdf": "application/pdf",
}


def receipt_mime_type(path: str | Path) -> str:
    """The MIME type for a supported receipt file.

    Raises ValueError if the file's extension is not one of the
    supported receipt formats (PNG, JPEG, HEIC/HEIF, PDF).
    """
    suffix = Path(path).suffix.lower()
    mime_type = _RECEIPT_MIME_TYPES.get(suffix)
    if mime_type is None:
        raise ValueError(
            format_placeholders(
                QCoreApplication.translate(
                    "ingest", "Unsupported receipt file type: %1"
                ),
                repr(str(path)),
            )
        )
    return mime_type


def _file_date(path: Path) -> date:
    """The file's creation date, falling back to its modification date.

    macOS and some BSDs expose st_birthtime; elsewhere the modification
    time is the closest available proxy.
    """
    stat = path.stat()
    timestamp = getattr(stat, "st_birthtime", None)
    if timestamp is None:
        timestamp = stat.st_mtime
    return datetime.fromtimestamp(timestamp).date()


def import_receipts(
    paths: Sequence[str | Path], db: Database
) -> ImportResult:
    """Import receipt files into the database as pending receipts.

    Each supported file is stored as an Attachment (gzipped by the
    column type) with a Receipt pointing at it. The receipt's default
    date comes from the file's creation date and its default memo from
    the file name without its extension. Duplicate files are imported
    again rather than rejected. Everything is added in a single session,
    so a failure on any file leaves none of them behind. Returns an
    ImportResult counting what was imported.
    """
    imported = 0
    with db.session_scope() as session:
        for raw_path in paths:
            path = Path(raw_path)
            mime_type = receipt_mime_type(path)
            content = path.read_bytes()
            if not content:
                raise ValueError(
                    format_placeholders(
                        QCoreApplication.translate(
                            "ingest", "Receipt file is empty: %1"
                        ),
                        repr(str(path)),
                    )
                )
            session.add(
                Receipt(
                    attachment=Attachment(
                        title=path.name,
                        content=content,
                        mime_type=mime_type,
                    ),
                    status=ReceiptStatus.PENDING,
                    date=_file_date(path),
                    memo=path.stem,
                )
            )
            imported += 1
    return ImportResult(imported=imported)
