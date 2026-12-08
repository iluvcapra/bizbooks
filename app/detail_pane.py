from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget


class DetailPane(QWidget):
    """Right-hand pane hosting the detail widget of the selected source."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # Hosts whichever widget the selected source provides via detail().
        self._container = QWidget()
        self._content_layout = QVBoxLayout(self._container)
        self._content_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._container)

    def set_detail(self, widget: QWidget | None) -> None:
        """Replace the currently shown detail widget; None clears the pane."""
        while (layout_item := self._content_layout.takeAt(0)) is not None:
            child = layout_item.widget()
            if child is not None:
                child.deleteLater()
        if widget is not None:
            self._content_layout.addWidget(widget)