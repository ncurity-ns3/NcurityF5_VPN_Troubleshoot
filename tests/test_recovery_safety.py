"""STEP 4-1 regression tests for recovery safety and common worker execution.

Mocks ONLY external Windows commands (pnputil, sc, netsh, certutil, PowerShell, ping),
verifying actual decision logic, execution order, return statuses, and UI/Worker lock behavior.
"""

from __future__ import annotations

import inspect
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import QApplication, QMessageBox

from app import actions, diagnose
from app.diagnose import CheckResult, DiagnosisReport
from app.pages.user_result import compute_recommended_actions
from app.user_symptoms import FULL_SCAN, RECOVERY_ACTIONS, SYMPTOMS, get_symptom
from app.worker import ActionWorker
from app.workflows import Step
from tests.qt_support import QtTestCase


def _cp(rc: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[bytes]:
    return subprocess.CompletedProcess(
        args=["mock"],
        returncode=rc,
        stdout=stdout.encode("utf-8"),
        stderr=stderr.encode("utf-8"),
    )


def _miniport_block(
    inst: str,
    desc: str,
    hwid: str,
    status: str = "Started",
    problem: str = "",
) -> str:
    lines = [
        f"Instance ID:                {inst}",
        f"Device Description:         {desc}",
        "Class Name:                 Net",
        f"Status:                     {status}",
    ]
    if problem:
        lines.append(f"Problem Code:               {problem}")
    lines.append("Hardware IDs:")
    lines.append(f"    {hwid}")
    return "\n".join(lines)


ALL_8_MINIPORTS = [
    ("SWD\\MSRRAS\\MS_IKEV2MINIPORT", "WAN Miniport (IKEv2)", "ms_agilevpnminiport"),
    ("SWD\\MSRRAS\\MS_L2TPMINIPORT", "WAN Miniport (L2TP)", "ms_l2tpminiport"),
    ("SWD\\MSRRAS\\MS_PPTPMINIPORT", "WAN Miniport (PPTP)", "ms_pptpminiport"),
    ("SWD\\MSRRAS\\MS_SSTPMINIPORT", "WAN Miniport (SSTP)", "ms_sstpminiport"),
    ("SWD\\MSRRAS\\MS_PPPOEMINIPORT", "WAN Miniport (PPPOE)", "ms_pppoeminiport"),
    ("SWD\\MSRRAS\\MS_NDISWANIP", "WAN Miniport (IP)", "ms_ndiswanip"),
    ("SWD\\MSRRAS\\MS_NDISWANIPV6", "WAN Miniport (IPv6)", "ms_ndiswanipv6"),
    ("SWD\\MSRRAS\\MS_NDISWANBH", "WAN Miniport (Network Monitor)", "ms_ndiswanbh"),
]


def _pnputil_output(
    entries: list[tuple[str, str, str, str, str]],
) -> str:
    header = "Microsoft PnP Utility\n\n"
    return header + "\n\n".join(
        _miniport_block(inst, desc, hwid, status=st, problem=prob)
        for inst, desc, hwid, st, prob in entries
    )


def _all_8_ok_text() -> str:
    return _pnputil_output([(i, d, h, "Started", "") for i, d, h in ALL_8_MINIPORTS])


class TestWanMiniportRecoverySafety(unittest.TestCase):
    def test_miniport_partial_removal_failure_still_rescans_and_not_ok(self) -> None:
        """Partial removal failure must NOT return ok, and must still run mandatory rescan."""
        errored = [
            (ALL_8_MINIPORTS[0][0], ALL_8_MINIPORTS[0][1], ALL_8_MINIPORTS[0][2], "Problem", "31 (0x1F)"),
            (ALL_8_MINIPORTS[1][0], ALL_8_MINIPORTS[1][1], ALL_8_MINIPORTS[1][2], "Problem", "10 (0xA)"),
        ] + [(i, d, h, "Started", "") for i, d, h in ALL_8_MINIPORTS[2:]]
        errored_text = _pnputil_output(errored)
        ok_text = _all_8_ok_text()

        calls: list[list[str]] = []
        scan_done = False

        def fake_run(cmd: list[str], **_kwargs):
            nonlocal scan_done
            calls.append(list(cmd))
            if "/enum-devices" in cmd:
                return _cp(0, ok_text if scan_done else errored_text)
            if "/remove-device" in cmd:
                if ALL_8_MINIPORTS[0][0] in cmd:
                    return _cp(0, "Device removed")
                return _cp(5, "", "Access denied")
            if "/scan-devices" in cmd:
                scan_done = True
                return _cp(0, "Scanning system")
            return _cp(1, "")

        logs: list[str] = []
        with (
            mock.patch("app.winproc.run_silent", side_effect=fake_run),
            mock.patch("app.diagnose.run_silent", side_effect=fake_run),
            mock.patch("time.sleep"),
        ):
            res = actions.repair_wan_miniports(logs.append)

        self.assertFalse(res.ok)
        self.assertEqual(res.status_code, "partial")
        # Both errored devices attempted, then mandatory /scan-devices + post-scan /enum-devices executed
        remove_cmds = [c for c in calls if "/remove-device" in c]
        scan_cmds = [c for c in calls if "/scan-devices" in c]
        self.assertEqual(len(remove_cmds), 2)
        self.assertEqual(len(scan_cmds), 1)
        self.assertTrue(scan_done)

    def test_miniport_rescan_failure_returns_failed(self) -> None:
        errored = [
            (ALL_8_MINIPORTS[0][0], ALL_8_MINIPORTS[0][1], ALL_8_MINIPORTS[0][2], "Problem", "31"),
        ] + [(i, d, h, "Started", "") for i, d, h in ALL_8_MINIPORTS[1:]]
        errored_text = _pnputil_output(errored)

        def fake_run(cmd: list[str], **_kwargs):
            if "/enum-devices" in cmd:
                return _cp(0, errored_text)
            if "/remove-device" in cmd:
                return _cp(0, "Removed")
            if "/scan-devices" in cmd:
                return _cp(1, "", "PnP scan failed")
            return _cp(1, "")

        with (
            mock.patch("app.winproc.run_silent", side_effect=fake_run),
            mock.patch("app.diagnose.run_silent", side_effect=fake_run),
            mock.patch("time.sleep"),
        ):
            res = actions.repair_wan_miniports(lambda _m: None)

        self.assertFalse(res.ok)
        self.assertEqual(res.status_code, "failed")

    def test_miniport_cancel_during_removal_still_rescans(self) -> None:
        errored = [
            (ALL_8_MINIPORTS[0][0], ALL_8_MINIPORTS[0][1], ALL_8_MINIPORTS[0][2], "Problem", "31"),
            (ALL_8_MINIPORTS[1][0], ALL_8_MINIPORTS[1][1], ALL_8_MINIPORTS[1][2], "Problem", "31"),
        ] + [(i, d, h, "Started", "") for i, d, h in ALL_8_MINIPORTS[2:]]
        errored_text = _pnputil_output(errored)
        ok_text = _all_8_ok_text()

        calls: list[list[str]] = []
        removed_count = 0
        scan_done = False

        def fake_run(cmd: list[str], **_kwargs):
            nonlocal removed_count, scan_done
            calls.append(list(cmd))
            if "/enum-devices" in cmd:
                return _cp(0, ok_text if scan_done else errored_text)
            if "/remove-device" in cmd:
                removed_count += 1
                return _cp(0, "Removed")
            if "/scan-devices" in cmd:
                scan_done = True
                return _cp(0, "Scanned")
            return _cp(1, "")

        # Cancel immediately after first device is removed
        cancel_fn = lambda: removed_count >= 1
        with (
            mock.patch("app.winproc.run_silent", side_effect=fake_run),
            mock.patch("app.diagnose.run_silent", side_effect=fake_run),
            mock.patch("time.sleep"),
        ):
            res = actions.repair_wan_miniports(lambda _m: None, cancel_check=cancel_fn)

        self.assertFalse(res.ok)
        self.assertEqual(res.status_code, "cancelled")
        self.assertEqual(removed_count, 1)
        # Mandatory rescan MUST still execute for already-removed device!
        self.assertTrue(any("/scan-devices" in c for c in calls))

    def test_miniport_missing_only_skips_deletion_and_flags_reboot_if_still_missing(self) -> None:
        """Missing devices without errored instances must rescan without deleting healthy devices;
        if still missing after rescan exit=0, must return reboot_needed (not ok)."""
        missing_2 = _pnputil_output([(i, d, h, "Started", "") for i, d, h in ALL_8_MINIPORTS[:6]])
        calls: list[list[str]] = []

        def fake_run(cmd: list[str], **_kwargs):
            calls.append(list(cmd))
            if "/enum-devices" in cmd:
                return _cp(0, missing_2)
            if "/scan-devices" in cmd:
                return _cp(0, "Scan exit 0")
            return _cp(1, "")

        with (
            mock.patch("app.winproc.run_silent", side_effect=fake_run),
            mock.patch("app.diagnose.run_silent", side_effect=fake_run),
            mock.patch("time.sleep"),
        ):
            res = actions.repair_wan_miniports(lambda _m: None)

        self.assertFalse(res.ok)
        self.assertEqual(res.status_code, "reboot_needed")
        # Zero /remove-device calls when only missing!
        self.assertFalse(any("/remove-device" in c for c in calls))
        self.assertTrue(any("/scan-devices" in c for c in calls))

    def test_standalone_remove_miniports_forces_rescan_protection(self) -> None:
        """Standalone remove_miniports must not delete healthy devices."""
        calls: list[list[str]] = []
        ok_text = _all_8_ok_text()

        def fake_run(cmd: list[str], **_kwargs):
            calls.append(list(cmd))
            if "/enum-devices" in cmd:
                return _cp(0, ok_text)
            if "/remove-device" in cmd:
                return _cp(0, "Removed")
            if "/scan-devices" in cmd:
                return _cp(0, "Scanned")
            return _cp(1, "")

        with (
            mock.patch("app.winproc.run_silent", side_effect=fake_run),
            mock.patch("app.diagnose.run_silent", side_effect=fake_run),
            mock.patch("time.sleep"),
        ):
            res = actions.remove_miniports(lambda _m: None)

        self.assertTrue(res.ok)
        self.assertFalse(any("/remove-device" in c for c in calls))

    def test_miniport_already_absent_distinguished_from_failure(self) -> None:
        """pnputil /remove-device reporting 'No matching devices' is already_absent, not failure."""
        errored = [
            (ALL_8_MINIPORTS[0][0], ALL_8_MINIPORTS[0][1], ALL_8_MINIPORTS[0][2], "Problem", "31"),
        ] + [(i, d, h, "Started", "") for i, d, h in ALL_8_MINIPORTS[1:]]
        errored_text = _pnputil_output(errored)
        ok_text = _all_8_ok_text()
        scan_done = False
        logs: list[str] = []

        def fake_run(cmd: list[str], **_kwargs):
            nonlocal scan_done
            if "/enum-devices" in cmd:
                return _cp(0, ok_text if scan_done else errored_text)
            if "/remove-device" in cmd:
                return _cp(259, "No matching devices found.")
            if "/scan-devices" in cmd:
                scan_done = True
                return _cp(0, "Scanned")
            return _cp(1, "")

        with (
            mock.patch("app.winproc.run_silent", side_effect=fake_run),
            mock.patch("app.diagnose.run_silent", side_effect=fake_run),
            mock.patch("time.sleep"),
        ):
            res = actions.repair_wan_miniports(logs.append)

        self.assertTrue(res.ok)
        self.assertEqual(res.status_code, "ok")
        self.assertTrue(any("이미 미존재: 1" in line for line in logs))

    def test_miniport_all_8_healthy_skips_deletion(self) -> None:
        """When all 8 Miniport types are Started with no error/duplicate, normal repair MUST NOT delete."""
        ok_text = _all_8_ok_text()
        calls: list[list[str]] = []

        def fake_run(cmd: list[str], **_kwargs):
            calls.append(list(cmd))
            if "/enum-devices" in cmd:
                return _cp(0, ok_text)
            return _cp(0, "")

        with (
            mock.patch("app.winproc.run_silent", side_effect=fake_run),
            mock.patch("app.diagnose.run_silent", side_effect=fake_run),
            mock.patch("time.sleep"),
        ):
            res = actions.repair_wan_miniports(lambda _m: None)

        self.assertTrue(res.ok)
        self.assertEqual(res.status_code, "ok")
        self.assertFalse(any("/remove-device" in c for c in calls))

    def test_miniport_enum_failure_aborts_without_fallback_deletion(self) -> None:
        """When pnputil /enum-devices fails, neither repair_wan_miniports nor remove_miniports may delete."""
        calls: list[list[str]] = []

        def fake_run(cmd: list[str], **_kwargs):
            calls.append(list(cmd))
            if "/enum-devices" in cmd:
                return _cp(1, "", "PnP enum error")
            return _cp(0, "")

        with (
            mock.patch("app.winproc.run_silent", side_effect=fake_run),
            mock.patch("app.diagnose.run_silent", side_effect=fake_run),
            mock.patch("time.sleep"),
        ):
            r1 = actions.repair_wan_miniports(lambda _m: None)
            r2 = actions.remove_miniports(lambda _m: None)

        self.assertFalse(r1.ok)
        self.assertEqual(r1.status_code, "unknown")
        self.assertFalse(r2.ok)
        self.assertEqual(r2.status_code, "unknown")
        self.assertFalse(any("/remove-device" in c for c in calls))

    def test_miniport_duplicate_preserves_healthy_instance(self) -> None:
        """When a Miniport type has one unhealthy instance and one healthy instance,
        preserve the healthy instance and remove only the unhealthy/excess duplicate."""
        dup_entries = [
            ("SWD\\MSRRAS\\MS_IKEV2MINIPORT_BAD", "WAN Miniport (IKEv2)", "ms_agilevpnminiport", "Problem", "31"),
            ("SWD\\MSRRAS\\MS_IKEV2MINIPORT_GOOD", "WAN Miniport (IKEv2)", "ms_agilevpnminiport", "Started", ""),
        ] + [(i, d, h, "Started", "") for i, d, h in ALL_8_MINIPORTS[1:]]
        dup_text = _pnputil_output(dup_entries)
        ok_text = _all_8_ok_text()
        removed_ids: list[str] = []
        scan_done = False

        def fake_run(cmd: list[str], **_kwargs):
            nonlocal scan_done
            if "/enum-devices" in cmd:
                return _cp(0, ok_text if scan_done else dup_text)
            if "/remove-device" in cmd:
                removed_ids.append(cmd[-1])
                return _cp(0, "Removed")
            if "/scan-devices" in cmd:
                scan_done = True
                return _cp(0, "Scanned")
            return _cp(1, "")

        with (
            mock.patch("app.winproc.run_silent", side_effect=fake_run),
            mock.patch("app.diagnose.run_silent", side_effect=fake_run),
            mock.patch("time.sleep"),
        ):
            res = actions.repair_wan_miniports(lambda _m: None)

        self.assertTrue(res.ok)
        self.assertEqual(removed_ids, ["SWD\\MSRRAS\\MS_IKEV2MINIPORT_BAD"])

    def test_miniport_exception_during_removal_still_rescans_and_cancel_rescan_fail_not_masked(self) -> None:
        """Exception mid-removal still runs mandatory rescan; cancel + failed rescan MUST NOT mask as cancelled."""
        errored = [
            (ALL_8_MINIPORTS[0][0], ALL_8_MINIPORTS[0][1], ALL_8_MINIPORTS[0][2], "Problem", "31"),
            (ALL_8_MINIPORTS[1][0], ALL_8_MINIPORTS[1][1], ALL_8_MINIPORTS[1][2], "Problem", "31"),
        ] + [(i, d, h, "Started", "") for i, d, h in ALL_8_MINIPORTS[2:]]
        errored_text = _pnputil_output(errored)
        ok_text = _all_8_ok_text()

        # Case 1: Exception thrown mid-removal -> mandatory /scan-devices STILL runs
        calls1: list[list[str]] = []
        scan1 = False

        def fake_run_exc(cmd: list[str], **_kwargs):
            nonlocal scan1
            calls1.append(list(cmd))
            if "/enum-devices" in cmd:
                return _cp(0, ok_text if scan1 else errored_text)
            if "/scan-devices" in cmd:
                scan1 = True
                return _cp(0, "Scanned")
            return _cp(0, "Removed")

        with (
            mock.patch("app.winproc.run_silent", side_effect=fake_run_exc),
            mock.patch("app.diagnose.run_silent", side_effect=fake_run_exc),
            mock.patch("app.actions._remove_selected_miniports", side_effect=RuntimeError("unexpected crash")),
            mock.patch("time.sleep"),
        ):
            r_exc = actions.repair_wan_miniports(lambda _m: None)

        self.assertFalse(r_exc.ok)
        self.assertEqual(r_exc.status_code, "failed")
        self.assertTrue(scan1)

        # Case 2: Cancel requested AND subsequent rescan fails -> MUST NOT return plain 'cancelled'
        removed_count = 0

        def fake_run_cancel_fail(cmd: list[str], **_kwargs):
            nonlocal removed_count
            if "/enum-devices" in cmd:
                return _cp(0, errored_text)
            if "/remove-device" in cmd:
                removed_count += 1
                return _cp(0, "Removed")
            if "/scan-devices" in cmd:
                return _cp(1, "", "Rescan failed")
            return _cp(1, "")

        with (
            mock.patch("app.winproc.run_silent", side_effect=fake_run_cancel_fail),
            mock.patch("app.diagnose.run_silent", side_effect=fake_run_cancel_fail),
            mock.patch("time.sleep"),
        ):
            r_cf = actions.repair_wan_miniports(lambda _m: None, cancel_check=lambda: removed_count >= 1)

        self.assertFalse(r_cf.ok)
        self.assertEqual(r_cf.status_code, "failed")
        self.assertIn("미완료", r_cf.message)


class TestVpnServiceRecovery(unittest.TestCase):
    def test_service_start_failure_and_timeout_not_ignored(self) -> None:
        """If a service fails to reach RUNNING (timeout), restart_vpn_services must fail."""
        def fake_info(name: str):
            return ("STOPPED", "AUTO")

        def fake_run(cmd: list[str], **_kwargs):
            if cmd[:2] == ["sc", "start"]:
                return _cp(0, "START_PENDING")
            if cmd[:2] == ["sc", "query"]:
                return _cp(0, "STATE : 1 STOPPED")
            return _cp(0, "")

        with (
            mock.patch("app.health._service_info", side_effect=fake_info),
            mock.patch("app.winproc.run_silent", side_effect=fake_run),
            mock.patch("time.sleep"),
        ):
            res = actions.restart_vpn_services(lambda _m: None)

        self.assertFalse(res.ok)
        self.assertEqual(res.status_code, "failed")

    def test_service_already_stopped_and_already_running_handled_cleanly(self) -> None:
        """Already STOPPED skips sc stop; sc start returning 1056 (already running) verifies RUNNING."""
        states = {"RasMan": "STOPPED", "TapiSrv": "RUNNING", "SstpSvc": "STOPPED"}
        calls: list[list[str]] = []

        def fake_info(name: str):
            return (states[name], "MANUAL")

        def fake_run(cmd: list[str], **_kwargs):
            calls.append(list(cmd))
            verb = cmd[1]
            svc = cmd[2]
            if verb == "stop":
                states[svc] = "STOPPED"
                return _cp(0, "STOP_PENDING")
            if verb == "start":
                if svc == "TapiSrv":
                    states[svc] = "RUNNING"
                    return _cp(1056, "[SC] StartService FAILED 1056: An instance of the service is already running")
                states[svc] = "RUNNING"
                return _cp(0, "START_PENDING")
            if verb == "query":
                return _cp(0, f"STATE : 4 {states[svc]}")
            return _cp(0, "")

        with (
            mock.patch("app.health._service_info", side_effect=fake_info),
            mock.patch("app.winproc.run_silent", side_effect=fake_run),
            mock.patch("time.sleep"),
        ):
            res = actions.restart_vpn_services(lambda _m: None)

        self.assertTrue(res.ok)
        self.assertEqual(res.status_code, "ok")
        # RasMan & SstpSvc were STOPPED (no sc stop); healthy RUNNING TapiSrv skipped unnecessarily restarting
        stop_targets = [c[2] for c in calls if len(c) >= 3 and c[1] == "stop"]
        self.assertEqual(stop_targets, [])

    def test_service_query_error_and_disabled_never_altered_or_hidden(self) -> None:
        """Query ERROR and DISABLED services must never be silently modified or marked ok."""
        info_map = {
            "RasMan": ("RUNNING", "MANUAL"),
            "TapiSrv": ("STOPPED", "DISABLED"),
            "SstpSvc": ("ERROR", ""),
        }
        calls: list[list[str]] = []
        rasman_state = "RUNNING"

        def fake_run(cmd: list[str], **_kwargs):
            nonlocal rasman_state
            calls.append(list(cmd))
            if cmd[1] == "stop":
                rasman_state = "STOPPED"
                return _cp(0, "STOPPED")
            if cmd[1] == "start":
                rasman_state = "RUNNING"
                return _cp(0, "RUNNING")
            if cmd[1] == "query":
                return _cp(0, f"STATE : {rasman_state}")
            return _cp(0, "")

        with (
            mock.patch("app.health._service_info", side_effect=lambda n: info_map[n]),
            mock.patch("app.winproc.run_silent", side_effect=fake_run),
            mock.patch("time.sleep"),
        ):
            res = actions.restart_vpn_services(lambda _m: None)

        # Partial recovery (RasMan ok, TapiSrv DISABLED, SstpSvc ERROR) -> MUST be ok=False, partial
        self.assertFalse(res.ok)
        self.assertEqual(res.status_code, "partial")
        # Must NEVER call `sc config` to alter DISABLED service without user consent
        self.assertFalse(any(len(c) >= 2 and c[1] == "config" for c in calls))

    def test_f5_service_recovery_targets_f5_services_separately(self) -> None:
        """restart_f5_services must target F5 services, not Windows RasMan/TapiSrv/SstpSvc."""
        seen: list[str] = []

        def fake_info(name: str):
            seen.append(name)
            if name == "F5 Networks Component Installer":
                return ("STOPPED", "AUTO")
            return ("MISSING", "")

        def fake_run(cmd: list[str], **_kwargs):
            if cmd[1] == "start":
                return _cp(0, "RUNNING")
            if cmd[1] == "query":
                return _cp(0, "STATE : 4 RUNNING")
            return _cp(0, "")

        with (
            mock.patch("app.health._service_info", side_effect=fake_info),
            mock.patch("app.winproc.run_silent", side_effect=fake_run),
            mock.patch("time.sleep"),
        ):
            res = actions.restart_f5_services(lambda _m: None)

        self.assertTrue(res.ok)
        self.assertIn("F5 Networks Component Installer", seen)
        self.assertNotIn("RasMan", seen)

    def test_os_vpn_manual_stopped_not_pc_issue_and_error_is_unknown(self) -> None:
        with mock.patch(
            "app.diagnose._service_info",
            side_effect=lambda _n: ("STOPPED", "MANUAL"),
        ):
            r_manual = diagnose.check_os_vpn_services()
        self.assertEqual(r_manual.status, "ok")

        with mock.patch(
            "app.diagnose._service_info",
            side_effect=lambda _n: ("ERROR", ""),
        ):
            r_err = diagnose.check_os_vpn_services()
        self.assertEqual(r_err.status, "unknown")

    def test_service_unknown_and_qc_failure_never_treated_as_manual_ok(self) -> None:
        """sc qc failure or UNKNOWN status MUST NOT be misclassified as MANUAL/ok in either Home or Issue diag."""
        from app import health

        # 1. sc query returns STOPPED (rc=0) but sc qc fails (rc=5) -> start must be UNKNOWN, not MANUAL
        def fake_sc(cmd: list[str], **_kwargs):
            if cmd[:2] == ["sc", "query"]:
                return _cp(0, "STATE : 1 STOPPED")
            if cmd[:2] == ["sc", "qc"]:
                return _cp(5, "", "Access is denied")
            return _cp(1, "")

        with mock.patch("app.health.run_silent", side_effect=fake_sc):
            st, start = health._service_info("RasMan")
        self.assertEqual(st, "STOPPED")
        self.assertEqual(start, "UNKNOWN")
        self.assertEqual(health.classify_os_vpn_service(st, start), "unknown")

        # 2. Issue diagnosis must return unknown (never ok) when start type is UNKNOWN or status is UNKNOWN
        with mock.patch("app.diagnose._service_info", return_value=("STOPPED", "UNKNOWN")):
            r_diag = diagnose.check_os_vpn_services()
        self.assertEqual(r_diag.status, "unknown")

        with mock.patch("app.diagnose._service_info", return_value=("UNKNOWN", "MANUAL")):
            r_unk = diagnose.check_os_vpn_services()
        self.assertEqual(r_unk.status, "unknown")

    def test_service_unknown_status_or_start_runs_no_sc_commands_and_stop_pending_handled(self) -> None:
        """When status or start type is UNKNOWN/ERROR, sc stop/start MUST NOT be executed;
        STOP_PENDING timeout reports incomplete recovery."""
        calls: list[list[str]] = []

        def fake_run(cmd: list[str], **_kwargs):
            calls.append(list(cmd))
            return _cp(0, "")

        with (
            mock.patch("app.health._service_info", return_value=("STOPPED", "UNKNOWN")),
            mock.patch("app.winproc.run_silent", side_effect=fake_run),
            mock.patch("time.sleep"),
        ):
            r_unk = actions.restart_vpn_services(lambda _m: None)
        self.assertFalse(r_unk.ok)
        self.assertEqual(r_unk.status_code, "failed")
        self.assertEqual(calls, [])

        # Services that are already running are left unchanged, so no stop command is issued.
        def fake_stop_pending(cmd: list[str], **_kwargs):
            if cmd[:2] == ["sc", "stop"]:
                return _cp(0, "STOP_PENDING")
            if cmd[:2] == ["sc", "query"]:
                return _cp(0, "STATE : 3 STOP_PENDING")
            return _cp(0, "")

        with (
            mock.patch("app.health._service_info", return_value=("RUNNING", "AUTO")),
            mock.patch("app.winproc.run_silent", side_effect=fake_stop_pending),
            mock.patch("time.sleep"),
        ):
            r_sp = actions.restart_vpn_services(lambda _m: None)
        self.assertTrue(r_sp.ok)
        self.assertEqual(r_sp.status_code, "ok")
        self.assertNotIn(["sc", "stop"], [cmd[:2] for cmd in calls])


class TestCertInstallSafety(unittest.TestCase):
    def test_cert_sha256_mismatch_aborts_before_import(self) -> None:
        """A tampered .cer with the official filename must fail SHA-256 verification before PowerShell."""
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            (tdir / "sectigo_public_code_signing_root_r46.cer").write_bytes(b"TAMPERED_ROOT_CERT")
            (tdir / "sectigo_public_code_signing_ca_ev_r36.cer").write_bytes(b"TAMPERED_CA_CERT")

            with (
                mock.patch("app.actions.resource_path", return_value=tdir),
                mock.patch("app.winproc.run_powershell_silent") as mock_ps,
            ):
                res = actions.install_root_certs(lambda _m: None)

        self.assertFalse(res.ok)
        self.assertEqual(res.status_code, "failed")
        mock_ps.assert_not_called()

    def test_cert_localmachine_fail_currentuser_ok_not_hidden(self) -> None:
        """LocalMachine failure MUST NOT be hidden by CurrentUser success."""
        # Use the real bundled official certificates in resources/certs/
        real_cert_dir = Path(__file__).resolve().parent.parent / "resources" / "certs"
        r46_sha256, r46_sha1 = actions._cert_der_hashes(
            real_cert_dir / "sectigo_public_code_signing_root_r46.cer"
        )
        r36_sha256, r36_sha1 = actions._cert_der_hashes(
            real_cert_dir / "sectigo_public_code_signing_ca_ev_r36.cer"
        )

        def fake_ps(script: str, timeout: int = 30):
            if "Cert:\\LocalMachine\\" in script:
                return _cp(1, "", "Access is denied to LocalMachine store")
            return _cp(0, "IMPORTED_OK")

        def fake_certutil(cmd: list[str], timeout: int = 25):
            if "-user" in cmd:
                return _cp(0, f"Cert Hash(sha1): {r46_sha1}\nCert Hash(sha1): {r36_sha1}\n")
            return _cp(0, "empty machine store")

        with (
            mock.patch("app.actions.resource_path", return_value=real_cert_dir),
            mock.patch("app.winproc.run_powershell_silent", side_effect=fake_ps),
            mock.patch("app.winproc.run_silent", side_effect=fake_certutil),
        ):
            res = actions.install_root_certs(lambda _m: None)

        self.assertFalse(res.ok)
        self.assertEqual(res.status_code, "partial")

    def test_cert_store_query_failure_returns_unknown_not_pc_issue(self) -> None:
        with mock.patch("app.diagnose.run_silent", return_value=_cp(1, "", "certutil failed")):
            r = diagnose.check_cert_sectigo_chain()
        self.assertEqual(r.status, "unknown")

    def test_cert_import_ok_but_store_reverify_missing_fails(self) -> None:
        """Even if PowerShell reports IMPORTED_OK, missing thumbprint in store re-verify must fail."""
        real_cert_dir = Path(__file__).resolve().parent.parent / "resources" / "certs"
        with (
            mock.patch("app.actions.resource_path", return_value=real_cert_dir),
            mock.patch("app.winproc.run_powershell_silent", return_value=_cp(0, "IMPORTED_OK")),
            mock.patch("app.winproc.run_silent", return_value=_cp(0, "Cert Hash(sha1): 00000000")),
        ):
            res = actions.install_root_certs(lambda _m: None)
        self.assertFalse(res.ok)
        self.assertEqual(res.status_code, "failed")

    def test_cert_second_file_tampered_aborts_before_any_store_mutation(self) -> None:
        """If cert #1 is valid but cert #2 fails pre-validation, ZERO stores may be mutated."""
        real_cert_dir = Path(__file__).resolve().parent.parent / "resources" / "certs"
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            # Copy real Root R46, tamper CA EV R36
            (tdir / "sectigo_public_code_signing_root_r46.cer").write_bytes(
                (real_cert_dir / "sectigo_public_code_signing_root_r46.cer").read_bytes()
            )
            (tdir / "sectigo_public_code_signing_ca_ev_r36.cer").write_bytes(b"TAMPERED_CA_CERT")

            with (
                mock.patch("app.actions.resource_path", return_value=tdir),
                mock.patch("app.winproc.run_powershell_silent") as mock_ps,
            ):
                res = actions.install_root_certs(lambda _m: None)

        self.assertFalse(res.ok)
        self.assertEqual(res.status_code, "failed")
        mock_ps.assert_not_called()

    def test_sectigo_missing_without_signing_error_is_info_and_not_recommended(self) -> None:
        """Missing Sectigo cert without confirmed signing error must be info (NOT pc_issue / NOT recommended)."""
        with (
            mock.patch("app.diagnose.run_silent", return_value=_cp(0, "empty store")),
            mock.patch("app.diagnose._sectigo_signing_error_evidence", return_value=""),
        ):
            r = diagnose.check_cert_sectigo_chain()

        self.assertEqual(r.status, "info")
        self.assertEqual(r.fix_action, "")
        report = DiagnosisReport(
            symptom_id="install_update_fail",
            symptom_title="설치 및 업데이트 실패",
            results=[r],
        )
        recs = compute_recommended_actions(report)
        self.assertEqual(recs, [])
        # VPN login auth symptom must be separated from code-signing cert check
        auth_sym = get_symptom("auth_fail")
        self.assertIsNotNone(auth_sym)
        assert auth_sym is not None
        self.assertNotIn("cert_sectigo_chain", auth_sym.check_ids)
        self.assertNotIn("cert_sectigo_chain", auth_sym.recommended_map)


class TestNetshResetSafety(unittest.TestCase):
    def test_netsh_reset_partial_failure_creates_backup_and_not_ok(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)

            def fake_run(cmd: list[str], **_kwargs):
                if cmd[:3] == ["netsh", "int", "ip"]:
                    return _cp(0, "Resetting, OK!")
                if cmd[:3] == ["netsh", "winsock", "reset"]:
                    return _cp(5, "", "Access denied")
                return _cp(0, "backup output")

            with (
                mock.patch("app.actions.troubleshoot_dir", return_value=tdir),
                mock.patch("app.winproc.run_silent", side_effect=fake_run),
            ):
                res = actions.netsh_reset(lambda _m: None)

            backups = list((tdir / "06_Recovery").glob("net_backup_before_reset_*.json"))
            self.assertEqual(len(backups), 1)
            self.assertFalse(res.ok)
            self.assertEqual(res.status_code, "partial_reboot")

    def test_netsh_reset_both_ok_returns_reboot_needed_not_final_ok(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)

            def fake_run(cmd: list[str], **_kwargs):
                return _cp(0, "OK")

            with (
                mock.patch("app.actions.troubleshoot_dir", return_value=tdir),
                mock.patch("app.winproc.run_silent", side_effect=fake_run),
            ):
                res = actions.netsh_reset(lambda _m: None)

            self.assertTrue(res.ok)
            self.assertEqual(res.status_code, "reboot_needed")

    def test_netsh_reset_aborts_when_backup_collection_or_save_fails(self) -> None:
        """If ipconfig /all, route print, or backup file save fails, netsh reset MUST NOT execute."""
        # Case 1: ipconfig /all fails
        calls1: list[list[str]] = []

        def fake_ip_fail(cmd: list[str], **_kwargs):
            calls1.append(list(cmd))
            if cmd[:2] == ["ipconfig", "/all"]:
                return _cp(1, "", "ipconfig error")
            return _cp(0, "ok")

        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch("app.actions.troubleshoot_dir", return_value=Path(tmp)),
                mock.patch("app.winproc.run_silent", side_effect=fake_ip_fail),
            ):
                r1 = actions.netsh_reset(lambda _m: None)

        self.assertFalse(r1.ok)
        self.assertEqual(r1.status_code, "failed")
        self.assertFalse(any(c[:2] == ["netsh", "int"] or c[:2] == ["netsh", "winsock"] for c in calls1))

        # Case 2: route print fails
        calls2: list[list[str]] = []

        def fake_rt_fail(cmd: list[str], **_kwargs):
            calls2.append(list(cmd))
            if cmd[:2] == ["route", "print"]:
                return _cp(1, "", "route error")
            return _cp(0, "IPv4 Address. . . : 10.0.0.5")

        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch("app.actions.troubleshoot_dir", return_value=Path(tmp)),
                mock.patch("app.winproc.run_silent", side_effect=fake_rt_fail),
            ):
                r2 = actions.netsh_reset(lambda _m: None)

        self.assertFalse(r2.ok)
        self.assertEqual(r2.status_code, "failed")
        self.assertFalse(any(c[:2] == ["netsh", "int"] or c[:2] == ["netsh", "winsock"] for c in calls2))

        # Case 3: Backup write fails
        calls3: list[list[str]] = []

        def fake_all_ok(cmd: list[str], **_kwargs):
            calls3.append(list(cmd))
            return _cp(0, "valid output")

        with (
            mock.patch("app.winproc.run_silent", side_effect=fake_all_ok),
            mock.patch("app.actions.troubleshoot_dir", side_effect=PermissionError("disk read-only")),
        ):
            r3 = actions.netsh_reset(lambda _m: None)

        self.assertFalse(r3.ok)
        self.assertEqual(r3.status_code, "failed")
        self.assertFalse(any(c[:2] == ["netsh", "int"] or c[:2] == ["netsh", "winsock"] for c in calls3))


