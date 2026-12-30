"""Fault simulation must not read or depend on this PC's proxy settings."""

from __future__ import annotations

import unittest
import urllib.request
import winreg
from unittest import mock

from app import dest_test, diagnose, net_snapshot
from app.fault_sim.harness import run_healthy_all_symptoms, run_scenario
from app.fault_sim.runtime import activate, deactivate, get_runtime

SCENARIOS = {
    "proxy_in_use": "info",
    "proxy_not_in_use": "ok",
    "proxy_query_failed": "unknown",
    "proxy_value_failed": "unknown",
    "proxy_winhttp_failed": "unknown",
}


class FaultSimProxyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.real_reads: list[str] = []
        real_open = winreg.OpenKey

        def pc_open_key(key, sub_key, *args, **kwargs):
            if "internet settings" in str(sub_key).lower():
                self.real_reads.append(str(sub_key))
                raise AssertionError("fault simulation read the real proxy settings")
            return real_open(key, sub_key, *args, **kwargs)

        patcher = mock.patch.object(winreg, "OpenKey", new=pc_open_key)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Runs first, so the simulation hands back the patched function before it is removed.
        self.addCleanup(deactivate, force=True)

    def test_healthy_pc_does_not_read_the_real_settings(self) -> None:
        results = run_healthy_all_symptoms()
        self.assertEqual([(item.scenario_id, item.errors) for item in results if not item.ok], [])
        self.assertTrue([item for item in results if item.check_status.get("proxy_settings") == "ok"])
        self.assertEqual(self.real_reads, [])

    def test_each_proxy_state_is_judged_by_the_real_check(self) -> None:
        for scenario, status in SCENARIOS.items():
            with self.subTest(scenario=scenario):
                result = run_scenario(scenario)
                self.assertEqual(result.errors, [])
                self.assertEqual(result.check_status["proxy_settings"], status)
        self.assertEqual(self.real_reads, [])

    def test_check_reports_the_simulated_values(self) -> None:
        activate("proxy_in_use")
        self.assertIn("ProxyEnable=True, ProxyServer=proxy.example.com:8080", diagnose.check_proxy_settings().tech_detail)
        activate("proxy_not_in_use")
        self.assertIn("ProxyEnable=False", diagnose.check_proxy_settings().tech_detail)
        for scenario in ("proxy_value_failed", "proxy_winhttp_failed"):
            activate(scenario)
            self.assertEqual(diagnose.check_proxy_settings().facts, {"proxy_query": "failed"})

    def test_other_proxy_readers_use_the_same_state(self) -> None:
        activate("proxy_in_use")
        self.assertEqual(net_snapshot._user_proxy(), (True, "proxy.example.com:8080"))
        self.assertIn("proxy.example.com:8080", net_snapshot._read_user_proxy_and_pac()[0])
        self.assertEqual(dest_test.getproxies()["https"], "http://proxy.example.com:8080")
        self.assertEqual(urllib.request.getproxies(), dest_test.getproxies())
        activate("proxy_not_in_use")
        self.assertEqual(net_snapshot._user_proxy()[0], False)
        self.assertEqual(dest_test.getproxies(), {})
        self.assertEqual(self.real_reads, [])

    def test_other_registry_keys_are_unchanged(self) -> None:
        activate("proxy_in_use")
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
            self.assertTrue(winreg.QueryValueEx(key, "CurrentBuild")[0])

    def test_no_scenario_state_is_not_reported_as_normal(self) -> None:
        activate("healthy_pc")
        get_runtime().state = None
        self.assertEqual(diagnose.check_proxy_settings().status, "unknown")
        self.assertEqual(self.real_reads, [])

    def test_original_functions_are_restored(self) -> None:
        before = (winreg.OpenKey, winreg.QueryValueEx, dest_test.getproxies, urllib.request.getproxies)
        activate("proxy_in_use")
        self.assertIsNot(winreg.OpenKey, before[0])
        deactivate(force=True)
        self.assertEqual(
            (winreg.OpenKey, winreg.QueryValueEx, dest_test.getproxies, urllib.request.getproxies), before
        )


if __name__ == "__main__":
    unittest.main()
