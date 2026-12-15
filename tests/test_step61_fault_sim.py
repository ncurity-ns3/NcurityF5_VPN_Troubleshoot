"""STEP 6-1 — fault simulation harness regression."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class TestFaultSimCatalog(unittest.TestCase):
    def test_required_scenarios_present(self) -> None:
        from app.fault_sim.scenarios import SCENARIOS

        required = {
            "healthy_pc",
            "edge_not_installed",
            "edge_binary_missing",
            "components_missing",
            "f5_service_stopped",
            "service_disabled",
            "wan_missing",
            "wan_duplicate",
            "wan_error",
            "cert_trust_error",
            "vpn_dns_fail",
            "vpn_tcp_fail",
            "vpn_tcp_timeout",
            "vpn_tls_fail",
            "vpn_https_timeout",
            "vpn_http_403",
            "vpn_http_404",
            "vpn_http_500",
            "https_latency_slow",
            "net_all_ok_login",
            "auth_fail",
            "no_internet_after_vpn",
            "no_internal_access",
            "vpn_connected",
            "vpn_disconnected",
            "vpn_tunnel_query_fail",
            "vpn_reconnect_loop",
            "post_disconnect_net",
            "admin_missing",
            "check_timeout",
            "check_parse_fail",
            "compound_install_dns",
            "policy_internet_false_positive",
            "recovery_command_fail",
            "recovery_partial",
            "recovery_persist",
            "recovery_reboot_needed",
            "recovery_cancelled",
        }
        self.assertTrue(required.issubset(set(SCENARIOS)))


class TestFaultSimSafety(unittest.TestCase):
    def test_mutating_commands_blocked(self) -> None:
        import app.winproc as winproc_mod
        from app.fault_sim.hooks import get_hook_bundle
        from app.fault_sim.runtime import activate, deactivate

        activate("healthy_pc")
        try:
            r = winproc_mod.run_silent(["sc", "stop", "RasMan"], timeout=5)
            self.assertNotEqual(r.returncode, 0)
            bundle = get_hook_bundle()
            self.assertTrue(any("sc stop" in c.lower() for c in bundle.blocked_commands))
        finally:
            deactivate()

    def test_paths_separated(self) -> None:
        from pathlib import Path

        from app.fault_sim.runtime import activate, deactivate
        from app.paths import appdata_root, user_results_root

        activate("healthy_pc")
        try:
            self.assertIn("FaultSim", str(appdata_root()))
            self.assertIn("FaultSim", str(user_results_root()))
            self.assertTrue(Path(user_results_root()).exists())
        finally:
            deactivate()


class TestFaultSimRegression(unittest.TestCase):
    def test_all_scenarios(self) -> None:
        from tests.support_paths import isolated_f5_paths
        from app.fault_sim.harness import run_all_scenarios, summarize_results

        with isolated_f5_paths():
            results = run_all_scenarios(include_recovery=True)
        summary = summarize_results(results)
        if summary["failed"]:
            detail = "\n".join(
                f"{f['id']}: {f['errors']}" for f in summary["failures"]
            )
            self.fail(f"{summary['failed']}/{summary['total']} scenarios failed:\n{detail}")
        self.assertEqual(summary["passed"], summary["total"])

    def test_healthy_pc_no_destructive(self) -> None:
        from tests.support_paths import isolated_f5_paths
        from app.fault_sim.harness import run_scenario

        with isolated_f5_paths():
            r = run_scenario("healthy_pc")
        self.assertTrue(r.ok, r.errors)
        self.assertNotIn("reinstall_edge_client", r.recommended)
        self.assertFalse(any("reinstall" in a for a in r.recommended))


if __name__ == "__main__":
    unittest.main()
