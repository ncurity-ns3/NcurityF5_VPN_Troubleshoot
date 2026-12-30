"""Selection-style form controls — 40px fields, list popup, datetime wheel (STEP 5-11)."""

from __future__ import annotations

from PyQt6.QtCore import QDate, QDateTime, QPoint, QRectF, QSize, Qt, QTime, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPalette,
    QPixmap,
    QRegion,
    QWheelEvent,
)
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.paths import resource_path

_BRAND = "#0260EA"
_TEXT = "#1A2332"
_PLACEHOLDER = "#64748B"
_MUTED = "#94A3B8"
_FAINT = "#B0B8C4"
_BORDER = "#E2E8F0"
_SOFT = "#F1F5F9"
_HOVER = "#EDF5FF"
_WHITE = "#FFFFFF"
_MINUTE_STEP = 5

_FIELD_H = 40
_ICON_PX = 15
_ITEM_H = 36
_POPUP_PAD = 4
_MAX_VISIBLE_ITEMS = 8
_WHEEL_ROW_H = 38
_WHEEL_VISIBLE = 5
_WHEEL_DATE_PAD_DAYS = 120
_WHEEL_EXTEND_CHUNK = 60

_ACTIVE_POPUP: QWidget | None = None

# Indexed by QDate.dayOfWeek(): 1=Mon … 7=Sun
_DOW_KO = ("", "월", "화", "수", "목", "금", "토", "일")

# Match select-field outer height (40px). App theme sets QLineEdit min-height which
# overrides setFixedHeight(); QSS must set min/max itself. Content min-height 38px
# + 1px border top/bottom => 40px outer (40px content min => 42px outer).
SINGLE_LINE_EDIT_QSS = f"""
QLineEdit {{
    background: {_WHITE};
    border: 1px solid {_BORDER};
    border-radius: 8px;
    padding: 0px 12px;
    min-height: 38px;
    max-height: 38px;
    color: {_TEXT};
    selection-background-color: {_BRAND};
}}
QLineEdit:focus {{
    border: 1px solid {_BRAND};
}}
QLineEdit:disabled {{
    background: {_SOFT};
    color: {_MUTED};
}}
"""


def icon_path(name: str) -> str:
    p = resource_path("icons", name)
    return p.as_posix() if p.is_file() else ""


def _close_active_popup(except_widget: QWidget | None = None) -> None:
    global _ACTIVE_POPUP
    if _ACTIVE_POPUP is not None and _ACTIVE_POPUP is not except_widget:
        try:
            if _ACTIVE_POPUP.isVisible():
                _ACTIVE_POPUP.hide()
        except RuntimeError:
            pass
    if except_widget is None:
        _ACTIVE_POPUP = None


def _set_active_popup(popup: QWidget) -> None:
    global _ACTIVE_POPUP
    _close_active_popup(except_widget=popup)
    _ACTIVE_POPUP = popup


def _apply_rounded_mask(widget: QWidget, radius: float = 8.0) -> None:
    """Clip window to rounded rect so opaque fill does not bleed past corners."""
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, widget.width(), widget.height()), radius, radius)
    widget.setMask(QRegion(path.toFillPolygon().toPolygon()))


# ---------------------------------------------------------------------------
# Shared field chrome
# ---------------------------------------------------------------------------


