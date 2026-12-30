"""One Miniport decision for diagnosis and every recovery entry point.

All device commands are mocked. No device is removed or rescanned.
"""

from __future__ import annotations

import subprocess
import unittest
from unittest import mock

from app import actions, diagnose, health
from app.diagnose import (
    _EXPECTED_MINIPORTS,
    _evaluate_wan_miniports,
    _parse_pnputil_net_devices,
    classify_miniport_device,
    parse_problem_code,
)

SSTP = "WAN Miniport (SSTP)"
SSTP_ID = "SWD\\MSRRAS\\MS_SSTPMINIPORT"

# status, problem code: none of these may select the device for removal
PROTECTED = [
    ("Disabled", "22"),
    ("Disabled", "22 (0x16) [CM_PROB_DISABLED]"),
    ("Disabled", "31"),
    ("Disabled", ""),
    ("사용 안 함", "22"),
    ("Unknown", "22"),
    ("Unknown", "31"),
    ("알 수 없음", "10"),
    ("", "31"),
    ("Problem", "22"),
    ("Problem", "0x16"),
    ("Problem", "0x00000016"),
    ("Problem", "00000016 (22)"),
    ("Problem", "22 (0x16) [CM_PROB_DISABLED]"),
    ("Error", "22"),
    ("Problem", "not-a-code"),
    ("Problem", "10 (0x16)"),
    ("Started", "31"),
    ("Stopped", "0"),
]
HEALTHY = [
    ("Started", ""),
    ("Started", "0"),
    ("Started", "0x0"),
    ("Started", "00000000"),
    ("Started", "0x00000000"),
    ("Started", "0 (0x0)"),
    ("시작됨", "0x00000000"),
]
FAULTS = [
    ("Problem", "31"),
    ("Problem", "31 (0x1F) [CM_PROB_FAILED_ADD]"),
    ("Problem", "0000001F (31)"),
    ("Problem", "0x0000000A"),
    ("Error", "0"),
]


def _listing(
    status: str = "Started",
    problem: str = "",
    *,
    hwid: str = "ms_sstpminiport",
    instance: str = SSTP_ID,
    extra: str = "",
) -> str:
    blocks = []
    for name, default_hwid, token in _EXPECTED_MINIPORTS:
        target = name == SSTP
        code = problem if target else ""
        blocks.append(
            f"Instance ID: {instance if target else 'SWD' + chr(92) + 'MSRRAS' + chr(92) + token.upper()}\n"
            f"Device Description: {name}\n"
            f"Status: {status if target else 'Started'}\n"
            + (f"Problem Code: {code}\n" if code else "")
            + f"Hardware IDs: {hwid if target else default_hwid}\n"
        )
    return "\n".join(blocks) + ("\n" + extra if extra else "")


ENTRY_POINTS = {
    "repair": lambda log: actions.repair_wan_miniports(log),
    "remove_miniports": lambda log: actions.remove_miniports(log),
    "force_full_reinstall": lambda log: actions.repair_wan_miniports(log, force_full_reinstall=True),
}


def _run_entry(entry, listing: str):
    """Run one recovery entry point and return its result and removed instance IDs."""
    removed: list[str] = []

    def fake_run(cmd, **_kwargs):
        if "/remove-device" in cmd:
            removed.append(cmd[-1])
        out = listing if "/enum-devices" in cmd else "ok"
        return subprocess.CompletedProcess(cmd, 0, out.encode("utf-8"), b"")

    with (
        mock.patch("app.winproc.run_silent", side_effect=fake_run),
        mock.patch("app.diagnose.run_silent", side_effect=fake_run),
        mock.patch("time.sleep"),
    ):
        result = entry(lambda _message: None)
    return result, removed


class ProblemCodeTests(unittest.TestCase):
    def test_forms_are_normalized(self) -> None:
        cases = {
            "": 0, "0": 0, "0x0": 0, "00000000": 0, "0x00000000": 0, "0 (0x0)": 0,
            "22": 22, "0x16": 22, "0X00000016": 22, "00000016 (22)": 22,
            "22 (0x16) [CM_PROB_DISABLED]": 22, "CM_PROB_DISABLED": 22,
            "31 (0x1F)": 31, "0000001F (31)": 31, "10 (0xA)": 10, "16": 16,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_problem_code(text), expected)
        self.assertEqual(parse_problem_code(None), 0)
        self.assertEqual(parse_problem_code(22), 22)

    def test_unreadable_or_inconsistent_text_is_not_a_code(self) -> None:
        for text in ("not-a-code", "10 (0x16)", "00000022", "31 [CM_PROB_DISABLED]", "0xC0000001"):
            with self.subTest(text=text):
                self.assertIsNone(parse_problem_code(text))


