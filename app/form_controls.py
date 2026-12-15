"""Selection-style form controls — button fields + opaque custom popups (STEP 5-9 final).

Does not subclass QComboBox / QDateEdit / QTimeEdit for interactive chrome.
"""

from __future__ import annotations

from PyQt6.QtCore import QPoint, QSize, Qt, QDate, QTime, pyqtSignal
from PyQt6.QtGui import QIcon, QKeyEvent, QPixmap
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

_FIELD_H = 38
_ICON_PX = 14
_ITEM_H = 36
_POPUP_PAD = 4

_ACTIVE_POPUP: QWidget | None = None

_MONTH_KO = (
    "1월", "2월", "3월", "4월", "5월", "6월",
    "7월", "8월", "9월", "10월", "11월", "12월",
)
_DOW_KO = ("일", "월", "화", "수", "목", "금", "토")


def icon_path(name: str) -> str:
    p = resource_path("icons", name)
    return p.as_posix() if p.is_file() else ""


def _icon(name: str) -> QIcon:
    path = resource_path("icons", name)
    return QIcon(str(path)) if path.is_file() else QIcon()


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


# ---------------------------------------------------------------------------
# Shared field chrome (button-like)
# ---------------------------------------------------------------------------


class _SelectField(QPushButton):
    """Opaque select button: text + trailing icon. Whole surface is one click target."""

    def __init__(self, icon_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SelectField")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumHeight(_FIELD_H)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCheckable(False)
        self._placeholder = ""
        self._display = ""
        self._is_placeholder = True

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 10, 0)
        lay.setSpacing(8)
        self._label = QLabel("")
        self._label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        lay.addWidget(self._label, stretch=1)
        self._icon = QLabel()
        self._icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._icon.setFixedSize(_ICON_PX + 2, _ICON_PX + 2)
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
                color: {_MUTED};
            }}
            """
        )
        self._refresh_label()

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
            self._label.setStyleSheet(f"color: {_PLACEHOLDER}; background: transparent; border: none;")
        else:
            self._label.setText(self._display)
            self._label.setStyleSheet(f"color: {_TEXT}; background: transparent; border: none; font-weight: 500;")

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if self.isEnabled():
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)


# ---------------------------------------------------------------------------
# Shared opaque popup shell
# ---------------------------------------------------------------------------


class _PopupShell(QFrame):
    """Self-owned Qt.Popup with opaque white fill — no private Qt container styling."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setObjectName("SelectPopupShell")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAutoFillBackground(True)
        self.setStyleSheet(
            f"""
            QFrame#SelectPopupShell {{
                background-color: {_WHITE};
                border: 1px solid {_BORDER};
                border-radius: 8px;
            }}
            """
        )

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
        self.show()
        self.raise_()


# ---------------------------------------------------------------------------
# List select (network environment)
# ---------------------------------------------------------------------------


class _ListPopup(_PopupShell):
    itemChosen = pyqtSignal(str, object)  # text, data

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: list[tuple[str, object]] = []
        self._selected_data: object = None
        self._rows: list[QPushButton] = []
        self._body = QVBoxLayout(self)
        self._body.setContentsMargins(_POPUP_PAD, _POPUP_PAD, _POPUP_PAD, _POPUP_PAD)
        self._body.setSpacing(2)

    def set_items(self, items: list[tuple[str, object]], selected_data: object = None) -> None:
        while self._body.count():
            item = self._body.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._rows.clear()
        self._items = list(items)
        self._selected_data = selected_data
        for text, data in self._items:
            btn = QPushButton()
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(_ITEM_H)
            btn.setProperty("itemData", data)
            btn.setProperty("itemText", text)
            selected = selected_data is not None and data == selected_data
            row = QHBoxLayout(btn)
            row.setContentsMargins(12, 0, 10, 0)
            row.setSpacing(8)
            lbl = QLabel(text)
            lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            row.addWidget(lbl, stretch=1)
            mark = QLabel("✓" if selected else "")
            mark.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            mark.setFixedWidth(16)
            mark.setStyleSheet(f"color: {_BRAND}; font-weight: 700;")
            row.addWidget(mark)
            if selected:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {_HOVER}; border: none; border-radius: 6px; }}"
                )
                lbl.setStyleSheet(f"color: {_BRAND}; font-weight: 600; background: transparent;")
            else:
                btn.setStyleSheet(
                    f"""
                    QPushButton {{ background: {_WHITE}; border: none; border-radius: 6px; }}
                    QPushButton:hover {{ background: {_HOVER}; }}
                    """
                )
                lbl.setStyleSheet(f"color: {_TEXT}; background: transparent;")
            btn.clicked.connect(self._on_row)
            self._body.addWidget(btn)
            self._rows.append(btn)

    def _on_row(self) -> None:
        btn = self.sender()
        if not isinstance(btn, QPushButton):
            return
        data = btn.property("itemData")
        text = str(btn.property("itemText") or "")
        self.itemChosen.emit(text, data)
        self.hide()