class _SelectField(QPushButton):
    """40px select button: text + icon, whole surface clickable."""

    def __init__(self, icon_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SelectField")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(_FIELD_H)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCheckable(False)
        self._placeholder = ""
        self._display = ""
        self._is_placeholder = True

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 12, 0)
        lay.setSpacing(8)
        self._label = QLabel("")
        self._label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._label.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self._label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        lay.addWidget(self._label, stretch=1)
        self._icon = QLabel()
        self._icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._icon.setFixedSize(_ICON_PX + 2, _ICON_PX + 2)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pix = QPixmap(str(resource_path("icons", icon_name)))
        if not pix.isNull():
            self._icon.setPixmap(
                pix.scaled(
                    _ICON_PX,
                    _ICON_PX,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        lay.addWidget(self._icon, alignment=Qt.AlignmentFlag.AlignVCenter)

        # min/max 38px content + 1px border => 40px outer (theme can override setFixedHeight).
        self.setStyleSheet(
            f"""
            QPushButton#SelectField {{
                background: {_WHITE};
                border: 1px solid {_BORDER};
                border-radius: 8px;
                text-align: left;
                padding: 0px;
                min-height: 38px;
                max-height: 38px;
            }}
            QPushButton#SelectField:hover {{
                border-color: #B8D4F0;
                background: {_WHITE};
            }}
            QPushButton#SelectField:focus {{
                border: 1px solid {_BRAND};
            }}
            QPushButton#SelectField:disabled {{
                background: {_SOFT};
            }}
            """
        )
        self._refresh_label()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(160, _FIELD_H)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(72, _FIELD_H)

    def set_placeholder(self, text: str) -> None:
        self._placeholder = text
        if self._is_placeholder:
            self._refresh_label()

    def set_display_text(self, text: str, *, placeholder: bool = False) -> None:
        self._display = text
        self._is_placeholder = placeholder or not text
        self._refresh_label()

    def display_text(self) -> str:
        return "" if self._is_placeholder else self._display

    def _refresh_label(self) -> None:
        if self._is_placeholder:
            self._label.setText(self._placeholder)
            self._label.setStyleSheet(
                f"color: {_PLACEHOLDER}; background: transparent; border: none;"
            )
        else:
            self._label.setText(self._display)
            self._label.setStyleSheet(
                f"color: {_TEXT}; background: transparent; border: none; font-weight: 500;"
            )

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if self.isEnabled():
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)


# ---------------------------------------------------------------------------
# Popup shell
# ---------------------------------------------------------------------------


class _PopupShell(QFrame):
    """Opaque white Popup — mask clips corners; no Qt private container styling."""

    def __init__(self, parent: QWidget | None = None, *, radius: int = 8) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self._radius = radius
        self.setObjectName("SelectPopupShell")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAutoFillBackground(True)
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor(_WHITE))
        pal.setColor(QPalette.ColorRole.Base, QColor(_WHITE))
        self.setPalette(pal)
        self.setStyleSheet(
            f"""
            QFrame#SelectPopupShell {{
                background-color: {_WHITE};
                border: 1px solid {_BORDER};
                border-radius: {radius}px;
            }}
            """
        )

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        _apply_rounded_mask(self, float(self._radius))

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        global _ACTIVE_POPUP
        if _ACTIVE_POPUP is self:
            _ACTIVE_POPUP = None
        super().hideEvent(event)

    def popup_near(self, anchor: QWidget) -> None:
        _set_active_popup(self)
        self.adjustSize()
        gap = 2
        below = anchor.mapToGlobal(QPoint(0, anchor.height() + gap))
        screen = anchor.screen() or QApplication.primaryScreen()
        geo = self.frameGeometry()
        geo.moveTopLeft(below)
        if screen is not None:
            avail = screen.availableGeometry()
            if geo.bottom() > avail.bottom():
                geo.moveTopLeft(anchor.mapToGlobal(QPoint(0, -geo.height() - gap)))
            if geo.right() > avail.right():
                geo.moveRight(avail.right() - 4)
            if geo.left() < avail.left():
                geo.moveLeft(avail.left() + 4)
            if geo.top() < avail.top():
                geo.moveTop(avail.top() + 4)
        self.setGeometry(geo)
        _apply_rounded_mask(self, float(self._radius))
        self.show()
        self.raise_()


# ---------------------------------------------------------------------------
# List select popup (network / hour / minute)
# ---------------------------------------------------------------------------


