"""STEP 4-3: path split, session lifecycle, ZIP layout, EVTX overwrite, no dual copy."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch


class TestKnownFolderDesktopAndAppData(unittest.TestCase):
    def test_desktop_prefers_known_folder_not_existence_shopping(self) -> None:
        from app import paths

        with tempfile.TemporaryDirectory() as td:
            fake_desktop = Path(td) / "RealDesktop"
            fake_desktop.mkdir()
            with patch.object(paths, "_known_folder_desktop", return_value=fake_desktop):
                self.assertEqual(paths.desktop_dir(), fake_desktop)
                root = paths.user_results_root()
                self.assertEqual(root, fake_desktop / "F5_VPN_Troubleshoot")
                self.assertTrue((root / "진단 결과").is_dir() or paths.diagnosis_results_dir().is_dir())
                self.assertTrue(paths.tool_results_dir().is_dir())

    def test_appdata_workspace_layout(self) -> None:
        from app import paths

        with tempfile.TemporaryDirectory() as td:
            with patch.dict(os.environ, {"LOCALAPPDATA": td}, clear=False):
                root = paths.appdata_root()
                self.assertEqual(root, Path(td) / "F5_VPN_Troubleshoot")
                self.assertTrue(paths.work_root().is_dir())
                self.assertTrue(paths.backups_dir().is_dir())
                self.assertTrue(paths.tools_dir().is_dir())
                self.assertTrue(paths.logs_dir().is_dir())


class TestSessionLifecycle(unittest.TestCase):
    def test_independent_jobs_do_not_reuse_prior_artifacts(self) -> None:
        from app.collect_session import (
            begin_collection_session,
            end_collection_session,
            has_artifact,
            record_artifact,
            reusable_artifact,
        )

        with tempfile.TemporaryDirectory() as td:
            f1 = Path(td) / "a.txt"
            f1.write_text("1", encoding="utf-8")
            begin_collection_session(work_dir=Path(td) / "job1")
            record_artifact("collect_f5_logs", str(f1), ok=True, status_code="ok")
            self.assertTrue(has_artifact("collect_f5_logs"))
            end_collection_session()

            begin_collection_session(work_dir=Path(td) / "job2")
            self.assertFalse(has_artifact("collect_f5_logs"))
            self.assertIsNone(reusable_artifact("collect_f5_logs"))
            end_collection_session()

    def test_reuse_requires_existing_session_file_not_mtime(self) -> None:
        from app.collect_session import (
            begin_collection_session,
            end_collection_session,
            record_artifact,
            reusable_artifact,
        )

        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "work"
            work.mkdir()
            begin_collection_session(work_dir=work)
            missing = work / "gone.html"
            record_artifact("collect_f5_logs", str(missing), ok=True, status_code="ok")
            # File never created — must not be reusable
            self.assertIsNone(reusable_artifact("collect_f5_logs"))

            present = work / "ok.html"
            present.write_text("<html/>", encoding="utf-8")
            record_artifact("collect_f5_logs", str(present), ok=True, status_code="ok")
            self.assertIsNotNone(reusable_artifact("collect_f5_logs"))
            end_collection_session()


class TestSupportPackSingleZipNoDateMirror(unittest.TestCase):
    def test_zip_to_diagnosis_dir_without_stamp_folder_and_includes_diagnosis(self) -> None:
        from app import actions
        from app.collect_session import begin_collection_session, end_collection_session, record_artifact
        from app.user_info import UserCaseInfo

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "work"
            out = Path(td) / "진단 결과"
            root.mkdir()
            out.mkdir()
            report = root / "03_F5" / "F5_Report_now.html"
            report.parent.mkdir(parents=True)
            report.write_text("<html>ok</html>", encoding="utf-8")
            diag = root / "00_Summary" / "diagnosis_full_scan_20260101_120000.txt"
            diag.parent.mkdir(parents=True)
            diag.write_text("full scan", encoding="utf-8")

            begin_collection_session(work_dir=root)
            record_artifact("collect_f5_logs", str(report), ok=True, status_code="ok")
            record_artifact("save_diagnosis_report", str(diag), ok=True, status_code="ok")

            fake_info = UserCaseInfo(user_id="u", issue_time="발생 시각 모름", vpn_domain="vpn.example.com")
            with (
                patch("app.actions.troubleshoot_dir", return_value=root),
                patch("app.paths.diagnosis_results_dir", return_value=out),
                patch("app.actions.open_workdir", return_value=actions.ActionResult(True)),
                patch("app.actions.os.startfile", return_value=None),
                patch("app.user_info.get_user_info", return_value=fake_info),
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

            end_collection_session()
            self.assertTrue(res.ok or res.status_code in ("ok", "partial"), msg=res.message)
            # No dated stamp folder under work
            stamp_dirs = [p for p in root.iterdir() if p.is_dir() and len(p.name) == 15 and p.name[8] == "_"]
            self.assertEqual(stamp_dirs, [])
            zips = list(out.glob("F5_VPN_SupportPack_*.zip"))
            self.assertEqual(len(zips), 1)
            # Dual-copy check: ZIP only in 진단 결과, not also as dated tree dump expectation
            self.assertFalse(list(root.glob("F5_VPN_SupportPack_*.zip")))
            with zipfile.ZipFile(zips[0], "r") as zf:
                names = zf.namelist()
                self.assertTrue(any("diagnosis_full_scan_" in n for n in names), msg=names)
                self.assertTrue(any("F5_Report_now.html" in n for n in names), msg=names)
                self.assertTrue(any("diagnosis_summary.html" in n for n in names))
                bad = zf.testzip()
                self.assertIsNone(bad)


class TestEventLogOverwrite(unittest.TestCase):
    def test_collect_event_logs_removes_existing_evtx_before_export(self) -> None:
        from app import actions
        from app.collect_session import begin_collection_session, end_collection_session

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            begin_collection_session(work_dir=root)
            target_dir = root / "04_Windows_Logs"
            target_dir.mkdir()
            stale = target_dir / "System.evtx"
            stale.write_bytes(b"STALE")

            calls: list[list[str]] = []

            def fake_run(cmd, log, **kwargs):
                calls.append(list(cmd))
                # Simulate wevtutil writing the file
                out = Path(cmd[3])
                out.write_bytes(b"NEWDATA")
                return actions.ActionResult(True, "ok")

            with (
                patch("app.actions.troubleshoot_dir", return_value=root),
                patch("app.actions._run", side_effect=fake_run),
            ):
                res = actions.collect_event_logs(lambda _m: None)

            end_collection_session()
            self.assertTrue(res.ok)
            self.assertEqual((target_dir / "System.evtx").read_bytes(), b"NEWDATA")
            self.assertEqual((target_dir / "Application.evtx").read_bytes(), b"NEWDATA")
            self.assertTrue(all(c[0] == "wevtutil" for c in calls))


class TestF5WininfoNotOnDesktop(unittest.TestCase):
    def test_f5_work_dir_uses_tools_dir(self) -> None:
        from app import actions

        with tempfile.TemporaryDirectory() as td:
            tools = Path(td) / "Tools"
            tools.mkdir()
            with patch("app.paths.tools_dir", return_value=tools):
                self.assertEqual(actions._f5_work_dir(), tools)


class TestIndividualToolResultsLocation(unittest.TestCase):
    def test_job_needs_work_session_only_for_support_pack(self) -> None:
        from app.collect_session import job_needs_work_session

        self.assertFalse(job_needs_work_session(["collect_client_info"]))
        self.assertFalse(job_needs_work_session(["collect_f5_logs", "check_client_health"]))
        self.assertTrue(job_needs_work_session(["collect_support_pack"]))
        self.assertTrue(job_needs_work_session(["collect_f5_logs", "collect_support_pack"]))

    def test_standalone_collector_writes_to_tool_results_not_work(self) -> None:
        from app import actions
        from app.collect_session import end_collection_session, is_session_active
        from app.paths import collection_dir

        end_collection_session()
        self.assertFalse(is_session_active())

        with tempfile.TemporaryDirectory() as td:
            tools_out = Path(td) / "개별 도구 결과"
            tools_out.mkdir()
            with patch("app.paths.tool_results_dir", return_value=tools_out):
                # No active Work session → collection root is 개별 도구 결과
                self.assertEqual(collection_dir(), tools_out)
                with patch("app.actions.troubleshoot_dir", return_value=tools_out):
                    with patch("app.winproc.run_silent") as rs:
                        rs.return_value = type(
                            "R",
                            (),
                            {
                                "returncode": 0,
                                "stdout": b"Microsoft Windows",
                                "stderr": b"",
                            },
                        )()
                        with patch("app.user_info.get_user_info") as gui:
                            from app.user_info import UserCaseInfo

                            gui.return_value = UserCaseInfo()
                            res = actions.collect_client_info(lambda _m: None)

            self.assertTrue(res.ok)
            out = Path(res.message)
            self.assertTrue(out.is_file())
            self.assertTrue(str(tools_out) in str(out.resolve()) or out.is_relative_to(tools_out))
            self.assertNotIn("Work", out.parts)


class TestWorkCleanup(unittest.TestCase):
    def test_cleanup_only_under_work_root_and_skips_foreign_paths(self) -> None:
        from app.collect_session import cleanup_work_job

        with tempfile.TemporaryDirectory() as td:
            local = Path(td) / "Local"
            local.mkdir()
            with patch.dict(os.environ, {"LOCALAPPDATA": str(local)}, clear=False):
                from app.paths import work_root

                job = work_root() / "job_cleanup_test"
                job.mkdir(parents=True)
                (job / "tmp.txt").write_text("x", encoding="utf-8")
                self.assertTrue(cleanup_work_job(job))
                self.assertFalse(job.exists())

                foreign = Path(td) / "DesktopResults" / "keep"
                foreign.mkdir(parents=True)
                (foreign / "a.txt").write_text("keep", encoding="utf-8")
                self.assertFalse(cleanup_work_job(foreign))
                self.assertTrue((foreign / "a.txt").is_file())

    def test_zip_success_cleans_work_job_failure_preserves(self) -> None:
        from app import actions
        from app.collect_session import (
            begin_collection_session,
            end_collection_session,
            record_artifact,
        )
        from app.user_info import UserCaseInfo

        with tempfile.TemporaryDirectory() as td:
            local = Path(td) / "Local"
            local.mkdir()
            out = Path(td) / "진단"
            out.mkdir()
            with patch.dict(os.environ, {"LOCALAPPDATA": str(local)}, clear=False):
                from app.paths import work_root

                begin_collection_session()
                from app.collect_session import session_work_dir

                work = session_work_dir()
                assert work is not None
                report = work / "03_F5" / "F5_Report_x.html"
                report.parent.mkdir(parents=True)
                report.write_text("<html/>", encoding="utf-8")
                record_artifact("collect_f5_logs", str(report), ok=True, status_code="ok")

                fake_info = UserCaseInfo(
                    user_id="u", issue_time="발생 시각 모름", vpn_domain="vpn.example.com"
                )
                with (
                    patch("app.paths.diagnosis_results_dir", return_value=out),
                    patch("app.actions.os.startfile", return_value=None),
                    patch("app.user_info.get_user_info", return_value=fake_info),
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
                    patch("app.actions.open_workdir", return_value=actions.ActionResult(True)),
                ):
                    res_ok = actions.collect_support_pack(lambda _m: None, include_f5_report=True)

                self.assertTrue(res_ok.ok, msg=res_ok.message)
                zips = list(out.glob("F5_VPN_SupportPack_*.zip"))
                self.assertTrue(zips)
                # ZIP-internal JSON must report zip_saved_ok=true
                with zipfile.ZipFile(zips[-1], "r") as zf:
                    raw = json.loads(
                        zf.read("00_Summary/diagnosis_result.json").decode("utf-8")
                    )
                    self.assertTrue(raw.get("zip_saved_ok"))
                # Cleanup is deferred until session end
                self.assertTrue(work.exists())
                end_collection_session()
                self.assertFalse(work.exists(), msg="Work job must be cleaned after session end")

                # Failure path: preserve work
                begin_collection_session()
                work2 = session_work_dir()
                assert work2 is not None
                (work2 / "keep.txt").write_text("preserve", encoding="utf-8")
                with (
                    patch("app.paths.diagnosis_results_dir", return_value=out),
                    patch("app.actions.os.startfile", return_value=None),
                    patch("app.user_info.get_user_info", return_value=fake_info),
                    patch(
                        "app.actions.collect_client_info",
                        return_value=actions.ActionResult(False, "fail", status_code="failed"),
                    ),
                    patch(
                        "app.actions.collect_event_logs",
                        return_value=actions.ActionResult(False, "fail", status_code="failed"),
                    ),
                    patch(
                        "app.actions.collect_reliability",
                        return_value=actions.ActionResult(False, "fail", status_code="failed"),
                    ),
                    patch(
                        "app.actions.collect_f5_components",
                        return_value=actions.ActionResult(False, "fail", status_code="failed"),
                    ),
                    patch(
                        "app.actions.collect_endpoint_detail",
                        return_value=actions.ActionResult(False, "fail", status_code="failed"),
                    ),
                    patch(
                        "app.actions.collect_browser_vpn_detail",
                        return_value=actions.ActionResult(False, "fail", status_code="failed"),
                    ),
                    patch(
                        "app.actions.collect_security_status",
                        return_value=actions.ActionResult(False, "fail", status_code="failed"),
                    ),
                    patch(
                        "app.actions.analyze_msi_failures",
                        return_value=actions.ActionResult(False, "fail", status_code="failed"),
                    ),
                    patch(
                        "app.actions.collect_filtered_events",
                        return_value=actions.ActionResult(False, "fail", status_code="failed"),
                    ),
                    patch(
                        "app.actions.analyze_f5_logs",
                        return_value=actions.ActionResult(False, "fail", status_code="failed"),
                    ),
                    patch(
                        "app.actions.collect_f5_logs",
                        return_value=actions.ActionResult(False, "fail", status_code="failed"),
                    ),
                    patch("app.actions.open_workdir", return_value=actions.ActionResult(True)),
                    patch("zipfile.ZipFile", side_effect=OSError("zip blocked")),
                ):
                    res_fail = actions.collect_support_pack(lambda _m: None, include_f5_report=True)

                self.assertFalse(res_fail.ok)
                end_collection_session()
                self.assertTrue(work2.exists(), msg="Work job must be preserved on ZIP/collection failure")
                self.assertTrue((work2 / "keep.txt").is_file())

    def test_partial_collection_with_complete_zip_allows_cleanup(self) -> None:
        from app import actions
        from app.collect_session import begin_collection_session, end_collection_session, session_work_dir
        from app.user_info import UserCaseInfo
        from tests.support_paths import isolated_f5_paths

        with isolated_f5_paths() as iso:
            begin_collection_session()
            work = session_work_dir()
            assert work is not None
            fake_info = UserCaseInfo(
                user_id="u", issue_time="발생 시각 모름", vpn_domain="vpn.example.com"
            )
            with (
                patch("app.paths.diagnosis_results_dir", return_value=iso.diagnosis_results),
                patch("app.actions.os.startfile", return_value=None),
                patch("app.user_info.get_user_info", return_value=fake_info),
                patch("app.actions.collect_client_info", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_event_logs", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_reliability", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_f5_components", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_endpoint_detail", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_browser_vpn_detail", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.collect_security_status", return_value=actions.ActionResult(True, "ok")),
                patch("app.actions.analyze_msi_failures", return_value=actions.ActionResult(True, "ok")),
                patch(
                    "app.actions.collect_filtered_events",
                    return_value=actions.ActionResult(False, "partial", status_code="partial"),
                ),
                patch("app.actions.analyze_f5_logs", return_value=actions.ActionResult(True, "ok")),
                patch(
                    "app.actions.collect_f5_logs",
                    return_value=actions.ActionResult(True, str(work / "03_F5" / "r.html")),
                ),
                patch("app.actions.open_workdir", return_value=actions.ActionResult(True)),
            ):
                (work / "03_F5").mkdir(parents=True, exist_ok=True)
                (work / "03_F5" / "r.html").write_text("<html/>", encoding="utf-8")
                res = actions.collect_support_pack(lambda _m: None, include_f5_report=True)

            self.assertEqual(res.status_code, "partial")
            self.assertFalse(res.ok)
            self.assertTrue(list(iso.diagnosis_results.glob("F5_VPN_SupportPack_*.zip")))
            self.assertTrue(work.exists(), msg="cleanup deferred until session end")
            end_collection_session()
            self.assertFalse(work.exists(), msg="partial collection still cleans when ZIP is complete")

    def test_prune_empty_work_jobs_only(self) -> None:
        from app.collect_session import (
            begin_collection_session,
            end_collection_session,
            prune_empty_work_jobs,
        )
        from tests.support_paths import isolated_f5_paths

        with isolated_f5_paths() as iso:
            empty1 = iso.work / "empty_a"
            empty2 = iso.work / "empty_b"
            kept = iso.work / "kept_job"
            empty1.mkdir()
            empty2.mkdir()
            (empty2 / "subdir").mkdir()
            kept.mkdir()
            (kept / "data.txt").write_text("keep", encoding="utf-8")
            # Active session must not be pruned
            begin_collection_session(work_dir=iso.work / "active_empty")
            removed = prune_empty_work_jobs()
            self.assertGreaterEqual(removed, 2)
            self.assertFalse(empty1.exists())
            self.assertFalse(empty2.exists())
            self.assertTrue((kept / "data.txt").is_file())
            self.assertTrue((iso.work / "active_empty").exists())
            end_collection_session()
            # Ending empty active session removes it
            self.assertFalse((iso.work / "active_empty").exists())


class TestOptionalEventChannelStatus(unittest.TestCase):
    def test_optional_unsupported_channel_is_ok_not_failure(self) -> None:
        from app.event_filter import ChannelQueryResult, EventFilterReport

        channels = [
            ChannelQueryResult("Application", "Application", "ok", "ok"),
            ChannelQueryResult("System", "System", "no_events", "none"),
            ChannelQueryResult("CAPI2", "CAPI2", "unsupported_channel", "15007"),
            ChannelQueryResult("Schannel", "Schannel", "unsupported_channel", "15007"),
        ]
        rep = EventFilterReport(
            path=Path("x"),
            mode="fallback_recent",
            requested_range="",
            actual_range="",
            channels=channels,
        )
        self.assertEqual(rep.overall_status, "ok")

    def test_core_or_access_denied_still_partial_or_failed(self) -> None:
        from app.event_filter import ChannelQueryResult, EventFilterReport

        channels = [
            ChannelQueryResult("Application", "Application", "ok", "ok"),
            ChannelQueryResult("System", "System", "ok", "ok"),
            ChannelQueryResult("Schannel", "Schannel", "access_denied", "denied"),
        ]
        rep = EventFilterReport(
            path=Path("x"),
            mode="fallback_recent",
            requested_range="",
            actual_range="",
            channels=channels,
        )
        self.assertEqual(rep.overall_status, "partial")


class TestPathIsolationHelper(unittest.TestCase):
    def test_isolated_paths_do_not_touch_real_desktop(self) -> None:
        from app.paths import appdata_root, desktop_dir, work_root
        from tests.support_paths import isolated_f5_paths

        with isolated_f5_paths() as iso:
            self.assertEqual(desktop_dir(), iso.desktop)
            self.assertTrue(str(appdata_root()).startswith(str(iso.local_appdata)))
            self.assertTrue(str(work_root()).startswith(str(iso.local_appdata)))
            self.assertIn("Desktop", str(iso.user_results))


class TestPackCancelAndMissingPreserve(unittest.TestCase):
    def test_cancel_during_pack_preserves_work(self) -> None:
        from app import actions
        from app.collect_session import begin_collection_session, end_collection_session, session_work_dir
        from app.user_info import UserCaseInfo
        from tests.support_paths import isolated_f5_paths

        with isolated_f5_paths() as iso:
            begin_collection_session()
            work = session_work_dir()
            assert work is not None
            (work / "marker.txt").write_text("keep", encoding="utf-8")
            cancelled = {"n": 0}

            def cancel_after_two() -> bool:
                cancelled["n"] += 1
                return cancelled["n"] > 2

            fake_info = UserCaseInfo(user_id="u", issue_time="발생 시각 모름", vpn_domain="vpn.example.com")
            with (
                patch("app.paths.diagnosis_results_dir", return_value=iso.diagnosis_results),
                patch("app.actions.os.startfile", return_value=None),
                patch("app.user_info.get_user_info", return_value=fake_info),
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
                patch("app.actions.collect_f5_logs", return_value=actions.ActionResult(True, "ok")),
            ):
                res = actions.collect_support_pack(
                    lambda _m: None,
                    include_f5_report=False,
                    cancel_check=cancel_after_two,
                )
            self.assertEqual(res.status_code, "cancelled")
            end_collection_session()
            self.assertTrue(work.exists())
            self.assertTrue((work / "marker.txt").is_file())

    def test_missing_expected_member_preserves_work(self) -> None:
        from app.collect_session import (
            begin_collection_session,
            end_collection_session,
            schedule_work_cleanup,
            session_work_dir,
            should_cleanup_work_after_pack,
        )
        from tests.support_paths import isolated_f5_paths

        with isolated_f5_paths() as iso:
            begin_collection_session()
            work = session_work_dir()
            assert work is not None
            (work / "data.txt").write_text("x", encoding="utf-8")
            # Integrity OK but expected file missing → no cleanup
            zpath = iso.diagnosis_results / "pack.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("00_Summary/diagnosis_result.json", '{"zip_saved_ok": true}')
                zf.writestr("00_Summary/diagnosis_summary.html", "<html/>")
            self.assertFalse(
                should_cleanup_work_after_pack(
                    zip_path=zpath,
                    zip_saved_ok=True,
                    cancelled=False,
                    copy_failures=None,
                    expected_relpaths={"00_Summary/diagnosis_result.json", "01_System/missing.txt"},
                )
            )
            schedule_work_cleanup(work)
            # Even if scheduled incorrectly, missing expected should not have scheduled —
            # clear and end: work with files must remain when not scheduled
            from app.collect_session import clear_scheduled_work_cleanup

            clear_scheduled_work_cleanup()
            end_collection_session()
            self.assertTrue((work / "data.txt").is_file())

    def test_junction_or_nonlocal_path_not_deleted(self) -> None:
        from app.collect_session import cleanup_work_job, is_direct_work_job_dir
        from tests.support_paths import isolated_f5_paths

        with isolated_f5_paths() as iso:
            foreign = iso.root / "elsewhere" / "job"
            foreign.mkdir(parents=True)
            (foreign / "f.txt").write_text("x", encoding="utf-8")
            self.assertFalse(is_direct_work_job_dir(foreign))
            self.assertFalse(cleanup_work_job(foreign))
            self.assertTrue((foreign / "f.txt").is_file())
            # Nested under Work but not direct child
            nested = iso.work / "parent" / "child"
            nested.mkdir(parents=True)
            (nested / "f.txt").write_text("x", encoding="utf-8")
            self.assertFalse(is_direct_work_job_dir(nested))
            self.assertFalse(cleanup_work_job(nested))
            self.assertTrue((nested / "f.txt").is_file())


if __name__ == "__main__":
    unittest.main()
