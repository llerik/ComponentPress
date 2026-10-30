"""Viewport rulers drawn in the editor's millimetre coordinate system."""

from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QPoint, QPointF
from PySide6.QtGui import QPaintEvent, QPainter, QPen
from PySide6.QtWidgets import QWidget


def _tick_step(pixels_per_mm: float) -> int:
    return 1 if pixels_per_mm >= 5 else 5 if pixels_per_mm >= 1 else 10


def _has_label(value: float) -> bool:
    return round(value) % 10 == 0


class CanvasRuler(QWidget):
    def __init__(self, canvas: Any, horizontal: bool):
        super().__init__(canvas)
        self.canvas = canvas
        self.horizontal = horizontal
        self.cursor_mm: float | None = None
        self.setMouseTracking(True)

    def set_cursor(self, value: float | None) -> None:
        self.cursor_mm = value
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().button())
        painter.setPen(self.palette().buttonText().color())
        self._draw_ticks(painter)
        if self.cursor_mm is not None:
            self._draw_cursor(painter)
        painter.end()

    def _draw_ticks(self, painter: QPainter) -> None:
        horizontal = self.horizontal
        extent = self.width() if horizontal else self.height()
        scale = self.canvas.transform().m11() * self.canvas._world_per_mm_x
        if not horizontal:
            scale = self.canvas.transform().m22() * self.canvas._world_per_mm_y
        first = self._coordinate(0 if horizontal else 1, 0)
        last = self._coordinate(0 if horizontal else 1, extent)
        tick_step = _tick_step(abs(scale))
        for tick in range(math.ceil(min(first, last)), math.floor(max(first, last)) + 1):
            value = float(tick)
            self._draw_tick(painter, value, self._pixel(value), extent, tick_step)

    def _coordinate(self, axis: int, pixel: int) -> float:
        point = self.canvas.mapToScene(QPoint(pixel if axis == 0 else 0, pixel if axis == 1 else 0))
        return point.x() / self.canvas._world_per_mm_x if axis == 0 else point.y() / self.canvas._world_per_mm_y

    def _pixel(self, millimetres: float) -> float:
        world = self.canvas._world_per_mm_x if self.horizontal else self.canvas._world_per_mm_y
        point = self.canvas.viewportTransform().map(QPointF(millimetres * world, millimetres * world))
        return point.x() if self.horizontal else point.y()

    def _draw_tick(self, painter: QPainter, value: float, pixel: float, extent: int, step: int) -> None:
        labelled = _has_label(value)
        major = round(value) % step == 0
        length = 8 if labelled else 6 if major else 3
        if self.horizontal:
            painter.drawLine(round(pixel), self.height(), round(pixel), self.height() - length)
            if labelled:
                painter.drawText(round(pixel) + 2, self.height() - 9, f"{value:g}")
        else:
            painter.drawLine(self.width(), round(pixel), self.width() - length, round(pixel))
            if labelled:
                painter.save()
                painter.translate(self.width() - 8, round(pixel) - 2)
                painter.rotate(-90)
                painter.drawText(0, 0, f"{value:g}")
                painter.restore()

    def _draw_cursor(self, painter: QPainter) -> None:
        pixel = round(self._pixel(self.cursor_mm))
        painter.setPen(QPen(self.palette().highlight().color(), 1))
        if self.horizontal:
            painter.drawLine(pixel, 0, pixel, self.height())
        else:
            painter.drawLine(0, pixel, self.width(), pixel)
