from __future__ import annotations

from abc import ABC, abstractmethod

from PySide6.QtWidgets import QLabel, QStyle, QWidget


class SourceItem(ABC):
    """A single entry in the sources list."""

    def __init__(self, name: str, icon: QStyle.StandardPixmap) -> None:
        self.name = name
        self.icon = icon

    @abstractmethod
    def detail(self) -> QWidget:
        """Return the widget shown in the detail pane for this source."""


class ComputerSourceItem(SourceItem):
    def __init__(self) -> None:
        super().__init__("Source 3", QStyle.StandardPixmap.SP_ComputerIcon)

    def detail(self) -> QWidget:
        return QLabel("Details for Source 3.")