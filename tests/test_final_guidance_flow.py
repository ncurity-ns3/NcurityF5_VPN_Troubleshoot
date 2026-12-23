"""Final guidance, completion navigation, and recurring recovery recommendations."""

from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QMessageBox, QPushButton

from app.diagnose import CheckResult, DiagnosisReport
from app.pages.user_result import UserResultPage, post_recovery_message
from app.user_symptoms import RECOVERY_ACTIONS, recovery_caution
from tests.qt_support import QtTestCase


def _report(check_id: str, status: str, symptom: str = "stuck_initializing") -> DiagnosisReport:
    return DiagnosisReport(
        symptom_id=symptom,
        symptom_title="점검",
        results=[
            CheckResult(
                check_id,
                check_id,
                status,
                "상태 확인",
                "",
                facts={"miniport_fault": "missing"} if check_id == "wan_miniport_hint" and status == "pc_issue" else {},
            )
        ],
    )


class CautionTests(unittest.TestCase):
    def test_disconnected_vpn_omits_current_connection_warning(self) -> None:
        for aid in (
            "reinstall_edge_client",
            "restart_f5_processes",
            "restart_f5_services",
            "restart_vpn_services",
            "repair_wan_miniport",
        ):
            text = recovery_caution(RECOVERY_ACTIONS[aid], "disconnected")
            self.assertNotIn("현재 VPN 연결", text)
            self.assertNotIn("VPN에 연결되어 있다면", text)

    def test_unknown_state_is_conditional_and_other_impacts_remain(self) -> None:
        unknown = recovery_caution(RECOVERY_ACTIONS["repair_wan_miniport"], "unknown")
        self.assertIn("VPN에 연결되어 있다면", unknown)
        self.assertIn("다른 VPN 연결", unknown)
        remote = recovery_caution(RECOVERY_ACTIONS["restart_vpn_services"], "disconnected")
        self.assertIn("원격지원 연결", remote)
        reset = recovery_caution(RECOVERY_ACTIONS["netsh_reset"], "disconnected")
        self.assertIn("원격지원 연결", reset)
        self.assertIn("다시 시작", reset)


