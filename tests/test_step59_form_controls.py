"""STEP 5-9: combo placeholder / custom calendar popup behaviour."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class TestStyledComboPlaceholder(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_placeholder_not_in_items_and_non_editable(self) -> None:
        from app.form_controls import StyledComboBox
        from app.pages.user_info_page import UserInfoPage, _NETWORK_ENV_OPTIONS, _NETWORK_ENV_PLACEHOLDER

        page = UserInfoPage()
        combo = page.network_env
        self.assertIsInstance(combo, StyledComboBox)
        self.assertFalse(combo.isEditable())
        self.assertEqual(combo.placeholderText(), _NETWORK_ENV_PLACEHOLDER)
        texts = [combo.itemText(i) for i in range(combo.count())]
        self.assertNotIn(_NETWORK_ENV_PLACEHOLDER, texts)
        self.assertNotIn("기타", texts)
        for opt in _NETWORK_ENV_OPTIONS:
            self.assertIn(opt, texts)
        self.assertEqual(combo.currentIndex(), -1)
        # Must use Qt default click handling (no mousePress override)
        self.assertNotIn("mousePressEvent", StyledComboBox.__dict__)

    def test_combo_popup_stays_open_after_mouse_click(self) -> None:
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QWidget

        from app.form_controls import StyledComboBox

        host = QWidget()
        host.resize(400, 200)
        combo = StyledComboBox(host)
        combo.addItems(["집 (가정용 인터넷)", "회사 (Wi-Fi / 유선)", "잘 모르겠어요"])
        combo.set_placeholder("인터넷 연결 환경을 선택해 주세요")
        combo.setGeometry(20, 20, 280, 36)
        host.show()
        QTest.qWait(20)
        QTest.mouseClick(combo, Qt.MouseButton.LeftButton)
        QTest.qWait(50)
        self.assertTrue(combo.view().isVisible(), "popup must remain open after press+release")
        combo.hidePopup()
        self.assertFalse(combo.view().isVisible())


class TestModernCalendar(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_leap_year_and_month_days(self) -> None:
        from PyQt6.QtCore import QDate, Qt

        from app.form_controls import ModernCalendarPopup, StyledDateEdit

        pop = ModernCalendarPopup()
        pop.setSelectedDate(QDate(2024, 2, 29))
        self.assertEqual(pop.selectedDate(), QDate(2024, 2, 29))
        # Navigate to Feb 2024 grid — day 29 cell must exist and be in-month
        pop._view_year = 2024
        pop._view_month = 2
        pop._refresh_days()
        days = [c.date() for c in pop._day_cells if c.date().month() == 2]
        self.assertIn(QDate(2024, 2, 29), days)
        self.assertNotIn(QDate(2024, 2, 30), days)

        # Non-leap Feb
        pop._view_year = 2025
        pop._view_month = 2
        pop._refresh_days()
        feb_days = [c.date().day() for c in pop._day_cells if c.date().month() == 2 and c.date().year() == 2025]
        self.assertEqual(max(feb_days), 28)

        edit = StyledDateEdit()
        self.assertFalse(edit.calendarPopup())
        self.assertTrue(
            edit._cal_btn.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        )
        captured: list[QDate] = []
        edit._cal_popup.dateSelected.connect(captured.append)
        edit._cal_popup.setSelectedDate(QDate(2026, 12, 15))
        edit._cal_popup._pick_today()
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0], QDate.currentDate())
        self.assertEqual(edit.date(), QDate.currentDate())

    def test_date_field_click_opens_calendar(self) -> None:
        from PyQt6.QtCore import QPoint, Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QWidget

        from app.form_controls import StyledDateEdit

        host = QWidget()
        host.resize(400, 240)
        edit = StyledDateEdit(host)
        edit.setGeometry(20, 20, 180, 36)
        host.show()
        QTest.qWait(20)
        # Click center of field (not only icon)
        QTest.mouseClick(edit, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(60, 18))
        QTest.qWait(80)
        self.assertTrue(edit._cal_popup.isVisible())
        edit._cal_popup.hide()
        self.assertFalse(edit._cal_popup.isVisible())


if __name__ == "__main__":
    unittest.main()
