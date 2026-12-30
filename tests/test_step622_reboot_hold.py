"""STEP 6-2-1 review — reboot hold, post-check validity, and hint filtering."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app.diagnose import CheckResult, DiagnosisReport
from app.judgment import execution_allowed, visible_check_hint
from app.reboot_hold import (
    boot_is_later,
    execution_block_reason,
    load_reboot_hold,
    save_reboot_hold,
)
from tests.qt_support import QtTestCase


def _boot(minutes: int = 0) -> datetime:
    return datetime(2026, 12, 16, 1, 0, tzinfo=timezone.utc) + timedelta(minutes=minutes)


class TestRebootHoldPersistence(unittest.TestCase):
    def test_same_boot_keeps_hold_across_restart(self) -> None:
        boot = _boot()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            save_reboot_hold({"reinstall_edge_client", "launch_installer"}, root, boot_time=boot)
            again = load_reboot_hold(root, current_boot=boot)
        self.assertEqual(again.actions, {"reinstall_edge_client", "launch_installer"})
        self.assertTrue(again.storage_ok)

    def test_later_boot_clears_hold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            save_reboot_hold({"reinstall_edge_client"}, root, boot_time=_boot())
            cleared = load_reboot_hold(root, current_boot=_boot(30))
            self.assertEqual(cleared.actions, set())
            self.assertTrue(cleared.storage_ok)
            self.assertFalse((root / "reboot_hold.json").exists())

    def test_boot_query_failure_does_not_clear(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            save_reboot_hold({"repair_wan_miniport"}, root, boot_time=_boot())
            kept = load_reboot_hold(root, current_boot=None)
        self.assertEqual(kept.actions, {"repair_wan_miniport"})
        self.assertIn("부팅 시각", kept.notice)
        self.assertFalse(boot_is_later(_boot(), None))
        self.assertFalse(boot_is_later(None, _boot()))

    def test_unknown_saved_boot_is_not_cleared_by_a_later_reading(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            save_reboot_hold({"reinstall_edge_client"}, root, boot_time=None)
            kept = load_reboot_hold(root, current_boot=_boot(60))
        self.assertEqual(kept.actions, {"reinstall_edge_client"})
        self.assertIn("기준 부팅 시각", kept.notice)


class TestDiagnosisDoesNotClearHold(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _window(self):
        from app.main_window import MainWindow

        with mock.patch.object(MainWindow, "_start_health_check", lambda self: None):
            return MainWindow()

    def _close(self, win) -> None:
        win._pending_recheck_symptom = ""
        win._thread = None
        win._worker = None
        win._diag_thread = None
        win._close_after_job = False
        win.close()

    def test_manual_rediagnosis_keeps_hold(self) -> None:
        win = self._window()
        try:
            win._reboot_hold = {"reinstall_edge_client"}
            win._last_symptom_id = "not_running"
            win._prepare_diagnosis_session("not_running", from_pending_recheck=False)
            self.assertEqual(win._reboot_hold, {"reinstall_edge_client"})
            self.assertFalse(win._post_check_completed)
        finally:
            self._close(win)

    def test_other_symptom_keeps_hold(self) -> None:
        win = self._window()
        try:
            win._reboot_hold = {"launch_installer"}
            win._last_symptom_id = "not_running"
            win._prepare_diagnosis_session("login_page_fail", from_pending_recheck=False)
            self.assertEqual(win._reboot_hold, {"launch_installer"})
        finally:
            self._close(win)

    def test_restart_reloads_hold_for_the_same_boot(self) -> None:
        from app.main_window import MainWindow

        boot = _boot()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            save_reboot_hold({"reinstall_edge_client"}, root, boot_time=boot)
            with (
                mock.patch("app.reboot_hold.hold_files", return_value=[root / "reboot_hold.json"]),
                mock.patch("app.reboot_hold.query_windows_boot_time", return_value=boot),
                mock.patch.object(MainWindow, "_start_health_check", lambda self: None),
            ):
                win = MainWindow()
                thread = win._startup_hold_worker_thread
                if thread is not None:
                    thread.join(10)
                win._poll_startup_hold()
            try:
                self.assertIn("reinstall_edge_client", win._reboot_hold)
                self.assertEqual(win._recovery_phase, "reboot_pending")
            finally:
                self._close(win)


class TestPostRecoveryValidity(QtTestCase):
    def test_independent_action_stays_allowed_during_reboot_wait(self) -> None:
        dns = DiagnosisReport(
            symptom_id="login_page_fail",
            symptom_title="login",
            results=[CheckResult("dns_vpn", "이름 조회", "suspect", "실패")],
        )
        install = DiagnosisReport(
            symptom_id="install_update_fail",
            symptom_title="설치",
            results=[
                CheckResult(
                    "install_presence",
                    "설치",
                    "pc_issue",
                    "미설치",
                    facts={"install_state": "absent"},
                )
            ],
        )
        hold = {"reinstall_edge_client", "launch_installer"}
        self.assertEqual(
            execution_block_reason(
                diagnosis_current=False,
                phase="reboot_pending",
                action_id="flush_dns",
                reboot_hold=hold,
            ),
            "",
        )
        self.assertTrue(execution_allowed(dns, "flush_dns", reboot_hold=hold)[0])
        self.assertTrue(execution_allowed(install, "launch_installer")[0])
        self.assertFalse(execution_allowed(install, "launch_installer", reboot_hold=hold)[0])

    def test_pre_recovery_result_does_not_authorize_followup(self) -> None:
        reason = execution_block_reason(
            diagnosis_current=False,
            phase="post_check_pending",
            action_id="flush_dns",
            reboot_hold=set(),
        )
        self.assertIn("복구 후 점검", reason)

    def test_support_notes_skip_comparison_without_post_check(self) -> None:
        from PyQt6.QtWidgets import QApplication

        from app.main_window import MainWindow

        QApplication.instance() or QApplication([])
        with mock.patch.object(MainWindow, "_start_health_check", lambda self: None):
            win = MainWindow()
        try:
            before = DiagnosisReport(
                symptom_id="not_running",
                symptom_title="실행",
                results=[CheckResult("f5_services", "서비스", "pc_issue", "중지")],
            )
            win._report_before_recovery = before
            win._last_report = before
            win._recovery_phase = "command_done"
            win._diagnosis_current = False
            win._post_check_completed = False
            text = "\n".join(win._recovery_note_lines())
            self.assertIn("복구 명령 완료", text)
            self.assertIn("사후 재진단을 완료하지 않아", text)
            self.assertNotIn("비교 ", text)
            self.assertIn("현재 시스템 상태가 아닙니다", text)
        finally:
            win._pending_recheck_symptom = ""
            win._thread = None
            win._worker = None
            win._diag_thread = None
            win.close()

    def test_cancelled_post_check_is_not_a_completed_comparison(self) -> None:
        from PyQt6.QtWidgets import QApplication

        from app.main_window import MainWindow

        QApplication.instance() or QApplication([])
        with mock.patch.object(MainWindow, "_start_health_check", lambda self: None):
            win = MainWindow()
        try:
            before = DiagnosisReport(
                symptom_id="not_running",
                symptom_title="실행",
                results=[CheckResult("f5_services", "서비스", "pc_issue", "중지")],
            )
            after = DiagnosisReport(
                symptom_id="not_running",
                symptom_title="실행",
                results=[CheckResult("f5_services", "서비스", "pc_issue", "중지")],
                cancelled=True,
            )
            win._report_before_recovery = before
            win._last_report = after
            win._recovery_phase = "post_check_cancelled"
            win._diagnosis_current = False
            win._post_check_completed = False
            text = "\n".join(win._recovery_note_lines())
            self.assertIn("사후 재진단 중지", text)
            self.assertIn("사후 재진단을 완료하지 않아", text)
            self.assertNotIn("비교 ", text)
            reason = execution_block_reason(
                diagnosis_current=False,
                phase="post_check_cancelled",
                action_id="restart_f5_services",
                reboot_hold=set(),
            )
            self.assertIn("중지", reason)
        finally:
            win._pending_recheck_symptom = ""
            win._thread = None
            win._worker = None
            win._diag_thread = None
            win.close()


class TestHintDoesNotRecommendBlockedRecovery(unittest.TestCase):
    def test_hint_without_fix_action_is_hidden_when_reinstall_is_not_allowed(self) -> None:
        result = CheckResult(
            "install_presence",
            "설치",
            "unknown",
            "설치 여부를 확인하지 못했습니다.",
            fix_hint="필요 시 재설치를 검토하세요.",
            facts={"install_state": "unknown"},
        )
        self.assertEqual(visible_check_hint(result, set()), "")
        self.assertEqual(result.fix_action, "")

    def test_unknown_install_check_does_not_suggest_reinstall(self) -> None:
        edge = mock.Mock()
        edge.status = "unclassified"
        edge.reason = "no match"
        edge.version = ""
        edge.path = ""
        edge.name = "BIG-IP Edge Client"
        with mock.patch("app.diagnose._get_components", return_value=[edge]):
            from app.diagnose import check_install_presence

            result = check_install_presence()
        self.assertEqual(result.facts.get("install_state"), "unknown")
        self.assertNotIn("재설치", result.fix_hint)
        self.assertEqual(result.fix_action, "")
