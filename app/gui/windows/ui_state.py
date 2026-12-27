"""Persistence of a window's UI state in the active document.

The mixin saves and restores the window's geometry — including whether
it was maximized — and, for hosts with a sources list, the class of the
last selected source, so both survive closing and reopening the
document. The state lives in the document's settings, so it follows the
document across sessions. Keys are qualified with the window's class
name, so windows of different classes can persist state side by side.

Mixed in as the first base of a Qt window class — QMainWindow or
QDialog. The mixin holds the persistence logic only; each host wires
its own save trigger, since exit paths differ — a main window saves on
its close event, a dialog on its finished signal.
"""

from __future__ import annotations

from typing import cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QListWidget, QWidget

from app.core.settings import get_setting, set_setting
from app.gui.views.source_item import SourceItem

# Settings key suffixes written by the mixin, appended to the window's
# class name (see UiStateMixin._state_key). Geometry stores the window's
# x, y, width, height, and whether it was maximized; the last source
# stores the class name of the source selected when the window closed —
# a stable identity that display names (i18n, renames) can't change.
_KEY_GEOMETRY = "geometry"
_KEY_LAST_SOURCE = "last_source"


class UiStateMixin:
    """Save and restore window UI state in the active document.

    Mixed in as the first base of a Qt window class — QMainWindow or
    QDialog. The host is a widget at runtime, so the geometry API is
    reached through a cast, mirroring the mixins in app.util.

    Interface the host supplies:

    - ``_document_path``: the document this window's state belongs to.
      It defaults to None, which disables persistence; hosts that track
      a document assign it. Hosts without a document path (a dialog
      opened over the active document, say) override
      ``_persist_enabled`` instead.
    - ``sources_list``: optional. Hosts that persist the selected source
      expose a ``sources_list`` attribute (a QListWidget); with it unset,
      the source part is skipped.
    """

    # Interface the host window supplies (see the class docstring):
    _document_path: str | None = None

    def _sources_list(self) -> QListWidget | None:
        """The host's sources list, if it exposes one."""
        sources = getattr(self, "sources_list", None)
        return sources if isinstance(sources, QListWidget) else None

    def _state_key(self, suffix: str) -> str:
        """Settings key for *suffix*, qualified by the window's class name.

        Qualifying by class keeps windows of different classes from
        overwriting each other's saved state. A renamed window class
        starts fresh: its previously saved keys are orphaned.
        """
        return f"{type(self).__name__}.{suffix}"

    def _persist_enabled(self) -> bool:
        """Whether this window persists its state to a document.

        The base ties persistence to an active document path; hosts
        without one may override.
        """
        return self._document_path is not None

    def _save_ui_state(self) -> None:
        """Persist the window geometry and current source to the document.

        A no-op when persistence is disabled.
        """
        if not self._persist_enabled():
            return
        self._save_window_geometry()
        self._save_current_source()

    def _save_window_geometry(self) -> None:
        """Persist the window rectangle and maximized flag.

        When maximized, the underlying rectangle is stored so the restored
        window returns to its pre-maximized size when un-maximized.
        """
        # The mixin is mixed into a Qt window class, so self is a widget
        # at runtime; the cast lets the type checker see that here.
        host = cast(QWidget, self)
        maximized = host.isMaximized()
        geometry = host.normalGeometry() if maximized else host.geometry()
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
        """Persist the class name of the currently selected source.

        The class name is the source's stable identity — unlike the
        display name, it doesn't change with translation or a rename.
        Skipped when the host has no sources list. With no selection,
        any previously saved source is left untouched.
        """
        sources_list = self._sources_list()
        if sources_list is None:
            return
        current = sources_list.currentItem()
        if current is not None:
            source = current.data(Qt.ItemDataRole.UserRole)
            if isinstance(source, SourceItem):
                set_setting(
                    self._state_key(_KEY_LAST_SOURCE),
                    {"class": type(source).__name__},
                )

    def _restore_ui_state(self) -> None:
        """Apply the persisted window geometry and source selection.

        Reads from the active document's settings; each key that is absent
        keeps the default set during construction (window size and, for
        hosts with a sources list, the first source). A no-op when
        persistence is disabled.
        """
        if not self._persist_enabled():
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
        # The mixin is mixed into a Qt window class, so self is a widget
        # at runtime; the cast lets the type checker see that here.
        host = cast(QWidget, self)
        host.setGeometry(
            geometry["x"], geometry["y"], geometry["width"], geometry["height"]
        )
        if geometry.get("maximized", False):
            host.setWindowState(Qt.WindowState.WindowMaximized)

    def _restore_current_source(self) -> None:
        """Select the persisted source by class name.

        Skipped when the host has no sources list. An absent or unknown
        class keeps the default selection made during construction (the
        first source).
        """
        sources_list = self._sources_list()
        if sources_list is None:
            return
        last_source = get_setting(self._state_key(_KEY_LAST_SOURCE))
        if last_source is None:
            return
        class_name = last_source.get("class")
        for row in range(sources_list.count()):
            item = sources_list.item(row)
            source = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(source, SourceItem) and type(source).__name__ == class_name:
                sources_list.setCurrentRow(row)
                break