class TestRecommendationGating(unittest.TestCase):
    def test_unknown_and_needs_admin_never_recommend_destructive(self) -> None:
        """unknown, needs_admin, and suspect must NEVER recommend destructive actions."""
        report = DiagnosisReport(
            symptom_id="stuck_initializing",
            symptom_title="초기화 중 / 터널 연결 실패",
            results=[
                CheckResult("wan_miniport_hint", "WAN Miniport", "unknown", "조회 실패"),
                CheckResult("component_files", "필수 파일", "needs_admin", "관리자 확인"),
                CheckResult("vpn_adapter", "VPN 어댑터", "suspect", "주의"),
                CheckResult("f5_services", "F5 서비스", "unknown", "확인 불가"),
            ],
        )
        recs = compute_recommended_actions(report)
        for spec, _reason in recs:
            self.assertFalse(spec.destructive, f"Destructive action {spec.id} must not be recommended")
        self.assertEqual([spec.id for spec, _reason in recs], ["collect_logs"])

    def test_icmp_blocked_never_recommends_netsh_reset(self) -> None:
        with mock.patch("app.diagnose._run", return_value=(1, "Request timed out.")):
            icmp_res = diagnose.check_internet_basic()
        self.assertEqual(icmp_res.status, "suspect")

        report = DiagnosisReport(
            symptom_id="post_disconnect_net",
            symptom_title="VPN 종료 후 인터넷 접속 불가",
            results=[
                icmp_res,
                CheckResult("routing_default", "기본 경로", "suspect", "확인 못함"),
            ],
        )
        recs = compute_recommended_actions(report)
        rec_ids = [spec.id for spec, _ in recs]
        self.assertNotIn("netsh_reset", rec_ids)

        # Also verify netsh_reset is not in any symptom's recommended_map
        for sym in list(SYMPTOMS) + [FULL_SCAN]:
            for mapped in sym.recommended_map.values():
                self.assertNotIn("netsh_reset", mapped, f"netsh_reset in {sym.id}.recommended_map")

    def test_vpn_adapter_issue_never_recommends_wan_miniport_delete(self) -> None:
        report = DiagnosisReport(
            symptom_id="stuck_initializing",
            symptom_title="초기화 중 / 터널 연결 실패",
            results=[
                CheckResult("vpn_adapter", "VPN 어댑터", "pc_issue", "F5 어댑터 없음"),
            ],
        )
        recs = compute_recommended_actions(report)
        rec_ids = [spec.id for spec, _ in recs]
        self.assertNotIn("repair_wan_miniport", rec_ids)
        self.assertNotIn("reinstall_edge_client", rec_ids)

    def test_dns_and_latency_checks_do_not_conclude_pc_corruption(self) -> None:
        with mock.patch("socket.getaddrinfo", side_effect=OSError("DNS failed")):
            r_dns = diagnose.check_dns_public()
            r_lat = diagnose.check_latency_dns()
        self.assertNotEqual(r_dns.status, "pc_issue")
        self.assertNotEqual(r_lat.status, "pc_issue")


