"""Shared form controls with SVG icons and readable popups (STEP 5-7)."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QPoint, QSize, Qt, QDate, QTime
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QCalendarWidget,
    QComboBox,
    QDateEdit,
    QListView,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QTimeEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.paths import resource_path


def _icon(name: str) -> QIcon:
    path = resource_path("icons", name)
    if path.is_file():
        return QIcon(str(path))
    return QIcon()


def icon_path(name: str) -> str:
    p = resource_path("icons", name)
    return p.as_posix() if p.is_file() else ""


class _ComboItemDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):  # noqa: N802
        size = super().sizeHint(option, index)
        size.setHeight(max(size.height(), 36))
        return size


class StyledComboBox(QComboBox):
    """Rounded combo with SVG chevron and light-blue selection list."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setView(QListView())
        self.view().setItemDelegate(_ComboItemDelegate(self))
        self.setIconSize(QSize(12, 12))
        self.setMaxVisibleItems(8)
        chevron = icon_path("chevron_down.svg")
        # Inline QSS for this widget so Fusion/Windows doesn't override the arrow
        self.setStyleSheet(
            f"""
            QComboBox {{
                background: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 8px;
                padding: 8px 36px 8px 12px;
                min-height: 22px;
                color: #1A2332;
            }}
            QComboBox:hover {{ border-color: #B8D4F0; }}
            QComboBox:focus {{ border: 1px solid #0260EA; }}
            QComboBox::drop-down {{
                subcontrol-origin: padding;
                subcontrol-position: center right;
                width: 32px;
                border: none;
                background: transparent;
            }}
            QComboBox::down-arrow {{
                image: url("{chevron}");
                width: 12px;
                height: 12px;
            }}
            QComboBox QAbstractItemView {{
                background: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 10px;
                padding: 6px;
                outline: none;
                selection-background-color: #EDF5FF;
                selection-color: #0260EA;
            }}
            QComboBox QAbstractItemView::item {{
                min-height: 34px;
                padding: 8px 12px;
                border-radius: 6px;
                color: #1A2332;
            }}
            QComboBox QAbstractItemView::item:hover {{
                background: #F4F8FC;
            }}
            QComboBox QAbstractItemView::item:selected {{
                background: #EDF5FF;
                color: #0260EA;
            }}
            """
        )

    def showPopup(self) -> None:  # noqa: N802
        super().showPopup()
        popup = self.view().window()
        if popup is None:
            return
        # Prefer opening below the field; keep within available screen space
        try:
            popup.setWindowFlags(
                Qt.WindowType.Popup
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.NoDropShadowWindowHint
            )
            popup.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
            geo = self.rect()
            below = self.mapToGlobal(QPoint(0, geo.height() + 4))
            screen = self.screen()
            if screen is not None:
                avail = screen.availableGeometry()
                ph = popup.sizeHint().height()
                if below.y() + ph > avail.bottom() and self.mapToGlobal(QPoint(0, 0)).y() - ph > avail.top():
                    above = self.mapToGlobal(QPoint(0, -ph - 4))
                    popup.move(above)
                else:
                    popup.move(below)
                popup.setFixedWidth(max(self.width(), popup.width()))
        except Exception:  # noqa: BLE001
            pass


