"""Shared form controls — SVG chrome, clickable combo, custom calendar (STEP 5-9)."""

from __future__ import annotations

from PyQt6.QtCore import QPoint, QSize, Qt, QDate, QTimer, pyqtSignal
from PyQt6.QtGui import QIcon, QKeyEvent, QMouseEvent, QResizeEvent
from PyQt6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDateEdit,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListView,
    QPushButton,
    QStackedWidget,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTimeEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.paths import resource_path

_BRAND = "#0260EA"
_TEXT = "#1A2332"
_MUTED = "#94A3B8"
_BORDER = "#E2E8F0"
_SOFT = "#F1F5F9"
_HOVER = "#EDF5FF"
_TODAY_RING = "#B8D4F0"


def _icon(name: str) -> QIcon:
    path = resource_path("icons", name)
    if path.is_file():
        return QIcon(str(path))
    return QIcon()


def icon_path(name: str) -> str:
    p = resource_path("icons", name)
    return p.as_posix() if p.is_file() else ""


class _ComboItemDelegate(QStyledItemDelegate):
    """Fixed row height — avoid stacking large QSS padding on top of sizeHint."""

    ROW_H = 36

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:  # noqa: N802
        size = super().sizeHint(option, index)
        size.setHeight(self.ROW_H)
        return size


_FIELD_QSS = f"""
background: #FFFFFF;
border: 1px solid {_BORDER};
border-radius: 8px;
padding: 8px 36px 8px 12px;
min-height: 22px;
color: {_TEXT};
"""


