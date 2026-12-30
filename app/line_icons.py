"""Small line icons drawn consistently for symptom selection."""

from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import QWidget


class LineIcon(QWidget):
    def __init__(self, name: str, size: int = 22, color: str = "#334155", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.name = name
        self.color = color
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_color(self, color: str) -> None:
        if color != self.color:
            self.color = color
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = min(self.width(), self.height())
        painter.translate((self.width() - side) / 2, (self.height() - side) / 2)
        painter.scale(side / 24.0, side / 24.0)
        pen = QPen(QColor(self.color), 1.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        _draw(painter, self.name)
        painter.end()


def status_pixmap(name: str, size: int, scale: float = 1.0) -> QPixmap:
    """A line icon on a soft round background, for popups."""
    ink, fill = {"warning": ("#B45309", "#FEF3C7")}.get(name, ("#0260EA", "#E4EFFF"))
    pixmap = QPixmap(round(size * scale), round(size * scale))
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(fill))
    painter.drawEllipse(QRectF(0, 0, size, size))
    painter.translate(size * 0.22, size * (0.19 if name == "warning" else 0.22))
    painter.scale(size * 0.56 / 24.0, size * 0.56 / 24.0)
    pen = QPen(QColor(ink), 2.2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    _draw(painter, name)
    painter.end()
    return pixmap


def _draw(p: QPainter, name: str) -> None:
    if name == "cube":
        path = QPainterPath()
        path.moveTo(12, 3)
        path.lineTo(20, 7.5)
        path.lineTo(20, 16.5)
        path.lineTo(12, 21)
        path.lineTo(4, 16.5)
        path.lineTo(4, 7.5)
        path.closeSubpath()
        path.moveTo(4, 7.5)
        path.lineTo(12, 12)
        path.lineTo(20, 7.5)
        path.moveTo(12, 12)
        path.lineTo(12, 21)
        p.drawPath(path)
    elif name == "login":
        p.drawLine(QPointF(4, 12), QPointF(15, 12))
        p.drawLine(QPointF(11, 8), QPointF(15, 12))
        p.drawLine(QPointF(11, 16), QPointF(15, 12))
        path = QPainterPath()
        path.moveTo(10, 4)
        path.lineTo(19, 4)
        path.lineTo(19, 20)
        path.lineTo(10, 20)
        p.drawPath(path)
    elif name == "wifi":
        p.drawArc(QRectF(3, 6, 18, 16), 45 * 16, 90 * 16)
        p.drawArc(QRectF(6.5, 10, 11, 10), 45 * 16, 90 * 16)
        p.drawArc(QRectF(9.5, 14, 5, 5), 45 * 16, 90 * 16)
        p.setBrush(QColor(p.pen().color()))
        p.drawEllipse(QPointF(12, 19), 1.1, 1.1)
    elif name == "power":
        p.drawArc(QRectF(5, 5, 14, 14), 125 * 16, 290 * 16)
        p.drawLine(QPointF(12, 3), QPointF(12, 11))
    elif name == "window":
        p.drawRoundedRect(QRectF(4, 5, 16, 14), 2, 2)
        p.drawLine(QPointF(4, 9), QPointF(20, 9))
        p.drawLine(QPointF(7, 7), QPointF(7.1, 7))
        p.drawLine(QPointF(10, 7), QPointF(10.1, 7))
    elif name == "user":
        p.drawEllipse(QPointF(10, 8), 3.2, 3.2)
        path = QPainterPath()
        path.moveTo(4.5, 19)
        path.cubicTo(5, 14, 15, 14, 15.5, 19)
        p.drawPath(path)
        p.drawLine(QPointF(17, 14), QPointF(21, 18))
        p.drawLine(QPointF(21, 14), QPointF(17, 18))
    elif name == "spinner":
        p.drawArc(QRectF(5, 5, 14, 14), 40 * 16, 270 * 16)
    elif name == "link":
        p.drawRoundedRect(QRectF(3, 9, 10, 6), 3, 3)
        p.drawRoundedRect(QRectF(11, 9, 10, 6), 3, 3)
        p.drawLine(QPointF(8, 12), QPointF(16, 12))
    elif name == "unlink":
        p.drawArc(QRectF(3, 8, 9, 8), 90 * 16, 180 * 16)
        p.drawArc(QRectF(12, 8, 9, 8), -90 * 16, 180 * 16)
        p.drawLine(QPointF(4, 4), QPointF(20, 20))
    elif name == "globe":
        p.drawEllipse(QRectF(4, 4, 16, 16))
        p.drawEllipse(QRectF(8.5, 4, 7, 16))
        p.drawLine(QPointF(4, 12), QPointF(20, 12))
    elif name == "building":
        p.drawRect(QRectF(6, 4, 12, 16))
        for y in (8, 12, 16):
            p.drawLine(QPointF(9, y), QPointF(10, y))
            p.drawLine(QPointF(14, y), QPointF(15, y))
        p.drawLine(QPointF(4, 20), QPointF(20, 20))
    elif name == "gauge":
        p.drawArc(QRectF(4, 6, 16, 16), 0, 180 * 16)
        p.drawLine(QPointF(12, 14), QPointF(16, 9))
        p.drawLine(QPointF(4, 14), QPointF(20, 14))
    elif name == "download":
        p.drawRoundedRect(QRectF(4, 4, 16, 16), 2, 2)
        p.drawLine(QPointF(12, 7), QPointF(12, 14))
        p.drawLine(QPointF(9, 11), QPointF(12, 14))
        p.drawLine(QPointF(15, 11), QPointF(12, 14))
        p.drawLine(QPointF(8, 17), QPointF(16, 17))
    elif name == "play":
        p.drawEllipse(QRectF(4, 4, 16, 16))
        path = QPainterPath()
        path.moveTo(10, 8.5)
        path.lineTo(15.5, 12)
        path.lineTo(10, 15.5)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "warning":
        path = QPainterPath()
        path.moveTo(12, 4)
        path.lineTo(21, 19)
        path.lineTo(3, 19)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(12, 9), QPointF(12, 14))
        p.drawPoint(QPointF(12, 16.5))
    elif name == "question":
        p.drawEllipse(QRectF(4, 4, 16, 16))
        path = QPainterPath()
        path.moveTo(9.3, 9.4)
        path.cubicTo(9.5, 6.5, 14.8, 6.5, 14.7, 9.5)
        path.cubicTo(14.6, 11.5, 12, 11.3, 12, 13.6)
        p.drawPath(path)
        p.drawPoint(QPointF(12, 16.6))
    elif name == "info":
        p.drawLine(QPointF(12, 11), QPointF(12, 19))
        p.drawPoint(QPointF(12, 5.5))
    elif name == "check":
        p.drawLine(QPointF(6, 12.5), QPointF(10, 16.5))
        p.drawLine(QPointF(10, 16.5), QPointF(18, 7.5))
    else:
        p.drawEllipse(QRectF(5, 5, 14, 14))
        _ = math
