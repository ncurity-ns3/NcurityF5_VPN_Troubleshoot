"""Selection-style form controls — 40px fields + opaque popups (STEP 5-10)."""

from __future__ import annotations

from PyQt6.QtCore import QPoint, QRectF, QSize, Qt, QDate, QTime, pyqtSignal
from PyQt6.QtGui import QColor, QKeyEvent, QPainterPath, QPalette, QPixmap, QRegion
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.paths import resource_path

_BRAND = "#0260EA"
_TEXT = "#1A2332"
_PLACEHOLDER = "#64748B"
_MUTED = "#94A3B8"
_BORDER = "#E2E8F0"
_SOFT = "#F1F5F9"
_HOVER = "#EDF5FF"
_TODAY_RING = "#B8D4F0"
_WHITE = "#FFFFFF"
_SUN = "#DC2626"
_SAT = "#2563EB"

_FIELD_H = 40
_ICON_PX = 15
_ITEM_H = 36
_POPUP_PAD = 4
_MAX_VISIBLE_ITEMS = 8

_ACTIVE_POPUP: QWidget | None = None

_MONTH_KO = (
    "1월", "2월", "3월", "4월", "5월", "6월",
    "7월", "8월", "9월", "10월", "11월", "12월",
)
_DOW_KO = ("일", "월", "화", "수", "목", "금", "토")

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

        self.setStyleSheet(
            f"""
            QPushButton#SelectField {{
                background: {_WHITE};
                border: 1px solid {_BORDER};
                border-radius: 8px;
                text-align: left;
                padding: 0px;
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
# Calendar
# ---------------------------------------------------------------------------


class _DayCell(QToolButton):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._date = QDate()
        self.setFixedSize(36, 36)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def configure(
        self,
        date: QDate,
        *,
        in_month: bool,
        is_today: bool,
        is_selected: bool,
        weekday: int,
    ) -> None:
        """weekday: Qt dayOfWeek 1=Mon … 7=Sun."""
        self._date = date
        self.setText(str(date.day()) if date.isValid() else "")
        self.setEnabled(date.isValid())
        if is_selected:
            self.setStyleSheet(
                f"QToolButton {{ background: {_BRAND}; color: {_WHITE}; border: none; "
                f"border-radius: 8px; font-weight: 700; }}"
            )
            return
        if not in_month:
            self.setStyleSheet(
                f"QToolButton {{ background: {_WHITE}; color: {_MUTED}; border: none; border-radius: 8px; }}"
                f"QToolButton:hover {{ background: {_HOVER}; }}"
            )
            return
        # Sunday=7 → red, Saturday=6 → blue
        if weekday == 7:
            color = _SUN
        elif weekday == 6:
            color = _SAT
        else:
            color = _TEXT
        if is_today:
            self.setStyleSheet(
                f"QToolButton {{ background: {_HOVER}; color: {color}; "
                f"border: 1px solid {_TODAY_RING}; border-radius: 8px; font-weight: 600; }}"
                f"QToolButton:hover {{ background: {_HOVER}; }}"
            )
        else:
            self.setStyleSheet(
                f"QToolButton {{ background: {_WHITE}; color: {color}; border: none; border-radius: 8px; }}"
                f"QToolButton:hover {{ background: {_HOVER}; }}"
            )

    def date(self) -> QDate:
        return self._date


class ModernCalendarPopup(_PopupShell):
    dateSelected = pyqtSignal(QDate)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, radius=12)
        self.setObjectName("ModernCalendarPopup")
        self.setStyleSheet(
            f"""
            QFrame#ModernCalendarPopup {{
                background-color: {_WHITE};
                border: 1px solid {_BORDER};
                border-radius: 12px;
            }}
            """
        )
        self._view_year = QDate.currentDate().year()
        self._view_month = QDate.currentDate().month()
        self._selected = QDate.currentDate()
        self._year_page_start = (self._view_year // 12) * 12

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(4)
        self.btn_prev = QToolButton()
        self.btn_prev.setText("‹")
        self.btn_prev.setFixedSize(36, 36)
        self.btn_year = QToolButton()
        self.btn_year.setMinimumSize(72, 36)
        self.btn_month = QToolButton()
        self.btn_month.setMinimumSize(56, 36)
        self.btn_next = QToolButton()
        self.btn_next.setText("›")
        self.btn_next.setFixedSize(36, 36)
        for b in (self.btn_prev, self.btn_year, self.btn_month, self.btn_next):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                f"QToolButton {{ background: transparent; border: none; border-radius: 6px; "
                f"color: {_TEXT}; font-weight: 700; padding: 4px 8px; }}"
                f"QToolButton:hover {{ background: {_HOVER}; color: {_BRAND}; }}"
            )
        head.addWidget(self.btn_prev)
        head.addStretch(1)
        head.addWidget(self.btn_year)
        head.addWidget(self.btn_month)
        head.addStretch(1)
        head.addWidget(self.btn_next)
        root.addLayout(head)

        self.stack = QStackedWidget()
        root.addWidget(self.stack)

        days_page = QWidget()
        days_page.setStyleSheet(f"background: {_WHITE};")
        days_lay = QVBoxLayout(days_page)
        days_lay.setContentsMargins(0, 0, 0, 0)
        days_lay.setSpacing(6)
        dow = QHBoxLayout()
        dow.setSpacing(4)
        for i, name in enumerate(_DOW_KO):
            lbl = QLabel(name)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setFixedSize(36, 22)
            if i == 0:
                color = _SUN
            elif i == 6:
                color = _SAT
            else:
                color = _MUTED
            lbl.setStyleSheet(f"color: {color}; font-size: 11px; font-weight: 600;")
            dow.addWidget(lbl)
        days_lay.addLayout(dow)
        grid = QGridLayout()
        grid.setSpacing(4)
        self._day_cells: list[_DayCell] = []
        for r in range(6):
            for c in range(7):
                cell = _DayCell()
                cell.clicked.connect(self._on_day_clicked)
                grid.addWidget(cell, r, c)
                self._day_cells.append(cell)
        days_lay.addLayout(grid)
        self.stack.addWidget(days_page)

        months_page = QWidget()
        months_page.setStyleSheet(f"background: {_WHITE};")
        mg = QGridLayout(months_page)
        mg.setSpacing(8)
        self._month_btns: list[QToolButton] = []
        for i, name in enumerate(_MONTH_KO):
            btn = QToolButton()
            btn.setText(name)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumSize(72, 40)
            btn.setProperty("month", i + 1)
            btn.clicked.connect(self._on_month_picked)
            mg.addWidget(btn, i // 3, i % 3)
            self._month_btns.append(btn)
        self.stack.addWidget(months_page)

        years_page = QWidget()
        years_page.setStyleSheet(f"background: {_WHITE};")
        yg = QGridLayout(years_page)
        yg.setSpacing(8)
        self._year_btns: list[QToolButton] = []
        for i in range(12):
            btn = QToolButton()
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumSize(72, 40)
            btn.clicked.connect(self._on_year_picked)
            yg.addWidget(btn, i // 3, i % 3)
            self._year_btns.append(btn)
        self.stack.addWidget(years_page)

        self.btn_today = QPushButton("오늘")
        self.btn_today.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_today.setMinimumHeight(36)
        self.btn_today.setStyleSheet(
            f"""
            QPushButton {{
                background: {_SOFT};
                border: 1px solid {_BORDER};
                border-radius: 8px;
                padding: 8px 12px;
                font-weight: 600;
                color: {_TEXT};
            }}
            QPushButton:hover {{ background: {_HOVER}; color: {_BRAND}; border-color: {_TODAY_RING}; }}
            """
        )
        self.btn_today.clicked.connect(self._pick_today)
        root.addWidget(self.btn_today)

        self.btn_prev.clicked.connect(self._on_prev)
        self.btn_next.clicked.connect(self._on_next)
        self.btn_month.clicked.connect(lambda: self._show_panel(1))
        self.btn_year.clicked.connect(lambda: self._show_panel(2))
        self.setFixedWidth(292)
        self._refresh_all()

    def setSelectedDate(self, date: QDate) -> None:  # noqa: N802
        if date.isValid():
            self._selected = date
            self._view_year = date.year()
            self._view_month = date.month()
            self._year_page_start = (self._view_year // 12) * 12
            self._refresh_all()

    def selectedDate(self) -> QDate:  # noqa: N802
        return self._selected

    def popup_near(self, anchor: QWidget) -> None:
        self._show_panel(0)
        self._refresh_all()
        super().popup_near(anchor)

    def _show_panel(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        self._refresh_header()
        if index == 1:
            self._refresh_months()
        elif index == 2:
            self._refresh_years()

    def _refresh_header(self) -> None:
        if self.stack.currentIndex() == 2:
            self.btn_year.setText(f"{self._year_page_start} – {self._year_page_start + 11}")
            self.btn_month.setText("연도")
        else:
            self.btn_year.setText(f"{self._view_year}년")
            self.btn_month.setText(_MONTH_KO[self._view_month - 1])

    def _refresh_all(self) -> None:
        self._refresh_header()
        self._refresh_days()
        self._refresh_months()
        self._refresh_years()

    def _refresh_days(self) -> None:
        first = QDate(self._view_year, self._view_month, 1)
        start_col = first.dayOfWeek() % 7
        cursor = first.addDays(-start_col)
        today = QDate.currentDate()
        for cell in self._day_cells:
            in_month = cursor.month() == self._view_month and cursor.year() == self._view_year
            cell.configure(
                cursor,
                in_month=in_month,
                is_today=cursor == today,
                is_selected=cursor == self._selected,
                weekday=cursor.dayOfWeek(),
            )
            cursor = cursor.addDays(1)

    def _refresh_months(self) -> None:
        for i, btn in enumerate(self._month_btns):
            selected = (i + 1) == self._view_month
            btn.setStyleSheet(
                f"QToolButton {{ background: {_BRAND if selected else _WHITE}; "
                f"color: {_WHITE if selected else _TEXT}; border: 1px solid "
                f"{_BRAND if selected else _BORDER}; border-radius: 8px; "
                f"font-weight: {'700' if selected else '600'}; }}"
                + ("" if selected else f"QToolButton:hover {{ background: {_HOVER}; color: {_BRAND}; }}")
            )

    def _refresh_years(self) -> None:
        for i, btn in enumerate(self._year_btns):
            y = self._year_page_start + i
            btn.setText(str(y))
            btn.setProperty("year", y)
            selected = y == self._view_year
            btn.setStyleSheet(
                f"QToolButton {{ background: {_BRAND if selected else _WHITE}; "
                f"color: {_WHITE if selected else _TEXT}; border: 1px solid "
                f"{_BRAND if selected else _BORDER}; border-radius: 8px; "
                f"font-weight: {'700' if selected else '600'}; }}"
                + ("" if selected else f"QToolButton:hover {{ background: {_HOVER}; color: {_BRAND}; }}")
            )

    def _on_prev(self) -> None:
        panel = self.stack.currentIndex()
        if panel == 0:
            d = QDate(self._view_year, self._view_month, 1).addMonths(-1)
            self._view_year, self._view_month = d.year(), d.month()
            self._refresh_all()
        elif panel == 1:
            self._view_year -= 1
            self._refresh_header()
            self._refresh_months()
        else:
            self._year_page_start -= 12
            self._refresh_header()
            self._refresh_years()

    def _on_next(self) -> None:
        panel = self.stack.currentIndex()
        if panel == 0:
            d = QDate(self._view_year, self._view_month, 1).addMonths(1)
            self._view_year, self._view_month = d.year(), d.month()
            self._refresh_all()
        elif panel == 1:
            self._view_year += 1
            self._refresh_header()
            self._refresh_months()
        else:
            self._year_page_start += 12
            self._refresh_header()
            self._refresh_years()

    def _on_month_picked(self) -> None:
        btn = self.sender()
        if isinstance(btn, QToolButton):
            self._view_month = int(btn.property("month"))
            self._show_panel(0)
            self._refresh_all()

    def _on_year_picked(self) -> None:
        btn = self.sender()
        if isinstance(btn, QToolButton):
            y = btn.property("year")
            if y is not None:
                self._view_year = int(y)
                self._show_panel(0)
                self._refresh_all()

    def _on_day_clicked(self) -> None:
        cell = self.sender()
        if not isinstance(cell, _DayCell):
            return
        d = cell.date()
        if not d.isValid():
            return
        self._selected = d
        self._view_year = d.year()
        self._view_month = d.month()
        self.dateSelected.emit(d)
        self.hide()

    def _pick_today(self) -> None:
        d = QDate.currentDate()
        self._selected = d
        self._view_year = d.year()
        self._view_month = d.month()
        self.dateSelected.emit(d)
        self.hide()


class StyledDateEdit(_SelectField):
    dateChanged = pyqtSignal(QDate)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("calendar.svg", parent)
        self._date = QDate.currentDate()
        self._popup = ModernCalendarPopup(self)
        self._popup.dateSelected.connect(self._on_picked)
        self.clicked.connect(self._toggle_popup)
        self._sync_label()

    def date(self) -> QDate:
        return self._date

    def setDate(self, date: QDate) -> None:  # noqa: N802
        if date.isValid():
            self._date = date
            self._sync_label()
            self.dateChanged.emit(self._date)

    def calendarPopup(self) -> bool:  # noqa: N802
        return False

    def _sync_label(self) -> None:
        self.set_display_text(self._date.toString("yyyy-MM-dd"), placeholder=False)

    def _toggle_popup(self) -> None:
        if not self.isEnabled():
            return
        if self._popup.isVisible():
            self._popup.hide()
            return
        self._popup.setSelectedDate(self._date)
        self._popup.popup_near(self)

    def _on_picked(self, date: QDate) -> None:
        self.setDate(date)


# ---------------------------------------------------------------------------
# Time = hour select + minute select (reuse StyledComboBox)
# ---------------------------------------------------------------------------


class StyledTimeEdit(QWidget):
    """Hour / minute dual selectors sharing the common list popup."""

    timeChanged = pyqtSignal(QTime)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StyledTimeEdit")
        self.setFixedHeight(_FIELD_H)
        self.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self._time = QTime.currentTime()
        self._block = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self.hour_select = StyledComboBox()
        self.minute_select = StyledComboBox()
        self.hour_select.set_center_popup_text(True)
        self.minute_select.set_center_popup_text(True)
        for h in range(24):
            self.hour_select.addItem(f"{h:02d}", h)
        for m in range(60):
            self.minute_select.addItem(f"{m:02d}", m)
        self.hour_select.setMinimumWidth(72)
        self.minute_select.setMinimumWidth(72)
        self.hour_select.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.minute_select.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        colon = QLabel(":")
        colon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        colon.setStyleSheet(f"color: {_TEXT}; font-weight: 700; font-size: 16px;")
        colon.setFixedWidth(10)

        lay.addWidget(self.hour_select)
        lay.addWidget(colon)
        lay.addWidget(self.minute_select)

        self.hour_select.currentIndexChanged.connect(self._on_part_changed)
        self.minute_select.currentIndexChanged.connect(self._on_part_changed)
        self._sync_selectors()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(170, _FIELD_H)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(150, _FIELD_H)

    def time(self) -> QTime:
        return self._time

    def setTime(self, time: QTime) -> None:  # noqa: N802
        if not time.isValid():
            return
        self._time = time
        self._sync_selectors()
        self.timeChanged.emit(self._time)

    def setEnabled(self, enabled: bool) -> None:  # noqa: N802
        super().setEnabled(enabled)
        self.hour_select.setEnabled(enabled)
        self.minute_select.setEnabled(enabled)

    def _sync_selectors(self) -> None:
        self._block = True
        self.hour_select.setCurrentIndex(self._time.hour())
        self.minute_select.setCurrentIndex(self._time.minute())
        self._block = False

    def _on_part_changed(self, _index: int = 0) -> None:
        if self._block:
            return
        h = self.hour_select.currentData()
        m = self.minute_select.currentData()
        if h is None or m is None:
            return
        self._time = QTime(int(h), int(m))
        self.timeChanged.emit(self._time)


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
