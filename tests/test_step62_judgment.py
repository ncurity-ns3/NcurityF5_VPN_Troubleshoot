"""STEP 6-2 — observation, cause, and recovery advice stay separate."""

from __future__ import annotations

import unittest

from app.diagnose import CheckResult, DiagnosisReport
from app.judgment import compare_reports, judge, screen_kind
from app.pages.user_result import classify_result_kind, compute_recommended_actions


def _report(symptom: str, *results: CheckResult) -> DiagnosisReport:
    return DiagnosisReport(symptom_id=symptom, symptom_title=symptom, results=list(results))


class TestInstallAdvice(unittest.TestCase):
    def test_absent_product_recommends_launch_not_reinstall(self) -> None:
        report = _report(
            "install_update_fail",
            CheckResult(
                "install_presence",
                "Edge Client 설치 상태",
                "pc_issue",
                "BIG-IP Edge Client가 설치되어 있지 않습니다.",
                fix_action="launch_installer",
                facts={"install_state": "absent"},
            ),
            CheckResult(
                "component_files",
                "F5 필수 구성 요소",
                "pc_issue",
                "필수 구성 요소가 미설치 상태입니다: Network Access",
                fix_action="reinstall_edge_client",
                facts={"component_gap": "missing"},
            ),
        )
        case = judge(report)
        ids = [a.action_id for a in case.advice]
        self.assertIn("launch_installer", ids)
        self.assertNotIn("reinstall_edge_client", ids)
        self.assertFalse(case.cause_confirmed)
        presence = next(f for f in case.findings if f.check_id == "install_presence")
        self.assertEqual(presence.cause, "observation_only")
        self.assertEqual(presence.observation, "pc_issue")

    def test_partial_install_recommends_reinstall_not_launch(self) -> None:
        report = _report(
            "install_update_fail",
            CheckResult(
                "install_presence",
                "설치",
                "ok",
                "BIG-IP Edge Client가 설치되어 있습니다.",
                facts={"install_state": "installed"},
            ),
            CheckResult(
                "component_files",
                "구성 요소",
                "pc_issue",
                "필수 구성 요소가 미설치 상태입니다: Network Access",
                fix_action="reinstall_edge_client",
                facts={"component_gap": "missing"},
            ),
        )
        ids = [a.action_id for a in judge(report).advice]
        self.assertEqual(ids, ["reinstall_edge_client"])


class TestCauseVersusObservation(unittest.TestCase):
    def test_dns_suspect_is_candidate_and_low_risk_only(self) -> None:
        report = _report(
            "login_page_fail",
            CheckResult("dns_vpn", "VPN 주소 이름 조회", "suspect", "이름 조회에 실패했습니다."),
            CheckResult("tls_vpn", "TLS", "suspect", "인증서 검증에 실패했습니다."),
        )
        case = judge(report)
        self.assertFalse(case.cause_confirmed)
        self.assertEqual(screen_kind(report), "A")
        ids = [a.action_id for a in case.advice]
        self.assertEqual(ids, ["flush_dns"])
        dns = next(f for f in case.findings if f.check_id == "dns_vpn")
        self.assertEqual(dns.cause, "candidate")
        self.assertEqual(dns.confidence, "low")

    def test_healthy_is_clear_not_unknown_cause(self) -> None:
        report = _report(
            "login_page_fail",
            CheckResult("dns_vpn", "DNS", "ok", "정상"),
            CheckResult("tcp_vpn", "TCP", "ok", "정상"),
            CheckResult("https_vpn", "HTTPS", "ok", "정상"),
        )
        self.assertEqual(classify_result_kind(report), "N")
        self.assertEqual(compute_recommended_actions(report), [])

    def test_missing_input_is_not_clear(self) -> None:
        report = _report(
            "login_page_fail",
            CheckResult(
                "vpn_fqdn_config",
                "VPN 주소",
                "skip",
                "VPN 접속 도메인이 없습니다.",
                facts={"skip_reason": "input_missing"},
            ),
            CheckResult("vpn_tunnel_state", "터널", "info", "연결되지 않음"),
        )
        self.assertEqual(screen_kind(report), "D")
        self.assertTrue(judge(report).needs_input)
        self.assertEqual(compute_recommended_actions(report), [])

    def test_query_failure_is_not_clear(self) -> None:
        report = _report(
            "stuck_initializing",
            CheckResult("wan_miniport_hint", "WAN", "unknown", "조회 시간이 초과되었습니다."),
        )
        self.assertEqual(screen_kind(report), "Q")
        ids = [spec.id for spec, _reason in compute_recommended_actions(report)]
        self.assertEqual(ids, ["collect_logs"])


class TestConflictsAndSafety(unittest.TestCase):
    def test_disabled_service_is_not_restarted(self) -> None:
        report = _report(
            "stuck_initializing",
            CheckResult(
                "os_vpn_services",
                "Windows VPN 서비스",
                "pc_issue",
                "Windows VPN 서비스가 비활성화(DISABLED)되어 있습니다: RasMan",
                fix_action="restart_vpn_services",
                facts={"service_presence": "installed", "start_type": "disabled", "runtime": "stopped"},
            ),
        )
        self.assertEqual(compute_recommended_actions(report), [])

    def test_same_action_is_not_advised_again(self) -> None:
        report = _report(
            "not_running",
            CheckResult(
                "f5_services",
                "F5 서비스",
                "pc_issue",
                "필수 F5 서비스 이상: Component Installer STOPPED",
                fix_action="restart_f5_services",
                facts={"service_presence": "installed", "start_type": "auto", "runtime": "stopped"},
            ),
        )
        once = [spec.id for spec, _ in compute_recommended_actions(report)]
        self.assertIn("restart_f5_services", once)
        again = compute_recommended_actions(report, blocked_actions={"restart_f5_services"})
        self.assertEqual(again, [])

    def test_policy_reset_not_advised_from_suspect(self) -> None:
        report = _report(
            "post_disconnect_net",
            CheckResult(
                "internet_basic",
                "ICMP",
                "suspect",
                "응답 없음",
                fix_action="netsh_reset",
            ),
        )
        ids = [spec.id for spec, _ in compute_recommended_actions(report)]
        self.assertNotIn("netsh_reset", ids)


class TestRecheckComparison(unittest.TestCase):
    def test_before_after_marks_resolved_and_remaining(self) -> None:
        before = _report(
            "not_running",
            CheckResult("f5_services", "F5 서비스", "pc_issue", "중지"),
            CheckResult("client_binary", "실행 파일", "pc_issue", "없음"),
        )
        after = _report(
            "not_running",
            CheckResult("f5_services", "F5 서비스", "ok", "실행 중"),
            CheckResult("client_binary", "실행 파일", "pc_issue", "없음"),
        )
        rows = {d["id"]: d for d in compare_reports(before, after)}
        self.assertEqual(rows["f5_services"]["change"], "resolved")
        self.assertEqual(rows["client_binary"]["change"], "unchanged")


if __name__ == "__main__":
    unittest.main()
