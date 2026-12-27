"""An in-app PDF preview for generated reports."""

from __future__ import annotations

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, QSize, QSizeF
from PySide6.QtGui import QPainter
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import QVBoxLayout, QWidget

# Resolution at which PDF pages are rasterized for printing. 300 DPI is
# sharp on paper without producing the huge images a printer's native
# resolution would demand.
_PRINT_DPI = 300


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


def _load_pdf(pdf: bytes) -> tuple[QBuffer, QPdfDocument]:
    """Load *pdf* into a document backed by an in-memory buffer."""
    buffer = QBuffer()
    buffer.setData(QByteArray(pdf))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    document = QPdfDocument()
    document.load(buffer)
    return buffer, document


def pdf_page_size(pdf: bytes) -> QSizeF | None:
    """The first page's size in points, or None when the PDF has no pages."""
    _buffer, document = _load_pdf(pdf)
    if document.pageCount() == 0:
        return None
    return document.pagePointSize(0)


def _paint_pdf(printer: QPrinter, pdf: bytes) -> bool:
    """Rasterize *pdf*'s pages and paint them onto *printer*."""
    _buffer, document = _load_pdf(pdf)
    page_count = document.pageCount()
    if page_count == 0:
        return False

    painter = QPainter(printer)
    if not painter.isActive():
        return False
    try:
        page_rect = printer.pageRect(QPrinter.Unit.DevicePixel)
        for page in range(page_count):
            if page > 0:
                printer.newPage()
            point_size = document.pagePointSize(page)
            image_size = QSize(
                max(1, round(point_size.width() * _PRINT_DPI / 72)),
                max(1, round(point_size.height() * _PRINT_DPI / 72)),
            )
            image = document.render(page, image_size)
            if image.isNull():
                continue
            scale = min(
                page_rect.width() / image.width(),
                page_rect.height() / image.height(),
            )
            width = image.width() * scale
            height = image.height() * scale
            x = page_rect.x() + (page_rect.width() - width) / 2
            y = page_rect.y() + (page_rect.height() - height) / 2
            painter.drawImage(QRectF(x, y, width, height), image)
    finally:
        painter.end()
    return True