class StyledComboBox(_SelectField):
    """Network-env style list selector (API-compatible with prior combo helpers)."""

    currentIndexChanged = pyqtSignal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("chevron_down.svg", parent)
        self._entries: list[tuple[str, object]] = []
        self._index = -1
        self._popup = _ListPopup(self)
        self._popup.itemChosen.connect(self._on_chosen)
        self.clicked.connect(self._toggle_popup)
        self.set_placeholder("선택해 주세요")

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
        self._popup.set_items(self._entries, self.currentData())
        self._popup.setFixedWidth(max(self.width(), 160))
        self._popup.popup_near(self)

    def _on_chosen(self, text: str, data: object) -> None:
        for i, (t, d) in enumerate(self._entries):
            if d == data or t == text:
                self.setCurrentIndex(i)
                return


# ---------------------------------------------------------------------------
# Date select
# ---------------------------------------------------------------------------


class _DayCell(QToolButton):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._date = QDate()
        self.setFixedSize(36, 36)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def configure(self, date: QDate, *, in_month: bool, is_today: bool, is_selected: bool) -> None:
        self._date = date
        self.setText(str(date.day()) if date.isValid() else "")
        self.setEnabled(date.isValid())
        if is_selected:
            self.setStyleSheet(
                f"QToolButton {{ background: {_BRAND}; color: {_WHITE}; border: none; "
                f"border-radius: 8px; font-weight: 700; }}"
            )
        elif is_today:
            self.setStyleSheet(
                f"QToolButton {{ background: {_HOVER}; color: {_BRAND}; "
                f"border: 1px solid {_TODAY_RING}; border-radius: 8px; font-weight: 600; }}"
            )
        elif not in_month:
            self.setStyleSheet(
                f"QToolButton {{ background: transparent; color: {_MUTED}; border: none; border-radius: 8px; }}"
                f"QToolButton:hover {{ background: {_SOFT}; }}"
            )
        else:
            self.setStyleSheet(
                f"QToolButton {{ background: {_SOFT}; color: {_TEXT}; border: none; border-radius: 8px; }}"
                f"QToolButton:hover {{ background: {_HOVER}; color: {_BRAND}; }}"
            )

    def date(self) -> QDate:
        return self._date