class _ListPopup(_PopupShell):
    itemChosen = pyqtSignal(str, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, radius=8)
        self._items: list[tuple[str, object]] = []
        self._rows: list[QPushButton] = []
        self._scroll: QScrollArea | None = None
        self._pending_scroll_btn: QPushButton | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(_POPUP_PAD, _POPUP_PAD, _POPUP_PAD, _POPUP_PAD)
        outer.setSpacing(0)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(
            f"QScrollArea {{ background: {_WHITE}; border: none; }}"
            f"QScrollBar:vertical {{ width: 8px; background: transparent; }}"
            f"QScrollBar::handle:vertical {{ background: #CBD5E1; border-radius: 4px; min-height: 24px; }}"
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}"
        )
        self._inner = QWidget()
        self._inner.setStyleSheet(f"background: {_WHITE};")
        self._body = QVBoxLayout(self._inner)
        self._body.setContentsMargins(0, 0, 0, 0)
        self._body.setSpacing(2)
        self._scroll.setWidget(self._inner)
        outer.addWidget(self._scroll)

    def set_items(
        self,
        items: list[tuple[str, object]],
        selected_data: object = None,
        *,
        center_text: bool = False,
    ) -> None:
        while self._body.count():
            item = self._body.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._rows.clear()
        self._items = list(items)
        selected_btn: QPushButton | None = None
        align = "center" if center_text else "left"
        # Hour/minute: compact padding so digits stay centered clear of scrollbar.
        # Network env: keep 12px left inset.
        pad = "0px 10px 0px 4px" if center_text else "0px 12px"
        for text, data in self._items:
            btn = QPushButton(text)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(_ITEM_H)
            btn.setProperty("itemData", data)
            btn.setProperty("itemText", text)
            selected = selected_data is not None and data == selected_data
            if selected:
                btn.setStyleSheet(
                    f"""
                    QPushButton {{
                        background: {_HOVER};
                        border: none;
                        border-radius: 6px;
                        color: {_BRAND};
                        font-weight: 600;
                        text-align: {align};
                        padding: {pad};
                    }}
                    """
                )
                selected_btn = btn
            else:
                btn.setStyleSheet(
                    f"""
                    QPushButton {{
                        background: {_WHITE};
                        border: none;
                        border-radius: 6px;
                        color: {_TEXT};
                        font-weight: 500;
                        text-align: {align};
                        padding: {pad};
                    }}
                    QPushButton:hover {{
                        background: {_HOVER};
                    }}
                    """
                )
            btn.clicked.connect(self._on_row)
            self._body.addWidget(btn)
            self._rows.append(btn)

        n = len(self._items)
        visible = min(_MAX_VISIBLE_ITEMS, max(n, 1))
        list_h = visible * _ITEM_H + max(0, visible - 1) * 2
        self._scroll.setFixedHeight(list_h)
        self.setFixedHeight(list_h + 2 * _POPUP_PAD)
        self._pending_scroll_btn = selected_btn

    def popup_near(self, anchor: QWidget) -> None:
        super().popup_near(anchor)
        btn = self._pending_scroll_btn
        if btn is not None and self._scroll is not None:
            self._scroll.ensureWidgetVisible(btn, 0, 8)
            self._pending_scroll_btn = None

    def _on_row(self) -> None:
        btn = self.sender()
        if not isinstance(btn, QPushButton):
            return
        self.itemChosen.emit(str(btn.property("itemText") or ""), btn.property("itemData"))
        self.hide()


class StyledComboBox(_SelectField):
    """List selector used for network env / hour / minute."""

    currentIndexChanged = pyqtSignal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("chevron_down.svg", parent)
        self._entries: list[tuple[str, object]] = []
        self._index = -1
        self._center_popup_text = False
        self._popup = _ListPopup(self)
        self._popup.itemChosen.connect(self._on_chosen)
        self.clicked.connect(self._toggle_popup)
        self.set_placeholder("선택해 주세요")

    def set_center_popup_text(self, enabled: bool) -> None:
        """Center digits in hour/minute lists; network env stays left-aligned."""
        self._center_popup_text = bool(enabled)

    def addItem(self, text: str, userData: object = None) -> None:  # noqa: N802
        self._entries.append((text, text if userData is None else userData))

    def addItems(self, texts: list[str]) -> None:  # noqa: N802
        for t in texts:
            self.addItem(t, t)

    def count(self) -> int:
        return len(self._entries)

    def itemText(self, index: int) -> str:  # noqa: N802
        if 0 <= index < len(self._entries):
            return self._entries[index][0]
        return ""

    def currentIndex(self) -> int:  # noqa: N802
        return self._index

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        if index < 0 or index >= len(self._entries):
            self._index = -1
            self.set_display_text("", placeholder=True)
        else:
            self._index = index
            self.set_display_text(self._entries[index][0], placeholder=False)
        self.currentIndexChanged.emit(self._index)

    def currentData(self, role: int = 0) -> object:  # noqa: N802, ARG002
        if self._index < 0 or self._index >= len(self._entries):
            return None
        return self._entries[self._index][1]

    def currentText(self) -> str:  # noqa: N802
        return self.display_text()

    def isEditable(self) -> bool:  # noqa: N802
        return False

    def setPlaceholderText(self, text: str) -> None:  # noqa: N802
        self.set_placeholder(text)

    def placeholderText(self) -> str:  # noqa: N802
        return self._placeholder

    def clear(self) -> None:
        self._entries.clear()
        self.setCurrentIndex(-1)

    def hidePopup(self) -> None:  # noqa: N802
        self._popup.hide()

    def _toggle_popup(self) -> None:
        if not self.isEnabled():
            return
        if self._popup.isVisible():
            self._popup.hide()
            return
        self._popup.set_items(
            self._entries,
            self.currentData(),
            center_text=self._center_popup_text,
        )
        self._popup.setFixedWidth(max(self.width(), 72))
        self._popup.popup_near(self)

    def _on_chosen(self, text: str, data: object) -> None:
        for i, (t, d) in enumerate(self._entries):
            if d == data or t == text:
                self.setCurrentIndex(i)
                return


