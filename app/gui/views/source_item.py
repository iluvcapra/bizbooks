from __future__ import annotations

from abc import ABC, abstractmethod

from PySide6.QtWidgets import QStyle, QWidget


class SourceItem(ABC):
    """A single entry in the sources list."""

    def __init__(self, icon: QStyle.StandardPixmap) -> None:
        self.icon = icon

    @property
    @abstractmethod
    def name(self) -> str:
        """The source's display name, translated on access.

        Subclasses translate their own literal so the name follows the
        active locale even though the source instances are built at
        import time.
        """

    @abstractmethod
    def detail(self) -> QWidget:
        """Return the widget shown in the detail pane for this source."""
