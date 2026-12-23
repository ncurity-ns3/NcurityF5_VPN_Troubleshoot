"""STEP 6-2-1 — structured state, incomplete diagnosis, and recovery gates."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.diagnose import CheckResult, DiagnosisReport, save_diagnosis_report
from app.judgment import (
    compare_reports,
    execution_allowed,
    judge,
    reboot_blocked_actions,
    screen_kind,
)
from app.pages.user_result import compute_recommended_actions
from app.user_symptoms import RECOVERY_ACTIONS
from tests.qt_support import QtTestCase


def _report(symptom: str, *results: CheckResult, cancelled: bool = False) -> DiagnosisReport:
    return DiagnosisReport(
        symptom_id=symptom,
        symptom_title=symptom,
        results=list(results),
        cancelled=cancelled,
    )


def _ids(report: DiagnosisReport) -> list[str]:
    return [item.action_id for item in judge(report).advice]


class TestInstallAndServiceFacts(unittest.TestCase):
    def test_unknown_install_plus_component_gap_does_not_reinstall(self) -> None:
        report = _report(
            "install_update_fail",
            CheckResult(
                "install_presence",
                "설치",
                "unknown",
                "설치 상태를 확인하지 못했습니다.",
                facts={"install_state": "unknown"},
            ),
            CheckResult(
                "component_files",
                "구성 요소",
                "pc_issue",
                "구성 요소 누락",
                fix_action="reinstall_edge_client",
                fix_hint="삭제 후 재설치를 권장합니다.",
                facts={"component_gap": "missing"},
            ),
        )
        self.assertNotIn("reinstall_edge_client", _ids(report))
        self.assertNotIn("launch_installer", _ids(report))
        self.assertNotIn("삭제 후 재설치", report.recommended_fix())

    def test_unchecked_install_plus_adapter_does_not_reinstall(self) -> None:
        report = _report(
            "stuck_initializing",
            CheckResult(
                "vpn_adapter",
                "VPN 어댑터",
                "pc_issue",
                "어댑터 없음",
                fix_action="reinstall_edge_client",
                facts={"adapter_state": "missing"},
            ),
        )
        ids = _ids(report)
        self.assertNotIn("reinstall_edge_client", ids)
        self.assertNotIn("repair_wan_miniport", ids)

    def test_installed_plus_adapter_gap_reinstalls_without_wan_repair(self) -> None:
        report = _report(
            "stuck_initializing",
            CheckResult(
                "install_presence",
                "설치",
                "ok",
                "설치됨",
                facts={"install_state": "installed"},
            ),
            CheckResult(
                "vpn_adapter",
                "VPN 어댑터",
                "pc_issue",
                "어댑터 없음",
                fix_action="reinstall_edge_client",
                facts={"adapter_state": "missing"},
            ),
        )
        ids = _ids(report)
        self.assertEqual(ids, ["reinstall_edge_client"])

    def test_partial_state_alone_does_not_reinstall(self) -> None:
        report = _report(
            "install_update_fail",
            CheckResult(
                "install_presence",
                "설치",
                "suspect",
                "등록 정보가 없습니다.",
                fix_action="reinstall_edge_client",
                facts={"install_state": "partial"},
            ),
        )
        self.assertEqual(_ids(report), [])

    def test_missing_service_is_not_restarted(self) -> None:
        report = _report(
            "not_running",
            CheckResult(
                "f5_services",
                "F5 서비스",
                "pc_issue",
                "Component Installer 미설치",
                fix_action="restart_f5_services",
                facts={"service_presence": "missing", "start_type": "unknown", "runtime": "unknown"},
            ),
        )
        self.assertEqual(_ids(report), [])

    def test_manual_stopped_service_is_not_restarted(self) -> None:
        report = _report(
            "not_running",
            CheckResult(
                "f5_services",
                "F5 서비스",
                "suspect",
                "중지",
                fix_action="restart_f5_services",
                facts={"service_presence": "installed", "start_type": "manual", "runtime": "stopped"},
            ),
        )
        self.assertEqual(_ids(report), [])

    def test_sectigo_without_file_evidence_is_not_confirmed(self) -> None:
        report = _report(
            "install_update_fail",
            CheckResult(
                "cert_sectigo_chain",
                "인증서",
                "pc_issue",
                "인증서 없음",
                fix_action="install_root_certs",
            ),
        )
        case = judge(report)
        self.assertFalse(case.cause_confirmed)
        self.assertEqual(_ids(report), [])

    def test_sectigo_file_evidence_is_confirmed_and_precedes_install(self) -> None:
        report = _report(
            "install_update_fail",
            CheckResult(
                "install_presence",
                "설치",
                "pc_issue",
                "미설치",
                fix_action="launch_installer",
                facts={"install_state": "absent"},
            ),
            CheckResult(
                "cert_sectigo_chain",
                "인증서",
                "pc_issue",
                "서명 오류",
                fix_action="install_root_certs",
                facts={"cert_defect": "signing_error", "evidence_target": "setup.msi"},
            ),
        )
        case = judge(report)
        self.assertTrue(case.cause_confirmed)
        self.assertEqual([a.action_id for a in case.advice], ["install_root_certs"])
        self.assertTrue(any(aid == "launch_installer" for aid, _why in case.suppressed))

    def test_service_restart_does_not_hide_independent_reinstall(self) -> None:
        report = _report(
            "not_running",
            CheckResult(
                "install_presence",
                "설치",
                "ok",
                "설치됨",
                facts={"install_state": "installed"},
            ),
            CheckResult(
                "client_binary",
                "실행 파일",
                "pc_issue",
                "실행 파일 없음",
                fix_action="reinstall_edge_client",
                facts={"binary_gap": "missing"},
            ),
            CheckResult(
                "f5_services",
                "F5 서비스",
                "pc_issue",
                "중지",
                fix_action="restart_f5_services",
                facts={"service_presence": "installed", "start_type": "auto", "runtime": "stopped"},
            ),
        )
        self.assertEqual(_ids(report), ["restart_f5_services", "reinstall_edge_client"])


class TestSkipAndCancel(unittest.TestCase):
    def test_dns_failure_followup_skip_is_not_missing_input(self) -> None:
        report = _report(
            "login_page_fail",
            CheckResult("vpn_fqdn_config", "VPN 주소", "ok", "vpn.example.com"),
            CheckResult("dns_vpn", "이름 조회", "suspect", "조회 실패"),
            CheckResult(
                "tcp_vpn",
                "TCP",
                "skip",
                "선행 검사 때문에 생략",
                facts={"skip_reason": "predecessor", "because": "dns_vpn"},
            ),
            CheckResult(
                "tls_vpn",
                "TLS",
                "skip",
                "선행 검사 때문에 생략",
                facts={"skip_reason": "predecessor", "because": "dns_vpn"},
            ),
        )
        case = judge(report)
        self.assertFalse(case.needs_input)
        self.assertTrue(case.incomplete)
        self.assertEqual(screen_kind(report), "A")
        self.assertEqual(_ids(report), ["flush_dns"])

    def test_optional_skip_is_not_missing_input(self) -> None:
        report = _report(
            "slow",
            CheckResult("dns_vpn", "DNS", "ok", "정상"),
            CheckResult(
                "internal_target_user",
                "업무 시스템",
                "skip",
                "주소를 입력하지 않았습니다.",
                facts={"skip_reason": "optional"},
            ),
        )
        case = judge(report)
        self.assertFalse(case.needs_input)
        self.assertTrue(case.incomplete)
        self.assertEqual(screen_kind(report), "S")
        self.assertEqual(compute_recommended_actions(report), [])

    def test_environment_skip_is_not_clear(self) -> None:
        report = _report(
            "login_page_fail",
            CheckResult(
                "tcp_vpn",
                "TCP",
                "skip",
                "환경상 실행하지 못했습니다.",
                facts={"skip_reason": "environment"},
            ),
        )
        self.assertEqual(screen_kind(report), "S")
        self.assertEqual(_ids(report), [])

    def test_cancel_before_checks_is_not_clear(self) -> None:
        report = _report("full_scan", cancelled=True)
        self.assertEqual(screen_kind(report), "X")
        self.assertEqual(_ids(report), [])
        self.assertIn("중지", report.recommended_fix())

    def test_cancel_mid_run_does_not_advise(self) -> None:
        report = _report(
            "not_running",
            CheckResult(
                "f5_services",
                "F5 서비스",
                "pc_issue",
                "중지",
                fix_action="restart_f5_services",
                facts={"service_presence": "installed", "start_type": "auto", "runtime": "stopped"},
            ),
            cancelled=True,
        )
        self.assertEqual(screen_kind(report), "X")
        self.assertEqual(compute_recommended_actions(report), [])


class TestCompareAndExecution(unittest.TestCase):
    def test_unknown_to_info_is_not_resolved(self) -> None:
        before = _report("stuck_initializing", CheckResult("wan_miniport_hint", "WAN", "unknown", "조회 실패"))
        after = _report("stuck_initializing", CheckResult("wan_miniport_hint", "WAN", "info", "참고"))
        rows = compare_reports(before, after)
        self.assertEqual(rows[0]["change"], "inconclusive")

    def test_stale_or_unadvised_action_is_refused(self) -> None:
        report = _report(
            "login_page_fail",
            CheckResult("dns_vpn", "이름 조회", "suspect", "실패"),
        )
        ok, _why = execution_allowed(report, "flush_dns")
        self.assertTrue(ok)
        stale_ok, stale_why = execution_allowed(report, "flush_dns", stale=True)
        self.assertFalse(stale_ok)
        self.assertIn("점검 정보가 바뀌었어요", stale_why)
        direct_ok, direct_why = execution_allowed(report, "reinstall_edge_client")
        self.assertFalse(direct_ok)
        self.assertIn("이 작업을 진행할 수 없어요", direct_why)

    def test_reboot_hold_blocks_followups_not_independent_dns(self) -> None:
        held = reboot_blocked_actions("netsh_reset")
        self.assertIn("reinstall_edge_client", held)
        self.assertNotIn("flush_dns", held)
        install = _report(
            "install_update_fail",
            CheckResult(
                "install_presence",
                "설치",
                "pc_issue",
                "미설치",
                fix_action="launch_installer",
                facts={"install_state": "absent"},
            ),
        )
        dns = _report(
            "login_page_fail",
            CheckResult("dns_vpn", "이름 조회", "suspect", "실패"),
        )
        self.assertTrue(execution_allowed(install, "launch_installer")[0])
        self.assertFalse(execution_allowed(install, "launch_installer", reboot_hold=held)[0])
        self.assertTrue(execution_allowed(dns, "flush_dns", reboot_hold=held)[0])

    def test_cancelled_report_refuses_recovery(self) -> None:
        report = _report(
            "not_running",
            CheckResult(
                "f5_services",
                "F5",
                "pc_issue",
                "중지",
                facts={"service_presence": "installed", "start_type": "auto", "runtime": "stopped"},
            ),
            cancelled=True,
        )
        ok, why = execution_allowed(report, "restart_f5_services")
        self.assertFalse(ok)
        self.assertIn("중지", why)

    def test_support_report_matches_advice_and_history(self) -> None:
        report = _report(
            "install_update_fail",
            CheckResult(
                "install_presence",
                "설치",
                "pc_issue",
                "미설치",
                fix_action="launch_installer",
                facts={"install_state": "absent"},
            ),
            CheckResult(
                "component_files",
                "구성 요소",
                "pc_issue",
                "누락",
                fix_action="reinstall_edge_client",
                fix_hint="삭제 후 재설치를 권장합니다.",
                facts={"component_gap": "missing"},
            ),
        )
        report.recovery_notes = ["변경 전 취소", "실행한 복구: flush_dns"]
        advice = report.recommended_fix()
        self.assertIn("설치 파일", advice)
        self.assertNotIn("삭제 후 재설치", advice)
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch("app.collect_session.is_session_active", return_value=False),
                mock.patch("app.paths.diagnosis_results_dir", return_value=Path(tmp)),
            ):
                path = save_diagnosis_report(report)
            text = path.read_text(encoding="utf-8-sig")
        self.assertIn("Advice:", text)
        self.assertIn(advice, text)
        self.assertIn("reinstall_edge_client", text)
        self.assertNotIn("삭제 후 재설치를 권장합니다.", text)
        self.assertIn("변경 전 취소", text)
        self.assertIn("실행한 복구: flush_dns", text)

    def test_full_scan_clear_has_no_recovery(self) -> None:
        report = _report(
            "full_scan",
            CheckResult("install_presence", "설치", "ok", "설치됨", facts={"install_state": "installed"}),
            CheckResult("dns_vpn", "DNS", "ok", "정상"),
            CheckResult("f5_services", "서비스", "ok", "실행"),
        )
        self.assertEqual(screen_kind(report), "N")
        self.assertEqual(compute_recommended_actions(report), [])


class TestRecoveryWindowGates(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _close(self, win) -> None:
        win._pending_recheck_symptom = ""
        win._thread = None
        win._worker = None
        win._diag_thread = None
        win._close_after_job = False
        win.close()

    def _window(self):
        from app.main_window import MainWindow

        with mock.patch.object(MainWindow, "_start_health_check", lambda self: None):
            return MainWindow()

    def test_cancel_before_change_does_not_recheck(self) -> None:
        win = self._window()
        try:
            win._active_log_target = "user_result"
            win._last_symptom_id = "not_running"
            win._active_user_recovery = RECOVERY_ACTIONS["restart_f5_services"]
            win._recovery_mutated = False
            win._on_finished_detail(False, "cancelled")
            self.assertNotIn("restart_f5_services", win._exhausted_actions)
            self.assertEqual(win._pending_recheck_symptom, "")
            self.assertIn("변경 전 취소", win._recovery_history)
        finally:
            self._close(win)

    def test_cancel_after_change_requests_readonly_recheck(self) -> None:
        win = self._window()
        try:
            win._active_log_target = "user_result"
            win._last_symptom_id = "not_running"
            win._active_user_recovery = RECOVERY_ACTIONS["restart_f5_services"]
            win._recovery_mutated = True
            win._on_step_started(0, "F5 서비스 재시작")
            win._on_finished_detail(False, "cancelled")
            self.assertIn("restart_f5_services", win._exhausted_actions)
            self.assertEqual(win._pending_recheck_symptom, "not_running")
        finally:
            self._close(win)

    def test_stale_result_and_unlisted_action_do_not_start(self) -> None:
        from PyQt6.QtWidgets import QMessageBox

        win = self._window()
        try:
            report = _report(
                "login_page_fail",
                CheckResult("dns_vpn", "이름 조회", "suspect", "실패"),
            )
            win._last_report = report
            win._last_symptom_id = "login_page_fail"
            win.user_result.mark_inputs_dirty()
            with (
                mock.patch.object(win, "_ensure_user_info", return_value=True),
                mock.patch.object(win, "_is_any_job_running", return_value=False),
                mock.patch.object(win, "_start_worker") as started,
                mock.patch.object(QMessageBox, "information"),
            ):
                win._apply_user_fix("flush_dns")
            started.assert_not_called()

            win.user_result._result_stale = False
            with (
                mock.patch.object(win, "_ensure_user_info", return_value=True),
                mock.patch.object(win, "_is_any_job_running", return_value=False),
                mock.patch.object(win, "_start_worker") as started,
                mock.patch.object(QMessageBox, "information") as info,
            ):
                win._apply_user_fix("reinstall_edge_client")
            started.assert_not_called()
            self.assertTrue(info.called)
        finally:
            self._close(win)

    def test_reboot_hold_blocks_followup_button(self) -> None:
        from PyQt6.QtWidgets import QMessageBox

        win = self._window()
        try:
            win._last_report = _report(
                "install_update_fail",
                CheckResult(
                    "install_presence",
                    "설치",
                    "pc_issue",
                    "미설치",
                    facts={"install_state": "absent"},
                ),
            )
            win._reboot_hold = reboot_blocked_actions("netsh_reset")
            with (
                mock.patch.object(win, "_ensure_user_info", return_value=True),
                mock.patch.object(win, "_is_any_job_running", return_value=False),
                mock.patch.object(win, "_start_worker") as started,
                mock.patch.object(QMessageBox, "information"),
            ):
                win._apply_user_fix("launch_installer")
            started.assert_not_called()
        finally:
            self._close(win)
