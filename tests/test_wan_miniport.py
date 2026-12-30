"""Unit tests for 8-type WAN Miniport PnP inspection."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from app.diagnose import (
    _EXPECTED_MINIPORTS,
    _evaluate_wan_miniports,
    _parse_pnputil_net_devices,
    check_wan_miniport_hint,
)


def _dev(name: str, hwid: str, status: str = "Started", problem_code: str = "") -> dict[str, object]:
    return {
        "instance_id": f"SWD\\MSRRAS\\{hwid.upper()}",
        "description": name,
        "status": status,
        "problem_code": problem_code,
        "hardware_ids": [hwid],
    }


def _all_eight() -> list[dict[str, object]]:
    return [_dev(name, hwid) for name, hwid, _ in _EXPECTED_MINIPORTS]


class TestWanMiniportInspection(unittest.TestCase):
    def test_all_eight_started_is_ok(self) -> None:
        res = _evaluate_wan_miniports(_all_eight())
        self.assertEqual(res.status, "ok")
        self.assertEqual(len(res.evidence), 8)
        self.assertIn("8개", res.user_detail)
        self.assertTrue(any("WAN Miniport" in e for e in res.evidence))

    def test_some_missing_is_pc_issue_with_repair_action(self) -> None:
        devs = [d for d in _all_eight() if d["description"] not in ("WAN Miniport (IP)", "WAN Miniport (SSTP)")]
        res = _evaluate_wan_miniports(devs)
        self.assertEqual(res.status, "pc_issue")
        self.assertEqual(res.fix_action, "repair_wan_miniport")
        self.assertIn("빠진 장치 2개", res.user_detail)
        self.assertTrue(any("WAN Miniport (IP): 누락" in e for e in res.evidence))
        self.assertTrue(any("WAN Miniport (SSTP): 누락" in e for e in res.evidence))

    def test_device_with_problem_code_is_pc_issue(self) -> None:
        devs = _all_eight()
        devs[1]["status"] = "Problem"
        devs[1]["problem_code"] = "0000001F (31)"
        res = _evaluate_wan_miniports(devs)
        self.assertEqual(res.status, "pc_issue")
        self.assertEqual(res.fix_action, "repair_wan_miniport")
        self.assertTrue(any("0000001F (31)" in e for e in res.evidence))

    def test_disconnected_hidden_device_not_counted_as_present(self) -> None:
        devs = _all_eight()
        devs[2]["status"] = "Disconnected"  # IPv6 hidden/removed ghost
        res = _evaluate_wan_miniports(devs)
        self.assertEqual(res.status, "pc_issue")
        self.assertTrue(any("WAN Miniport (IPv6): 누락" in e and "숨김/미연결" in e for e in res.evidence))

    def test_duplicate_type_not_double_counted_to_hide_missing(self) -> None:
        # Remove SSTP, add a duplicate IP -> total count is still 8, but SSTP is missing!
        devs = [d for d in _all_eight() if d["description"] != "WAN Miniport (SSTP)"]
        devs.append(_dev("WAN Miniport (IP) #2", "ms_ndiswanip"))
        res = _evaluate_wan_miniports(devs)
        self.assertEqual(res.status, "pc_issue")
        self.assertTrue(any("WAN Miniport (SSTP): 누락" in e for e in res.evidence))
        self.assertTrue(any("중복 등록 2개" in e for e in res.evidence))

    def test_duplicate_with_all_eight_present_is_suspect(self) -> None:
        devs = _all_eight()
        devs.append(_dev("WAN Miniport (IP) #2", "ms_ndiswanip"))
        res = _evaluate_wan_miniports(devs)
        self.assertEqual(res.status, "suspect")
        self.assertTrue(any("중복 등록 2개" in e for e in res.evidence))

    def test_pnputil_failure_returns_unknown(self) -> None:
        with patch("app.diagnose._run", return_value=(1, "Access denied")):
            res = check_wan_miniport_hint()
        self.assertEqual(res.status, "unknown")

    def test_pnputil_parser_extracts_hardware_ids_and_problem_code(self) -> None:
        sample = """
Microsoft PnP Utility

Instance ID:                SWD\\MSRRAS\\MS_NDISWANIP
Device Description:         WAN Miniport (IP)
Class Name:                 Net
Status:                     Problem
Problem Code:               00000016 (22)
Hardware IDs:               ms_ndiswanip
                            SWD\\Generic
"""
        parsed = _parse_pnputil_net_devices(sample)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["problem_code"], "00000016 (22)")
        self.assertIn("ms_ndiswanip", parsed[0]["hardware_ids"])


if __name__ == "__main__":
    unittest.main()
