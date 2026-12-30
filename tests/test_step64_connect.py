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
        self.assertEqual(result.status, "suspect")
        self.assertEqual(result.facts.get("https_stage"), "http_error")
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


class TestUrlErrorSsl(unittest.TestCase):
    def test_ssl_inside_urlerror_is_tls(self) -> None:
        import ssl
        from urllib.error import URLError

        from app.diagnose import check_https_vpn

        with (
            mock.patch("app.resolve.resolve_vpn_fqdn", return_value=("vpn.example.com", "user_info")),
            mock.patch(
                "app.diagnose.urlopen",
                side_effect=URLError(ssl.SSLError("certificate verify failed inspection")),
            ),
        ):
            result = check_https_vpn()
        self.assertEqual(result.facts.get("https_stage"), "tls")
        self.assertEqual(result.facts.get("tls_cause"), "inspection")
        self.assertEqual(result.facts.get("cert_scope"), "server_tls")


class TestAuthRecord(unittest.TestCase):
    def test_success_word_is_not_an_auth_failure(self) -> None:
        from app.diagnose import _auth_category

        self.assertEqual(_auth_category("OTP 인증에 성공했습니다"), "")
        self.assertEqual(_auth_category("비밀번호"), "")
        self.assertEqual(_auth_category("비밀번호가 올바르지 않습니다"), "credential")

    def test_failure_and_time_must_be_on_the_same_line(self) -> None:
        from app.diagnose import _auth_from_logs
        from app.user_info import UserCaseInfo, clear_user_info_cache, save_user_info
        from tests.support_paths import isolated_f5_paths

        excerpt = "\n".join(
            [
                "2026-12-17 05:00 OTP 인증에 성공했습니다",
                "2026-01-01 00:00 OTP 인증에 실패했습니다",
            ]
        )
        with isolated_f5_paths():
            clear_user_info_cache()
            save_user_info(
                UserCaseInfo(
                    user_id="u",
                    vpn_domain="vpn.example.com",
                    issue_time="2026-12-17 05:00",
                    symptom="",
                    error_text="",
                )
            )
            kind = _auth_from_logs(excerpt)
        self.assertEqual(kind, "")


class TestSecretRedaction(unittest.TestCase):
    def test_user_info_file_hides_password_and_redirect_token(self) -> None:
        from app.user_info import UserCaseInfo, clear_user_info_cache, redact_sensitive_text, save_user_info
        from tests.support_paths import isolated_f5_paths

        raw = (
            "password=Secret123 OTP: Abcd1234 SAMLResponse=payloadXX "
            "https://vpn.example.com/login?token=abc123&next=ok#id_token=frag"
        )
        with isolated_f5_paths():
            clear_user_info_cache()
            _json_path, txt_path = save_user_info(
                UserCaseInfo(
                    user_id="u",
                    vpn_domain="vpn.example.com",
                    issue_time="발생 시각 모름",
                    issue_time_unknown=True,
                    symptom="",
                    error_text=raw,
                )
            )
            saved = txt_path.read_text(encoding="utf-8-sig")
        self.assertNotIn("Secret123", saved)
        self.assertNotIn("abc123", saved)
        self.assertNotIn("Abcd1234", saved)
        self.assertNotIn("payloadXX", saved)
        self.assertNotIn("frag", saved)
        self.assertIn("(숨김)", saved)
        self.assertIn("XYZ", redact_sensitive_text("알 수 없는 고유 오류 XYZ"))


class TestUnrelatedRepair(unittest.TestCase):
    def test_auth_and_component_gap_does_not_reinstall(self) -> None:
        from app.diagnose import CheckResult, DiagnosisReport
        from app.judgment import judge

        report = DiagnosisReport(
            "browser_vpn",
            "연결",
            [
                CheckResult(
                    "component_files",
                    "구성 요소",
                    "pc_issue",
                    "구성 요소가 없습니다.",
                    facts={"component_gap": "missing"},
                ),
                CheckResult(
                    "error_message_hint",
                    "오류",
                    "needs_admin",
                    "비밀번호 오류",
                    facts={"auth_cause": "credential"},
                ),
            ],
        )
        ids = [item.action_id for item in judge(report).advice]
        self.assertIn("collect_logs", ids)
        self.assertNotIn("reinstall_edge_client", ids)
        self.assertNotIn("restart_f5_services", ids)