class TestWorkerAndMainWindowLocks(QtTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_worker_mandatory_finish_runs_on_cancel_and_never_reports_false_success(self) -> None:
        """Cancelling after remove_miniports MUST still run mandatory rescan_devices,
        and emit finished_detail(False, 'cancelled')."""
        executed: list[str] = []
        worker = ActionWorker()

        def fake_remove(log, cancel_check=None):
            executed.append("remove_miniports")
            worker.request_cancel()
            return actions.ActionResult(True, "removed", status_code="ok")

        def fake_rescan(log):
            executed.append("rescan_devices")
            return actions.ActionResult(True, "rescanned", status_code="ok")

        outcomes: list[tuple[bool, str]] = []
        worker.finished_detail.connect(lambda ok, out: outcomes.append((ok, out)))

        with mock.patch.dict(
            actions.ACTIONS,
            {"remove_miniports": fake_remove, "rescan_devices": fake_rescan},
        ):
            worker.run_steps(
                [Step("remove_miniports", "삭제"), Step("rescan_devices", "재검색")]
            )

        self.assertEqual(executed, ["remove_miniports", "rescan_devices"])
        self.assertEqual(outcomes, [(False, "cancelled")])

    def test_worker_partial_failure_and_exception_never_report_ok(self) -> None:
        worker = ActionWorker()
        outcomes: list[tuple[bool, str]] = []
        worker.finished_detail.connect(lambda ok, out: outcomes.append((ok, out)))

        with mock.patch.dict(
            actions.ACTIONS,
            {
                "flush_dns": lambda _log: actions.ActionResult(False, "partial", status_code="partial"),
            },
        ):
            worker.run_steps([Step("flush_dns", "DNS")])
        self.assertEqual(outcomes[-1], (False, "partial"))

        def boom(_log):
            raise RuntimeError("boom")

        with mock.patch.dict(actions.ACTIONS, {"flush_dns": boom}):
            worker.run_steps([Step("flush_dns", "DNS")])
        self.assertEqual(outcomes[-1], (False, "failed"))

    def test_no_900s_timer_and_concurrent_job_lock_and_close_event(self) -> None:
        from app.main_window import MainWindow

        # 1. Verify 900,000ms forced busy-clear timer is completely removed
        src = inspect.getsource(MainWindow)
        self.assertNotIn("900_000", src)
        self.assertNotIn("_clear_busy_if", src)

        # Build MainWindow with initial health probe stubbed out
        with mock.patch.object(MainWindow, "_start_health_check", lambda self: None):
            win = MainWindow()

        try:
            # Simulate an active long-running non-cancelable recovery worker (e.g., >15 min)
            fake_thread = mock.MagicMock()
            fake_thread.isRunning.return_value = True
            fake_worker = ActionWorker()
            fake_worker._current_action_id = "repair_wan_miniports"

            win._thread = fake_thread
            win._worker = fake_worker
            win._active_log_target = "user_result"
            win._active_user_recovery = RECOVERY_ACTIONS["repair_wan_miniport"]
            win._set_busy(True)

            # 2. Attempting to run from Tools / Issue / Admin while recovery is running MUST be rejected
            #    WITHOUT clobbering _active_log_target or _active_user_recovery!
            with mock.patch.object(win, "_ensure_user_info", return_value=True):
                win._run_from_tools([Step("flush_dns", "DNS")])
                win._run_from_issue([Step("flush_dns", "DNS")])
                win._run_admin_selected([])
                win._apply_user_fix("flush_dns")

            self.assertEqual(win._active_log_target, "user_result")
            self.assertEqual(win._active_user_recovery, RECOVERY_ACTIONS["repair_wan_miniport"])
            self.assertTrue(win.user_result._busy)

            # 3. Stale health probe completion during recovery must be ignored
            with mock.patch.object(win.home, "set_health") as mock_set_health:
                win._on_health_done("Healthy", "정상", [], [])
                mock_set_health.assert_not_called()

            # 4. Closing window during non-cancelable recovery MUST ignore closeEvent and warn
            ev1 = QCloseEvent()
            with mock.patch.object(QMessageBox, "warning") as mock_warn:
                win.closeEvent(ev1)
                mock_warn.assert_called_once()
            self.assertFalse(ev1.isAccepted())

            # 5. Closing window during cancelable recovery prompts user; Yes defers close safely
            fake_worker._current_action_id = "flush_dns"
            ev2 = QCloseEvent()
            with mock.patch.object(
                QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes
            ):
                win.closeEvent(ev2)
            self.assertFalse(ev2.isAccepted())
            self.assertTrue(win._close_after_job)
            self.assertTrue(fake_worker._cancel)

            # 6. Verify failure/partial outcome never shows '성공' on user_result badge
            win._on_finished_detail(False, "partial")
            self.assertEqual(win.user_result.run_state_badge.text(), "일부만 완료")

            win._active_log_target = "user_result"
            win._on_finished_detail(False, "failed")
            self.assertEqual(win.user_result.run_state_badge.text(), "복구 실패")

            # Clean up mock thread references so close/destroy doesn't warn
            win._thread = None
            win._worker = None
            win._close_after_job = False
        finally:
            win.close()

    def test_close_event_protects_running_home_health_thread(self) -> None:
        from app.main_window import MainWindow

        with mock.patch.object(MainWindow, "_start_health_check", lambda self: None):
            win = MainWindow()
        try:
            fake_health_thread = mock.MagicMock()
            fake_health_thread.isRunning.return_value = True
            win._health_thread = fake_health_thread

            ev = QCloseEvent()
            win.closeEvent(ev)
            self.assertFalse(ev.isAccepted())
            self.assertTrue(win._close_after_job)

            win._health_thread = None
            win._close_after_job = False
        finally:
            win.close()

    def test_auto_recheck_preserves_recovery_console_and_blocks_competing_recovery(self) -> None:
        from app.main_window import MainWindow

        with mock.patch.object(MainWindow, "_start_health_check", lambda self: None):
            win = MainWindow()
        try:
            # Seed console with recovery execution logs
            win._active_log_target = "user_result"
            win._last_symptom_id = "not_running"
            win._active_user_recovery = RECOVERY_ACTIONS["restart_f5_services"]
            win.user_result.append_log("===== [F5 서비스 재시작] 실행 시작 =====")
            win.user_result.append_log("복구 상세 로그 라인")

            # Finish recovery with command_done -> queues auto-recheck
            win._on_finished_detail(True, "ok")
            self.assertEqual(win.user_result.run_state_badge.text(), "복구 작업 완료")
            self.assertEqual(win._pending_recheck_symptom, "not_running")
            # Competing recovery MUST be rejected while auto-recheck is pending
            self.assertTrue(win._is_any_job_running())

            # Auto-recheck completes with preserve_console=True -> prior recovery log MUST stay intact
            win._diag_preserve_console = True
            win._pending_recheck_symptom = ""
            report = DiagnosisReport(
                symptom_id="not_running",
                symptom_title="프로그램 실행 실패",
                results=[CheckResult("f5_services", "F5 서비스", "ok", "정상 실행 중")],
            )
            win._on_user_diagnosis_done(report)
            console_text = win.user_result.console.toPlainText()
            self.assertIn("복구 상세 로그 라인", console_text)
            self.assertIn("복구 후 다시 점검", console_text)
            self.assertEqual(win.user_result.run_state_badge.text(), "복구 후 점검 완료")
        finally:
            win.close()

    def test_worker_mandatory_finish_failure_and_partial_reboot_compound_outcomes(self) -> None:
        """Mandatory finish failure MUST NOT be masked by cancelled; partial+reboot surfaces compound state."""
        from app.main_window import MainWindow

        # 1. Cancel after remove_miniports + mandatory rescan_devices FAILS -> mandatory_failed (NOT cancelled)
        worker = ActionWorker()
        outcomes: list[tuple[bool, str]] = []
        worker.finished_detail.connect(lambda ok, out: outcomes.append((ok, out)))

        def fake_remove(log, cancel_check=None):
            worker.request_cancel()
            return actions.ActionResult(True, "removed", status_code="ok")

        def fake_rescan_fail(log):
            return actions.ActionResult(False, "rescan error", status_code="failed")

        with mock.patch.dict(
            actions.ACTIONS,
            {"remove_miniports": fake_remove, "rescan_devices": fake_rescan_fail},
        ):
            worker.run_steps([Step("remove_miniports", "삭제"), Step("rescan_devices", "재검색")])
        self.assertEqual(outcomes[-1], (False, "mandatory_failed"))

        # 2. Compound partial_reboot outcome surfaced accurately in worker and UI badge
        with mock.patch.dict(
            actions.ACTIONS,
            {
                "netsh_reset": lambda _log: actions.ActionResult(
                    False, "IP ok, Winsock fail", status_code="partial_reboot"
                ),
            },
        ):
            worker.run_steps([Step("netsh_reset", "네트워크 초기화")])
        self.assertEqual(outcomes[-1], (False, "partial_reboot"))

        with mock.patch.object(MainWindow, "_start_health_check", lambda self: None):
            win = MainWindow()
        try:
            win._active_log_target = "user_result"
            win._on_finished_detail(False, "partial_reboot")
            self.assertEqual(win.user_result.run_state_badge.text(), "일부 실패 · 재부팅 필요")

            win._on_finished_detail(False, "mandatory_failed")
            self.assertEqual(win.user_result.run_state_badge.text(), "마무리 작업 실패")
        finally:
            win.close()

    def test_diagnosis_cancel_stops_remaining_checks(self) -> None:
        """run_diagnosis cancel_check must actually stop executing remaining checks."""
        executed: list[str] = []

        def c1(_log=None):
            executed.append("c1")
            return CheckResult("c1", "C1", "ok", "ok")

        def c2(_log=None):
            executed.append("c2")
            return CheckResult("c2", "C2", "ok", "ok")

        with mock.patch.dict(diagnose.CHECKS, {"c1": c1, "c2": c2}):
            rep = diagnose.run_diagnosis(
                "test_cancel",
                "취소 테스트",
                ("c1", "c2"),
                cancel_check=lambda: len(executed) >= 1,
            )

        self.assertTrue(rep.cancelled)
        self.assertEqual(executed, ["c1"])


if __name__ == "__main__":
    unittest.main()
