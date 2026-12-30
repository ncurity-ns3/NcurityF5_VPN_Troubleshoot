"""STEP 6-3-1 follow-up: pre-check blocks stay retryable through rediagnosis."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from app import actions
from app.diagnose import CheckResult, DiagnosisReport
from app.edge_install import VerifyResult
from app.workflows import Step
from tests.qt_support import QtTestCase


def _boot() -> datetime:
    return datetime(2026, 12, 17, 0, 0, tzinfo=timezone.utc)


def _absent_report() -> DiagnosisReport:
    return DiagnosisReport(
        "install_update_fail",
        "설치",
        [
            CheckResult(
                "install_presence",
                "설치",
                "pc_issue",
                "미설치",
                facts={"install_state": "absent"},
            ),
            CheckResult(
                "windows_installer",
                "설치 기능",
                "ok",
                "사용 가능",
                facts={"installer_service": "available"},
            ),
        ],
    )


def _installed_gap_report() -> DiagnosisReport:
    return DiagnosisReport(
        "install_update_fail",
        "설치",
        [
            CheckResult(
                "install_presence",
                "설치",
                "ok",
                "설치됨",
                facts={"install_state": "installed"},
            ),
            CheckResult(
                "component_files",
                "구성 요소",
                "pc_issue",
                "구성 요소 누락",
                facts={"component_gap": "missing"},
            ),
            CheckResult(
                "windows_installer",
                "설치 기능",
                "ok",
                "사용 가능",
                facts={"installer_service": "available"},
            ),
        ],
    )


class TestRecoveryFlowAfterPrecheck(QtTestCase):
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

    def _window(self, root: Path):
        from app.main_window import MainWindow

        patchers = [
            mock.patch("app.reboot_hold.hold_files", return_value=[root / "reboot_hold.json"]),
            mock.patch("app.reboot_hold.query_windows_boot_time", return_value=_boot()),
            mock.patch.object(MainWindow, "_start_health_check", lambda self: None),
        ]
        for patcher in patchers:
            patcher.start()
        self.addCleanup(lambda: [patcher.stop() for patcher in patchers])
        return MainWindow()

    def _allow_dialogs(self, win):
        from PyQt6.QtWidgets import QMessageBox

        return (
            mock.patch.object(win, "_ensure_user_info", return_value=True),
            mock.patch.object(win, "_is_any_job_running", return_value=False),
            mock.patch.object(win, "_verify_high_risk_guard", return_value=True),
            mock.patch("app.pages.recovery_dialog.confirm_recovery", return_value=True),
            mock.patch.object(QMessageBox, "information"),
            mock.patch.object(QMessageBox, "warning"),
        )

    def test_cancel_confirmation_clears_installer_and_does_not_start(self) -> None:
        from PyQt6.QtWidgets import QDialog, QMessageBox

        from app.edge_install import peek_pending_installer, set_pending_installer

        with tempfile.TemporaryDirectory() as tmp:
            win = self._window(Path(tmp))
            self.addCleanup(set_pending_installer, None)
            installer = Path(tmp) / "setup.exe"
            win._last_report = _absent_report()
            win._last_symptom_id = "install_update_fail"
            win._diagnosis_current = True
            with (
                mock.patch.object(win, "_ensure_user_info", return_value=True),
                mock.patch.object(win, "_is_any_job_running", return_value=False),
                mock.patch.object(win, "_verify_high_risk_guard", return_value=True),
                mock.patch.object(QMessageBox, "information"),
                mock.patch.object(QMessageBox, "warning"),
                mock.patch("app.pages.installer_dialog.prompt_select_installer", return_value=installer),
                mock.patch("app.edge_install.verify_installer_file", return_value=VerifyResult(True, installer, "ok", [])),
                mock.patch("app.pages.recovery_dialog.RecoveryDialog.exec", return_value=QDialog.DialogCode.Rejected) as ask,
                mock.patch.object(win, "_start_worker") as start,
            ):
                win._apply_user_fix("launch_installer")
                ask.assert_called_once()
                start.assert_not_called()
                self.assertIsNone(peek_pending_installer())
            self._close(win)

    def test_cert_precheck_can_install_after_certs_and_rediagnosis(self) -> None:
        import app.diagnose as diagnose
        from app.edge_install import peek_pending_installer

        installer = Path(r"C:\setup\F5EdgeSetup.exe")
        signature = {"status": "NotTrusted", "chain": "Sectigo Public Code Signing Root R46"}

        def authenticode(_path):
            return (signature["status"], "CN=F5, Inc.", "trust", signature["chain"])

        def approval(_path, signature_status="", signer=""):
            status = signature_status or signature["status"]
            return "" if str(status).replace(" ", "").lower() == "valid" else "승인되지 않음"

        def verify(path, include_signature_info=False, log=None):
            details = []
            if include_signature_info:
                details = [
                    f"signature={signature['status']} (참고용)",
                    "signer=F5 Networks",
                    f"chain={signature['chain']}",
                ]
            return VerifyResult(True, Path(path), "ok", details)

        with tempfile.TemporaryDirectory() as tmp:
            win = self._window(Path(tmp))
            try:
                win._last_symptom_id = "install_update_fail"
                win._diagnosis_current = True
                win._last_report = _absent_report()
                started: list[list[str]] = []

                def start_thread(_steps, raw_ids):
                    from app.install_diagnostics import installer_gate_block

                    blocked = installer_gate_block(raw_ids)
                    if blocked:
                        win._on_finished_detail(False, "not_started")
                        return True
                    if not win._complete_deferred_reboot_arm():
                        win._on_finished_detail(False, "not_started")
                        return True
                    started.append(list(raw_ids))
                    return True

                dialogs = self._allow_dialogs(win)
                with dialogs[0], dialogs[1], dialogs[2], dialogs[3], dialogs[4], dialogs[5]:
                    with (
                        mock.patch("app.pages.installer_dialog.prompt_select_installer", return_value=installer),
                        mock.patch("app.edge_install.verify_installer_file", side_effect=verify),
                        mock.patch("app.edge_install._authenticode", side_effect=authenticode),
                        mock.patch("app.edge_install.installer_approval_problem", side_effect=approval),
                        mock.patch(
                            "app.install_diagnostics.read_security_event_xml",
                            return_value=("", False),
                        ),
                        mock.patch.object(win, "_start_worker_thread", side_effect=start_thread),
                    ):
                        win._apply_user_fix("launch_installer")
                        import time
                        from PyQt6.QtWidgets import QApplication

                        deadline = time.monotonic() + 60
                        while win._recovery_preparing and time.monotonic() < deadline:
                            QApplication.processEvents()
                            time.sleep(0.01)
                        self.assertEqual(started, [])
                        self.assertNotIn("launch_installer", win._exhausted_actions)
                        self.assertTrue(win._diagnosis_current)
                        self.assertFalse(win._recovery_mutated)
                        self.assertEqual(win._reboot_pending_action, "")
                        self.assertEqual(peek_pending_installer(), installer)

                        with mock.patch.object(diagnose, "_cert_thumbprint_present", return_value=False):
                            cert = diagnose.check_cert_sectigo_chain()
                        self.assertEqual(cert.facts.get("cert_defect"), "signing_error")
                        found = _absent_report()
                        found.results.append(cert)
                        win._on_user_diagnosis_done(found)
                        self.assertTrue(win._diagnosis_current)
                        advised = [item.action_id for item in found.judgment.advice]
                        self.assertIn("install_root_certs", advised)
                        self.assertNotIn("launch_installer", advised)

                        def finish_certs(steps):
                            win._on_step_started(0, steps[0].title)
                            win._on_finished_detail(True, "ok")
                            return True

                        with mock.patch.object(win, "_start_worker", side_effect=finish_certs):
                            win._apply_user_fix("install_root_certs")
                        self.assertIn("install_root_certs", win._exhausted_actions)
                        self.assertNotIn("launch_installer", win._exhausted_actions)
                        self.assertEqual(win._pending_recheck_symptom, "install_update_fail")
                        self.assertEqual(peek_pending_installer(), installer)

                        signature["status"] = "Valid"
                        signature["chain"] = "F5 Networks"
                        with mock.patch.object(diagnose, "_cert_thumbprint_present", return_value=True):
                            fixed = diagnose.check_cert_sectigo_chain()
                        self.assertEqual(fixed.status, "ok")
                        after = _absent_report()
                        after.results.append(fixed)
                        win._pending_recheck_symptom = ""
                        win._on_user_diagnosis_done(after)
                        advised = [item.action_id for item in after.judgment.advice]
                        self.assertIn("launch_installer", advised)
                        self.assertNotIn("install_root_certs", advised)

                        win._apply_user_fix("launch_installer")
                        import time
                        from PyQt6.QtWidgets import QApplication

                        deadline = time.monotonic() + 60
                        while win._recovery_preparing and time.monotonic() < deadline:
                            QApplication.processEvents()
                            time.sleep(0.01)
                        self.assertEqual(started, [["launch_verified_installer"]])
                        self.assertNotIn("launch_installer", win._exhausted_actions)
                        self.assertEqual(peek_pending_installer(), installer)
            finally:
                self._close(win)

    def test_corrupt_file_can_be_replaced_and_a_real_failure_stays_exhausted(self) -> None:
        from app.edge_install import peek_pending_installer

        bad = Path(r"C:\setup\Broken.exe")
        good = Path(r"C:\setup\Good.exe")
        chosen = {"path": bad}

        def authenticode(path):
            if Path(path).name == "Broken.exe":
                return ("HashMismatch", "", "damaged", "")
            return ("Valid", "CN=F5, Inc.", "", "")

        def verify(path, include_signature_info=False, log=None):
            return VerifyResult(True, Path(path), "ok", [])

        def approval(path, signature_status="", signer=""):
            status = signature_status or authenticode(path)[0]
            return "" if str(status).replace(" ", "").lower() == "valid" else "승인되지 않음"

        def prompt(_parent):
            return chosen["path"]

        with tempfile.TemporaryDirectory() as tmp:
            win = self._window(Path(tmp))
            try:
                win._last_symptom_id = "install_update_fail"
                win._diagnosis_current = True
                win._last_report = _installed_gap_report()
                started: list[list[str]] = []

                def start_thread(_steps, raw_ids):
                    from app.install_diagnostics import installer_gate_block

                    blocked = installer_gate_block(raw_ids)
                    if blocked:
                        win._on_finished_detail(False, "not_started")
                        return True
                    if not win._complete_deferred_reboot_arm():
                        win._on_finished_detail(False, "not_started")
                        return True
                    started.append(list(raw_ids))
                    return True

                dialogs = self._allow_dialogs(win)
                with dialogs[0], dialogs[1], dialogs[2], dialogs[3], dialogs[4], dialogs[5]:
                    with (
                        mock.patch("app.pages.installer_dialog.prompt_select_installer", side_effect=prompt),
                        mock.patch("app.edge_install.verify_installer_file", side_effect=verify),
                        mock.patch("app.edge_install._authenticode", side_effect=authenticode),
                        mock.patch("app.edge_install.installer_approval_problem", side_effect=approval),
                        mock.patch(
                            "app.install_diagnostics.read_security_event_xml",
                            return_value=("", False),
                        ),
                        mock.patch("app.actions.remove_edge_client") as remove,
                        mock.patch.object(win, "_start_worker_thread", side_effect=start_thread),
                    ):
                        import time
                        from PyQt6.QtWidgets import QApplication

                        def wait_prepare():
                            deadline = time.monotonic() + 60
                            while (win._recovery_preparing or win._thread is not None) and time.monotonic() < deadline:
                                QApplication.processEvents()
                                time.sleep(0.01)
                            QApplication.processEvents()
                            if win._thread is None:
                                win._release_recovery_run_lock()

                        win._apply_user_fix("reinstall_edge_client")
                        wait_prepare()
                        remove.assert_not_called()
                        self.assertEqual(started, [])
                        self.assertNotIn("reinstall_edge_client", win._exhausted_actions)
                        self.assertEqual(peek_pending_installer(), bad)

                        chosen["path"] = good
                        win._apply_user_fix("reinstall_edge_client")
                        wait_prepare()
                        remove.assert_not_called()
                        self.assertEqual(started, [["reinstall_edge_client"]])
                        self.assertEqual(peek_pending_installer(), good)
                        self.assertNotIn("reinstall_edge_client", win._exhausted_actions)
                        win._settle_reboot_guard("not_started", None)

                        def fail_after_start(_steps, raw_ids):
                            win._on_step_started(0, "재설치")
                            win._on_finished_detail(False, "failed")
                            return True

                        started.clear()
                        with mock.patch.object(win, "_start_worker_thread", side_effect=fail_after_start):
                            win._apply_user_fix("reinstall_edge_client")
                            wait_prepare()
                        self.assertIn("reinstall_edge_client", win._exhausted_actions)
                        with mock.patch.object(win, "_start_worker_thread", side_effect=start_thread):
                            win._apply_user_fix("reinstall_edge_client")
                            wait_prepare()
                        self.assertEqual(started, [])
            finally:
                self._close(win)

    def test_selected_installer_stays_in_this_session_only(self) -> None:
        from app.edge_install import peek_pending_installer, set_pending_installer

        with tempfile.TemporaryDirectory() as tmp:
            win = self._window(Path(tmp))
            try:
                win._last_symptom_id = "install_update_fail"
                set_pending_installer(Path(r"C:\setup\F5EdgeSetup.exe"))
                win._prepare_diagnosis_session("install_update_fail", from_pending_recheck=True)
                self.assertEqual(peek_pending_installer(), Path(r"C:\setup\F5EdgeSetup.exe"))

                win._prepare_diagnosis_session("not_running", from_pending_recheck=False)
                self.assertIsNone(peek_pending_installer())

                set_pending_installer(Path(r"C:\setup\F5EdgeSetup.exe"))
                win._enter_vpn_solve(force_new=True)
                self.assertIsNone(peek_pending_installer())
            finally:
                self._close(win)

    def test_worker_precheck_does_not_start_the_step(self) -> None:
        from app.worker import ActionWorker

        worker = ActionWorker()
        started: list[str] = []
        outcomes: list[str] = []
        worker.step_started.connect(lambda _index, title: started.append(title))
        worker.finished_detail.connect(lambda _ok, outcome: outcomes.append(outcome))
        with (
            mock.patch(
                "app.install_diagnostics.installer_gate_block",
                return_value="서명이 손상되어 설치와 기존 제품 삭제를 중단합니다.",
            ),
            mock.patch("app.actions.remove_edge_client") as remove,
        ):
            worker.run_steps([Step("reinstall_edge_client", "재설치")])
        self.assertEqual(started, [])
        self.assertEqual(outcomes, ["not_started"])
        remove.assert_not_called()

    def test_cancel_during_installer_check_does_not_start(self) -> None:
        from app.worker import ActionWorker

        worker = ActionWorker()
        started: list[str] = []
        outcomes: list[str] = []
        worker.step_started.connect(lambda _index, _title: started.append("start"))
        worker.finished_detail.connect(lambda _ok, outcome: outcomes.append(outcome))

        def gate(_ids: list[str]) -> str:
            worker.request_cancel()
            return ""

        with (
            mock.patch("app.install_diagnostics.installer_gate_block", side_effect=gate),
            mock.patch("app.actions.remove_edge_client") as remove,
        ):
            worker.run_steps([Step("reinstall_edge_client", "재설치")])
        self.assertEqual(started, [])
        self.assertEqual(outcomes, ["cancelled"])
        remove.assert_not_called()

    def test_reboot_arm_is_after_verification(self) -> None:
        from app.actions import ActionResult
        from app.worker import ActionWorker

        worker = ActionWorker()
        worker.defer_reboot_arm = True
        order: list[str] = []

        def on_arm() -> None:
            order.append("arm")
            worker.note_arm_result(True)

        def reinstall(_log: object) -> ActionResult:
            order.append("action")
            return ActionResult(True, "ok", skip_followup=True)

        worker.arm_requested.connect(on_arm)
        worker.step_started.connect(lambda _index, _title: order.append("start"))
        with (
            mock.patch("app.install_diagnostics.installer_gate_block", return_value=""),
            mock.patch.dict(actions.ACTIONS, {"reinstall_edge_client": reinstall}),
        ):
            worker.run_steps([Step("reinstall_edge_client", "재설치")])
        self.assertEqual(order, ["arm", "start", "action"])
