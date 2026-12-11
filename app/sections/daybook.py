from __future__ import annotations

from PySide6.QtWidgets import QStyle, QWidget

from app.source_item import SourceItem


class DaybookSourceItem(SourceItem):
    """The Daybook View

    The Daybook displays all entries that are not yet a part of a balanced transaction.

    """

    def __init__(self) -> None:
        super().__init__("Daybook", QStyle.StandardPixmap.SP_FileIcon)

    def detail(self) -> QWidget:
        container = QWidget()

        return container
