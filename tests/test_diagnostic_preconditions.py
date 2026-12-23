"""Diagnostic preconditions, connection mismatches, and recovery restrictions."""

from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.diag_context import clear_diag_context, set_vpn_link_answer
from app.diagnose import CheckResult, DiagnosisReport, run_diagnosis
from app.judgment import execution_allowed, judge, screen_kind
from app.user_symptoms import SYMPTOMS, get_symptom
from tests.qt_support import QtTestCase


POST_CHECKS = (
    "vpn_tunnel_state",
    "routing_default",
    "dns_public",
    "https_public",
    "proxy_settings",
    "internet_basic",
    "post_disconnect_net_hint",
)


def _tunnel(state: str):
    return mock.patch(
        "app.vpn_monitor.probe_vpn_tunnel_state",
        return_value=(state, [f"state={state}"]),
    )


def _network_ok(cid: str) -> CheckResult:
    return CheckResult(cid, cid, "ok", "ok")


class PostDisconnectPrecondition(unittest.TestCase):
    def setUp(self) -> None:
        clear_diag_context()

    def tearDown(self) -> None:
        clear_diag_context()

    def _run(self, detected: str, answer: str, final: str | None = None) -> DiagnosisReport:
        set_vpn_link_answer(answer)
        states = [detected]
        if final is not None:
            states.append(final)

        def probe():
            state = states.pop(0) if len(states) > 1 else states[0]
            return state, [f"state={state}"]

        checks = {cid: (lambda _log=None, cid=cid: _network_ok(cid)) for cid in POST_CHECKS if cid != "vpn_tunnel_state"}
        with mock.patch("app.vpn_monitor.probe_vpn_tunnel_state", side_effect=probe):
            with mock.patch.dict("app.diagnose.CHECKS", checks):
                return run_diagnosis("post_disconnect_net", "VPN 종료 후 인터넷이 안 돼요", POST_CHECKS)

    def _advice(self, report: DiagnosisReport) -> list[str]:
        return [item.action_id for item in judge(report).advice]

    def test_disconnected_runs_post_disconnect_checks(self) -> None:
        report = self._run("disconnected", "disconnected")
        statuses = {item.id: item.status for item in report.results}
        self.assertEqual(statuses["vpn_tunnel_state"], "info")
        self.assertNotEqual(statuses["https_public"], "skip")
        self.assertEqual(self._advice(report), [])

    def test_unknown_answer_uses_detected_disconnection(self) -> None:
        report = self._run("disconnected", "unknown")
        statuses = {item.id: item.status for item in report.results}
        self.assertNotEqual(statuses["dns_public"], "skip")

    def test_connected_selection_blocks_checks_and_recovery(self) -> None:
        report = self._run("connected", "connected")
        statuses = {item.id: item.status for item in report.results}
        for cid in POST_CHECKS[1:]:
            self.assertEqual(statuses[cid], "skip", cid)
        self.assertEqual(self._advice(report), [])
        self.assertIn("종료", judge(report).user_summary)
        self.assertFalse(execution_allowed(report, "flush_dns")[0])

    def test_unknown_detection_is_not_treated_as_disconnected(self) -> None:
        for answer in ("unknown", "disconnected"):
            with self.subTest(answer=answer):
                report = self._run("unknown", answer)
                statuses = {item.id: item.status for item in report.results}
                self.assertEqual(statuses["https_public"], "skip")
                self.assertEqual(self._advice(report), [])
                self.assertNotEqual(screen_kind(report), "N")

    def test_user_and_detection_mismatch_requires_confirmation(self) -> None:
        cases = (("connected", "disconnected"), ("disconnected", "connected"))
        for detected, answer in cases:
            with self.subTest(detected=detected, answer=answer):
                report = self._run(detected, answer)
                tunnel = next(item for item in report.results if item.id == "vpn_tunnel_state")
                self.assertEqual(tunnel.facts.get("mismatch"), "yes")
                statuses = {item.id: item.status for item in report.results}
                self.assertEqual(statuses["routing_default"], "skip")
                self.assertEqual(self._advice(report), [])
                self.assertIn("달라", judge(report).user_summary)

    def test_reconnection_during_diagnosis_discards_post_disconnect_result(self) -> None:
        set_vpn_link_answer("disconnected")
        calls = {"n": 0}

        def probe():
            calls["n"] += 1
            # Initial tunnel check and checks that probe the tunnel see disconnected.
            # The final reevaluation sees a reconnection.
            if calls["n"] >= 2:
                return "connected", ["reconnected"]
            return "disconnected", ["disconnected"]

        checks = {
            cid: (lambda _log=None, cid=cid: CheckResult(cid, cid, "suspect", "조회 실패", facts={"dns_cause": "lookup_failed"} if cid == "dns_public" else {}))
            for cid in POST_CHECKS
            if cid != "vpn_tunnel_state"
        }
        with mock.patch("app.vpn_monitor.probe_vpn_tunnel_state", side_effect=probe):
            with mock.patch.dict("app.diagnose.CHECKS", checks):
                report = run_diagnosis("post_disconnect_net", "VPN 종료 후", POST_CHECKS)
        tunnel = next(item for item in report.results if item.id == "vpn_tunnel_state")
        self.assertEqual(tunnel.facts.get("state_changed"), "yes")
        self.assertEqual(self._advice(report), [])
        self.assertTrue(all(item.status == "skip" for item in report.results if item.id in POST_CHECKS[1:]))

    def test_dns_failure_does_not_claim_dns_configuration_fault(self) -> None:
        from app.diagnose import check_dns_public

        with mock.patch("app.diagnose.socket.getaddrinfo", side_effect=OSError("lookup failed")):
            result = check_dns_public()
        self.assertEqual(result.facts.get("cache_corrupt"), "no")
        self.assertNotIn("설정이 잘못", result.user_detail)
        report = DiagnosisReport(
            symptom_id="post_disconnect_net",
            symptom_title="VPN 종료 후",
            results=[
                CheckResult("vpn_tunnel_state", "VPN 연결 상태", "info", "미연결", facts={"tunnel": "disconnected"}),
                result,
            ],
        )
        for advice in judge(report).advice:
            self.assertNotIn("설정에 문제가 있습니다", advice.reason)


