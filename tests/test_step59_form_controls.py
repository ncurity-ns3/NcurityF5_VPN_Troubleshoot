"""STEP 5-9 final: selection-field popups (not QComboBox/QDateEdit chrome)."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class TestNetworkSelect(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_placeholder_and_options(self) -> None:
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
        self.assertEqual(list(texts), list(_NETWORK_ENV_OPTIONS))
        self.assertEqual(combo.currentIndex(), -1)
        self.assertIsNone(combo.currentData())

    def test_click_opens_opaque_list_and_selects(self) -> None:
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QWidget

        from app.form_controls import StyledComboBox

        host = QWidget()
        host.resize(420, 260)
        combo = StyledComboBox(host)
        for opt in ("집 (가정용 인터넷)", "회사 (Wi-Fi / 유선)", "잘 모르겠어요"):
            combo.addItem(opt, opt)
        combo.set_placeholder("인터넷 연결 환경을 선택해 주세요")
        combo.setGeometry(20, 20, 280, 38)
        host.show()
        QTest.qWait(30)
        QTest.mouseClick(combo, Qt.MouseButton.LeftButton)
        QTest.qWait(60)
        self.assertTrue(combo._popup.isVisible())
        # Popup shell must be opaque white styled background
        self.assertTrue(combo._popup.autoFillBackground() or combo._popup.testAttribute(Qt.WidgetAttribute.WA_StyledBackground))
        # Choose first row
        QTest.mouseClick(combo._popup._rows[0], Qt.MouseButton.LeftButton)
        QTest.qWait(40)
        self.assertFalse(combo._popup.isVisible())
        self.assertEqual(combo.currentIndex(), 0)
        self.assertEqual(combo.currentData(), "집 (가정용 인터넷)")


class TestDateSelect(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_leap_year_grid_and_today(self) -> None:
        from PyQt6.QtCore import QDate

        from app.form_controls import ModernCalendarPopup, StyledDateEdit

        pop = ModernCalendarPopup()
        pop.setSelectedDate(QDate(2024, 2, 29))
        self.assertEqual(pop.selectedDate(), QDate(2024, 2, 29))
        pop._view_year = 2024
        pop._view_month = 2
        pop._refresh_days()
        days = [c.date() for c in pop._day_cells if c.date().month() == 2 and c.date().year() == 2024]
        self.assertIn(QDate(2024, 2, 29), days)
        pop._view_year = 2025
        pop._view_month = 2
        pop._refresh_days()
        feb = [c.date().day() for c in pop._day_cells if c.date().month() == 2 and c.date().year() == 2025]
        self.assertEqual(max(feb), 28)

        edit = StyledDateEdit()
        self.assertFalse(edit.calendarPopup())
        captured: list[QDate] = []
        edit._popup.dateSelected.connect(captured.append)
        edit._popup._pick_today()
        self.assertEqual(captured[0], QDate.currentDate())
        self.assertEqual(edit.date(), QDate.currentDate())

    def test_field_click_opens_calendar(self) -> None:
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QWidget

        from app.form_controls import StyledDateEdit

        host = QWidget()
        host.resize(400, 280)
        edit = StyledDateEdit(host)
        edit.setGeometry(20, 20, 180, 38)
        host.show()
        QTest.qWait(30)
        QTest.mouseClick(edit, Qt.MouseButton.LeftButton)
        QTest.qWait(60)
        self.assertTrue(edit._popup.isVisible())
        edit._popup.hide()


class TestTimeSelect(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_time_popup_confirm(self) -> None:
        from PyQt6.QtCore import QTime, Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QWidget

        from app.form_controls import StyledTimeEdit

        host = QWidget()
        host.resize(400, 320)
        edit = StyledTimeEdit(host)
        edit.setTime(QTime(9, 30))
        edit.setGeometry(20, 20, 120, 38)
        host.show()
        QTest.qWait(30)
        QTest.mouseClick(edit, Qt.MouseButton.LeftButton)
        QTest.qWait(60)
        self.assertTrue(edit._popup.isVisible())
        edit._popup._hour = 14
        edit._popup._minute = 5
        edit._popup._confirm()
        QTest.qWait(20)
        self.assertEqual(edit.time(), QTime(14, 5))
        self.assertFalse(edit._popup.isVisible())


if __name__ == "__main__":
    unittest.main()