# ---------------------------------------------------------------------------
# Date/time wheel picker (STEP 5-11)
# ---------------------------------------------------------------------------


def _format_wheel_date(date: QDate) -> str:
    dow = _DOW_KO[date.dayOfWeek()] if 1 <= date.dayOfWeek() <= 7 else ""
    return f"{date.month()}. {date.day()}. ({dow})"


def _floor_to_minute_step(time: QTime, step: int = _MINUTE_STEP) -> QTime:
    """Round minutes down to the nearest step (e.g. 13:27 → 13:25)."""
    if not time.isValid():
        return time
    return QTime(time.hour(), (time.minute() // step) * step)


def _wheel_item_color(_data: object, *, selected: bool, distance: int) -> QColor:
    """Shared wheel text colors — no weekday special casing."""
    if selected:
        return QColor(_BRAND)
    if distance <= 1:
        return QColor(_TEXT)
    if distance == 2:
        return QColor(_MUTED)
    return QColor(_FAINT)


class WheelColumn(QWidget):
    """Single vertical wheel column — wheel / click / drag / keyboard."""

    valueChanged = pyqtSignal(object)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        cyclic: bool = False,
        color_fn=None,
    ) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setFixedHeight(_WHEEL_ROW_H * _WHEEL_VISIBLE)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._items: list[tuple[str, object]] = []
        self._index = 0
        self._pixel_offset = 0.0
        self._cyclic = cyclic
        self._color_fn = color_fn
        self._press_y: int | None = None
        self._press_offset = 0.0
        self._dragged = False
        self._wheel_accum = 0
        self._extend_cb = None  # optional callable(col) when near edge

    def set_extend_callback(self, cb) -> None:
        self._extend_cb = cb

    def set_items(self, items: list[tuple[str, object]], selected: object = None) -> None:
        self._items = list(items)
        self._pixel_offset = 0.0
        if not self._items:
            self._index = 0
            self.update()
            return
        idx = 0
        if selected is not None:
            for i, (_t, data) in enumerate(self._items):
                if data == selected:
                    idx = i
                    break
        self._index = idx
        self.update()

    def current_data(self) -> object | None:
        if not self._items:
            return None
        return self._items[self._index][1]

    def current_index(self) -> int:
        return self._index

    def set_current_data(self, data: object) -> None:
        for i, (_t, d) in enumerate(self._items):
            if d == data:
                self._index = i
                self._pixel_offset = 0.0
                self.update()
                return

    def step(self, delta: int) -> None:
        if not self._items or delta == 0:
            return
        n = len(self._items)
        if self._cyclic:
            self._index = (self._index + delta) % n
        else:
            self._index = max(0, min(n - 1, self._index + delta))
        self._pixel_offset = 0.0
        if self._extend_cb is not None:
            self._extend_cb(self)
        self.valueChanged.emit(self.current_data())
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(100, _WHEEL_ROW_H * _WHEEL_VISIBLE)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.fillRect(self.rect(), QColor(_WHITE))
        mid = self.height() / 2.0
        # Center selection strip — abutting columns form one continuous band.
        p.fillRect(
            QRectF(0, mid - _WHEEL_ROW_H / 2.0, self.width(), _WHEEL_ROW_H),
            QColor(_HOVER),
        )
        if not self._items:
            return
        font = QFont(self.font())
        for i, (text, data) in enumerate(self._items):
            y = mid + (i - self._index) * _WHEEL_ROW_H + self._pixel_offset
            if y < -_WHEEL_ROW_H or y > self.height() + _WHEEL_ROW_H:
                continue
            dist = abs(i - self._index)
            selected = i == self._index and abs(self._pixel_offset) < 1.0
            if self._color_fn is not None:
                color = self._color_fn(data, selected=selected, distance=dist)
            elif selected:
                color = QColor(_BRAND)
            elif dist <= 1:
                color = QColor(_TEXT)
            elif dist == 2:
                color = QColor(_MUTED)
            else:
                color = QColor(_FAINT)
            font.setBold(selected)
            font.setWeight(QFont.Weight.DemiBold if selected else QFont.Weight.Normal)
            p.setFont(font)
            p.setPen(color)
            rect = QRectF(0, y - _WHEEL_ROW_H / 2.0, self.width(), _WHEEL_ROW_H)
            p.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), text)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if delta == 0:
            delta = event.pixelDelta().y()
        self._wheel_accum += delta
        steps = 0
        while self._wheel_accum >= 120:
            self._wheel_accum -= 120
            steps -= 1
        while self._wheel_accum <= -120:
            self._wheel_accum += 120
            steps += 1
        if steps:
            self.step(steps)
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_y = int(event.position().y())
            self._press_offset = self._pixel_offset
            self._dragged = False
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._press_y is None:
            return
        dy = int(event.position().y()) - self._press_y
        if abs(dy) >= 4:
            self._dragged = True
        if self._dragged:
            self._pixel_offset = self._press_offset + dy
            self._clamp_drag_offset()
            self.update()
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or self._press_y is None:
            super().mouseReleaseEvent(event)
            return
        if self._dragged:
            self._snap_from_offset()
        else:
            y = int(event.position().y())
            mid = self.height() / 2.0
            row_delta = int(round((y - mid) / _WHEEL_ROW_H))
            if row_delta:
                self.step(row_delta)
        self._press_y = None
        self._dragged = False
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Up:
            self.step(-1)
            event.accept()
            return
        if event.key() == Qt.Key.Key_Down:
            self.step(1)
            event.accept()
            return
        super().keyPressEvent(event)

    def _clamp_drag_offset(self) -> None:
        if not self._items:
            self._pixel_offset = 0.0
            return
        if self._cyclic:
            return
        # Allow half-row overscroll at ends, then snap.
        if self._index == 0 and self._pixel_offset > _WHEEL_ROW_H / 2:
            self._pixel_offset = _WHEEL_ROW_H / 2
        if self._index == len(self._items) - 1 and self._pixel_offset < -_WHEEL_ROW_H / 2:
            self._pixel_offset = -_WHEEL_ROW_H / 2

    def _snap_from_offset(self) -> None:
        if not self._items:
            self._pixel_offset = 0.0
            self.update()
            return
        shift = int(round(-self._pixel_offset / _WHEEL_ROW_H))
        self._pixel_offset = 0.0
        if shift:
            self.step(shift)
        else:
            self.update()


