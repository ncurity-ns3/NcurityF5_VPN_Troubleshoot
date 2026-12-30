"""STEP 5-12: result-page navigation must not crash (issue_hub → issues)."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from tests.qt_support import QtTestCase

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _minimal_report(symptom_id: str = "slow"):
    from app.diagnose import CheckResult, DiagnosisReport
    from app.user_symptoms import get_symptom

    sym = get_symptom(symptom_id)
    title = sym.title if sym else symptom_id
    return DiagnosisReport(
        symptom_id=symptom_id,
        symptom_title=title,
        results=[
            CheckResult(
                id="demo_ok",
                user_label="데모 검사",
                status="ok",
                user_detail="정상",
            )
        ],
        started_at="2026-12-15 12:00:00",
        finished_at="2026-12-15 12:00:05",
    )


class TestResultNavigation(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _make_window_at_result(self, symptom_id: str = "slow"):
        from PyQt6.QtTest import QTest

        from app.diag_context import set_internal_target, set_vpn_link_answer
        from app.main_window import MainWindow
        from app.user_info import (
            UserCaseInfo,
            clear_session_case_confirmed,
            clear_user_info_cache,
            mark_session_case_confirmed,
            save_user_info,
        )
        from tests.support_paths import isolated_f5_paths

        self._iso_cm = isolated_f5_paths()
        self._iso_cm.__enter__()
        self.addCleanup(lambda: self._iso_cm.__exit__(None, None, None))

        clear_user_info_cache()
        clear_session_case_confirmed()
        save_user_info(
            UserCaseInfo(
                user_id="nav.user",
                vpn_domain="vpn.example.com",
                issue_time="2026-12-15 12:00",
            )
        )
        mark_session_case_confirmed()

        with patch.object(MainWindow, "_start_health_check", lambda self: None):
            win = MainWindow()
        win.show()
        QTest.qWait(30)

        # Keep case info in the live form (save_user_info alone does not fill widgets).
        win.user_info.user_id.setText("nav.user")
        win.user_info.vpn_domain.setText("vpn.example.com")

        win._last_symptom_id = symptom_id
        win._last_report = _minimal_report(symptom_id)
        win.issues._on_select(symptom_id)
        if win.issues._needs_precheck(symptom_id):
            if hasattr(win.issues, "radio_link_yes"):
                win.issues.radio_link_yes.setChecked(True)
            if hasattr(win.issues, "target_edit"):
                win.issues.target_edit.setText("intranet.example.com")
            set_vpn_link_answer("connected")
            set_internal_target("intranet.example.com")

        win.user_result.show_report(win._last_report)
        win.wizard.go_resolution()
        win.stack.setCurrentIndex(win._stack_index("issues"))
        QTest.qWait(40)
        return win

    def test_choose_other_symptom_via_button(self) -> None:
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest

        win = self._make_window_at_result("slow")
        self.assertTrue(hasattr(win, "issues"))
        self.assertFalse(hasattr(win, "issue_hub"))

        user_id_before = win.user_info.user_id.text()
        QTest.mouseClick(win.user_result.btn_choose_other, Qt.MouseButton.LeftButton)
        QTest.qWait(50)

        self.assertEqual(win.wizard.current_step, win.wizard.STEP_SYMPTOM)
        self.assertEqual(win.issues.stack.currentIndex(), 0)
        self.assertEqual(win.issues.selected_symptom_id(), "")
        self.assertEqual(win.user_info.user_id.text(), user_id_before)
        win.issues._on_select("auth_fail")
        self.assertEqual(win.issues.selected_symptom_id(), "auth_fail")

    def test_edit_inputs_opens_precheck(self) -> None:
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest

        win = self._make_window_at_result("no_internal")
        self.assertTrue(win.user_result.btn_edit_inputs.isVisible())

        QTest.mouseClick(win.user_result.btn_edit_inputs, Qt.MouseButton.LeftButton)
        QTest.qWait(50)

        self.assertEqual(win.wizard.current_step, win.wizard.STEP_SYMPTOM)
        self.assertEqual(win.issues.stack.currentIndex(), 1)
        self.assertEqual(win.issues.selected_symptom_id(), "no_internal")
        self.assertTrue(win.user_result._result_stale)
        self.assertEqual(win.issues.target_edit.text(), "intranet.example.com")

    def test_recheck_calls_diagnosis_with_same_symptom(self) -> None:
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest

        win = self._make_window_at_result("slow")
        calls: list[str] = []

        def fake_start(
            symptom_id: str,
            *,
            preserve_console: bool = False,
            from_pending_recheck: bool = False,
        ) -> None:
            calls.append(symptom_id)

        with patch.object(win, "_start_user_diagnosis", side_effect=fake_start):
            QTest.mouseClick(win.user_result.btn_recheck_nav, Qt.MouseButton.LeftButton)
            QTest.qWait(40)

        self.assertEqual(calls, ["slow"])

    def test_other_then_edit_then_recheck_repeat(self) -> None:
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest

        win = self._make_window_at_result("slow")
        recheck_calls: list[str] = []

        def fake_start(
            symptom_id: str,
            *,
            preserve_console: bool = False,
            from_pending_recheck: bool = False,
        ) -> None:
            recheck_calls.append(symptom_id)

        QTest.mouseClick(win.user_result.btn_choose_other, Qt.MouseButton.LeftButton)
        QTest.qWait(40)
        self.assertEqual(win.issues.stack.currentIndex(), 0)

        win.issues._on_select("no_internal")
        win._last_symptom_id = "no_internal"
        win._last_report = _minimal_report("no_internal")
        win.user_result.show_report(win._last_report)
        win.wizard.go_resolution()
        QTest.qWait(30)

        QTest.mouseClick(win.user_result.btn_edit_inputs, Qt.MouseButton.LeftButton)
        QTest.qWait(40)
        self.assertEqual(win.issues.stack.currentIndex(), 1)
        self.assertEqual(win.issues.selected_symptom_id(), "no_internal")

        win.user_result.show_report(win._last_report)
        win.wizard.go_resolution()
        with patch.object(win, "_start_user_diagnosis", side_effect=fake_start):
            QTest.mouseClick(win.user_result.btn_recheck_nav, Qt.MouseButton.LeftButton)
            QTest.qWait(40)
        self.assertEqual(recheck_calls, ["no_internal"])

        win.user_result.show_report(win._last_report)
        win.wizard.go_resolution()
        QTest.mouseClick(win.user_result.btn_choose_other, Qt.MouseButton.LeftButton)
        QTest.qWait(40)
        win.issues._on_select("auth_fail")
        self.assertEqual(win.issues.selected_symptom_id(), "auth_fail")
        self.assertEqual(win.user_info.user_id.text(), "nav.user")


if __name__ == "__main__":
    unittest.main()