class StyledComboBox(QComboBox):
    """Non-editable combo using Qt's default click-to-open (no mousePress override)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StyledComboBox")
        self.setEditable(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        view = QListView(self)
        view.setObjectName("StyledComboView")
        view.setMouseTracking(True)
        view.setSpacing(0)
        view.setUniformItemSizes(True)
        view.setFrameShape(QFrame.Shape.NoFrame)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setView(view)
        self.view().setItemDelegate(_ComboItemDelegate(self))
        self.setIconSize(QSize(12, 12))
        self.setMaxVisibleItems(8)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        chevron = icon_path("chevron_down.svg")
        # Single border on the list view only — container stays frameless (no double chrome)
        self.setStyleSheet(
            f"""
            QComboBox#StyledComboBox {{
                {_FIELD_QSS}
            }}
            QComboBox#StyledComboBox:hover {{ border-color: #B8D4F0; }}
            QComboBox#StyledComboBox:focus {{ border: 1px solid {_BRAND}; }}
            QComboBox#StyledComboBox::drop-down {{
                subcontrol-origin: padding;
                subcontrol-position: center right;
                width: 28px;
                border: none;
                background: transparent;
            }}
            QComboBox#StyledComboBox::down-arrow {{
                image: url("{chevron}");
                width: 12px;
                height: 12px;
            }}
            QListView#StyledComboView {{
                background: #FFFFFF;
                border: 1px solid {_BORDER};
                border-radius: 8px;
                padding: 2px;
                outline: none;
                selection-background-color: {_HOVER};
                selection-color: {_BRAND};
            }}
            QListView#StyledComboView::item {{
                height: 36px;
                padding: 0px 12px;
                margin: 0px;
                border-radius: 6px;
                color: {_TEXT};
            }}
            QListView#StyledComboView::item:hover {{
                background: #F4F8FC;
            }}
            QListView#StyledComboView::item:selected {{
                background: {_HOVER};
                color: {_BRAND};
            }}
            """
        )

    def set_placeholder(self, text: str) -> None:
        """Native placeholder on a non-editable combo (not inserted as a list item)."""
        self.setEditable(False)
        self.setPlaceholderText(text)
        self.setCurrentIndex(-1)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def showPopup(self) -> None:  # noqa: N802
        # Do not change WindowFlags after open — that recreates the popup and
        # the same click's mouseRelease dismisses it immediately.
        view = self.view()
        if view is not None:
            view.setFrameShape(QFrame.Shape.NoFrame)
        super().showPopup()
        try:
            container = view.parentWidget() if view is not None else None
            if isinstance(container, QFrame):
                container.setFrameShape(QFrame.Shape.NoFrame)
                container.setLineWidth(0)
                container.setMidLineWidth(0)
                # Transparent shell so only the list view border shows (no double frame)
                container.setStyleSheet("QFrame { border: none; background: transparent; }")
            popup = view.window() if view is not None else None
            if popup is not None:
                popup.setFixedWidth(max(self.width(), 160))
                # Tuck popup tight under the field
                below = self.mapToGlobal(QPoint(0, self.height() + 1))
                screen = self.screen()
                ph = popup.size().height()
                if screen is not None:
                    avail = screen.availableGeometry()
                    if below.y() + ph > avail.bottom():
                        above = self.mapToGlobal(QPoint(0, -ph - 1))
                        popup.move(above.x(), above.y())
                    else:
                        popup.move(below.x(), below.y())
                    x = min(max(popup.x(), avail.left()), max(avail.left(), avail.right() - popup.width()))
                    popup.move(x, popup.y())
                else:
                    popup.move(below)
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# Custom calendar popup (no Qt month menu / year spinbox)
# ---------------------------------------------------------------------------

_MONTH_KO = (
    "1월", "2월", "3월", "4월", "5월", "6월",
    "7월", "8월", "9월", "10월", "11월", "12월",
)
_DOW_KO = ("일", "월", "화", "수", "목", "금", "토")


class _DayCell(QToolButton):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._date = QDate()
        self._in_month = True
        self._is_today = False
        self._is_selected = False
        self.setFixedSize(36, 36)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._apply_style()

    def configure(self, date: QDate, *, in_month: bool, is_today: bool, is_selected: bool) -> None:
        self._date = date
        self._in_month = in_month
        self._is_today = is_today
        self._is_selected = is_selected
        self.setText(str(date.day()) if date.isValid() else "")
        self.setEnabled(date.isValid())
        self._apply_style()

    def date(self) -> QDate:
        return self._date

    def _apply_style(self) -> None:
        if self._is_selected:
            self.setStyleSheet(
                f"QToolButton {{ background: {_BRAND}; color: #FFFFFF; border: none; "
                f"border-radius: 8px; font-weight: 700; }}"
            )
        elif self._is_today:
            self.setStyleSheet(
                f"QToolButton {{ background: {_HOVER}; color: {_BRAND}; "
                f"border: 1px solid {_TODAY_RING}; border-radius: 8px; font-weight: 600; }}"
                f"QToolButton:hover {{ background: {_HOVER}; }}"
            )
        elif not self._in_month:
            self.setStyleSheet(
                f"QToolButton {{ background: transparent; color: {_MUTED}; border: none; "
                f"border-radius: 8px; }}"
                f"QToolButton:hover {{ background: {_SOFT}; }}"
            )
        else:
            self.setStyleSheet(
                f"QToolButton {{ background: {_SOFT}; color: {_TEXT}; border: none; "
                f"border-radius: 8px; }}"
                f"QToolButton:hover {{ background: {_HOVER}; color: {_BRAND}; }}"
            )


class ModernCalendarPopup(QFrame):
    """Frameless popup: day / month / year panels with brand styling."""

    dateSelected = pyqtSignal(QDate)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setObjectName("ModernCalendarPopup")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self.setStyleSheet(
            f"""
            QFrame#ModernCalendarPopup {{
                background: #FFFFFF;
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

        # Header: ‹  year  month  ›
        head = QHBoxLayout()
        head.setSpacing(4)
        self.btn_prev = QToolButton()
        self.btn_prev.setText("‹")
        self.btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_prev.setFixedSize(32, 32)
        self.btn_year = QToolButton()
        self.btn_year.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_year.setMinimumHeight(32)
        self.btn_month = QToolButton()
        self.btn_month.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_month.setMinimumHeight(32)
        self.btn_next = QToolButton()
        self.btn_next.setText("›")
        self.btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_next.setFixedSize(32, 32)
        for b in (self.btn_prev, self.btn_year, self.btn_month, self.btn_next):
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

        # --- Days panel ---
        days_page = QWidget()
        days_lay = QVBoxLayout(days_page)
        days_lay.setContentsMargins(0, 0, 0, 0)
        days_lay.setSpacing(6)
        dow_row = QHBoxLayout()
        dow_row.setSpacing(4)
        for name in _DOW_KO:
            lbl = QLabel(name)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setFixedSize(36, 22)
            lbl.setStyleSheet(f"color: {_MUTED}; font-size: 11px; font-weight: 600;")
            dow_row.addWidget(lbl)
        days_lay.addLayout(dow_row)
        self._day_grid = QGridLayout()
        self._day_grid.setSpacing(4)
        self._day_grid.setContentsMargins(0, 0, 0, 0)
        self._day_cells: list[_DayCell] = []
        for r in range(6):
            for c in range(7):
                cell = _DayCell()
                cell.clicked.connect(self._on_day_clicked)
                self._day_grid.addWidget(cell, r, c)
                self._day_cells.append(cell)
        days_lay.addLayout(self._day_grid)
        self.stack.addWidget(days_page)

        # --- Months panel (3×4) ---
        months_page = QWidget()
        mg = QGridLayout(months_page)
        mg.setSpacing(8)
        mg.setContentsMargins(4, 8, 4, 8)
        self._month_btns: list[QToolButton] = []
        for i, name in enumerate(_MONTH_KO):
            btn = QToolButton()
            btn.setText(name)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumSize(72, 40)
            btn.setProperty("month", i + 1)
            btn.clicked.connect(self._on_month_picked)
            btn.setStyleSheet(
                f"QToolButton {{ background: {_SOFT}; border: none; border-radius: 8px; "
                f"color: {_TEXT}; font-weight: 600; }}"
                f"QToolButton:hover {{ background: {_HOVER}; color: {_BRAND}; }}"
            )
            mg.addWidget(btn, i // 3, i % 3)
            self._month_btns.append(btn)
        self.stack.addWidget(months_page)

        # --- Years panel (4×3 = 12 years) ---
        years_page = QWidget()
        yg = QGridLayout(years_page)
        yg.setSpacing(8)
        yg.setContentsMargins(4, 8, 4, 8)
        self._year_btns: list[QToolButton] = []
        for i in range(12):
            btn = QToolButton()
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumSize(72, 40)
            btn.clicked.connect(self._on_year_picked)
            btn.setStyleSheet(
                f"QToolButton {{ background: {_SOFT}; border: none; border-radius: 8px; "
                f"color: {_TEXT}; font-weight: 600; }}"
                f"QToolButton:hover {{ background: {_HOVER}; color: {_BRAND}; }}"
            )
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
        self.adjustSize()
        below = anchor.mapToGlobal(QPoint(0, anchor.height() + 4))
        screen = anchor.screen() or QApplication.primaryScreen()
        geo = self.frameGeometry()
        geo.moveTopLeft(below)
        if screen is not None:
            avail = screen.availableGeometry()
            if geo.bottom() > avail.bottom():
                above = anchor.mapToGlobal(QPoint(0, -geo.height() - 4))
                geo.moveTopLeft(above)
            if geo.right() > avail.right():
                geo.moveRight(avail.right() - 4)
            if geo.left() < avail.left():
                geo.moveLeft(avail.left() + 4)
            if geo.top() < avail.top():
                geo.moveTop(avail.top() + 4)
        self.setGeometry(geo)
        self.show()
        self.raise_()
        self.activateWindow()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)

    def _show_panel(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        # Prev/next meaning changes per panel
        self._refresh_header()
        if index == 1:
            self._refresh_months()
        elif index == 2:
            self._refresh_years()

    def _refresh_header(self) -> None:
        panel = self.stack.currentIndex()
        if panel == 2:
            end = self._year_page_start + 11
            self.btn_year.setText(f"{self._year_page_start} – {end}")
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
        # Qt: dayOfWeek 1=Mon … 7=Sun — convert to Sunday-first index 0..6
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
            m = i + 1
            selected = m == self._view_month
            if selected:
                btn.setStyleSheet(
                    f"QToolButton {{ background: {_BRAND}; color: #FFFFFF; border: none; "
                    f"border-radius: 8px; font-weight: 700; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QToolButton {{ background: {_SOFT}; border: none; border-radius: 8px; "
                    f"color: {_TEXT}; font-weight: 600; }}"
                    f"QToolButton:hover {{ background: {_HOVER}; color: {_BRAND}; }}"
                )

    def _refresh_years(self) -> None:
        for i, btn in enumerate(self._year_btns):
            y = self._year_page_start + i
            btn.setText(str(y))
            btn.setProperty("year", y)
            selected = y == self._view_year
            if selected:
                btn.setStyleSheet(
                    f"QToolButton {{ background: {_BRAND}; color: #FFFFFF; border: none; "
                    f"border-radius: 8px; font-weight: 700; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QToolButton {{ background: {_SOFT}; border: none; border-radius: 8px; "
                    f"color: {_TEXT}; font-weight: 600; }}"
                    f"QToolButton:hover {{ background: {_HOVER}; color: {_BRAND}; }}"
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
        if not isinstance(btn, QToolButton):
            return
        self._view_month = int(btn.property("month"))
        self._show_panel(0)
        self._refresh_all()

    def _on_year_picked(self) -> None:
        btn = self.sender()
        if not isinstance(btn, QToolButton):
            return
        y = btn.property("year")
        if y is None:
            return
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


class StyledDateEdit(QDateEdit):
    """Date field with custom calendar popup (no Qt month menu / year spin)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StyledDateEdit")
        self.setCalendarPopup(False)
        self.setDisplayFormat("yyyy-MM-dd")
        self.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(
            f"""
            QDateEdit#StyledDateEdit {{
                background: #FFFFFF;
                border: 1px solid {_BORDER};
                border-radius: 8px;
                padding: 8px 40px 8px 12px;
                min-height: 22px;
                color: {_TEXT};
            }}
            QDateEdit#StyledDateEdit:focus {{ border: 1px solid {_BRAND}; }}
            QDateEdit#StyledDateEdit::up-button,
            QDateEdit#StyledDateEdit::down-button {{
                width: 0px;
                height: 0px;
                border: none;
                background: transparent;
            }}
            """
        )
        # Decorative icon only — clicks pass through to the date field
        self._cal_btn = QToolButton(self)
        self._cal_btn.setObjectName("StyledDateCalBtn")
        self._cal_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._cal_btn.setIcon(_icon("calendar.svg"))
        self._cal_btn.setIconSize(QSize(14, 14))
        self._cal_btn.setFixedSize(28, 28)
        self._cal_btn.setStyleSheet("QToolButton { border: none; background: transparent; }")
        self._cal_btn.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self._cal_popup = ModernCalendarPopup(self)
        self._cal_popup.dateSelected.connect(self._on_popup_date)
        self._press_pos: QPoint | None = None

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        margin = 6
        self._cal_btn.move(
            self.width() - self._cal_btn.width() - margin,
            (self.height() - self._cal_btn.height()) // 2,
        )
        self._cal_btn.raise_()

    def _on_popup_date(self, date: QDate) -> None:
        if date.isValid():
            self.setDate(date)

    def _open_calendar(self) -> None:
        """Open only (never toggle-close) — avoids press/release dismiss races."""
        if not self.isEnabled() or self._cal_popup.isVisible():
            return
        self._cal_popup.setSelectedDate(self.date())
        # Defer so the current mouse release is not treated as an outside click
        QTimer.singleShot(0, lambda: self._cal_popup.popup_near(self) if self.isEnabled() else None)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        super().mouseReleaseEvent(event)
        if event.button() != Qt.MouseButton.LeftButton or not self.isEnabled():
            self._press_pos = None
            return
        # Whole field (text / padding / icon area) opens the calendar on a normal click
        if self._press_pos is not None and (event.position().toPoint() - self._press_pos).manhattanLength() <= 6:
            if not self._cal_popup.isVisible():
                self._open_calendar()
        self._press_pos = None

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_F4) and not event.modifiers():
            if self._cal_popup.isVisible():
                self._cal_popup.hide()
            else:
                self._open_calendar()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and self._cal_popup.isVisible():
            self._cal_popup.hide()
            event.accept()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        if self._cal_popup.isVisible():
            self._cal_popup.hide()
        super().hideEvent(event)

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == event.Type.EnabledChange:
            self._cal_btn.setVisible(True)
            if not self.isEnabled() and self._cal_popup.isVisible():
                self._cal_popup.hide()


class StyledTimeEdit(QTimeEdit):
    """Time field with direct keyboard entry — no spin / gray bar buttons."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StyledTimeEdit")
        self.setDisplayFormat("HH:mm")
        self.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.setStyleSheet(
            f"""
            QTimeEdit#StyledTimeEdit {{
                background: #FFFFFF;
                border: 1px solid {_BORDER};
                border-radius: 8px;
                padding: 8px 12px;
                min-height: 22px;
                color: {_TEXT};
            }}
            QTimeEdit#StyledTimeEdit:focus {{ border: 1px solid {_BRAND}; }}
            QTimeEdit#StyledTimeEdit::up-button,
            QTimeEdit#StyledTimeEdit::down-button {{
                width: 0px;
                height: 0px;
                border: none;
                background: transparent;
            }}
            """
        )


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
    background: #FFFFFF;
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