class DateTimeWheelPopup(_PopupShell):
    """Unified date / hour / minute wheel with confirm / cancel."""

    confirmed = pyqtSignal(QDateTime)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, radius=8)
        self.setObjectName("DateTimeWheelPopup")
        self.setStyleSheet(
            f"""
            QFrame#DateTimeWheelPopup {{
                background-color: {_WHITE};
                border: 1px solid {_BORDER};
                border-radius: 8px;
            }}
            """
        )
        self._committed = False
        self._dates: list[QDate] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        headers = QHBoxLayout()
        headers.setSpacing(0)
        for text, stretch in (("날짜", 2), ("시", 1), ("분", 1)):
            lbl = QLabel(text)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet(f"color: {_PLACEHOLDER}; font-size: 12px; font-weight: 600;")
            headers.addWidget(lbl, stretch)
        root.addLayout(headers)

        wheel_host = QFrame()
        wheel_host.setObjectName("WheelHost")
        wheel_host.setStyleSheet(f"QFrame#WheelHost {{ background: {_WHITE}; border: none; }}")
        wheel_host.setFixedHeight(_WHEEL_ROW_H * _WHEEL_VISIBLE)
        host_lay = QHBoxLayout(wheel_host)
        host_lay.setContentsMargins(0, 0, 0, 0)
        host_lay.setSpacing(0)

        self.date_col = WheelColumn(color_fn=_wheel_item_color)
        # Hour/minute must stop at range ends (00–23, 00–55); no wrap-around.
        self.hour_col = WheelColumn(cyclic=False, color_fn=_wheel_item_color)
        self.minute_col = WheelColumn(cyclic=False, color_fn=_wheel_item_color)
        self.date_col.set_extend_callback(self._maybe_extend_dates)
        host_lay.addWidget(self.date_col, 2)
        host_lay.addWidget(self.hour_col, 1)
        host_lay.addWidget(self.minute_col, 1)
        root.addWidget(wheel_host)

        self.hint_lbl = QLabel("")
        self.hint_lbl.setWordWrap(True)
        self.hint_lbl.setStyleSheet(f"color: #DC2626; font-size: 12px;")
        self.hint_lbl.hide()
        root.addWidget(self.hint_lbl)

        btns = QHBoxLayout()
        btns.setSpacing(10)
        self.cancel_btn = QPushButton("취소")
        self.ok_btn = QPushButton("확인")
        for b in (self.cancel_btn, self.ok_btn):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setMinimumHeight(36)
        self.cancel_btn.setStyleSheet(
            f"""
            QPushButton {{
                background: {_SOFT}; border: 1px solid {_BORDER}; border-radius: 8px;
                padding: 6px 16px; font-weight: 600; color: {_TEXT};
            }}
            QPushButton:hover {{ background: {_HOVER}; color: {_BRAND}; }}
            """
        )
        self.ok_btn.setStyleSheet(
            f"""
            QPushButton {{
                background: {_BRAND}; border: none; border-radius: 8px;
                padding: 6px 16px; font-weight: 600; color: {_WHITE};
            }}
            QPushButton:hover {{ background: #0250C8; }}
            """
        )
        btns.addWidget(self.cancel_btn, 1)
        btns.addWidget(self.ok_btn, 1)
        root.addLayout(btns)

        self.cancel_btn.clicked.connect(self.cancel)
        self.ok_btn.clicked.connect(self._on_ok)
        self.date_col.valueChanged.connect(lambda _v: self._clear_hint())
        self.hour_col.valueChanged.connect(lambda _v: self._clear_hint())
        self.minute_col.valueChanged.connect(lambda _v: self._clear_hint())

        self.setFixedWidth(360)
        self._columns = (self.date_col, self.hour_col, self.minute_col)
        self._col_index = 0

        hours = [(f"{h:02d}", h) for h in range(24)]
        minutes = [(f"{m:02d}", m) for m in range(0, 60, _MINUTE_STEP)]
        self.hour_col.set_items(hours)
        self.minute_col.set_items(minutes)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.date_col.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        key = event.key()
        if key in (Qt.Key.Key_Escape,):
            self.cancel()
            event.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._on_ok()
            event.accept()
            return
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Backtab):
            self._col_index = (self._col_index - 1) % 3
            self._columns[self._col_index].setFocus(Qt.FocusReason.TabFocusReason)
            event.accept()
            return
        if key in (Qt.Key.Key_Right, Qt.Key.Key_Tab):
            self._col_index = (self._col_index + 1) % 3
            self._columns[self._col_index].setFocus(Qt.FocusReason.TabFocusReason)
            event.accept()
            return
        # Forward up/down to focused column
        focus = self.focusWidget()
        if isinstance(focus, WheelColumn) and key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            focus.keyPressEvent(event)
            return
        super().keyPressEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        if not self._committed:
            # Outside click / Esc already handled; ensure no partial apply.
            pass
        self._committed = False
        super().hideEvent(event)

    def open_for(self, anchor: QWidget, dt: QDateTime) -> None:
        self._committed = False
        self._clear_hint()
        self._rebuild_dates(center=dt.date())
        snapped = QDateTime(dt.date(), _floor_to_minute_step(dt.time()))
        self.date_col.set_current_data(snapped.date())
        self.hour_col.set_current_data(snapped.time().hour())
        self.minute_col.set_current_data(snapped.time().minute())
        self.setFixedHeight(320)
        self.popup_near(anchor)

    def cancel(self) -> None:
        self._committed = False
        self.hide()

    def _on_ok(self) -> None:
        dt = self._temp_datetime()
        if dt is None:
            return
        now = QDateTime.currentDateTime()
        if dt.date() > now.date():
            self.hint_lbl.setText("미래 날짜는 선택할 수 없습니다.")
            self.hint_lbl.show()
            return
        if dt > now:
            self.hint_lbl.setText("미래 시각은 선택할 수 없습니다. 현재 시각 이전으로 선택해 주세요.")
            self.hint_lbl.show()
            return
        self._committed = True
        self.confirmed.emit(dt)
        self.hide()

    def _temp_datetime(self) -> QDateTime | None:
        d = self.date_col.current_data()
        h = self.hour_col.current_data()
        m = self.minute_col.current_data()
        if not isinstance(d, QDate) or h is None or m is None:
            return None
        return QDateTime(d, QTime(int(h), int(m)))

    def _clear_hint(self) -> None:
        self.hint_lbl.hide()
        self.hint_lbl.setText("")

    def _rebuild_dates(self, center: QDate) -> None:
        today = QDate.currentDate()
        if not center.isValid() or center > today:
            center = today
        start = center.addDays(-_WHEEL_DATE_PAD_DAYS)
        self._dates = []
        d = start
        while d <= today:
            self._dates.append(d)
            d = d.addDays(1)
        items = [(_format_wheel_date(x), x) for x in self._dates]
        self.date_col.set_items(items, selected=center)

    def _maybe_extend_dates(self, col: WheelColumn) -> None:
        if col is not self.date_col or not self._dates:
            return
        idx = col.current_index()
        if idx > 15:
            return
        # Prepend older dates (no cycling).
        oldest = self._dates[0]
        extra: list[QDate] = []
        for i in range(_WHEEL_EXTEND_CHUNK, 0, -1):
            extra.append(oldest.addDays(-i))
        self._dates = extra + self._dates
        current = col.current_data()
        items = [(_format_wheel_date(x), x) for x in self._dates]
        col.set_items(items, selected=current)


