"""STEP 5-10/5-11: select fields, network list, datetime wheel picker."""

from __future__ import annotations

import os
import unittest

from tests.qt_support import QtTestCase

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class TestNetworkSelect(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_placeholder_and_options(self) -> None:
        from app.form_controls import StyledComboBox, StyledDateTimePicker, _FIELD_H
        from app.pages.user_info_page import UserInfoPage, _NETWORK_ENV_OPTIONS, _NETWORK_ENV_PLACEHOLDER
        from app.theme import apply_theme

        apply_theme(self.app)
        page = UserInfoPage()
        page.show()
        self.app.processEvents()
        combo = page.network_env
        self.assertIsInstance(combo, StyledComboBox)
        self.assertIsInstance(page.issue_datetime, StyledDateTimePicker)
        self.assertEqual(combo.height(), _FIELD_H)
        self.assertEqual(page.user_id.height(), _FIELD_H)
        self.assertEqual(page.vpn_domain.height(), _FIELD_H)
        self.assertEqual(page.extra_note.height(), _FIELD_H)
        self.assertEqual(page.issue_datetime.height(), _FIELD_H)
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


class TestDateTimeWheel(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_field_opens_wheel_and_confirm(self) -> None:
        from PyQt6.QtCore import QDate, QDateTime, QTime, Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QWidget

        from app.form_controls import StyledDateTimePicker, _FIELD_H

        host = QWidget()
        host.resize(480, 420)
        picker = StyledDateTimePicker(host)
        picker.setDateTime(QDateTime(QDate(2026, 12, 10), QTime(9, 30)))
        picker.setGeometry(20, 20, 300, 40)
        host.show()
        QTest.qWait(30)
        self.assertEqual(picker.height(), _FIELD_H)
        QTest.mouseClick(picker, Qt.MouseButton.LeftButton)
        QTest.qWait(80)
        self.assertTrue(picker._popup.isVisible())
        # Change hour via step, then confirm
        picker._popup.hour_col.step(1)
        picker._popup.minute_col.set_current_data(45)
        picker._popup._on_ok()
        QTest.qWait(40)
        self.assertFalse(picker._popup.isVisible())
        self.assertEqual(picker.date(), QDate(2026, 12, 10))
        self.assertEqual(picker.time().hour(), 10)
        self.assertEqual(picker.time().minute(), 45)

    def test_cancel_keeps_previous_value(self) -> None:
        from PyQt6.QtCore import QDate, QDateTime, QTime, Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QWidget

        from app.form_controls import StyledDateTimePicker

        host = QWidget()
        host.resize(480, 420)
        picker = StyledDateTimePicker(host)
        original = QDateTime(QDate(2026, 11, 1), QTime(8, 15))
        picker.setDateTime(original)
        picker.setGeometry(20, 20, 300, 40)
        host.show()
        QTest.qWait(20)
        QTest.mouseClick(picker, Qt.MouseButton.LeftButton)
        QTest.qWait(60)
        picker._popup.hour_col.step(3)
        picker._popup.cancel()
        QTest.qWait(30)
        self.assertEqual(picker.dateTime(), original)

    def test_future_time_blocked_on_confirm(self) -> None:
        from PyQt6.QtCore import QDateTime, QTime

        from app.form_controls import DateTimeWheelPopup

        pop = DateTimeWheelPopup()
        now = QDateTime.currentDateTime()
        # 23:59 today is future unless wall-clock is already past it.
        candidate = QDateTime(now.date(), QTime(23, 55))
        if candidate <= now:
            self.skipTest("already past 23:55 today")
        pop._rebuild_dates(center=now.date())
        pop.date_col.set_current_data(now.date())
        pop.hour_col.set_current_data(23)
        pop.minute_col.set_current_data(55)
        pop._on_ok()
        # Parent popup is not shown in this unit test — check hide flag + text.
        self.assertFalse(pop.hint_lbl.isHidden())
        self.assertIn("미래", pop.hint_lbl.text())
        self.assertFalse(pop._committed)

    def test_leap_day_and_year_boundary(self) -> None:
        from PyQt6.QtCore import QDate

        from app.form_controls import DateTimeWheelPopup, _format_wheel_date

        self.assertEqual(_format_wheel_date(QDate(2024, 2, 29)), "2. 29. (목)")
        self.assertTrue(_format_wheel_date(QDate(2025, 12, 31)).endswith("(수)"))
        pop = DateTimeWheelPopup()
        pop._rebuild_dates(center=QDate(2024, 2, 29))
        self.assertIn(QDate(2024, 2, 29), pop._dates)
        self.assertEqual(pop.date_col.current_data(), QDate(2024, 2, 29))

    def test_minute_step_five_and_no_weekend_colors(self) -> None:
        from PyQt6.QtCore import QDate, QDateTime, QTime

        from app.form_controls import (
            DateTimeWheelPopup,
            StyledDateTimePicker,
            _BRAND,
            _MINUTE_STEP,
            _TEXT,
            _floor_to_minute_step,
            _wheel_item_color,
        )

        self.assertEqual(_MINUTE_STEP, 5)
        self.assertEqual(_floor_to_minute_step(QTime(13, 27)), QTime(13, 25))
        self.assertEqual(_floor_to_minute_step(QTime(0, 4)), QTime(0, 0))

        pop = DateTimeWheelPopup()
        mins = [d for _t, d in pop.minute_col._items]
        self.assertEqual(mins, list(range(0, 60, 5)))
        # Non-cyclic: 55 stays at end; hour unchanged
        pop.hour_col.set_current_data(10)
        pop.minute_col.set_current_data(55)
        pop.minute_col.step(1)
        self.assertEqual(pop.minute_col.current_data(), 55)
        self.assertEqual(pop.hour_col.current_data(), 10)
        pop.hour_col.set_current_data(23)
        pop.hour_col.step(1)
        self.assertEqual(pop.hour_col.current_data(), 23)
        pop.hour_col.set_current_data(0)
        pop.hour_col.step(-1)
        self.assertEqual(pop.hour_col.current_data(), 0)

        # weekday colors removed — Sunday uses same palette as Monday
        sun = QDate(2026, 12, 13)
        mon = QDate(2026, 12, 14)
        self.assertEqual(
            _wheel_item_color(sun, selected=False, distance=0),
            _wheel_item_color(mon, selected=False, distance=0),
        )
        self.assertEqual(
            _wheel_item_color(sun, selected=False, distance=0).name().lower(),
            _TEXT.lower(),
        )
        self.assertEqual(
            _wheel_item_color(sun, selected=True, distance=0).name().lower(),
            _BRAND.lower(),
        )

        picker = StyledDateTimePicker()
        picker.setDateTime(QDateTime(QDate(2026, 12, 10), QTime(9, 33)))
        self.assertEqual(picker.time().minute(), 30)

    def test_unknown_closes_popup(self) -> None:
        from app.pages.user_info_page import UserInfoPage
        from app.theme import apply_theme

        apply_theme(self.app)
        page = UserInfoPage()
        page.show()
        self.app.processEvents()
        page.issue_datetime._toggle_popup()
        self.app.processEvents()
        self.assertTrue(page.issue_datetime._popup.isVisible())
        page.unknown_time_chk.setChecked(True)
        self.app.processEvents()
        self.assertFalse(page.issue_datetime.isEnabled())
        self.assertFalse(page.issue_datetime._popup.isVisible())
        page.unknown_time_chk.setChecked(False)
        self.assertTrue(page.issue_datetime.isEnabled())


if __name__ == "__main__":
    unittest.main()
