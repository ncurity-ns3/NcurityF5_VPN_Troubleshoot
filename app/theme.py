"""Ncurity brand theme — white-first, blue accents (aligned with F5 Managing Tool)."""

from __future__ import annotations

from PyQt6.QtGui import QColor, QFont, QPalette
from PyQt6.QtWidgets import QApplication

# --- Brand tokens (26Y PPT palette) ---
BRAND_ACCENT_LIGHT = "#25B6FF"
BRAND_ACCENT = "#0093F2"
BRAND_PRIMARY = "#0260EA"
BRAND_NAVY = "#0032DF"

BG_APP = "#F7F9FC"
BG_SURFACE = "#FFFFFF"
BG_SIDEBAR = "#FFFFFF"

BORDER = "#E2E8F0"
BORDER_STRONG = "#94A3B8"
BORDER_FOCUS = "#B8D4F0"

TEXT = "#1A2332"
TEXT_MUTED = "#64748B"

NAV_SELECTED_BG = "#EDF5FF"
NAV_HOVER_BG = "#F4F8FC"
SOFT_FILL = "#F1F5F9"

OK = "#1A7F37"
WARN = "#B45309"
FAIL = "#B42318"

FONT_UI = '"Malgun Gothic", "Segoe UI", sans-serif'
FONT_MONO = '"Consolas", "Malgun Gothic", monospace'


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    app.setFont(QFont("Malgun Gothic", 10))

    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(BG_APP))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Base, QColor(BG_SURFACE))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(SOFT_FILL))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor(BG_SURFACE))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(BRAND_PRIMARY))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
    app.setPalette(palette)
    app.setStyleSheet(APP_STYLESHEET)


