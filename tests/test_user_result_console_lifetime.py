"""Regression: UserResultPage console must survive body rebuild + DeferredDelete."""

from __future__ import annotations

import os
import unittest

from tests.qt_support import QtTestCase

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _flush_deferred_deletes(app) -> None:
    from PyQt6.QtCore import QCoreApplication, QEvent

    # Process posted DeferredDelete events so deleteLater() actually destroys widgets.
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def _console_alive(page) -> bool:
    from PyQt6 import sip

    return page.console is not None and not sip.isdeleted(page.console)


def _sample_report(symptom_id: str = "no_internet_after", title: str = "VPN 연결 후 인터넷"):
    from app.diagnose import CheckResult, DiagnosisReport

    report = DiagnosisReport(symptom_id=symptom_id, symptom_title=title, started_at="t0")
    report.results.append(
        CheckResult("vpn_tunnel_state", "VPN 연결 상태", "ok", "연결됨", "tech")
    )
    report.results.append(
        CheckResult("dns_public", "공인 DNS", "ok", "정상", "tech")
    )
    return report


class TestConsoleLifetime(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_repeated_show_report_keeps_console_after_deferred_delete(self) -> None:
        from app.pages.user_result import UserResultPage

        page = UserResultPage()
        page.show()
        page.show_report(_sample_report("no_internet_after"))
        page.console.appendPlainText("first-run-marker")
        _flush_deferred_deletes(self.app)
        self.assertTrue(_console_alive(page))

        page.show_report(_sample_report("no_internal", "사내 시스템"))
        _flush_deferred_deletes(self.app)
        self.assertTrue(_console_alive(page))
        # New diagnosis clears log unless preserve_console
        self.assertNotIn("first-run-marker", page.console.toPlainText())
        page.console.appendPlainText("second-run-marker")
        self.assertIn("second-run-marker", page.console.toPlainText())

    def test_preserve_console_across_post_recovery_rediagnosis(self) -> None:
        from app.pages.user_result import UserResultPage

        page = UserResultPage()
        page.show()
        page.show_report(_sample_report())
        page.console.appendPlainText("keep-me-across-recheck")
        before = page.console.toPlainText()

        page.show_report(_sample_report(), preserve_console=True, show_outcome=True)
        _flush_deferred_deletes(self.app)
        self.assertTrue(_console_alive(page))
        text = page.console.toPlainText()
        self.assertIn("keep-me-across-recheck", text)
        self.assertIn("복구 후 다시 점검", text)
        self.assertTrue(len(text) >= len(before))

    def test_reset_for_new_session_clears_log_and_survives_delete(self) -> None:
        from app.pages.user_result import UserResultPage
        from app.pages.vpn_wizard import VpnWizardPage

        page = UserResultPage()
        page.show()
        page.show_report(_sample_report())
        page.console.appendPlainText("should-clear-on-new-start")
        _flush_deferred_deletes(self.app)

        page.reset_for_new_session()
        _flush_deferred_deletes(self.app)
        self.assertTrue(_console_alive(page))
        self.assertEqual(page.console.toPlainText().strip(), "")

        # Wizard path used by home "새로 시작"
        wiz = VpnWizardPage()
        wiz.result_page.show_report(_sample_report("slow", "속도"))
        wiz.result_page.console.appendPlainText("wizard-log")
        wiz.begin_new_session()
        _flush_deferred_deletes(self.app)
        self.assertTrue(_console_alive(wiz.result_page))
        self.assertEqual(wiz.result_page.console.toPlainText().strip(), "")

    def test_switch_symptom_then_recheck_same_console(self) -> None:
        from app.pages.user_result import UserResultPage

        page = UserResultPage()
        page.show()
        for sid, title in (
            ("no_internet_after", "인터넷"),
            ("browser_vpn", "연결 안 됨"),
            ("stuck_initializing", "초기화"),
            ("no_internet_after", "인터넷 재점검"),
        ):
            page.show_report(_sample_report(sid, title))
            _flush_deferred_deletes(self.app)
            self.assertTrue(_console_alive(page), sid)
            page.console.appendPlainText(f"log-{sid}")
            self.assertIn(f"log-{sid}", page.console.toPlainText())


if __name__ == "__main__":
    unittest.main()