class PostRecoveryTests(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_failed_collection_does_not_say_completed(self) -> None:
        title, _body = post_recovery_message(
            symptom_id="stuck_initializing", action_id="collect_logs", outcome="failed"
        )
        self.assertEqual(title, "기술지원 자료를 수집하지 못했어요")
        partial, _ = post_recovery_message(
            symptom_id="stuck_initializing", action_id="collect_logs", outcome="partial"
        )
        self.assertEqual(partial, "기술지원 자료를 일부만 수집했어요")

    def test_recovery_outcomes_are_distinct(self) -> None:
        titles = {
            outcome: post_recovery_message(
                symptom_id="not_running", action_id="restart_f5_services", outcome=outcome
            )[0]
            for outcome in ("ok", "failed", "partial", "cancelled", "unknown")
        }
        self.assertEqual(len(set(titles.values())), len(titles))

    def test_reboot_hides_resolution_buttons(self) -> None:
        page = UserResultPage()
        page.show_report(
            _report("routing_default", "suspect", "post_disconnect_net"),
            show_outcome=True,
            reboot_needed=True,
            recovery_action="netsh_reset",
            recovery_outcome="reboot_needed",
        )
        page.show()
        self.app.processEvents()
        visible = [b.text() for b in page.findChildren(QPushButton) if b.isVisible()]
        self.assertNotIn("문제가 해결되었어요", visible)
        self.assertNotIn("아직 문제가 있어요", visible)
        self.assertEqual(page.outcome_title.text(), "PC를 다시 시작해 주세요")
        page.close()


class FlowTests(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from app.main_window import MainWindow

        patcher = mock.patch.object(MainWindow, "_start_health_check", lambda self: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.win = MainWindow()
        self.win.wizard.mark_session_active()

    def tearDown(self) -> None:
        self.win.close()

    def _finish(self, report: DiagnosisReport, *, post: bool = False) -> None:
        self.win._diag_preserve_console = post
        self.win._on_user_diagnosis_done(report)

    def test_recurrence_after_normalization_recommends_recovery_again(self) -> None:
        win = self.win
        win._prepare_diagnosis_session("stuck_initializing", from_pending_recheck=False)
        self._finish(_report("wan_miniport_hint", "pc_issue"))
        win._exhausted_actions.add("repair_wan_miniport")
        win._recovery_history.append("ok: repair_wan_miniport")
        self._finish(_report("wan_miniport_hint", "ok"), post=True)
        self.assertIn("repair_wan_miniport", win._normalized_actions)

        win._prepare_diagnosis_session("stuck_initializing", from_pending_recheck=False)
        again = _report("wan_miniport_hint", "pc_issue")
        self._finish(again)
        self.assertNotIn("repair_wan_miniport", win._exhausted_actions)
        self.assertIn("repair_wan_miniport", [item.action_id for item in again.judgment.advice])

    def test_unresolved_failure_keeps_repeat_limit(self) -> None:
        win = self.win
        win._prepare_diagnosis_session("stuck_initializing", from_pending_recheck=False)
        win._exhausted_actions.add("repair_wan_miniport")
        win._recovery_history.append("failed: repair_wan_miniport")
        self._finish(_report("wan_miniport_hint", "pc_issue"), post=True)
        win._prepare_diagnosis_session("stuck_initializing", from_pending_recheck=False)
        again = _report("wan_miniport_hint", "pc_issue")
        self._finish(again)
        self.assertIn("repair_wan_miniport", win._exhausted_actions)
        self.assertNotIn("repair_wan_miniport", [item.action_id for item in again.judgment.advice])
        self.assertIn("이미 진행했지만 문제가 아직 남아 있어요", again.judgment.user_summary)

    def test_service_recurrence_uses_same_rule(self) -> None:
        win = self.win
        win._prepare_diagnosis_session("not_running", from_pending_recheck=False)
        win._exhausted_actions.add("restart_f5_services")
        self._finish(_report("f5_services", "ok", "not_running"), post=True)
        self._finish(_report("f5_services", "pc_issue", "not_running"))
        self.assertNotIn("restart_f5_services", win._exhausted_actions)

    def test_resolved_returns_to_symptom_selection(self) -> None:
        win = self.win
        win._last_symptom_id = "stuck_initializing"
        win.wizard.go_resolution()
        with mock.patch.object(QMessageBox, "information"):
            win._on_outcome_resolved()
        self.assertEqual(win.stack.currentIndex(), win._stack_index("home"))
        win._resume_vpn_solve()
        self.assertEqual(win.wizard.current_step, win.wizard.STEP_SYMPTOM)
        win._enter_vpn_solve(from_nav=True)
        self.assertEqual(win.wizard.current_step, win.wizard.STEP_SYMPTOM)
        self.assertEqual(win.issues.selected_symptom_id(), "")
        self.assertIn("stuck_initializing", win._completed_symptoms)

    def test_navigation_keeps_current_result(self) -> None:
        win = self.win
        win._prepare_diagnosis_session("stuck_initializing", from_pending_recheck=False)
        report = _report("wan_miniport_hint", "pc_issue")
        self._finish(report)
        win.user_result.append_log("보존할 실행 기록")
        win._goto("home")
        win._goto("tools")
        win._resume_vpn_solve()
        win._enter_vpn_solve(from_nav=True)
        self.assertEqual(win.wizard.current_step, win.wizard.STEP_FIX)
        self.assertIs(win._last_report, report)
        self.assertIn("보존할 실행 기록", win.user_result.console.toPlainText())

    def test_unresolved_keeps_outcome_card(self) -> None:
        win = self.win
        win._last_report = _report("wan_miniport_hint", "ok")
        win.wizard.go_resolution()
        win.user_result.show_post_recovery_outcome()
        from PyQt6.QtWidgets import QDialog

        with mock.patch.object(QMessageBox, "information"), mock.patch.object(
            QDialog, "exec", return_value=QDialog.DialogCode.Rejected
        ):
            win._on_outcome_unresolved()
        win._goto("home")
        win._resume_vpn_solve()
        self.assertEqual(win.wizard.current_step, win.wizard.STEP_FIX)
        self.assertFalse(win.user_result.outcome_card.isHidden())

    def test_new_start_goes_to_basic_information_and_keeps_reboot_hold(self) -> None:
        win = self.win
        win._reboot_hold.add("netsh_reset")
        with mock.patch.object(
            QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes
        ):
            win._confirm_restart_vpn_solve()
        self.assertEqual(win.wizard.current_step, win.wizard.STEP_INFO)
        self.assertIn("netsh_reset", win._reboot_hold)


if __name__ == "__main__":
    unittest.main()
