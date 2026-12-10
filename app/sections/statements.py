from PySide6.QtWidgets import QLabel, QStyle, QWidget

from app.source_item import SourceItem


class StatementsSourceItem(SourceItem):
    def __init__(self) -> None:
        super().__init__("Statements", QStyle.StandardPixmap.SP_DirIcon)

    def detail(self) -> QWidget:
        return QLabel("Details for Source 2.")
