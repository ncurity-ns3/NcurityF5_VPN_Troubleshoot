"""Home screen check groups and boot-time query reuse."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.diagnose import CheckResult, _evaluate_wan_miniports
from app.f5_components import (
    STATUS_INSTALLED,
    STATUS_NOT_INSTALLED,
    STATUS_UNKNOWN,
    ComponentInfo,
)
from app.health import _vpn_adapter_ok, check_edge_client_health
from app.reboot_hold import (
    commit_reboot_hold,
    load_reboot_hold,
    query_windows_boot_time,
    reuse_boot_time_query,
    save_reboot_hold,
)
from tests.test_health import _base_components
from tests.qt_support import QtTestCase


def _boot() -> datetime:
    return datetime(2026, 12, 11, 18, 24, 27, tzinfo=timezone.utc)


def _device(description: str, status: str = "Started", problem: str = "0", instance: str = "") -> dict:
    return {
        "instance_id": instance or f"ROOT\\{description}",
        "description": description,
        "status": status,
        "problem_code": problem,
        "hardware_ids": [],
    }


def _miniports(skip: str = "") -> list[dict]:
    names = [
        "WAN Miniport (IKEv2)",
        "WAN Miniport (IP)",
        "WAN Miniport (IPv6)",
        "WAN Miniport (L2TP)",
        "WAN Miniport (Network Monitor)",
        "WAN Miniport (PPPOE)",
        "WAN Miniport (PPTP)",
        "WAN Miniport (SSTP)",
    ]
    return [_device(name, instance=f"SWD\\MSRRAS\\{name}") for name in names if name != skip]


class HomeCheckTests(unittest.TestCase):
    def _health(self, comps, miniport: CheckResult, adapter=(True, "OK")):
        with (
            mock.patch("app.f5_components.collect_components", return_value=comps),
            mock.patch("app.diagnose._service_info", return_value=("RUNNING", "AUTO")),
            mock.patch("app.diagnose._vpn_adapter_ok", return_value=adapter),
            mock.patch("app.diagnose.check_wan_miniport_hint", return_value=miniport),
        ):
            return check_edge_client_health()

    def test_missing_wan_miniport_is_an_error_on_home(self) -> None:
        healthy = _evaluate_wan_miniports(_miniports())
        missing = _evaluate_wan_miniports(_miniports("WAN Miniport (SSTP)"))
        self.assertEqual(healthy.status, "ok")
        self.assertEqual(missing.status, "pc_issue")

        before = self._health(_base_components(), healthy)
        after = self._health(_base_components(), missing)
        self.assertEqual(before.status, "Healthy")
        self.assertEqual(after.status, "Unhealthy")
        by_label = {item.label: item for item in after.items}
        self.assertEqual(by_label["Windows VPN 연결 장치"].status, "fail")
        self.assertEqual({item.label: item for item in before.items}["Windows VPN 연결 장치"].status, "ok")

    def test_optional_components_missing_from_customer_package_stay_healthy(self) -> None:
        optional = {
            name: ComponentInfo(name, False, STATUS_NOT_INSTALLED, service_status="미설치")
            for name in (
                "Base Controls",
                "Endpoint Security",
                "OPSWAT Integration Libraries",
                "Windows Logon Integration",
                "BIG-IP Edge Client COM API",
                "DNS Relay Proxy",
                "Traffic Control",
            )
        }
        optional["Browser Helper"] = ComponentInfo("Browser Helper", False, STATUS_UNKNOWN)
        result = self._health(
            _base_components(**optional),
            _evaluate_wan_miniports(_miniports()),
        )
        self.assertEqual(result.status, "Healthy")
        self.assertTrue(all(item.status == "ok" for item in result.items))

    def test_miniport_query_failure_is_unknown(self) -> None:
        unknown = CheckResult("wan_miniport_hint", "VPN 연결 장치", "unknown", "조회 실패")
        result = self._health(_base_components(), unknown)
        self.assertEqual(result.status, "Unknown")
        self.assertEqual(
            {item.label: item for item in result.items}["Windows VPN 연결 장치"].status,
            "unknown",
        )


class AdapterDeviceTests(unittest.TestCase):
    def _check(self, devices: list[dict], registry=(True, "OK"), code: int = 0):
        lines = []
        for dev in devices:
            lines.extend(
                [
                    f"Instance ID: {dev['instance_id']}",
                    f"Device Description: {dev['description']}",
                    f"Status: {dev['status']}",
                    f"Problem Code: {dev['problem_code']}",
                    "",
                ]
            )
        proc = subprocess.CompletedProcess([], code, "\n".join(lines).encode("utf-8"), b"")
        with (
            mock.patch("app.health._vpn_adapter_registry", return_value=registry),
            mock.patch("app.health.run_silent", return_value=proc),
        ):
            return _vpn_adapter_ok()

    def test_registry_entry_without_actual_device_is_not_normal(self) -> None:
        ok, status = self._check(_miniports(), registry=(True, "OK"))
        self.assertFalse(ok)
        self.assertIn("실제 장치가 없음", status)

    def test_device_error_is_not_normal(self) -> None:
        devices = [*_miniports(), _device("F5 Networks VPN Adapter", "Problem", "22", "ROOT\\NET\\0000")]
        ok, status = self._check(devices)
        self.assertFalse(ok)
        self.assertIn("22", status)

    def test_started_device_and_disconnected_device_are_installed(self) -> None:
        started = [*_miniports(), _device("F5 Networks VPN Adapter", "Started", "0", "ROOT\\NET\\0000")]
        self.assertEqual(self._check(started), (True, "OK"))
        disconnected = [
            *_miniports(),
            _device("F5 Networks VPN Adapter", "Disconnected", "0", "ROOT\\NET\\0000"),
        ]
        ok, status = self._check(disconnected)
        self.assertTrue(ok)
        self.assertIn("Disconnected", status)

    def test_device_query_failure_is_unknown(self) -> None:
        ok, status = self._check([], code=1)
        self.assertFalse(ok)
        self.assertTrue(status.startswith("확인 실패"))


class BootQueryTests(unittest.TestCase):
    def test_kernel_boot_time_is_available_without_powershell(self) -> None:
        with mock.patch("app.winproc.run_silent", side_effect=AssertionError("PowerShell must not run")):
            value = query_windows_boot_time()
        self.assertIsInstance(value, datetime)
        self.assertLessEqual(value, datetime.now(timezone.utc))

    def test_commit_queries_boot_time_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reboot_hold.json"
            save_reboot_hold({"netsh_reset"}, paths=[path], boot_time=_boot())
            calls = []

            def query():
                calls.append(1)
                return _boot()

            with mock.patch("app.reboot_hold._query_kernel_boot_time", side_effect=query):
                state, saved = commit_reboot_hold({"netsh_reset"}, paths=[path])
            self.assertTrue(saved.ok)
            self.assertEqual(state.actions, {"netsh_reset"})
            self.assertEqual(len(calls), 1)

    def test_failed_query_is_reused_and_keeps_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reboot_hold.json"
            save_reboot_hold({"netsh_reset"}, paths=[path], boot_time=_boot())
            calls = []

            def query():
                calls.append(1)
                return None

            with mock.patch("app.reboot_hold._query_kernel_boot_time", side_effect=query):
                with reuse_boot_time_query():
                    loaded = load_reboot_hold(paths=[path])
                    state, saved = commit_reboot_hold({"netsh_reset"}, paths=[path])
            self.assertEqual(loaded.actions, {"netsh_reset"})
            self.assertEqual(state.actions, {"netsh_reset"})
            self.assertTrue(saved.ok)
            self.assertEqual(len(calls), 1)
            kept = load_reboot_hold(paths=[path], current_boot=None)
            self.assertEqual(kept.actions, {"netsh_reset"})

    def test_later_boot_still_clears_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reboot_hold.json"
            save_reboot_hold({"netsh_reset"}, paths=[path], boot_time=_boot())
            later = _boot() + timedelta(days=1)
            state = load_reboot_hold(paths=[path], current_boot=later)
            self.assertEqual(state.actions, set())
            self.assertTrue(state.cleared_by_boot)

    def test_query_failure_does_not_clear_saved_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reboot_hold.json"
            save_reboot_hold({"netsh_reset"}, paths=[path], boot_time=_boot())
            with mock.patch("app.reboot_hold._query_kernel_boot_time", return_value=None):
                state = load_reboot_hold(paths=[path])
            self.assertEqual(state.actions, {"netsh_reset"})
            self.assertTrue(path.exists())


class StartupHoldTests(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_system_change_waits_until_startup_check_finishes(self) -> None:
        import threading

        from PyQt6.QtWidgets import QMessageBox

        from app.main_window import MainWindow

        release = threading.Event()

        def delayed(*_args, **_kwargs):
            from app.reboot_hold import HoldState

            release.wait(10)
            return HoldState()

        with (
            mock.patch("app.reboot_hold.load_reboot_hold", side_effect=delayed),
            mock.patch.object(MainWindow, "_start_health_check", lambda self: None),
        ):
            win = MainWindow()
            try:
                self.assertTrue(win._startup_hold_pending)
                with mock.patch.object(QMessageBox, "information"):
                    self.assertFalse(win._guard_loaded_hold(["netsh_reset"]))
                    self.assertTrue(win._guard_loaded_hold(["collect_logs"]))
                release.set()
                thread = win._startup_hold_worker_thread
                if thread is not None:
                    thread.join(10)
                win._poll_startup_hold()
                self.assertFalse(win._startup_hold_pending)
            finally:
                release.set()
                win._startup_hold_pending = False
                win.close()

    def test_startup_check_runs_off_the_ui_thread(self) -> None:
        import threading

        from app.main_window import MainWindow
        from app.reboot_hold import HoldState

        seen = []

        def load(*_args, **_kwargs):
            seen.append(threading.current_thread().name)
            return HoldState()

        with (
            mock.patch("app.reboot_hold.load_reboot_hold", side_effect=load),
            mock.patch.object(MainWindow, "_start_health_check", lambda self: None),
        ):
            win = MainWindow()
            try:
                thread = win._startup_hold_worker_thread
                if thread is not None:
                    thread.join(10)
                win._poll_startup_hold()
            finally:
                win.close()
        self.assertEqual(seen, ["startup-reboot-hold"])


if __name__ == "__main__":
    unittest.main()
