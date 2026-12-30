"""User-facing result wording and post-recovery card composition."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

from app.diagnose import CheckResult, DiagnosisReport
from app.pages.user_result import UserResultPage, post_recovery_message
from tests.qt_support import QtTestCase


def _labels(page: UserResultPage) -> list[str]:
    return [w.text() for w in page.findChildren(QLabel) if w.isVisible()]


def _buttons(page: UserResultPage) -> list[str]:
    return [w.text() for w in page.findChildren(QPushButton) if w.isVisible()]


class PostRecoveryCopyTests(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_device_recovery_uses_requested_title_and_buttons(self) -> None:
        page = UserResultPage()
        report = DiagnosisReport(
            symptom_id="stuck_initializing",
            symptom_title="'초기화 중' 화면에서 멈춰요",
            results=[
                CheckResult(
                    "wan_miniport_hint",
                    "VPN 연결 장치",
                    "ok",
                    "VPN 연결에 필요한 Windows 장치 8개가 모두 정상 상태예요.",
                    "WAN Miniport 8/8",
                )
            ],
        )
        page.show_report(
            report,
            preserve_console=True,
            show_outcome=True,
            post_check_completed=True,
            recovery_action="repair_wan_miniport",
            recovery_outcome="ok",
        )
        page.show()
        self.app.processEvents()
        labels = _labels(page)
        self.assertEqual(page.outcome_title.text(), "복구 작업이 끝났어요")
        self.assertIn(
            "VPN 연결에 필요한 Windows 장치가 정상 상태로 확인되었어요.",
            page.outcome_hint.text(),
        )
        self.assertFalse(any("복구 작업 후 재점검이 끝났습니다" in text for text in labels))
        self.assertFalse(any("복구 후 점검을 마쳤어요" in text for text in labels))
        self.assertEqual(sum(text == "복구 작업이 끝났어요" for text in labels), 1)
        buttons = _buttons(page)
        self.assertIn("문제가 해결되었어요", buttons)
        self.assertIn("아직 문제가 있어요", buttons)
        self.assertEqual(buttons.count("다시 점검하기"), 1)
        page.close()

    def test_recovery_body_changes_with_action_and_outcome(self) -> None:
        dns_title, dns_body = post_recovery_message(
            symptom_id="login_page_fail",
            action_id="flush_dns",
            outcome="ok",
            post_check_completed=True,
        )
        device_title, device_body = post_recovery_message(
            symptom_id="stuck_initializing",
            action_id="repair_wan_miniport",
            outcome="ok",
            post_check_completed=True,
            device_ok=True,
        )
        fail_title, _fail_body = post_recovery_message(
            symptom_id="not_running",
            action_id="restart_f5_services",
            outcome="failed",
            post_check_completed=True,
        )
        reboot_title, reboot_body = post_recovery_message(
            symptom_id="post_disconnect_net",
            action_id="netsh_reset",
            outcome="reboot_needed",
            reboot_needed=True,
        )
        self.assertEqual(dns_title, "복구 작업이 끝났어요")
        self.assertEqual(device_title, "복구 작업이 끝났어요")
        self.assertNotEqual(dns_body, device_body)
        self.assertIn("로그인 화면", dns_body)
        self.assertEqual(fail_title, "복구 작업을 끝내지 못했어요")
        self.assertEqual(reboot_title, "PC를 다시 시작해 주세요")
        self.assertIn("PC를 다시 시작", reboot_body)
        for text in (dns_body, device_body, reboot_body):
            self.assertNotIn("복구 명령", text)
            self.assertNotIn("검사 값", text)

    def test_reboot_screen_does_not_repeat_previous_result_card(self) -> None:
        page = UserResultPage()
        report = DiagnosisReport(
            symptom_id="post_disconnect_net",
            symptom_title="VPN 종료 후 인터넷이 안 돼요",
            results=[
                CheckResult(
                    "routing_default",
                    "기본 경로",
                    "suspect",
                    "네트워크 연결 경로를 확인해야 해요.",
                    "",
                )
            ],
        )
        page.show_report(
            report,
            show_outcome=True,
            reboot_needed=True,
            recovery_action="netsh_reset",
            recovery_outcome="reboot_needed",
        )
        page.show()
        self.app.processEvents()
        labels = _labels(page)
        self.assertEqual(page.outcome_title.text(), "PC를 다시 시작해 주세요")
        self.assertFalse(any(text == "점검에서 확인된 내용이 있어요" for text in labels))
        self.assertFalse(page.reboot_hint.isVisible())
        page.close()


if __name__ == "__main__":
    unittest.main()
