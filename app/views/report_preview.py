"""An in-app PDF preview for generated reports."""

from __future__ import annotations

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import QVBoxLayout, QWidget


class ReportPreview(QWidget):
    """A widget showing a generated report's PDF pages.

    ``set_pdf`` loads PDF bytes into a ``QPdfDocument`` backed by an
    in-memory buffer and displays it in a ``QPdfView``. The buffer and
    document are kept alive for as long as the preview holds them.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self._view = QPdfView()
        self._view.setPageMode(QPdfView.PageMode.MultiPage)
        self._view.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        layout.addWidget(self._view)

        self._buffer: QBuffer | None = None
        self._document: QPdfDocument | None = None
        self._pdf: bytes | None = None

    def set_pdf(self, pdf: bytes) -> None:
        """Load *pdf* bytes and show the document."""
        buffer = QBuffer()
        buffer.setData(QByteArray(pdf))
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        document = QPdfDocument(self)
        document.load(buffer)
        previous = self._document
        self._buffer = buffer
        self._document = document
        self._pdf = pdf
        self._view.setDocument(document)
        if previous is not None:
            previous.deleteLater()

    def pdf(self) -> bytes | None:
        """The PDF bytes currently shown, or None before one is loaded."""
        return self._pdf
