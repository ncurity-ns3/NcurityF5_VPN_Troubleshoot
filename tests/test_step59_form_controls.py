"""STEP 5-10: 40px select fields, split time, calendar weekend colors."""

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
        from app.form_controls import StyledComboBox, _FIELD_H
        from app.pages.user_info_page import UserInfoPage, _NETWORK_ENV_OPTIONS, _NETWORK_ENV_PLACEHOLDER
        from app.theme import apply_theme

        apply_theme(self.app)
        page = UserInfoPage()
        page.show()
        self.app.processEvents()
        combo = page.network_env
        self.assertIsInstance(combo, StyledComboBox)
        self.assertEqual(combo.height(), _FIELD_H)
        self.assertEqual(page.user_id.height(), _FIELD_H)
        self.assertEqual(page.vpn_domain.height(), _FIELD_H)
        self.assertEqual(page.extra_note.height(), _FIELD_H)
        self.assertEqual(page.issue_date.height(), _FIELD_H)
        self.assertEqual(page.error_text.height(), 80)
        texts = [combo.itemText(i) for i in range(combo.count())]
        self.assertEqual(list(texts), list(_NETWORK_ENV_OPTIONS))
        self.assertEqual(combo.placeholderText(), _NETWORK_ENV_PLACEHOLDER)
        self.assertEqual(combo.currentIndex(), -1)

    def test_list_rows_have_no_checkmark(self) -> None:
        from PyQt6.QtWidgets import QLabel

        from app.form_controls import StyledComboBox, _HOVER, _BRAND

        combo = StyledComboBox()
        for opt in ("집 (가정용 인터넷)", "회사 (Wi-Fi / 유선)"):
            combo.addItem(opt, opt)
        combo.setCurrentIndex(0)
        combo._popup.set_items(combo._entries, combo.currentData())
        row = combo._popup._rows[0]
        self.assertEqual(row.text(), "집 (가정용 인터넷)")
        self.assertEqual(row.findChildren(QLabel), [])
        self.assertIn(_HOVER, row.styleSheet())
        self.assertIn(_BRAND, row.styleSheet())
        self.assertNotIn("✓", row.text())

    def test_click_opens_list_and_selects(self) -> None:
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
        combo.setGeometry(20, 20, 280, 40)
        host.show()
        QTest.qWait(30)
        QTest.mouseClick(combo, Qt.MouseButton.LeftButton)
        QTest.qWait(60)
        self.assertTrue(combo._popup.isVisible())
        QTest.mouseClick(combo._popup._rows[0], Qt.MouseButton.LeftButton)
        QTest.qWait(40)
        self.assertFalse(combo._popup.isVisible())
        self.assertEqual(combo.currentData(), "집 (가정용 인터넷)")


class TestDateSelect(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_weekend_colors_and_today(self) -> None:
        from PyQt6.QtCore import QDate

        from app.form_controls import ModernCalendarPopup, StyledDateEdit, _SAT, _SUN

        pop = ModernCalendarPopup()
        # 2026-12-13 = Sunday
        pop.setSelectedDate(QDate(2026, 12, 14))
        pop._view_year = 2026
        pop._view_month = 12
        pop._refresh_days()
        sun = next(c for c in pop._day_cells if c.date() == QDate(2026, 12, 13))
        sat = next(c for c in pop._day_cells if c.date() == QDate(2026, 12, 12))
        self.assertIn(_SUN, sun.styleSheet())
        self.assertIn(_SAT, sat.styleSheet())
        # selected overrides weekend color with white text
        sel = next(c for c in pop._day_cells if c.date() == QDate(2026, 12, 14))
        self.assertIn("#FFFFFF", sel.styleSheet())

        edit = StyledDateEdit()
        edit._popup._pick_today()
        self.assertEqual(edit.date(), QDate.currentDate())

    def test_field_click_opens_calendar(self) -> None:
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QWidget

        from app.form_controls import StyledDateEdit

        host = QWidget()
        host.resize(400, 280)
        edit = StyledDateEdit(host)
        edit.setGeometry(20, 20, 180, 40)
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

    def test_hour_minute_selectors(self) -> None:
        from PyQt6.QtCore import QTime, Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QWidget

        from app.form_controls import StyledTimeEdit, _FIELD_H

        host = QWidget()
        host.resize(400, 320)
        edit = StyledTimeEdit(host)
        edit.setTime(QTime(9, 30))
        edit.setGeometry(20, 20, 180, 40)
        host.show()
        QTest.qWait(30)
        self.assertEqual(edit.height(), _FIELD_H)
        self.assertEqual(edit.hour_select.count(), 24)
        self.assertEqual(edit.minute_select.count(), 60)
        QTest.mouseClick(edit.hour_select, Qt.MouseButton.LeftButton)
        QTest.qWait(40)
        self.assertTrue(edit.hour_select._popup.isVisible())
        # pick 23
        QTest.mouseClick(edit.hour_select._popup._rows[23], Qt.MouseButton.LeftButton)
        QTest.qWait(40)
        self.assertEqual(edit.time().hour(), 23)
        edit.minute_select.setCurrentIndex(59)
        self.assertEqual(edit.time(), QTime(23, 59))
        edit.setEnabled(False)
        self.assertFalse(edit.hour_select.isEnabled())
        self.assertFalse(edit.minute_select.isEnabled())


if __name__ == "__main__":
    unittest.main()