class StyledDateEdit(QDateEdit):
    """Date field with calendar icon and restyled popup calendar."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCalendarPopup(True)
        self.setDisplayFormat("yyyy-MM-dd")
        cal_icon = icon_path("calendar.svg")
        self.setStyleSheet(
            f"""
            QDateEdit {{
                background: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 8px;
                padding: 8px 36px 8px 12px;
                min-height: 22px;
                color: #1A2332;
            }}
            QDateEdit:focus {{ border: 1px solid #0260EA; }}
            QDateEdit::drop-down {{
                subcontrol-origin: padding;
                subcontrol-position: center right;
                width: 32px;
                border: none;
                background: transparent;
            }}
            QDateEdit::down-arrow {{
                image: url("{cal_icon}");
                width: 14px;
                height: 14px;
            }}
            QDateEdit::up-button, QDateEdit::down-button {{
                width: 0px;
                border: none;
            }}
            """
        )
        cal = self.calendarWidget()
        if cal is not None:
            self._style_calendar(cal)
            self._add_today_button(cal)

    def _style_calendar(self, cal: QCalendarWidget) -> None:
        cal.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        cal.setHorizontalHeaderFormat(QCalendarWidget.HorizontalHeaderFormat.SingleLetterDayNames)
        cal.setGridVisible(False)
        cal.setStyleSheet(
            """
            QCalendarWidget {
                background: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 12px;
            }
            QCalendarWidget QWidget#qt_calendar_navigationbar {
                background: #F8FAFC;
                border: none;
                border-top-left-radius: 12px;
                border-top-right-radius: 12px;
                min-height: 40px;
            }
            QCalendarWidget QToolButton {
                background: transparent;
                border: none;
                border-radius: 6px;
                color: #1A2332;
                font-weight: 700;
                padding: 6px 10px;
                min-width: 28px;
                min-height: 28px;
            }
            QCalendarWidget QToolButton:hover {
                background: #EDF5FF;
                color: #0260EA;
            }
            QCalendarWidget QToolButton::menu-indicator { image: none; }
            QCalendarWidget QSpinBox {
                background: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 6px;
                padding: 4px 8px;
                selection-background-color: #EDF5FF;
                selection-color: #0260EA;
            }
            QCalendarWidget QSpinBox::up-button, QCalendarWidget QSpinBox::down-button {
                width: 0; border: none;
            }
            QCalendarWidget QAbstractItemView:enabled {
                background: #FFFFFF;
                color: #1A2332;
                selection-background-color: #EDF5FF;
                selection-color: #0260EA;
                outline: none;
                font-size: 13px;
            }
            QCalendarWidget QAbstractItemView:enabled:hover {
                background: #F4F8FC;
            }
            """
        )
        # Enlarge day cells a bit via font metrics / fixed size
        cal.setFixedSize(320, 300)
        for btn in cal.findChildren(QToolButton):
            name = btn.objectName()
            if name in ("qt_calendar_prevmonth", "qt_calendar_nextmonth"):
                btn.setText("‹" if "prev" in name else "›")
                btn.setIcon(QIcon())

    def _add_today_button(self, cal: QCalendarWidget) -> None:
        if getattr(cal, "_today_btn_added", False):
            return
        btn = QPushButton("오늘", cal)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setStyleSheet(
            """
            QPushButton {
                background: #F1F5F9;
                border: 1px solid #E2E8F0;
                border-radius: 8px;
                padding: 6px 12px;
                font-weight: 600;
                color: #1A2332;
            }
            QPushButton:hover { background: #EDF5FF; color: #0260EA; border-color: #B8D4F0; }
            """
        )
        btn.clicked.connect(lambda: cal.setSelectedDate(QDate.currentDate()))
        # Place at bottom by adjusting layout if present
        lay = cal.layout()
        if lay is not None:
            lay.addWidget(btn)
        cal._today_btn_added = True  # type: ignore[attr-defined]


class StyledTimeEdit(QTimeEdit):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setDisplayFormat("HH:mm")
        self.setStyleSheet(
            """
            QTimeEdit {
                background: #FFFFFF;
                border: 1px solid #E2E8F0;
                border-radius: 8px;
                padding: 8px 12px;
                min-height: 22px;
                color: #1A2332;
            }
            QTimeEdit:focus { border: 1px solid #0260EA; }
            QTimeEdit::up-button, QTimeEdit::down-button {
                width: 0px; border: none; background: transparent;
            }
            """
        )


CHECKBOX_QSS = f"""
QCheckBox {{
    spacing: 10px;
    color: #1A2332;
}}
QCheckBox::indicator {{
    width: 18px;
    height: 18px;
    border: 1.5px solid #94A3B8;
    border-radius: 4px;
    background: #FFFFFF;
}}
QCheckBox::indicator:hover {{
    border-color: #0260EA;
}}
QCheckBox::indicator:checked {{
    background: #0260EA;
    border-color: #0260EA;
    image: url("{icon_path('check_white.svg')}");
}}
"""
