"""Startup window flashes and the home-screen path to discovered problems."""

from __future__ import annotations

import os
import time
import unittest
from unittest import mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QObject
from PyQt6.QtWidgets import QApplication, QWidget

from app.health import HealthItem
from app.main_window import MainWindow
from app.widgets import page_header
from tests.qt_support import QtTestCase


@pytest.fixture(autouse=True, scope="module")
def _disable_background_health_checks():
    """Keep the delayed startup health check from running after a test restores its patch."""
    patcher = mock.patch.object(MainWindow, "_start_health_check", lambda self: None)
    patcher.start()
    try:
        yield
    finally:
        app = QApplication.instance()
        deadline = time.perf_counter() + 0.5
        while time.perf_counter() < deadline:
            if app is not None:
                app.processEvents()
            time.sleep(0.02)
        if app is not None:
            for widget in app.allWidgets():
                if type(widget).__name__ != "MainWindow":
                    continue
                health = getattr(widget, "_health_thread", None)
                if health is not None and health.isRunning():
                    health.quit()
                    health.wait(15000)
        patcher.stop()


class _WindowWatch(QObject):
    def __init__(self) -> None:
        super().__init__()
        self.shown: list[tuple[str, str]] = []

    def eventFilter(self, obj, event):  # noqa: N802
        if (
            event.type() == QEvent.Type.Show
            and isinstance(obj, QWidget)
            and obj.isWindow()
        ):
            self.shown.append((type(obj).__name__, obj.objectName()))
        return False


