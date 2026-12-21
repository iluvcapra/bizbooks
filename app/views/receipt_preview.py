"""Inline preview of a receipt file."""

from __future__ import annotations

import importlib
import tempfile
from pathlib import Path
from typing import Any, cast

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

# Maximum size the inline image preview is scaled to.
_PREVIEW_SIZE = QSize(420, 600)


def _pdf_classes() -> tuple[Any, Any] | None:
    """The QtPdf document and view classes, or None if unavailable.

    QtPdf ships with PySide6-Addons, which the pyside6 meta-package
    pulls in, but a minimal Qt build may omit it; the import is done
    dynamically so the preview can fall back to opening the file
    externally.
    """
    try:
        pdf_module = importlib.import_module("PySide6.QtPdf")
        widgets_module = importlib.import_module("PySide6.QtPdfWidgets")
    except ImportError:
        return None
    return pdf_module.QPdfDocument, widgets_module.QPdfView


class ReceiptPreview(QWidget):
    """Inline preview of a receipt file with an open-externally fallback.

    Images are decoded with QPixmap and scaled to fit; PDFs are shown
    with QtPdf when the Qt build provides it. Anything that cannot be
    rendered inline — an unsupported image codec such as HEIC on some
    platforms, or a Qt build without QtPdf — falls back to a message and
    the Open externally button, which hands the file to the system's
    default application.
    """

    def __init__(
        self,
        content: bytes,
        mime_type: str,
        file_name: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._content = content
        self._file_name = file_name
        self._pdf_document: Any = None

        layout = QVBoxLayout(self)
        self._preview: QWidget = QLabel()
        label = cast(QLabel, self._preview)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setMinimumSize(320, 320)
        layout.addWidget(self._preview, 1)

        open_button = QPushButton(self.tr("Open externally"))
        open_button.clicked.connect(self._open_externally)
        layout.addWidget(open_button)

        self._show_preview(mime_type)

    def _show_preview(self, mime_type: str) -> None:
        """Render the file inline, or show the fallback message."""
        if mime_type.startswith("image/"):
            pixmap = QPixmap()
            if pixmap.loadFromData(self._content):
                label = cast(QLabel, self._preview)
                label.setPixmap(
                    pixmap.scaled(
                        _PREVIEW_SIZE,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
                return
        elif mime_type == "application/pdf" and self._show_pdf():
            return
        cast(QLabel, self._preview).setText(self.tr("Preview not available"))

    def _show_pdf(self) -> bool:
        """Show the PDF inline; returns False when QtPdf cannot render it."""
        classes = _pdf_classes()
        if classes is None:
            return False
        pdf_document_class, pdf_view_class = classes
        path = self._write_temp_file()
        document = pdf_document_class(self)
        document.load(str(path))
        if document.status() not in (
            pdf_document_class.Status.Ready,
            pdf_document_class.Status.Loading,
        ):
            return False
        view = pdf_view_class(self)
        view.setDocument(document)
        view.setPageMode(pdf_view_class.PageMode.MultiPage)
        view.setZoomMode(pdf_view_class.ZoomMode.FitToWidth)
        layout = self.layout()
        if isinstance(layout, QVBoxLayout):
            layout.removeWidget(self._preview)
            self._preview.deleteLater()
            layout.insertWidget(0, view, 1)
        self._preview = view
        self._pdf_document = document
        return True

    def _write_temp_file(self) -> Path:
        """Write the receipt bytes to a temp file under its own name."""
        temp_dir = tempfile.mkdtemp()
        path = Path(temp_dir) / Path(self._file_name).name
        path.write_bytes(self._content)
        return path

    def _open_externally(self) -> None:
        """Hand the receipt file to the system's default application."""
        path = self._write_temp_file()
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