APP_STYLESHEET = f"""
QWidget {{
    font-family: {FONT_UI};
    color: {TEXT};
}}

QMainWindow, QDialog {{
    background: {BG_APP};
}}

#navFrame {{
    background: {BG_SIDEBAR};
    border-right: 1px solid {BORDER};
}}

#navHeader {{
    background: {BG_SIDEBAR};
    border-bottom: 1px solid {BORDER};
    padding: 14px 12px;
}}

#navList {{
    background: {BG_SIDEBAR};
    border: none;
    outline: none;
    padding: 8px;
}}

#navList::item {{
    padding: 10px 12px;
    margin: 2px 0;
    border-radius: 8px;
    border-left: 3px solid transparent;
    color: {TEXT};
}}

#navList::item:hover {{
    background: {NAV_HOVER_BG};
}}

#navList::item:selected {{
    background: {NAV_SELECTED_BG};
    border-left: 3px solid {BRAND_PRIMARY};
    color: {BRAND_PRIMARY};
    font-weight: 600;
}}

#contentHost {{
    background: {BG_APP};
}}

#pageTitle {{
    font-size: 20px;
    font-weight: 700;
    color: {TEXT};
}}

#pageSubtitle {{
    font-size: 12px;
    color: {TEXT_MUTED};
}}

QFrame#card, QFrame#stepCard, QFrame#infoCard, QFrame#heroCard {{
    background: {BG_SURFACE};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}

QFrame#card:hover {{
    border-color: {BORDER_FOCUS};
    background: {NAV_HOVER_BG};
}}

QLabel#cardTitle {{
    font-size: 14px;
    font-weight: 700;
}}

QLabel#muted {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}

QLabel#badge {{
    background: {NAV_SELECTED_BG};
    color: {BRAND_PRIMARY};
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}

QLabel#healthOk {{
    background: #ECFDF3;
    color: {OK};
    border: 1px solid #A7F3D0;
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 700;
}}

QLabel#healthWarn {{
    background: #FFFBEB;
    color: #B45309;
    border: 1px solid #FDE68A;
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 700;
}}

QLabel#healthBad {{
    background: #FFF5F5;
    color: {FAIL};
    border: 1px solid #FECACA;
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 700;
}}

QLabel#healthPending {{
    background: {SOFT_FILL};
    color: {TEXT_MUTED};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 600;
}}

QFrame#healthChip {{
    background: {SOFT_FILL};
    border: 1px solid {BORDER};
    border-radius: 8px;
}}

QFrame#healthAttention {{
    background: #FFFBEB;
    border: 1px solid #FDE68A;
    border-radius: 8px;
}}

QPushButton {{
    background: {BG_SURFACE};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 8px 14px;
    min-height: 18px;
}}

QPushButton:hover {{
    background: {NAV_HOVER_BG};
    border-color: {BORDER_FOCUS};
}}

QPushButton:pressed {{
    background: {SOFT_FILL};
}}

QPushButton:disabled {{
    color: {TEXT_MUTED};
    background: {SOFT_FILL};
}}

QPushButton[role="primary"] {{
    background: {BRAND_PRIMARY};
    color: #FFFFFF;
    border: 1px solid {BRAND_PRIMARY};
    font-weight: 600;
}}

QPushButton[role="primary"]:hover {{
    background: {BRAND_ACCENT};
    border-color: {BRAND_ACCENT};
}}

QPushButton[role="primary"]:pressed {{
    background: {BRAND_NAVY};
    border-color: {BRAND_NAVY};
}}

QPushButton[role="danger"] {{
    background: #FFF5F5;
    color: {FAIL};
    border: 1px solid #FECACA;
    font-weight: 600;
}}

QPushButton[role="danger"]:hover {{
    background: #FEE2E2;
}}

QPushButton[role="success"] {{
    background: #ECFDF3;
    color: {OK};
    border: 1px solid #A7F3D0;
    font-weight: 600;
}}

QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QDateEdit, QTimeEdit, QDateTimeEdit {{
    background: {BG_SURFACE};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 8px 10px;
    min-height: 18px;
    selection-background-color: {BRAND_PRIMARY};
}}

QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus,
QComboBox:focus, QDateEdit:focus, QTimeEdit:focus, QDateTimeEdit:focus {{
    border: 1px solid {BRAND_PRIMARY};
}}

QComboBox {{
    padding-right: 28px;
}}

QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: center right;
    width: 28px;
    border: none;
    background: transparent;
}}

QComboBox::down-arrow {{
    width: 0;
    height: 0;
    border-left: 5px solid transparent;
    border-right: 5px solid transparent;
    border-top: 6px solid {TEXT_MUTED};
    margin-right: 10px;
}}

QComboBox QAbstractItemView {{
    background: {BG_SURFACE};
    border: 1px solid {BORDER};
    border-radius: 8px;
    outline: none;
    padding: 4px;
    selection-background-color: {NAV_SELECTED_BG};
    selection-color: {BRAND_PRIMARY};
}}

QComboBox QAbstractItemView::item {{
    min-height: 28px;
    padding: 6px 10px;
    border-radius: 6px;
}}

QComboBox QAbstractItemView::item:hover {{
    background: {NAV_HOVER_BG};
}}

QDateEdit::drop-down, QDateTimeEdit::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: center right;
    width: 28px;
    border: none;
    background: transparent;
}}

QDateEdit::down-arrow, QDateTimeEdit::down-arrow {{
    width: 0;
    height: 0;
    border-left: 5px solid transparent;
    border-right: 5px solid transparent;
    border-top: 6px solid {TEXT_MUTED};
    margin-right: 10px;
}}

QDateEdit::up-button, QDateEdit::down-button,
QTimeEdit::up-button, QTimeEdit::down-button,
QDateTimeEdit::up-button, QDateTimeEdit::down-button {{
    width: 0;
    border: none;
    background: transparent;
}}

QCalendarWidget {{
    background: {BG_SURFACE};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}

QCalendarWidget QWidget#qt_calendar_navigationbar {{
    background: {SOFT_FILL};
    border: none;
    border-top-left-radius: 10px;
    border-top-right-radius: 10px;
    padding: 4px;
}}

QCalendarWidget QToolButton {{
    background: transparent;
    border: none;
    border-radius: 6px;
    color: {TEXT};
    font-weight: 600;
    padding: 4px 8px;
    min-width: 28px;
}}

QCalendarWidget QToolButton:hover {{
    background: {NAV_HOVER_BG};
    color: {BRAND_PRIMARY};
}}

QCalendarWidget QToolButton:pressed {{
    background: {NAV_SELECTED_BG};
}}

QCalendarWidget QToolButton::menu-indicator {{
    image: none;
}}

QCalendarWidget QSpinBox {{
    background: {BG_SURFACE};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 2px 6px;
    selection-background-color: {BRAND_PRIMARY};
}}

QCalendarWidget QSpinBox::up-button, QCalendarWidget QSpinBox::down-button {{
    width: 0;
    border: none;
}}

QCalendarWidget QAbstractItemView:enabled {{
    background: {BG_SURFACE};
    color: {TEXT};
    selection-background-color: {BRAND_PRIMARY};
    selection-color: #FFFFFF;
    outline: none;
}}

QCalendarWidget QAbstractItemView:enabled:hover {{
    background: {NAV_HOVER_BG};
}}

QCalendarWidget QWidget {{
    alternate-background-color: {SOFT_FILL};
}}

QScrollBar:vertical {{
    background: transparent;
    width: 12px;
    margin: 2px;
    border: none;
}}

QScrollBar::handle:vertical {{
    background: #CBD5E1;
    border-radius: 6px;
    min-height: 28px;
}}

QScrollBar::handle:vertical:hover {{
    background: #94A3B8;
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    height: 0;
    background: transparent;
    border: none;
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 12px;
    margin: 2px;
    border: none;
}}

QScrollBar::handle:horizontal {{
    background: #CBD5E1;
    border-radius: 6px;
    min-width: 28px;
}}

QScrollBar::handle:horizontal:hover {{
    background: #94A3B8;
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    width: 0;
    background: transparent;
    border: none;
}}

QSplitter::handle {{
    background: {BORDER};
}}

QSplitter::handle:horizontal {{
    width: 2px;
    margin: 4px 0;
}}

QSplitter::handle:vertical {{
    height: 2px;
    margin: 0 4px;
}}

QSplitter::handle:hover {{
    background: {BRAND_PRIMARY};
}}

QFrame#wizardStepBar {{
    background: {BG_SURFACE};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}

QTabWidget#toolsTabs {{
    background: transparent;
    border: none;
}}

QTabWidget#toolsTabs::pane {{
    border: none;
    background: transparent;
    top: 0;
    margin-top: 8px;
}}

QTabWidget#toolsTabs::tab-bar {{
    alignment: left;
}}

QTabBar#toolsTabBar {{
    background: {SOFT_FILL};
    border: none;
    border-radius: 10px;
    qproperty-drawBase: 0;
}}

QTabBar#toolsTabBar::tab {{
    background: transparent;
    color: {TEXT};
    border: none;
    border-radius: 8px;
    min-height: 34px;
    padding: 8px 16px;
    margin: 4px 3px;
    font-weight: 600;
}}

QTabBar#toolsTabBar::tab:selected {{
    background: {BRAND_PRIMARY};
    color: #FFFFFF;
}}

QTabBar#toolsTabBar::tab:!selected:hover {{
    background: {NAV_HOVER_BG};
    color: {BRAND_PRIMARY};
}}

QTabBar#toolsTabBar::tab:disabled {{
    color: {TEXT_MUTED};
}}

QPlainTextEdit#logView {{
    font-family: {FONT_MONO};
    font-size: 12px;
    background: #0F172A;
    color: #E2E8F0;
    border-radius: 10px;
    border: 1px solid #1E293B;
    padding: 10px;
}}

QProgressBar {{
    border: 1px solid {BORDER};
    border-radius: 6px;
    background: {SOFT_FILL};
    text-align: center;
    height: 14px;
}}

QProgressBar::chunk {{
    background: {BRAND_PRIMARY};
    border-radius: 5px;
}}

QScrollArea {{
    border: none;
    background: transparent;
}}

QStatusBar {{
    background: {BG_SURFACE};
    border-top: 1px solid {BORDER};
    color: {TEXT_MUTED};
}}

QGroupBox {{
    background: {BG_SURFACE};
    border: 1px solid {BORDER};
    border-radius: 12px;
    margin-top: 12px;
    padding: 16px 12px 12px 12px;
    font-weight: 600;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: 14px;
    padding: 0 6px;
    color: {TEXT};
}}

QCheckBox {{
    spacing: 8px;
    color: {TEXT};
}}

QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border: 1px solid {BORDER_STRONG};
    border-radius: 4px;
    background: {BG_SURFACE};
}}

QCheckBox::indicator:hover {{
    border-color: {BRAND_PRIMARY};
}}

QCheckBox::indicator:checked {{
    background: {BRAND_PRIMARY};
    border-color: {BRAND_PRIMARY};
    image: none;
}}

QRadioButton {{
    spacing: 8px;
    color: {TEXT};
}}

QRadioButton::indicator {{
    width: 16px;
    height: 16px;
    border: 1px solid {BORDER_STRONG};
    border-radius: 8px;
    background: {BG_SURFACE};
}}

QRadioButton::indicator:hover {{
    border-color: {BRAND_PRIMARY};
}}

QRadioButton::indicator:checked {{
    background: {BRAND_PRIMARY};
    border-color: {BRAND_PRIMARY};
}}

QListWidget#stepList {{
    background: transparent;
    border: none;
}}

QListWidget#stepList::item {{
    background: {BG_SURFACE};
    border: 1px solid {BORDER};
    border-radius: 10px;
    padding: 10px;
    margin: 4px 0;
}}
"""
