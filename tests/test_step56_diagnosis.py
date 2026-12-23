"""STEP 5-6 — diagnosis mapping, judgment, and UI regression."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from tests.qt_support import QtTestCase

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class TestAuthFailNoAutoRecovery(unittest.TestCase):
    def test_auth_fail_has_no_pc_recovery_map(self) -> None:
        from app.user_symptoms import get_symptom
        from app.pages.user_result import compute_recommended_actions
        from app.diagnose import CheckResult, DiagnosisReport

        sym = get_symptom("auth_fail")
        assert sym is not None
        self.assertEqual(sym.recommended_map, {})
        report = DiagnosisReport(
            symptom_id="auth_fail",
            symptom_title=sym.title,
            results=[
                CheckResult(
                    "auth_policy_guidance",
                    "인증 정책 안내",
                    "needs_admin",
                    "PC에서 판정 불가",
                )
            ],
        )
        self.assertEqual(compute_recommended_actions(report), [])


class TestErrorTextField(unittest.TestCase):
    def test_error_message_uses_error_text_not_symptom(self) -> None:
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
                    symptom="기타 전달 내용",
                    error_text="",
                )
            )
            clear_user_info_cache()
            r = check_error_message_hint()
            self.assertEqual(r.status, "skip")

            save_user_info(
                UserCaseInfo(
                    user_id="u",
                    vpn_domain="vpn.example.com",
                    issue_time="발생 시각 모름",
                    issue_time_unknown=True,
                    symptom="서버에 연결할 수 없습니다",
                    error_text="알 수 없는 고유 오류 XYZ",
                )
            )
            clear_user_info_cache()
            r2 = check_error_message_hint()
            self.assertEqual(r2.status, "info")
            self.assertIn("XYZ", r2.tech_detail)
            self.assertNotEqual(r2.status, "pc_issue")


class TestEndpointOptional(unittest.TestCase):
    def test_missing_opswat_is_info_not_pc_issue(self) -> None:
        from app.diagnose import check_endpoint_inspect_hint
        from app.f5_components import ComponentInfo, STATUS_NOT_INSTALLED

        comps = [
            ComponentInfo(
                name="Endpoint Security",
                present=False,
                status=STATUS_NOT_INSTALLED,
                reason="미설치",
            ),
            ComponentInfo(
                name="OPSWAT Integration Libraries",
                present=False,
                status=STATUS_NOT_INSTALLED,
                reason="미설치",
            ),
        ]
        with patch("app.diagnose._get_components", return_value=comps):
            r = check_endpoint_inspect_hint()
        self.assertEqual(r.status, "info")
        self.assertEqual(r.fix_action, "")


class TestBrowserHelperOptional(unittest.TestCase):
    def test_missing_helper_is_info(self) -> None:
        from app.diagnose import check_browser_helper_hint
        from app.diag_context import clear_diag_context, set_access_path

        clear_diag_context()
        set_access_path("client")
        with patch("app.diagnose._get_components", return_value=[]):
            r = check_browser_helper_hint()
        self.assertEqual(r.status, "info")
        self.assertNotEqual(r.status, "pc_issue")


class TestAdminElevationNotPcIssue(unittest.TestCase):
    def test_admin_elevation_info(self) -> None:
        from app.diagnose import check_admin_elevation

        with patch("ctypes.windll.shell32.IsUserAnAdmin", return_value=0):
            r = check_admin_elevation()
        self.assertEqual(r.status, "info")


class TestHttpsVpnNotPcIssue(unittest.TestCase):
    def test_https_failure_is_suspect(self) -> None:
        from app.diagnose import check_https_vpn

        with patch("app.resolve.resolve_vpn_fqdn", return_value=("vpn.example.com", "user_info")):
            with patch("app.diagnose.urlopen", side_effect=OSError("timed out")):
                r = check_https_vpn()
        self.assertEqual(r.status, "suspect")
        self.assertNotEqual(r.status, "pc_issue")


class TestInternalTargetUser(unittest.TestCase):
    def test_skip_without_target(self) -> None:
        from app.diag_context import clear_diag_context, set_internal_target
        from app.diagnose import check_internal_target_user, check_dns_user_target

        clear_diag_context()
        set_internal_target("", unknown=False)
        r = check_internal_target_user()
        self.assertEqual(r.status, "skip")
        self.assertTrue(r.blocks_followup)
        self.assertNotIn("config.json", r.user_detail.lower())
        self.assertEqual(check_dns_user_target().status, "skip")

    def test_unknown_address_skip(self) -> None:
        from app.diag_context import clear_diag_context, set_internal_target
        from app.diagnose import check_internal_target_user

        clear_diag_context()
        set_internal_target("", unknown=False)
        r = check_internal_target_user()
        self.assertEqual(r.status, "skip")
        self.assertIn("입력하지 않아", r.user_detail)
        self.assertIn("확인하지 않았", r.user_detail)


class TestHeadlineSkip(unittest.TestCase):
    def test_material_skip_avoids_all_ok_headline(self) -> None:
        from app.diagnose import CheckResult, DiagnosisReport

        # Empty destination skip is non-material; a core skip still changes the headline
        empty_dest = DiagnosisReport(
            symptom_id="no_internal",
            symptom_title="사내",
            results=[
                CheckResult("vpn_adapter", "어댑터", "ok", "설치됨"),
                CheckResult(
                    "internal_target_user",
                    "업무 시스템 주소",
                    "skip",
                    "주소 미입력",
                    blocks_followup=True,
                ),
            ],
        )
        self.assertTrue(empty_dest.has_material_skip)
        self.assertIn("점검하지 못", empty_dest.headline())

        report = DiagnosisReport(
            symptom_id="login_page_fail",
            symptom_title="로그인 화면",
            results=[
                CheckResult("vpn_adapter", "어댑터", "ok", "설치됨"),
                CheckResult(
                    "vpn_fqdn_config",
                    "VPN 접속 주소",
                    "skip",
                    "주소 설정 확인 불가",
                    blocks_followup=True,
                ),
            ],
        )
        self.assertTrue(report.has_material_skip)
        self.assertIn("점검하지 못", report.headline())


class TestTunnelStateApi(unittest.TestCase):
    def test_probe_returns_known_states(self) -> None:
        from app.vpn_monitor import probe_vpn_tunnel_state

        state, evidence = probe_vpn_tunnel_state()
        self.assertIn(state, ("connected", "disconnected", "unknown"))
        self.assertTrue(evidence)


class TestUiSmoke56(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_user_info_field_order_and_network(self) -> None:
        from app.pages.user_info_page import UserInfoPage, _NETWORK_ENV_OPTIONS

        page = UserInfoPage()
        self.assertEqual(page.save_btn.text(), "다음")
        texts = [page.network_env.itemText(i) for i in range(page.network_env.count())]
        self.assertNotIn("인터넷 연결 환경을 선택해 주세요", texts)
        self.assertNotIn("기타", texts)
        for opt in _NETWORK_ENV_OPTIONS:
            self.assertIn(opt, texts)
        self.assertEqual(page.network_env.currentIndex(), -1)
        self.assertTrue(hasattr(page, "issue_date"))
        self.assertTrue(hasattr(page, "issue_time"))

    def test_issue_hub_hides_endpoint(self) -> None:
        from app.pages.issue_hub import IssueHubPage

        page = IssueHubPage()
        self.assertNotIn("endpoint_check", page._cards)
        self.assertIn("login_page_fail", page._cards)
        page._on_select("no_internal")
        self.assertEqual(page.start_btn.text(), "다음")
        page._on_primary()
        self.assertEqual(page.stack.currentIndex(), 1)
        self.assertFalse(page.target_block.isHidden())

    def test_precheck_requires_explicit_answer(self) -> None:
        from app.pages.issue_hub import IssueHubPage

        page = IssueHubPage()
        page._on_select("no_internet_after")
        page._open_precheck()
        page._on_pre_start()
        self.assertFalse(page.pre_err.isHidden())
        self.assertEqual(page.stack.currentIndex(), 1)


if __name__ == "__main__":
    unittest.main()
