from __future__ import annotations

from PySide6.QtWidgets import QStyle, QVBoxLayout, QWidget

from app.core.fetch import fetch_balanced_transactions
from app.views.ledger_table import LedgerTable
from app.views.source_item import SourceItem


class LedgerItem(SourceItem):
    """The Ledger view.

    Displays the balanced transactions: each transaction is a row by
    date, with one sub-row per entry beneath it.
    """

    def __init__(self) -> None:
        super().__init__("Ledger", QStyle.StandardPixmap.SP_FileIcon)

    def detail(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)

        table = LedgerTable()
        table.load_transactions(fetch_balanced_transactions())
        layout.addWidget(table)

        return container