class SymptomConnectionStates(unittest.TestCase):
    def tearDown(self) -> None:
        clear_diag_context()

    def test_all_thirteen_user_symptoms_have_checks(self) -> None:
        visible = [sym.id for sym in SYMPTOMS if sym.user_visible]
        visible.append("full_scan")
        self.assertEqual(len(visible), 13)
        for sid in visible:
            sym = get_symptom(sid)
            self.assertIsNotNone(sym)
            self.assertTrue(sym.check_ids, sid)

    def test_connected_premised_symptoms_skip_destination_when_disconnected(self) -> None:
        for sid in ("no_internet_after", "no_internal"):
            sym = get_symptom(sid)
            assert sym is not None
            clear_diag_context()
            set_vpn_link_answer("disconnected")
            with _tunnel("disconnected"):
                report = run_diagnosis(sid, sym.title, sym.check_ids)
            skipped = [
                item for item in report.results
                if item.status == "skip" and str(item.facts.get("vpn_gate") or "") == "disconnected"
            ]
            self.assertTrue(skipped, sid)
            self.assertNotEqual(screen_kind(report), "N", sid)

    def test_mismatch_is_recorded_for_symptoms_that_check_connection(self) -> None:
        for sid in ("no_internet_after", "no_internal", "disconnect_reconnect", "slow", "post_disconnect_net"):
            sym = get_symptom(sid)
            assert sym is not None
            clear_diag_context()
            set_vpn_link_answer("connected")
            with _tunnel("disconnected"):
                report = run_diagnosis(sid, sym.title, sym.check_ids)
            tunnel = next(item for item in report.results if item.id == "vpn_tunnel_state")
            self.assertEqual(tunnel.facts.get("mismatch"), "yes", sid)

    def test_unknown_actual_state_skips_connection_premised_destinations(self) -> None:
        from app.diag_context import SLOW_SCOPE_CONNECT, SLOW_SCOPE_INTERNET, set_slow_scope

        for sid in ("no_internet_after", "no_internal", "slow"):
            for answer in ("connected", "unknown", "disconnected"):
                sym = get_symptom(sid)
                assert sym is not None
                clear_diag_context()
                set_vpn_link_answer(answer)
                if sid == "slow":
                    set_slow_scope(SLOW_SCOPE_INTERNET)
                with _tunnel("unknown"):
                    report = run_diagnosis(sid, sym.title, sym.check_ids)
                skipped = [
                    item for item in report.results
                    if item.status == "skip" and str(item.facts.get("vpn_gate") or "") == "unknown"
                ]
                self.assertTrue(skipped, f"{sid} answer={answer}")
                self.assertNotIn("flush_dns", [item.action_id for item in judge(report).advice])
                self.assertNotEqual(screen_kind(report), "N", sid)

        clear_diag_context()
        set_vpn_link_answer("disconnected")
        set_slow_scope(SLOW_SCOPE_CONNECT)
        sym = get_symptom("slow")
        assert sym is not None
        from app.diag_context import filter_symptom_check_ids

        with _tunnel("unknown"):
            report = run_diagnosis("slow", sym.title, filter_symptom_check_ids("slow", sym.check_ids))
        self.assertFalse(
            any(str(item.facts.get("vpn_gate") or "") == "unknown" for item in report.results)
        )

    def test_connection_failure_symptoms_are_not_gated_by_unknown_tunnel(self) -> None:
        for sid in ("stuck_initializing", "browser_vpn", "disconnect_reconnect"):
            sym = get_symptom(sid)
            assert sym is not None
            clear_diag_context()
            set_vpn_link_answer("unknown")
            with _tunnel("unknown"):
                report = run_diagnosis(sid, sym.title, sym.check_ids)
            self.assertFalse(
                any(str(item.facts.get("vpn_gate") or "") == "unknown" for item in report.results),
                sid,
            )

    def test_ping_failure_text_does_not_declare_internet_outage(self) -> None:
        from app.diagnose import check_internet_basic

        with mock.patch("app.diagnose._run", return_value=(1, "Request timed out.")):
            result = check_internet_basic()
        self.assertIn("인터넷 장애라고 볼 수는 없어요", result.user_detail)


