"""Persistence of a window's UI state in the active document.

The mixin saves and restores the window's geometry — including whether
it was maximized — and the name of the last selected source, so both
survive closing and reopening the document. The state lives in the
document's settings, so it follows the document across sessions. Keys
are qualified with the window's class name, so windows of different
classes can persist state side by side.

Mixed into QMainWindow subclasses. The host must provide ``_document_path``
(None when no document is active) and expose its source list as
``sources_list``; with no document active, nothing is persisted.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QListWidget, QMainWindow

from app.core.settings import get_setting, set_setting
from app.views.source_item import SourceItem

# Settings key suffixes written by the mixin, appended to the window's
# class name (see UiStateMixin._state_key). Geometry stores the window's
# x, y, width, height, and whether it was maximized; the last source
# stores the name of the source that was selected when the window closed.
_KEY_GEOMETRY = "geometry"
_KEY_LAST_SOURCE = "last_source"


class UiStateMixin(QMainWindow):
    """Save and restore the window geometry and selected source."""

    # Interface the host window must supply:
    _document_path: str | None
    sources_list: QListWidget

    def _state_key(self, suffix: str) -> str:
        """Settings key for *suffix*, qualified by the window's class name.

        Qualifying by class keeps windows of different classes from
        overwriting each other's saved state. A renamed window class
        starts fresh: its previously saved keys are orphaned.
        """
        return f"{type(self).__name__}.{suffix}"

    def closeEvent(self, event: QCloseEvent) -> None:
        self._save_ui_state()
        super().closeEvent(event)

    def _save_ui_state(self) -> None:
        """Persist the window geometry and current source to the document.

        A no-op when no document is active.
        """
        if self._document_path is None:
            return
        self._save_window_geometry()
        self._save_current_source()

    def _save_window_geometry(self) -> None:
        """Persist the window rectangle and maximized flag.

        When maximized, the underlying rectangle is stored so the restored
        window returns to its pre-maximized size when un-maximized.
        """
        maximized = self.isMaximized()
        geometry = self.normalGeometry() if maximized else self.geometry()
        set_setting(
            self._state_key(_KEY_GEOMETRY),
            {
                "x": geometry.x(),
                "y": geometry.y(),
                "width": geometry.width(),
                "height": geometry.height(),
                "maximized": maximized,
            },
        )

    def _save_current_source(self) -> None:
        """Persist the name of the currently selected source.

        With no selection, any previously saved source is left untouched.
        """
        current = self.sources_list.currentItem()
        if current is not None:
            source = current.data(Qt.ItemDataRole.UserRole)
            if isinstance(source, SourceItem):
                set_setting(self._state_key(_KEY_LAST_SOURCE), {"name": source.name})

    def _restore_ui_state(self) -> None:
        """Apply the persisted window geometry and source selection.

        Reads from the active document's settings; each key that is absent
        keeps the default set during construction (window size and the
        first source). A no-op when no document is active.
        """
        if self._document_path is None:
            return
        self._restore_window_geometry()
        self._restore_current_source()

    def _restore_window_geometry(self) -> None:
        """Apply the persisted window rectangle and maximized flag.

        A row saved before the maximized flag existed restores as a plain
        window.
        """
        geometry = get_setting(self._state_key(_KEY_GEOMETRY))
        if geometry is None:
            return
        self.setGeometry(
            geometry["x"], geometry["y"], geometry["width"], geometry["height"]
        )
        if geometry.get("maximized", False):
            self.setWindowState(Qt.WindowState.WindowMaximized)

    def _restore_current_source(self) -> None:
        """Select the persisted source by name.

        An absent or unknown name keeps the default selection made during
        construction (the first source).
        """
        last_source = get_setting(self._state_key(_KEY_LAST_SOURCE))
        if last_source is None:
            return
        name = last_source.get("name")
        for row in range(self.sources_list.count()):
            item = self.sources_list.item(row)
            source = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(source, SourceItem) and source.name == name:
                self.sources_list.setCurrentRow(row)
                break