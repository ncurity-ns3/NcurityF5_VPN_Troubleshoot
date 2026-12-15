"""STEP 6-1 follow-up — fault-sim UI safety, recovery codes, healthy sweep."""

from __future__ import annotations

import os
import unittest
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class TestProcessGuardBlocksRealRecovery(unittest.TestCase):
    def tearDown(self) -> None:
        from app.fault_sim.runtime import deactivate, get_runtime

        # Force full uninstall for test isolation
        rt = get_runtime()
        rt.process_guard = False
        deactivate(force=True)

    def test_soft_deactivate_keeps_mutation_block_under_guard(self) -> None:
        import app.actions as actions_mod
        import app.winproc as winproc_mod
        from app.fault_sim.hooks import get_hook_bundle
        from app.fault_sim.runtime import (
            activate,
            enable_process_guard,
            mutations_allowed,
            recovery_execution_allowed,
            soft_deactivate,
        )

        enable_process_guard()
        activate("f5_service_stopped")
        self.assertFalse(mutations_allowed())
        self.assertTrue(recovery_execution_allowed())

        soft_deactivate()
        self.assertFalse(mutations_allowed())
        self.assertFalse(recovery_execution_allowed())

        # ACTIONS still wrapped — calling restart must not touch real OS
        result = actions_mod.ACTIONS["restart_f5_services"](lambda _m: None)
        self.assertFalse(result.ok)
        self.assertIn("차단", result.message)

        r = winproc_mod.run_silent(["sc", "stop", "RasMan"], timeout=5)
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(
            any("sc stop" in c.lower() for c in get_hook_bundle().blocked_commands)
        )

    def test_no_state_blocks_recovery_even_if_action_callable(self) -> None:
        import app.actions as actions_mod
        from app.fault_sim.runtime import activate, enable_process_guard, soft_deactivate

        enable_process_guard()
        activate("healthy_pc")
        soft_deactivate()
        result = actions_mod.ACTIONS["reinstall_edge_client"](lambda _m: None)
        self.assertFalse(result.ok)
        self.assertEqual(result.status_code, "failed")


class TestRecoveryStatusCodes(unittest.TestCase):
    def test_recovery_outcome_codes(self) -> None:
        from tests.support_paths import isolated_f5_paths
        from app.fault_sim.harness import run_scenario

        cases = {
            "recovery_command_fail": "failed",
            "recovery_partial": "partial",
            "recovery_persist": "ok",
            "recovery_reboot_needed": "reboot_needed",
            "recovery_cancelled": "cancelled",
            "f5_service_stopped": "ok",
        }
        with isolated_f5_paths():
            for sid, want in cases.items():
                with self.subTest(sid=sid):
                    r = run_scenario(sid, include_recovery=True)
                    self.assertTrue(r.ok, r.errors)
                    self.assertEqual(r.recovery_status, want)


class TestHealthyAllSymptoms(unittest.TestCase):
    def test_no_destructive_on_major_symptoms(self) -> None:
        from tests.support_paths import isolated_f5_paths
        from app.fault_sim.harness import run_healthy_all_symptoms, summarize_results

        with isolated_f5_paths():
            results = run_healthy_all_symptoms()
        summary = summarize_results(results)
        if summary["failed"]:
            detail = "\n".join(f"{f['id']}: {f['errors']}" for f in summary["failures"])
            self.fail(f"healthy symptom sweep failed:\n{detail}")
        self.assertEqual(summary["passed"], summary["total"])
        self.assertGreaterEqual(summary["passed"], 8)

        by_id = {r.scenario_id: r for r in results}
        login = by_id["healthy_symptom__login_page_fail"]
        for cid in ("dns_vpn", "tcp_vpn", "tls_vpn", "https_vpn"):
            self.assertEqual(login.check_status.get(cid), "ok", login.check_status)
        slow = by_id["healthy_symptom__slow"]
        self.assertEqual(slow.check_status.get("latency_https"), "ok", slow.check_status)
        self.assertEqual(slow.check_status.get("latency_dns"), "ok", slow.check_status)


