from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction, QFont
from PySide6.QtWidgets import (
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QSplitter,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from app.detail_pane import DetailPane
from app.sections.chart_of_accounts import ChartOfAccountsItem
from app.source_item import (
    ComputerSourceItem,
    DirectorySourceItem,
    SourceItem,
)

_SAMPLE_SOURCES = [
    ChartOfAccountsItem(),
    DirectorySourceItem(),
    ComputerSourceItem(),
]


class MainWindow(QMainWindow):
    """Main application window."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Qt Test")
        self.resize(QSize(900, 600))

        self._build_menu()
        self._build_central_widget()

    def _build_menu(self) -> None:
        menubar = self.menuBar()

        file_menu = menubar.addMenu("&File")

        exit_action = QAction("E&xit", self)
        exit_action.setShortcut("Ctrl+Q")
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

        help_menu = menubar.addMenu("&Help")

        about_action = QAction("&About", self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)

    def _build_central_widget(self) -> None:
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._build_sources_pane())
        splitter.addWidget(self._build_detail_pane())
        # Keep the sources pane at its current width on resize; the
        # detail pane absorbs all growth and shrinkage.
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([280, 620])
        self.setCentralWidget(splitter)

        # Select the first source now that both panes exist.
        self.sources_list.setCurrentRow(0)

    def _build_sources_pane(self) -> QWidget:
        pane = QWidget()
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)

        self.sources_list = QListWidget()
        font = QFont()
        font.setPointSize(13)
        self.sources_list.setFont(font)

        for source in _SAMPLE_SOURCES:
            item = QListWidgetItem(source.name)
            item.setData(Qt.ItemDataRole.UserRole, source)
            item.setIcon(self.style().standardIcon(source.icon))
            self.sources_list.addItem(item)

        self.sources_list.setIconSize(
            QSize(
                QStyle.PixelMetric.PM_LargeIconSize, QStyle.PixelMetric.PM_LargeIconSize
            )
        )

        self.sources_list.currentItemChanged.connect(self._on_source_changed)
        layout.addWidget(self.sources_list)

        return pane

    def _build_detail_pane(self) -> DetailPane:
        self.detail_pane = DetailPane()
        return self.detail_pane

    def _on_source_changed(
        self, current: QListWidgetItem | None, previous: QListWidgetItem | None
    ) -> None:
        source = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        if isinstance(source, SourceItem):
            self.detail_pane.set_detail(source.detail())
        else:
            self.detail_pane.set_detail(None)

    def _show_about(self) -> None:
        pass
