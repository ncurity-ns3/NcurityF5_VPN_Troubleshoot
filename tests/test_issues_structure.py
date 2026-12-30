"""Unit tests for STEP 3-2: 12-symptom catalog, common diagnosis, and async recovery structure."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app import actions
from app.diagnose import (
    CHECKS,
    CheckResult,
    DiagnosisReport,
    check_f5_services,
    check_leftover_install,
    run_diagnosis,
)
from app.f5_components import (
    STATUS_INFO,
    STATUS_INSTALLED,
    STATUS_NOT_INSTALLED,
    ComponentInfo,
)
from app.user_symptoms import (
    FULL_SCAN,
    RECOVERY_ACTIONS,
    SYMPTOM_GROUPS,
    SYMPTOMS,
    get_symptom,
    get_symptoms_by_group,
)
from app.worker import ActionWorker
from app.workflows import Step
from tests.qt_support import QtTestCase


class TestSymptomCatalog(unittest.TestCase):
    def test_four_groups_twelve_symptoms(self) -> None:
        self.assertEqual(len(SYMPTOM_GROUPS), 4)
        # 12 user-visible + hidden endpoint_check compatibility entry
        self.assertEqual(len(SYMPTOMS), 13)
        grouped = get_symptoms_by_group()
        self.assertEqual(sum(len(items) for _, items in grouped), 12)
        self.assertFalse(get_symptom("endpoint_check").user_visible)  # type: ignore[union-attr]

    def test_aliases_for_merged_symptoms(self) -> None:
        self.assertEqual(get_symptom("install_fail").id, "install_update_fail")
        self.assertEqual(get_symptom("update_fail").id, "install_update_fail")
        self.assertEqual(get_symptom("disconnects").id, "disconnect_reconnect")
        self.assertEqual(get_symptom("reconnect_fail").id, "disconnect_reconnect")
        self.assertEqual(get_symptom("connect_error_msg").id, "other_error")
        self.assertEqual(get_symptom("full_scan").id, "full_scan")

    def test_full_scan_has_no_duplicate_checks(self) -> None:
        self.assertEqual(len(FULL_SCAN.check_ids), len(set(FULL_SCAN.check_ids)))
        for cid in FULL_SCAN.check_ids:
            self.assertIn(cid, CHECKS)

    def test_all_recovery_actions_map_to_real_actions_and_safe_confirm(self) -> None:
        for aid, spec in RECOVERY_ACTIONS.items():
            self.assertTrue(spec.steps, f"{aid} must define steps")
            for step_id in spec.steps:
                self.assertIn(step_id, actions.ACTIONS, f"{step_id} missing from actions.ACTIONS")

        # Impactful actions must require user confirmation
        for must_confirm in (
            "reinstall_edge_client",
            "launch_installer",
            "restart_f5_services",
            "restart_vpn_services",
            "repair_wan_miniport",
            "install_root_certs",
            "netsh_reset",
            "run_sfc",
            "run_dism_restore",
        ):
            self.assertTrue(RECOVERY_ACTIONS[must_confirm].requires_confirm, must_confirm)
        # Every recovery asks before it runs. Collecting data does not change the PC.
        silent = [aid for aid, spec in RECOVERY_ACTIONS.items() if not spec.asks_before_run]
        self.assertEqual(silent, ["collect_logs"])

        # WAN Miniport recovery must run as one unified safe recovery action
        self.assertEqual(
            RECOVERY_ACTIONS["repair_wan_miniport"].steps,
            ("repair_wan_miniports",),
        )


class TestCommonDiagnosis(unittest.TestCase):
    def test_nine_guidance_hints_are_info_not_warning_or_admin(self) -> None:
        # Pure reference hints stay info; policy/auth guidance is needs_admin.
        info_hint_ids = (
            "session_admin_hint",
            "security_soft_hint",
            "tunnel_init_hint",
            "bigip_possible_hint",
            "reconnect_hint",
            "update_fail_hint",
            "post_disconnect_net_hint",
        )
        report = run_diagnosis("test_hints", "힌트 테스트", info_hint_ids)
        for r in report.results:
            self.assertEqual(r.status, "info", f"{r.id} should be info, got {r.status}")
        self.assertFalse(report.has_pc_issue)
        self.assertFalse(report.has_suspect)
        self.assertFalse(report.has_needs_admin)

        auth = run_diagnosis("test_auth_failure_hint", "인증 안내", ("auth_failure_hint",))
        self.assertTrue(auth.has_needs_admin)
        self.assertEqual(auth.results[0].status, "needs_admin")
        # acl_admin_hint is conditional — no destination → info, not needs_admin
        acl = run_diagnosis("test_acl_admin_hint", "ACL 안내", ("acl_admin_hint",))
        self.assertFalse(acl.has_needs_admin)
        self.assertEqual(acl.results[0].status, "info")

    def test_conflict_leftover_is_info_even_with_22_items(self) -> None:
        fake_comps = [
            ComponentInfo(
                "삭제 잔존 (Conflict.*)", False, STATUS_INFO, note="22개",
                reason="Downloaded Program Files 내 Conflict.* 22개 (참고 정보)",
            )
        ]
        with patch("app.diagnose._get_components", return_value=fake_comps):
            res = check_leftover_install()
        self.assertEqual(res.status, "info")

    def test_f5_services_ignores_uninstalled_optional_components(self) -> None:
        fake_comps = [
            ComponentInfo(
                "Component Installer", True, STATUS_INSTALLED,
                service="F5 Networks Component Installer",
                service_status="설치됨 (RUNNING / 시작유형: AUTO)",
            ),
            ComponentInfo("DNS Relay Proxy", False, STATUS_NOT_INSTALLED, service="F5FltSrv", service_status="미설치"),
            ComponentInfo("Traffic Control", False, STATUS_NOT_INSTALLED, service="F5TrafficSrv", service_status="미설치"),
            ComponentInfo("Windows Logon Integration", False, STATUS_NOT_INSTALLED, service="F5PrelogonHelperService64", service_status="미설치"),
        ]
        with patch("app.diagnose._get_components", return_value=fake_comps):
            res = check_f5_services()
        self.assertEqual(res.status, "ok")


class TestAsyncWorkerRecovery(unittest.TestCase):
    def test_worker_handles_success_failure_and_exception(self) -> None:
        ok_fn = lambda log: actions.ActionResult(True, "ok")  # noqa: E731
        fail_fn = lambda log: actions.ActionResult(False, "failed step")  # noqa: E731

        def boom_fn(log):
            raise RuntimeError("unexpected")

        with patch.dict(
            actions.ACTIONS,
            {"_t_ok": ok_fn, "_t_fail": fail_fn, "_t_boom": boom_fn},
        ):
            w1 = ActionWorker()
            done1: list[bool] = []
            w1.finished.connect(done1.append)
            w1.run_steps([Step("_t_ok", "OK")])
            self.assertEqual(done1, [True])

            w2 = ActionWorker()
            done2: list[bool] = []
            w2.finished.connect(done2.append)
            w2.run_steps([Step("_t_fail", "FAIL")])
            self.assertEqual(done2, [False])

            w3 = ActionWorker()
            done3: list[bool] = []
            w3.finished.connect(done3.append)
            w3.run_steps([Step("_t_boom", "BOOM")])
            self.assertEqual(done3, [False])


class TestIssuePagesUI(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_issue_hub_and_result_page_render_and_toggle(self) -> None:
        from app.pages.issue_hub import IssueHubPage
        from app.pages.user_result import UserResultPage, _ExpandableDiagRow

        hub = IssueHubPage()
        hub.resize(1100, 760)
        hub.resize(1920, 1080)

        page = UserResultPage()
        report = DiagnosisReport(
            symptom_id="stuck_initializing",
            symptom_title="초기화 중 / 터널 연결 실패",
            results=[
                CheckResult("install_presence", "Edge Client 설치 상태", "ok", "설치됨", evidence=["v7272"]),
                CheckResult("os_vpn_services", "Windows VPN 서비스", "pc_issue", "RasMan 중지", evidence=["RasMan: STOPPED"]),
                CheckResult("tunnel_init_hint", "초기화 중 안내", "info", "참고 안내"),
            ],
        )
        page.show_report(report)

        rows = page.findChildren(_ExpandableDiagRow)
        # detail section: pc_issue + ok + info (hints included under 참고)
        self.assertEqual(len(rows), 3)
        self.assertFalse(rows[0].is_expanded())
        rows[0].toggle()
        self.assertTrue(rows[0].is_expanded())

        page.set_busy(True)
        self.assertFalse(page.btn_recheck.isEnabled())
        self.assertEqual(page.run_state_badge.text(), "작업 진행 중…")

        page.set_busy(False)
        self.assertTrue(page.btn_recheck.isEnabled())
        page.set_run_state("reboot_needed")
        self.assertEqual(page.run_state_badge.text(), "재부팅 필요")


if __name__ == "__main__":
    unittest.main()