class TestNetFaultScenarios(unittest.TestCase):
    def test_independent_net_faults(self) -> None:
        from tests.support_paths import isolated_f5_paths
        from app.fault_sim.harness import run_scenario

        cases = {
            "net_all_ok_login": {"dns_vpn": "ok", "tcp_vpn": "ok", "tls_vpn": "ok", "https_vpn": "ok"},
            "vpn_dns_fail": {"dns_vpn": "suspect"},
            "vpn_tcp_fail": {"tcp_vpn": "suspect"},
            "vpn_tcp_timeout": {"tcp_vpn": "suspect"},
            "vpn_tls_fail": {"tls_vpn": "suspect", "https_vpn": "suspect"},
            "vpn_https_timeout": {"https_vpn": "suspect"},
            "vpn_http_403": {"https_vpn": "suspect", "dns_vpn": "ok"},
            "vpn_http_404": {"https_vpn": "suspect"},
            "vpn_http_500": {"https_vpn": "suspect"},
            "https_latency_slow": {"latency_https": "info"},
        }
        with isolated_f5_paths():
            for sid, want in cases.items():
                with self.subTest(sid=sid):
                    r = run_scenario(sid, include_recovery=False)
                    self.assertTrue(r.ok, r.errors)
                    for cid, status in want.items():
                        self.assertEqual(r.check_status.get(cid), status, r.check_status)

    def test_mock_urlopen_no_real_network_and_no_setsockopt_leak(self) -> None:
        from tests.support_paths import isolated_f5_paths
        from app.fault_sim.harness import _seed_user_info
        from app.fault_sim.runtime import activate, deactivate
        from app.diagnose import check_https_vpn, check_latency_https

        with isolated_f5_paths():
            activate("healthy_pc")
            try:
                _seed_user_info("vpn.example.com")
                https = check_https_vpn()
                lat = check_latency_https()
            finally:
                deactivate(force=True)
        self.assertEqual(https.status, "ok", https.tech_detail)
        self.assertEqual(lat.status, "ok", lat.tech_detail)
        blob = f"{https.tech_detail} {https.user_detail} {lat.tech_detail}"
        self.assertNotIn("setsockopt", blob)
        self.assertNotIn("AttributeError", blob)


class TestCompoundFaultsDetected(unittest.TestCase):
    def test_compound_checks_declared_faults(self) -> None:
        from tests.support_paths import isolated_f5_paths
        from app.fault_sim.harness import run_scenario

        with isolated_f5_paths():
            r = run_scenario("compound_install_dns", include_recovery=False)
        self.assertTrue(r.ok, r.errors)
        self.assertEqual(r.check_status.get("client_binary"), "pc_issue")
        self.assertEqual(r.check_status.get("f5_services"), "pc_issue")


class TestReconnectMonitorSequence(unittest.TestCase):
    def test_monitor_transitions(self) -> None:
        from tests.support_paths import isolated_f5_paths
        from app.fault_sim.harness import run_scenario

        with isolated_f5_paths():
            r = run_scenario("vpn_reconnect_loop", include_recovery=True)
        self.assertTrue(r.ok, r.errors)


class TestUiGuards(unittest.TestCase):
    def test_busy_blocks_soft_deactivate(self) -> None:
        from app.fault_sim.runtime import (
            activate,
            can_release_environment,
            clear_ui_guards,
            enable_process_guard,
            register_ui_guards,
            request_soft_deactivate,
        )

        enable_process_guard()
        activate("healthy_pc")
        register_ui_guards(busy_check=lambda: True, main_open_check=lambda: False)
        try:
            ok, reason = can_release_environment()
            self.assertFalse(ok)
            self.assertIn("Worker", reason)
            ok2, _ = request_soft_deactivate()
            self.assertFalse(ok2)
        finally:
            clear_ui_guards()
            from app.fault_sim.runtime import get_runtime, deactivate

            get_runtime().process_guard = False
            deactivate(force=True)

    def test_main_open_blocks_soft_deactivate(self) -> None:
        from app.fault_sim.runtime import (
            activate,
            clear_ui_guards,
            enable_process_guard,
            register_ui_guards,
            request_soft_deactivate,
            get_runtime,
            deactivate,
        )

        enable_process_guard()
        activate("healthy_pc")
        register_ui_guards(busy_check=lambda: False, main_open_check=lambda: True)
        try:
            ok, reason = request_soft_deactivate()
            self.assertFalse(ok)
            self.assertIn("MainWindow", reason)
        finally:
            clear_ui_guards()
            get_runtime().process_guard = False
            deactivate(force=True)


class TestWindowTitle(unittest.TestCase):
    def test_title_contains_mock_marker(self) -> None:
        from app.fault_sim.runtime import activate, deactivate, window_title_for_scenario

        activate("healthy_pc")
        try:
            title = window_title_for_scenario()
            self.assertIn("모의 테스트", title)
            self.assertIn("1.9.5", title)
            self.assertIn("정상 PC", title)
        finally:
            deactivate(force=True)


class TestUiThemeBootstrap(unittest.TestCase):
    def test_cmd_ui_applies_theme_symbols(self) -> None:
        """Smoke: UI entry imports theme helpers used by main.py (no elevate)."""
        import scripts.run_fault_sim as rfs

        src = open(rfs.__file__, encoding="utf-8").read()
        self.assertIn("apply_theme", src)
        self.assertIn("setApplicationName", src)
        self.assertIn("enable_process_guard", src)
        self.assertNotIn("elevate_and_exit", src)


if __name__ == "__main__":
    unittest.main()