class StyledDateTimePicker(_SelectField):
    """Unified issue datetime field — opens DateTimeWheelPopup."""

    dateTimeChanged = pyqtSignal(QDateTime)
    dateChanged = pyqtSignal(QDate)
    timeChanged = pyqtSignal(QTime)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("calendar.svg", parent)
        self.setMinimumWidth(280)
        self.setMaximumWidth(320)
        self.setFixedHeight(_FIELD_H)
        self._dt = QDateTime.currentDateTime()
        self._popup = DateTimeWheelPopup(self)
        self._popup.confirmed.connect(self._on_confirmed)
        self.clicked.connect(self._toggle_popup)
        self._sync_label()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(300, _FIELD_H)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(280, _FIELD_H)

    def dateTime(self) -> QDateTime:  # noqa: N802
        return self._dt

    def setDateTime(self, dt: QDateTime) -> None:  # noqa: N802
        if not dt.isValid():
            return
        now = QDateTime.currentDateTime()
        if dt > now:
            dt = now
        # Persist on 5-minute grid (floor); hour/date unchanged by minute snap.
        dt = QDateTime(dt.date(), _floor_to_minute_step(dt.time()))
        if dt > now:
            dt = QDateTime(now.date(), _floor_to_minute_step(now.time()))
        self._dt = dt
        self._sync_label()
        self.dateTimeChanged.emit(self._dt)
        self.dateChanged.emit(self._dt.date())
        self.timeChanged.emit(self._dt.time())

    def date(self) -> QDate:
        return self._dt.date()

    def setDate(self, date: QDate) -> None:  # noqa: N802
        if date.isValid():
            self.setDateTime(QDateTime(date, self._dt.time()))

    def time(self) -> QTime:
        return self._dt.time()

    def setTime(self, time: QTime) -> None:  # noqa: N802
        if time.isValid():
            self.setDateTime(QDateTime(self._dt.date(), time))

    def setEnabled(self, enabled: bool) -> None:  # noqa: N802
        super().setEnabled(enabled)
        if not enabled and self._popup.isVisible():
            self._popup.cancel()

    def _sync_label(self) -> None:
        self.set_display_text(self._dt.toString("yyyy-MM-dd HH:mm"), placeholder=False)

    def _toggle_popup(self) -> None:
        if not self.isEnabled():
            return
        if self._popup.isVisible():
            self._popup.cancel()
            return
        self._popup.open_for(self, self._dt)

    def _on_confirmed(self, dt: QDateTime) -> None:
        self.setDateTime(dt)


CHECKBOX_QSS = f"""
QCheckBox {{
    spacing: 10px;
    color: {_TEXT};
}}
QCheckBox::indicator {{
    width: 18px;
    height: 18px;
    border: 1.5px solid {_MUTED};
    border-radius: 4px;
    background: {_WHITE};
}}
QCheckBox::indicator:hover {{
    border-color: {_BRAND};
}}
QCheckBox::indicator:checked {{
    background: {_BRAND};
    border-color: {_BRAND};
    image: url("{icon_path('check_white.svg')}");
}}
"""