class ExecutionStateCheck(unittest.TestCase):
    def test_execution_allowed_does_not_query_live_vpn_state(self) -> None:
        report = DiagnosisReport(
            symptom_id="post_disconnect_net",
            symptom_title="VPN 종료 후",
            results=[
                CheckResult(
                    "vpn_tunnel_state",
                    "VPN 연결 상태",
                    "info",
                    "미연결",
                    facts={"tunnel": "disconnected"},
                ),
                CheckResult(
                    "dns_public",
                    "인터넷 이름 조회",
                    "suspect",
                    "조회 실패",
                    facts={"dns_cause": "lookup_failed"},
                ),
            ],
        )
        with mock.patch(
            "app.vpn_monitor.probe_vpn_tunnel_state",
            side_effect=AssertionError("UI execution check queried VPN state"),
        ):
            execution_allowed(report, "flush_dns")

    def test_live_state_check_blocks_when_vpn_is_connected_or_unknown(self) -> None:
        from app.judgment import post_disconnect_live_state_allowed

        report = DiagnosisReport(
            symptom_id="post_disconnect_net",
            symptom_title="VPN 종료 후",
            results=[
                CheckResult(
                    "vpn_tunnel_state",
                    "VPN 연결 상태",
                    "info",
                    "미연결",
                    facts={"tunnel": "disconnected"},
                )
            ],
        )
        for state, expected in (("disconnected", True), ("connected", False), ("unknown", False)):
            with self.subTest(state=state), _tunnel(state):
                allowed, _reason = post_disconnect_live_state_allowed(report, "flush_dns")
                self.assertEqual(allowed, expected)
        with _tunnel("connected"):
            allowed, _reason = post_disconnect_live_state_allowed(report, "collect_logs")
            self.assertTrue(allowed)

    def test_worker_rechecks_state_before_running_recovery(self) -> None:
        from app.worker import ActionWorker, Step

        report = DiagnosisReport(
            symptom_id="post_disconnect_net",
            symptom_title="VPN 종료 후",
            results=[
                CheckResult(
                    "vpn_tunnel_state",
                    "VPN 연결 상태",
                    "info",
                    "미연결",
                    facts={"tunnel": "disconnected"},
                )
            ],
        )
        worker = ActionWorker()
        worker.require_post_disconnect = True
        worker.post_disconnect_report = report
        worker.post_disconnect_action = "flush_dns"
        called = []
        outcomes = []
        worker.finished_detail.connect(lambda ok, outcome: outcomes.append(outcome))
        with _tunnel("connected"), mock.patch.dict(
            "app.actions.ACTIONS",
            {"flush_dns": lambda _log: called.append("ran")},
        ):
            worker.run_steps([Step("flush_dns", "DNS")])
        self.assertEqual(called, [])
        self.assertEqual(outcomes, ["not_started"])
        self.assertTrue(worker.post_disconnect_blocked)


class PostDisconnectUiGate(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_connected_selection_shows_disconnect_guidance_and_disables_start(self) -> None:
        from app.pages.issue_hub import IssueHubPage

        page = IssueHubPage()
        page._on_select("post_disconnect_net")
        page._open_precheck()
        page.radio_link_yes.setChecked(True)
        self.assertFalse(page.pre_start.isEnabled())
        self.assertFalse(page.disconnect_guide.isHidden())
        self.assertIn("종료", page.disconnect_guide_title.text())
        self.assertTrue(page.pre_connect_check.isHidden())

        page.radio_link_no.setChecked(True)
        self.assertTrue(page.pre_start.isEnabled())

        page.radio_link_unk.setChecked(True)
        self.assertTrue(page.pre_start.isEnabled())
        page.deleteLater()

    def test_selecting_symptom_emits_selection_for_status_reset(self) -> None:
        from app.pages.issue_hub import IssueHubPage

        page = IssueHubPage()
        seen: list[str] = []
        page.symptom_selected.connect(seen.append)
        page._on_select("not_running")
        self.assertEqual(seen, ["not_running"])
        page.deleteLater()


if __name__ == "__main__":
    unittest.main()
