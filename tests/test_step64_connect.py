"""STEP 6-4: connection stages, authentication text, and adapter display."""

from __future__ import annotations

import unittest
from unittest import mock
from urllib.error import HTTPError


class TestHttpsStages(unittest.TestCase):
    def test_http_error_is_not_a_connection_failure(self) -> None:
        from app.diagnose import check_https_vpn

        with (
            mock.patch("app.resolve.resolve_vpn_fqdn", return_value=("vpn.example.com", "user_info")),
            mock.patch("app.diagnose.urlopen", side_effect=HTTPError("https://vpn.example.com/", 403, "no", None, None)),
        ):
            result = check_https_vpn()
        self.assertEqual(result.status, "info")
        self.assertEqual(result.facts.get("https_stage"), "http_status")
        self.assertNotEqual(result.facts.get("https_stage"), "connect")

    def test_timeout_stays_a_connection_failure(self) -> None:
        from app.diagnose import check_https_vpn

        with (
            mock.patch("app.resolve.resolve_vpn_fqdn", return_value=("vpn.example.com", "user_info")),
            mock.patch("app.diagnose.urlopen", side_effect=TimeoutError("timed out")),
        ):
            result = check_https_vpn()
        self.assertEqual(result.status, "suspect")
        self.assertEqual(result.facts.get("https_stage"), "connect")


class TestAuthText(unittest.TestCase):
    def test_password_phrase_is_not_stored(self) -> None:
        from app.diagnose import check_error_message_hint
        from app.user_info import UserCaseInfo, clear_user_info_cache, save_user_info
        from tests.support_paths import isolated_f5_paths

        with isolated_f5_paths():
            clear_user_info_cache()
            save_user_info(
                UserCaseInfo(
                    user_id="u",
                    vpn_domain="vpn.example.com",
                    issue_time="발생 시각 모름",
                    issue_time_unknown=True,
                    symptom="",
                    error_text="비밀번호가 올바르지 않습니다",
                )
            )
            clear_user_info_cache()
            result = check_error_message_hint()
        self.assertEqual(result.facts.get("auth_cause"), "credential")
        self.assertNotIn("비밀번호가 올바르지", result.tech_detail)
        self.assertEqual(result.fix_action, "")
        self.assertNotEqual(result.status, "pc_issue")


class TestServerCertificateIsNotCodeSigning(unittest.TestCase):
    def test_tls_failure_does_not_recommend_certificate_install(self) -> None:
        from app.diagnose import CheckResult, DiagnosisReport
        from app.judgment import judge

        report = DiagnosisReport(
            "login_page_fail",
            "로그인 화면",
            [
                CheckResult("dns_vpn", "DNS", "ok", "정상"),
                CheckResult("tcp_vpn", "TCP", "ok", "정상"),
                CheckResult(
                    "tls_vpn",
                    "TLS",
                    "suspect",
                    "서버 인증서",
                    facts={"cert_scope": "server_tls", "tls_cause": "inspection"},
                ),
            ],
        )
        ids = [item.action_id for item in judge(report).advice]
        self.assertEqual(ids, ["collect_logs"])
        self.assertNotIn("install_root_certs", ids)
        self.assertNotIn("reinstall_edge_client", ids)
        self.assertNotIn("netsh_reset", ids)
