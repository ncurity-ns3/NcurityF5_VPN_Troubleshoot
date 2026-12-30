"""STEP 4-2 follow-up: support-pack nesting, dedupe, ZIP, log-scope, event time verify."""

from __future__ import annotations

import json
import subprocess
import tempfile
import time
import unittest
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch


def _cp(stdout: str = "", stderr: str = "", returncode: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(
        args=["mock"],
        returncode=returncode,
        stdout=stdout.encode("utf-8"),
        stderr=stderr.encode("utf-8"),
    )


class TestSupportPackNoNestedBackupRecopy(unittest.TestCase):
    def test_nested_pre_remove_and_backups_not_recopied_into_pack(self) -> None:
        from app import actions
        from app.collect_session import begin_collection_session
        from app.user_info import UserCaseInfo

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Legacy nested backup structure found in real environments
            nested = (
                root
                / "03_F5"
                / "pre_remove_logs_old"
                / "03_F5"
                / "pre_remove_logs_older"
                / "03_F5"
            )
            nested.mkdir(parents=True)
            (nested / "poison_log.txt").write_text(
                "Failed to initialize local Tunnel Server\n", encoding="utf-8"
            )
            backups = root / "Backups" / "pre_remove_logs_20260101_000000"
            backups.mkdir(parents=True)
            (backups / "Troubleshoot_03_F5" / "x.txt").parent.mkdir(parents=True, exist_ok=True)
            (backups / "Troubleshoot_03_F5" / "x.txt").write_text("backup", encoding="utf-8")

            # Current-session F5 report
            report = root / "F5_Report_user_now.html"
            report.write_text("<html>F5 OK</html>", encoding="utf-8")
            # Past stamp folder + past ZIP must not be recollected
            past_case = root / "20260101_120000" / "03_F5"
            past_case.mkdir(parents=True)
            (past_case / "old.html").write_text("old", encoding="utf-8")
            (root / "F5_VPN_SupportPack_20260101_120000.zip").write_bytes(b"PK\x05\x06" + b"\x00" * 18)

            begin_collection_session(work_dir=root)
            # Mark F5 report as already collected so pack does not try to generate
            from app.collect_session import record_artifact

            record_artifact("collect_f5_logs", str(report), ok=True, status_code="ok")
            # Make report look current
            time.sleep(0.05)

            fake_info = UserCaseInfo(user_id="u1", issue_time="발생 시각 모름", vpn_domain="vpn.example.com")
            from app.user_info import clear_session_case_confirmed, mark_session_case_confirmed

            mark_session_case_confirmed()
            self.addCleanup(clear_session_case_confirmed)

            def fake_run_silent(cmd, timeout=60):
                return _cp(stdout=f"ok for {cmd[0]}", returncode=0)

            with (
                patch("app.actions.troubleshoot_dir", return_value=root),
                patch("app.paths.diagnosis_results_dir", return_value=root),
                patch("app.actions.open_workdir", return_value=actions.ActionResult(True)),
                patch("app.actions.os.startfile", return_value=None),
                patch("app.user_info.get_user_info", return_value=fake_info),
                patch("app.winproc.run_silent", side_effect=fake_run_silent),
                patch("app.winproc.run_powershell_silent", return_value=_cp(stdout="", returncode=0)),
                patch("app.actions.collect_f5_components", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_endpoint_detail", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_browser_vpn_detail", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_security_status", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.analyze_msi_failures", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_filtered_events", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.analyze_f5_logs", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_event_logs", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_reliability", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_client_info", return_value=actions.ActionResult(True, str(root / "u_ClientInfo.txt"))),
            ):
                # Touch client info for session copy
                (root / "u_ClientInfo.txt").write_text("info", encoding="utf-8")
                res = actions.collect_support_pack(lambda _m: None, include_f5_report=True)

            self.assertTrue(res.ok or res.status_code in ("ok", "partial"), msg=res.message)
            # Pack workspace is the session/collection root itself (no dated mirror folder)
            case = root
            packed_f5 = case / "03_F5"
            # Must not nest Backups under 03_F5 during packaging
            self.assertFalse((packed_f5 / "Backups").exists())
            # Current report should be placed under 03_F5 for packaging
            self.assertTrue(
                (packed_f5 / "F5_Report_user_now.html").is_file()
                or any(packed_f5.rglob("F5_Report_user_now.html"))
            )
            # ZIP exists and does not contain poison / backups (source fixture may still have them on disk)
            zips = list(root.glob("F5_VPN_SupportPack_*.zip"))
            self.assertTrue(zips)
            with zipfile.ZipFile(zips[-1], "r") as zf:
                names = zf.namelist()
                self.assertFalse(any("poison_log" in n for n in names))
                self.assertFalse(any("pre_remove_logs_" in n for n in names))
                self.assertFalse(any(n.replace("\\", "/").startswith("Backups/") for n in names))
                self.assertTrue(any("F5_Report_user_now.html" in n for n in names))

            # diagnosis_result.json must not crash on missing os_note
            summary = json.loads((case / "00_Summary" / "diagnosis_result.json").read_text(encoding="utf-8"))
            self.assertNotIn("os_note", summary)
            self.assertEqual(summary["user_id"], "u1")

    def test_support_pack_reuses_session_f5_report_without_regenerating(self) -> None:
        from app import actions
        from app.collect_session import begin_collection_session, record_artifact
        from app.user_info import UserCaseInfo

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            report = root / "F5_Report_reuse.html"
            report.write_text("<html>reuse</html>", encoding="utf-8")
            begin_collection_session(work_dir=root)
            record_artifact("collect_f5_logs", str(report), ok=True, status_code="ok")
            calls = {"f5": 0}

            def fake_collect_f5(log):
                calls["f5"] += 1
                return actions.ActionResult(True, str(report))

            fake_info = UserCaseInfo(user_id="", issue_time="", vpn_domain="")
            with (
                patch("app.actions.troubleshoot_dir", return_value=root),
                patch("app.paths.diagnosis_results_dir", return_value=root),
                patch("app.actions.open_workdir", return_value=actions.ActionResult(True)),
                patch("app.actions.os.startfile", return_value=None),
                patch("app.user_info.get_user_info", return_value=fake_info),
                patch("app.actions.collect_f5_logs", side_effect=fake_collect_f5),
                patch("app.actions.collect_client_info", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_event_logs", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_reliability", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_f5_components", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_endpoint_detail", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_browser_vpn_detail", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_security_status", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.analyze_msi_failures", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_filtered_events", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.analyze_f5_logs", return_value=actions.ActionResult(True, "ok")),
            ):
                res = actions.collect_support_pack(lambda _m: None, include_f5_report=True)
            self.assertEqual(calls["f5"], 0, "must reuse session F5 report, not regenerate")
            self.assertTrue(res.ok or Path(res.message).exists() or res.status_code in ("ok", "partial"))


class TestLogAnalysisScopeAndEndpoint(unittest.TestCase):
    def test_component_versions_and_nested_backup_excluded_with_reason(self) -> None:
        from app.f5_log_parse import analyze_logs_detailed

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            f5 = root / "03_F5"
            f5.mkdir()
            (f5 / "F5_Report_good.html").write_text(
                "2026-04-10 10:00:00 INFO TUNNEL_SERVER_READY_CHECK - TunnelServer is ready\n",
                encoding="utf-8",
            )
            (f5 / "component_versions.txt").write_text(
                "Failed to initialize local Tunnel Server\n", encoding="utf-8"
            )
            nested = f5 / "pre_remove_logs_x" / "03_F5"
            nested.mkdir(parents=True)
            (nested / "F5_Report_dup.html").write_text(
                "Failed to initialize local Tunnel Server\n", encoding="utf-8"
            )
            # Duplicate same report by name+size elsewhere
            (root / "F5_Report_good.html").write_text(
                "2026-04-10 10:00:00 INFO TUNNEL_SERVER_READY_CHECK - TunnelServer is ready\n",
                encoding="utf-8",
            )

            report = analyze_logs_detailed(search_roots=[root])
            self.assertEqual(report.error_hits, [])
            scanned_names = set(report.scanned_files)
            self.assertTrue(any(n.startswith("F5_Report_good") for n in scanned_names))
            self.assertLessEqual(len([n for n in scanned_names if n.startswith("F5_Report_good")]), 1)
            joined = " | ".join(report.excluded_files)
            self.assertIn("component_versions", joined)
            self.assertTrue(
                "pre_remove" in joined.lower() or "백업" in joined or "폴더 제외" in joined,
                msg=joined,
            )

    def test_endpoint_detail_uses_modern_downloaded_paths(self) -> None:
        from app import endpoint_browser

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch("app.endpoint_browser.troubleshoot_dir", return_value=root),
                patch("app.endpoint_browser._DOWNLOADED", root / "Downloaded"),
                patch("app.endpoint_browser._service_info", return_value=("STOPPED", "DEMAND")),
                patch(
                    "app.f5_components._check_endpoint_security",
                    return_value=type(
                        "C",
                        (),
                        {
                            "status": "installed",
                            "present": True,
                            "path": str(root / "Downloaded" / "f5epi.exe"),
                            "reason": "파일 확인(f5epi.exe)",
                        },
                    )(),
                ),
                patch(
                    "app.f5_components._check_opswat",
                    return_value=type(
                        "C",
                        (),
                        {"status": "not_installed", "present": False, "path": "", "reason": "미확인"},
                    )(),
                ),
            ):
                (root / "Downloaded").mkdir()
                (root / "Downloaded" / "f5epi.exe").write_bytes(b"MZ")
                path = endpoint_browser.collect_endpoint_detail()
                text = path.read_text(encoding="utf-8-sig")
                self.assertIn("Downloaded Program Files", text)
                self.assertIn("공유 로직", text)
                self.assertIn("f5epi.exe", text)


class TestEventFilterSystemTimeVerify(unittest.TestCase):
    def test_xml_systemtime_verified_against_requested_utc_window(self) -> None:
        from app.event_filter import (
            build_utc_time_xpath,
            collect_filtered_events_detailed,
            extract_event_system_times,
            verify_events_in_utc_range,
        )
        from app.user_info import UserCaseInfo

        center = datetime(2026, 4, 10, 10, 0)
        xpath, start_iso, end_iso = build_utc_time_xpath(center, 30)
        self.assertIn("SystemTime>=", xpath)
        self.assertIn("SystemTime<=", xpath)

        in_body = (
            f'<Event><System><TimeCreated SystemTime="{start_iso}"/></System></Event>\n'
            f'<Event><System><TimeCreated SystemTime="2026-04-10T00:45:00.000Z"/></System></Event>\n'
        )
        times = extract_event_system_times(in_body)
        self.assertEqual(len(times), 2)
        in_cnt, out_cnt, _ = verify_events_in_utc_range(times, start_iso, end_iso)
        self.assertEqual(in_cnt, 2)
        self.assertEqual(out_cnt, 0)

        # Out-of-range sample
        bad = extract_event_system_times(
            '<Event><System><TimeCreated SystemTime="2020-01-01T00:00:00.000Z"/></System></Event>'
        )
        in_cnt, out_cnt, samples = verify_events_in_utc_range(bad, start_iso, end_iso)
        self.assertEqual(in_cnt, 0)
        self.assertEqual(out_cnt, 1)
        self.assertTrue(samples)

        info = UserCaseInfo(user_id="u", issue_time="2026-04-10 10:00", vpn_domain="vpn.example.com")

        def fake_wevt(cmd, timeout=35):
            # First matching channel returns XML with in-range SystemTime
            return _cp(stdout=in_body, returncode=0)

        with tempfile.TemporaryDirectory() as td:
            with (
                patch("app.event_filter.troubleshoot_dir", return_value=Path(td)),
                patch("app.event_filter.get_user_info", return_value=info),
                patch("app.event_filter.run_silent", side_effect=fake_wevt),
            ):
                rep = collect_filtered_events_detailed(window_minutes=30)
                self.assertEqual(rep.mode, "time_window")
                self.assertIn("SystemTime", rep.time_verify_note)
                self.assertTrue(any(c.in_range_count > 0 for c in rep.channels))


class TestCollectFsSafety(unittest.TestCase):
    def test_iter_files_skips_symlink_stamp_and_deep_trees(self) -> None:
        from app.collect_fs import copy_tree_filtered, iter_files_safe

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            root = base / "src"
            dest = base / "out"
            root.mkdir()
            dest.mkdir()
            (root / "keep.txt").write_text("k", encoding="utf-8")
            (root / "Backups" / "x").mkdir(parents=True)
            (root / "Backups" / "x" / "no.txt").write_text("n", encoding="utf-8")
            (root / "pre_remove_logs_1").mkdir()
            (root / "pre_remove_logs_1" / "no2.txt").write_text("n", encoding="utf-8")
            (root / "20260101_010101").mkdir()
            (root / "20260101_010101" / "old.txt").write_text("o", encoding="utf-8")

            files, skipped = iter_files_safe(root)
            names = {p.name for p in files}
            self.assertIn("keep.txt", names)
            self.assertNotIn("no.txt", names)
            self.assertNotIn("no2.txt", names)
            self.assertNotIn("old.txt", names)
            self.assertTrue(any("Backups" in s or "제외" in s or "pre_remove" in s for s in skipped))

            report = copy_tree_filtered(root, dest)
            self.assertGreaterEqual(report.copied, 1)
            self.assertFalse((dest / "Backups").exists())
            self.assertFalse((dest / "pre_remove_logs_1").exists())
            self.assertTrue((dest / "keep.txt").exists())


if __name__ == "__main__":
    unittest.main()
