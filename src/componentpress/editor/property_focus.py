"""Return keyboard focus from property inputs to the editing canvas."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QComboBox, QLineEdit, QPlainTextEdit, QWidget

_INPUTS = (QLineEdit, QAbstractSpinBox, QPlainTextEdit, QComboBox)


class PropertyFocusReturn(QObject):
    """Moves focus to the canvas after Enter or a click outside the property input fields.

    Moving to another input field keeps focus there; leaving the property panels for another
    panel (tree, events) keeps that panel's focus.
    """

    def __init__(self, panels: tuple[QWidget, ...], canvas: Callable[[], QWidget | None], parent: QObject | None = None):
        super().__init__(parent)
        self._panels = panels
        self._canvas = canvas
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.focusChanged.connect(self._focus_changed)
        for panel in panels:
            for widget in panel.findChildren(QAbstractSpinBox) + panel.findChildren(QLineEdit):
                if isinstance(widget, QLineEdit) and isinstance(widget.parent(), QAbstractSpinBox):
                    continue
                widget.editingFinished.connect(lambda widget=widget: self._editing_finished(widget))

    def _in_panels(self, widget: QWidget | None) -> bool:
        return widget is not None and any(panel is widget or panel.isAncestorOf(widget) for panel in self._panels)

    def _editing_finished(self, widget: QWidget) -> None:
        if widget.hasFocus():
            self._schedule(widget)

    def _focus_changed(self, old: QWidget | None, new: QWidget | None) -> None:
        if not self._in_panels(old) or not isinstance(old, _INPUTS) or isinstance(new, _INPUTS):
            return
        if new is None or self._in_panels(new):
            self._schedule(None)

    def _schedule(self, origin: QWidget | None) -> None:
        QTimer.singleShot(0, self, lambda: self._focus_canvas(origin))

    def _focus_canvas(self, origin: QWidget | None) -> None:
        canvas = self._canvas()
        blocked = QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None
        if canvas is None or blocked or not canvas.isVisible():
            return
        focus = QApplication.focusWidget()
        if focus is None or focus is origin or (self._in_panels(focus) and not isinstance(focus, _INPUTS)):
            canvas.setFocus()
