"""STEP 6-1 — slow symptom precheck copy/scope and check filtering."""

from __future__ import annotations

import os
import unittest

from tests.qt_support import QtTestCase

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class TestSlowScopeContext(unittest.TestCase):
    def tearDown(self) -> None:
        from app.diag_context import clear_diag_context

        clear_diag_context()

    def test_slow_symptom_flags(self) -> None:
        from app.user_symptoms import get_symptom

        sym = get_symptom("slow")
        assert sym is not None
        self.assertTrue(sym.needs_slow_scope)
        self.assertFalse(sym.needs_internal_target)

    def test_filter_by_scope(self) -> None:
        from app.diag_context import (
            SLOW_SCOPE_CONNECT,
            SLOW_SCOPE_INTERNAL,
            SLOW_SCOPE_INTERNET,
            filter_symptom_check_ids,
            set_internal_target,
            set_slow_scope,
        )
        from app.user_symptoms import get_symptom

        sym = get_symptom("slow")
        assert sym is not None
        set_slow_scope(SLOW_SCOPE_CONNECT)
        ids = filter_symptom_check_ids("slow", sym.check_ids)
        self.assertIn("slow_scope_note", ids)
        self.assertNotIn("latency_https", ids)
        self.assertNotIn("latency_user_target", ids)

        set_slow_scope(SLOW_SCOPE_INTERNET)
        ids = filter_symptom_check_ids("slow", sym.check_ids)
        self.assertIn("latency_https", ids)
        self.assertNotIn("latency_user_target", ids)

        set_slow_scope(SLOW_SCOPE_INTERNAL)
        set_internal_target("")
        ids = filter_symptom_check_ids("slow", sym.check_ids)
        self.assertNotIn("latency_dns", ids)
        self.assertIn("latency_user_target", ids)  # no host → recorded as not checked

        set_internal_target("https://intranet.example.com")
        ids = filter_symptom_check_ids("slow", sym.check_ids)
        self.assertIn("latency_user_target", ids)
        self.assertNotIn("latency_https", ids)


class TestSlowPrecheckUi(QtTestCase):
    def test_slow_scope_radios_and_conditional_address(self) -> None:
        from PyQt6.QtWidgets import QApplication

        from app.pages.issue_hub import IssueHubPage

        app = QApplication.instance() or QApplication([])
        page = IssueHubPage()
        page.show()
        page._on_select("slow")  # noqa: SLF001
        self.assertTrue(page.open_precheck_for("slow", restore_answers=False))
        self.assertFalse(page.slow_scope_block.isHidden())
        self.assertTrue(page.target_block.isHidden())

        page.radio_slow_internal.setChecked(True)
        self.assertFalse(page.target_block.isHidden())
        self.assertIn("속도가 느린 업무 시스템", page.target_prompt.text())
        self.assertNotIn("접속되지 않는", page.target_prompt.text())

        page.radio_slow_internet.setChecked(True)
        self.assertTrue(page.target_block.isHidden())

        # no_internal still uses access-failure wording
        page._on_select("no_internal")  # noqa: SLF001
        page.open_precheck_for("no_internal", restore_answers=False)
        self.assertFalse(page.target_block.isHidden())
        self.assertIn("접속되지 않는", page.target_prompt.text())
        del app


class TestVpnDisconnectPrecheckGate(QtTestCase):
    def test_disconnected_hides_target_and_disables_start(self) -> None:
        from PyQt6.QtWidgets import QApplication

        from app.pages.issue_hub import IssueHubPage

        app = QApplication.instance() or QApplication([])
        page = IssueHubPage()
        page.show()
        page._on_select("no_internal")  # noqa: SLF001
        page.open_precheck_for("no_internal", restore_answers=False)
        self.assertFalse(page.target_block.isHidden())
        self.assertTrue(page.pre_start.isEnabled())
        self.assertTrue(page.disconnect_guide.isHidden())

        page.radio_link_no.setChecked(True)
        self.assertTrue(page.target_block.isHidden())
        self.assertFalse(page.pre_start.isEnabled())
        self.assertFalse(page.disconnect_guide.isHidden())
        self.assertFalse(page.pre_connect_check.isHidden())

        page.radio_link_yes.setChecked(True)
        self.assertFalse(page.target_block.isHidden())
        self.assertTrue(page.pre_start.isEnabled())
        self.assertTrue(page.disconnect_guide.isHidden())
        del app

    def test_slow_connect_delay_allows_start_while_disconnected(self) -> None:
        from PyQt6.QtWidgets import QApplication

        from app.pages.issue_hub import IssueHubPage

        app = QApplication.instance() or QApplication([])
        page = IssueHubPage()
        page.show()
        page._on_select("slow")  # noqa: SLF001
        page.open_precheck_for("slow", restore_answers=False)
        page.radio_link_no.setChecked(True)
        # No scope yet → still blocked (post-connect scopes need VPN)
        self.assertFalse(page.pre_start.isEnabled())

        page.radio_slow_connect.setChecked(True)
        self.assertTrue(page.pre_start.isEnabled())
        self.assertTrue(page.disconnect_guide.isHidden())
        self.assertTrue(page.target_block.isHidden())

        page.radio_slow_internet.setChecked(True)
        self.assertFalse(page.pre_start.isEnabled())
        self.assertFalse(page.disconnect_guide.isHidden())
        del app

    def test_stuck_initializing_not_gated(self) -> None:
        from PyQt6.QtWidgets import QApplication

        from app.pages.issue_hub import IssueHubPage
        from app.user_symptoms import get_symptom

        app = QApplication.instance() or QApplication([])
        page = IssueHubPage()
        page.show()
        sym = get_symptom("stuck_initializing")
        assert sym is not None
        # stuck has no vpn link question — list starts diagnosis directly
        self.assertFalse(page._needs_precheck("stuck_initializing"))  # noqa: SLF001

        page._on_select("disconnect_reconnect")  # noqa: SLF001
        page.open_precheck_for("disconnect_reconnect", restore_answers=False)
        page.radio_link_no.setChecked(True)
        self.assertTrue(page.pre_start.isEnabled())
        self.assertTrue(page.disconnect_guide.isHidden())
        del app


if __name__ == "__main__":
    unittest.main()