class ModernCalendarPopup(_PopupShell):
    dateSelected = pyqtSignal(QDate)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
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
        self.btn_prev.setFixedSize(32, 32)
        self.btn_year = QToolButton()
        self.btn_year.setMinimumHeight(32)
        self.btn_month = QToolButton()
        self.btn_month.setMinimumHeight(32)
        self.btn_next = QToolButton()
        self.btn_next.setText("›")
        self.btn_next.setFixedSize(32, 32)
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
        days_lay = QVBoxLayout(days_page)
        days_lay.setContentsMargins(0, 0, 0, 0)
        days_lay.setSpacing(6)
        dow = QHBoxLayout()
        dow.setSpacing(4)
        for name in _DOW_KO:
            lbl = QLabel(name)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setFixedSize(36, 22)
            lbl.setStyleSheet(f"color: {_MUTED}; font-size: 11px; font-weight: 600;")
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
            )
            cursor = cursor.addDays(1)

    def _refresh_months(self) -> None:
        for i, btn in enumerate(self._month_btns):
            selected = (i + 1) == self._view_month
            btn.setStyleSheet(
                f"QToolButton {{ background: {_BRAND if selected else _SOFT}; "
                f"color: {_WHITE if selected else _TEXT}; border: none; border-radius: 8px; "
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
                f"QToolButton {{ background: {_BRAND if selected else _SOFT}; "
                f"color: {_WHITE if selected else _TEXT}; border: none; border-radius: 8px; "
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
    """Date selector button — no inline digit editing."""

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
# Time select
# ---------------------------------------------------------------------------


class _TimePopup(_PopupShell):
    timeSelected = pyqtSignal(QTime)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TimeSelectPopup")
        self.setStyleSheet(
            f"""
            QFrame#TimeSelectPopup {{
                background-color: {_WHITE};
                border: 1px solid {_BORDER};
                border-radius: 8px;
            }}
            """
        )
        self._hour = 0
        self._minute = 0
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        cols = QHBoxLayout()
        cols.setSpacing(8)
        self._hour_box = self._make_scroll_col("시")
        self._minute_box = self._make_scroll_col("분")
        cols.addWidget(self._hour_box[0], 1)
        cols.addWidget(self._minute_box[0], 1)
        root.addLayout(cols)

        self._hour_btns: list[QPushButton] = []
        self._minute_btns: list[QPushButton] = []
        for h in range(24):
            btn = self._make_item(f"{h:02d}", self._hour_box[1])
            btn.setProperty("hour", h)
            btn.clicked.connect(self._on_hour)
            self._hour_btns.append(btn)
        for m in range(60):
            btn = self._make_item(f"{m:02d}", self._minute_box[1])
            btn.setProperty("minute", m)
            btn.clicked.connect(self._on_minute)
            self._minute_btns.append(btn)

        confirm = QPushButton("확인")
        confirm.setCursor(Qt.CursorShape.PointingHandCursor)
        confirm.setStyleSheet(
            f"""
            QPushButton {{
                background: {_BRAND};
                color: {_WHITE};
                border: none;
                border-radius: 8px;
                padding: 8px;
                font-weight: 700;
            }}
            QPushButton:hover {{ background: #0250C8; }}
            """
        )
        confirm.clicked.connect(self._confirm)
        root.addWidget(confirm)
        self.setFixedWidth(220)

    def _make_scroll_col(self, title: str) -> tuple[QWidget, QVBoxLayout]:
        wrap = QWidget()
        lay = QVBoxLayout(wrap)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lbl = QLabel(title)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet(f"color: {_PLACEHOLDER}; font-weight: 600;")
        lay.addWidget(lbl)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFixedHeight(180)
        scroll.setStyleSheet(
            f"QScrollArea {{ border: 1px solid {_BORDER}; border-radius: 6px; background: {_WHITE}; }}"
        )
        inner = QWidget()
        inner_lay = QVBoxLayout(inner)
        inner_lay.setContentsMargins(2, 2, 2, 2)
        inner_lay.setSpacing(2)
        scroll.setWidget(inner)
        lay.addWidget(scroll)
        return wrap, inner_lay

    def _make_item(self, text: str, layout: QVBoxLayout) -> QPushButton:
        btn = QPushButton(text)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFixedHeight(32)
        layout.addWidget(btn)
        return btn

    def setTime(self, time: QTime) -> None:  # noqa: N802
        if time.isValid():
            self._hour = time.hour()
            self._minute = time.minute()
            self._restyle()

    def _restyle(self) -> None:
        for btn in self._hour_btns:
            sel = int(btn.property("hour")) == self._hour
            btn.setStyleSheet(self._item_qss(sel))
        for btn in self._minute_btns:
            sel = int(btn.property("minute")) == self._minute
            btn.setStyleSheet(self._item_qss(sel))

    @staticmethod
    def _item_qss(selected: bool) -> str:
        if selected:
            return (
                f"QPushButton {{ background: {_HOVER}; color: {_BRAND}; border: none; "
                f"border-radius: 6px; font-weight: 700; }}"
            )
        return (
            f"QPushButton {{ background: {_WHITE}; color: {_TEXT}; border: none; border-radius: 6px; }}"
            f"QPushButton:hover {{ background: {_HOVER}; color: {_BRAND}; }}"
        )

    def _on_hour(self) -> None:
        btn = self.sender()
        if isinstance(btn, QPushButton):
            self._hour = int(btn.property("hour"))
            self._restyle()

    def _on_minute(self) -> None:
        btn = self.sender()
        if isinstance(btn, QPushButton):
            self._minute = int(btn.property("minute"))
            self._restyle()

    def _confirm(self) -> None:
        self.timeSelected.emit(QTime(self._hour, self._minute))
        self.hide()


class StyledTimeEdit(_SelectField):
    """Time selector button with hour/minute popup — no digit-segment editing."""

    timeChanged = pyqtSignal(QTime)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("chevron_down.svg", parent)
        self._time = QTime.currentTime()
        self._popup = _TimePopup(self)
        self._popup.timeSelected.connect(self._on_picked)
        self.clicked.connect(self._toggle_popup)
        self._sync_label()

    def time(self) -> QTime:
        return self._time

    def setTime(self, time: QTime) -> None:  # noqa: N802
        if time.isValid():
            self._time = time
            self._sync_label()
            self.timeChanged.emit(self._time)

    def _sync_label(self) -> None:
        self.set_display_text(self._time.toString("HH:mm"), placeholder=False)

    def _toggle_popup(self) -> None:
        if not self.isEnabled():
            return
        if self._popup.isVisible():
            self._popup.hide()
            return
        self._popup.setTime(self._time)
        self._popup.popup_near(self)

    def _on_picked(self, time: QTime) -> None:
        self.setTime(time)


# ---------------------------------------------------------------------------
# Checkbox QSS (shared)
# ---------------------------------------------------------------------------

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