class StartupWindowTests(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_page_header_subtitle_stays_inside_its_header(self) -> None:
        watch = _WindowWatch()
        self.app.installEventFilter(watch)
        try:
            header = page_header("제목", "부제")
            self.app.processEvents()
            self.assertIs(header.subtitle_label.parent(), header)
            self.assertFalse(header.subtitle_label.isWindow())
            self.assertNotIn(("QLabel", "pageSubtitle"), watch.shown)
        finally:
            self.app.removeEventFilter(watch)

    def test_main_window_startup_shows_no_subtitle_window(self) -> None:
        watch = _WindowWatch()
        self.app.installEventFilter(watch)
        try:
            with mock.patch.object(MainWindow, "_start_health_check", lambda self: None):
                win = MainWindow()
                win._start_health_check = lambda: None
                thread = win._startup_hold_worker_thread
                if thread is not None:
                    thread.join(10)
                if win._startup_hold_pending:
                    win._poll_startup_hold()
                win.show()
                self.app.processEvents()
                self.assertFalse(any(name == "pageSubtitle" for _kind, name in watch.shown))
                # The startup health check is scheduled 200 ms after construction.
                # Let that timer run while the health check is still disabled.
                deadline = __import__("time").perf_counter() + 0.4
                while __import__("time").perf_counter() < deadline:
                    self.app.processEvents()
                    __import__("time").sleep(0.02)
                win.close()
                self.app.processEvents()
                health = win._health_thread
                if health is not None:
                    health.quit()
                    health.wait(10000)
        finally:
            self.app.removeEventFilter(watch)


class HomeIssueFlowTests(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        patcher = mock.patch.object(MainWindow, "_start_health_check", lambda self: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.win = MainWindow()
        self.win._start_health_check = lambda: None
        thread = self.win._startup_hold_worker_thread
        if thread is not None:
            thread.join(10)
        if self.win._startup_hold_pending:
            self.win._poll_startup_hold()
        self.win.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        import time

        self.win._last_report = None
        # Consume the delayed startup health check before the patch is removed.
        deadline = time.perf_counter() + 0.4
        while time.perf_counter() < deadline:
            self.app.processEvents()
            time.sleep(0.02)
        self.win.close()
        self.app.processEvents()
        health = self.win._health_thread
        if health is not None:
            health.quit()
            health.wait(10000)
        self.win.deleteLater()
        self.app.processEvents()

    def _related(self) -> list[str]:
        return [
            sid
            for sid, card in self.win.issues._cards.items()
            if getattr(card, "_related", False)
        ]

    def _checked(self) -> list[str]:
        return [
            sid
            for sid, card in self.win.issues._cards.items()
            if card._mark.text() == "✓"
        ]

    def test_button_visibility_follows_home_state(self) -> None:
        cases = {
            "Healthy": ([HealthItem("Windows VPN 연결 장치", "ok", "정상")], False),
            "Unhealthy": ([HealthItem("Windows VPN 연결 장치", "fail", "누락")], True),
            "Warning": ([HealthItem("F5 서비스 동작", "warn", "주의")], True),
            "Unknown": ([HealthItem("VPN 어댑터", "unknown", "확인 실패")], True),
        }
        for status, (items, visible) in cases.items():
            with self.subTest(status=status):
                self.win.home.set_health(status, "", [], items)
                self.assertEqual(not self.win.home.btn_solve_found.isHidden(), visible)
                self.assertEqual(self.win.home.btn_solve_found.text(), "발견된 문제 해결하기")

    def _fill_info(self) -> None:
        self.win.user_info.user_id.setText("tester")
        self.win.user_info.vpn_domain.setText("vpn.example.com")

    def test_miniport_error_starts_automatic_check_without_selecting_a_symptom(self) -> None:
        win = self.win
        win.user_info.prepare_for_new_case()
        self._fill_info()
        win.user_info.extra_note.setText("사용자가 적은 증상")
        win.wizard._session_active = False
        win.home.set_health(
            "Unhealthy", "", [], [HealthItem("Windows VPN 연결 장치", "fail", "빠진 장치")]
        )
        with mock.patch.object(win, "_start_user_diagnosis") as start:
            win.home.btn_solve_found.click()
            self.app.processEvents()
            start.assert_called_once_with("home_findings")

        self.assertEqual(win._home_findings_checks, ("wan_miniport_hint",))
        self.assertEqual(win.user_info.user_id.text(), "tester")
        self.assertEqual(win.user_info.extra_note.text(), "사용자가 적은 증상")
        self.assertEqual(win.issues.selected_symptom_id(), "")
        self.assertEqual(self._checked(), [])
        self.assertTrue(win.issues.home_guidance.isHidden())
        self.assertEqual(self._related(), [])

    def test_f5_service_error_checks_f5_services(self) -> None:
        win = self.win
        self._fill_info()
        win.wizard._session_active = False
        win.home.set_health(
            "Unhealthy", "", [], [HealthItem("F5 서비스 동작", "fail", "서비스 중지")]
        )
        with mock.patch.object(win, "_start_user_diagnosis") as start:
            win.home.btn_solve_found.click()
            start.assert_called_once_with("home_findings")
        self.assertEqual(win._home_findings_checks, ("f5_services",))
        self.assertEqual(win.issues.selected_symptom_id(), "")

    def test_missing_basic_information_checks_after_input(self) -> None:
        win = self.win
        win.user_info.prepare_for_new_case()
        win.wizard._session_active = False
        win.home.set_health(
            "Unhealthy", "", [], [HealthItem("F5 서비스 동작", "fail", "서비스 중지")]
        )
        with mock.patch.object(win, "_start_user_diagnosis") as start:
            win.home.btn_solve_found.click()
            self.app.processEvents()
            self.assertEqual(win.wizard.current_step, win.wizard.STEP_INFO)
            start.assert_not_called()
            self.assertTrue(win._pending_home_findings)

            self._fill_info()
            win.user_info.save_btn.click()
            self.app.processEvents()
            start.assert_called_once_with("home_findings")
        self.assertEqual(win._home_findings_checks, ("f5_services",))
        self.assertFalse(win._pending_home_findings)
        self.assertEqual(win.issues.selected_symptom_id(), "")

    def test_multiple_errors_check_related_items_together(self) -> None:
        win = self.win
        self._fill_info()
        win.wizard._session_active = False
        win.home.set_health(
            "Unhealthy",
            "",
            [],
            [
                HealthItem("Windows VPN 연결 장치", "fail", "누락"),
                HealthItem("F5 서비스 동작", "fail", "서비스 중지"),
                HealthItem("OS VPN 서비스", "warn", "주의"),
            ],
        )
        with mock.patch.object(win, "_start_user_diagnosis") as start:
            win.home.btn_solve_found.click()
            self.app.processEvents()
            start.assert_called_once_with("home_findings")
        self.assertEqual(
            win._home_findings_checks,
            ("f5_services", "os_vpn_services", "wan_miniport_hint"),
        )
        self.assertEqual(win.issues.selected_symptom_id(), "")
        self.assertEqual(self._checked(), [])

    def test_running_job_is_not_replaced(self) -> None:
        win = self.win
        self._fill_info()
        win.home.set_health(
            "Unhealthy", "", [], [HealthItem("Windows VPN 연결 장치", "fail", "누락")]
        )
        with (
            mock.patch.object(win, "_is_any_job_running", return_value=True),
            mock.patch.object(win, "_start_user_diagnosis") as start,
        ):
            step = win.wizard.current_step
            win.home.btn_solve_found.click()
            start.assert_not_called()
            self.assertEqual(win.wizard.current_step, step)

    def test_active_session_keeps_selection_and_result(self) -> None:
        win = self.win
        win.user_info.user_id.setText("tester")
        win.user_info.vpn_domain.setText("vpn.example.com")
        win.wizard.mark_session_active()
        win.issues._on_select("not_running")
        win.wizard.go_resolution()
        win.user_result.append_log("기존 세션 기록")
        marker = object()
        win._last_report = marker
        win.home.set_health(
            "Unhealthy", "", [], [HealthItem("Windows VPN 연결 장치", "fail", "누락")]
        )
        with mock.patch.object(win, "_start_user_diagnosis") as start:
            win.home.btn_solve_found.click()
            self.app.processEvents()
            start.assert_not_called()

        self.assertTrue(win.wizard.has_active_session())
        self.assertEqual(win.wizard.current_step, win.wizard.STEP_FIX)
        self.assertEqual(win.issues.selected_symptom_id(), "not_running")
        self.assertIs(win._last_report, marker)
        self.assertIn("기존 세션 기록", win.user_result.console.toPlainText())
        self.assertEqual(win.user_info.user_id.text(), "tester")
        win.wizard.go_resolution()
        self.assertEqual(win.wizard.current_step, win.wizard.STEP_FIX)
        self.assertIn("기존 세션 기록", win.user_result.console.toPlainText())


if __name__ == "__main__":
    unittest.main()