class SharedVerdictTests(unittest.TestCase):
    def _sstp(self, listing: str):
        devices = _parse_pnputil_net_devices(listing)
        return next(d for d in devices if d["description"] == SSTP), devices

    def test_protected_states_are_never_removed(self) -> None:
        for status, problem in PROTECTED:
            listing = _listing(status, problem)
            device, devices = self._sstp(listing)
            with self.subTest(status=status, problem=problem):
                self.assertEqual(classify_miniport_device(device).kind, "protected")
                report = _evaluate_wan_miniports(devices)
                self.assertEqual(report.status, "unknown")
                self.assertNotEqual(report.fix_action, "repair_wan_miniport")
            for name, entry in ENTRY_POINTS.items():
                with self.subTest(status=status, problem=problem, entry=name):
                    result, removed = _run_entry(entry, listing)
                    self.assertEqual(removed, [])
                    self.assertFalse(result.ok)

    def test_zero_code_in_any_form_is_healthy(self) -> None:
        for status, problem in HEALTHY:
            listing = _listing(status, problem)
            device, devices = self._sstp(listing)
            with self.subTest(status=status, problem=problem):
                self.assertEqual(classify_miniport_device(device).kind, "healthy")
                self.assertEqual(_evaluate_wan_miniports(devices).status, "ok")
            for name, entry in ENTRY_POINTS.items():
                with self.subTest(status=status, problem=problem, entry=name):
                    result, removed = _run_entry(entry, listing)
                    self.assertEqual(removed, [])
                    self.assertTrue(result.ok)

    def test_confirmed_fault_selects_only_that_device(self) -> None:
        for status, problem in FAULTS:
            listing = _listing(status, problem)
            _device, devices = self._sstp(listing)
            with self.subTest(status=status, problem=problem):
                self.assertEqual(_evaluate_wan_miniports(devices).fix_action, "repair_wan_miniport")
            for name, entry in ENTRY_POINTS.items():
                with self.subTest(status=status, problem=problem, entry=name):
                    _result, removed = _run_entry(entry, listing)
                    self.assertEqual(removed, [SSTP_ID])

    def test_conflicting_identity_blocks_removal_even_with_a_fault_code(self) -> None:
        listings = {
            "hardware_vs_instance": _listing("Problem", "31", hwid="ms_pptpminiport"),
            "name_vs_id": _listing(
                "Problem", "31", hwid="ms_l2tpminiport", instance="SWD\\MSRRAS\\MS_L2TPMINIPORT"
            ),
        }
        for label, listing in listings.items():
            for name, entry in ENTRY_POINTS.items():
                with self.subTest(case=label, entry=name):
                    result, removed = _run_entry(entry, listing)
                    self.assertEqual(removed, [])
                    self.assertEqual(result.status_code, "unknown")

    def test_name_only_match_is_not_removed(self) -> None:
        listing = _listing("Problem", "31", hwid="oem_other", instance="ROOT\\NET\\0007")
        for name, entry in ENTRY_POINTS.items():
            with self.subTest(entry=name):
                _result, removed = _run_entry(entry, listing)
                self.assertEqual(removed, [])

    def test_disabled_device_stays_when_another_type_has_a_fault(self) -> None:
        listing = _listing("Disabled", "22").replace(
            "Device Description: WAN Miniport (PPTP)\nStatus: Started\n",
            "Device Description: WAN Miniport (PPTP)\nStatus: Problem\nProblem Code: 31\n",
        )
        for name, entry in ENTRY_POINTS.items():
            with self.subTest(entry=name):
                _result, removed = _run_entry(entry, listing)
                self.assertEqual(removed, ["SWD\\MSRRAS\\MS_PPTPMINIPORT"])

    def test_state_that_changes_after_the_first_check_is_judged_again(self) -> None:
        first = diagnose._evaluate_wan_miniports(_parse_pnputil_net_devices(_listing("Problem", "31")))
        self.assertEqual(first.status, "pc_issue")
        with mock.patch("app.diagnose.check_wan_miniport_hint", return_value=first):
            result, removed = _run_entry(ENTRY_POINTS["repair"], _listing("Disabled", "22"))
        self.assertEqual(removed, [])
        self.assertEqual(result.status_code, "unknown")


class AdapterCodeTests(unittest.TestCase):
    def _state(self, status: str, problem: str) -> str:
        text = (
            "Instance ID: ROOT\\NET\\0000\nDevice Description: F5 Networks VPN Adapter\n"
            f"Status: {status}\nProblem Code: {problem}\n"
        )
        proc = subprocess.CompletedProcess([], 0, text.encode("utf-8"), b"")
        with mock.patch("app.health.run_silent", return_value=proc):
            return health._vpn_adapter_device()[0]

    def test_home_uses_the_same_code_normalization(self) -> None:
        self.assertEqual(self._state("Started", "0x00000000"), "present")
        self.assertEqual(self._state("Problem", "0x16"), "error")
        self.assertEqual(self._state("Started", "not-a-code"), "unknown")


if __name__ == "__main__":
    unittest.main()
