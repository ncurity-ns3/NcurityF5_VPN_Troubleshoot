"""Regression tests for STEP 4-2 (real-environment test findings & diagnostic reliability)."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

from tests.qt_support import QtTestCase


def _cp(stdout: str = "", stderr: str = "", returncode: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(
        args=["mock"],
        returncode=returncode,
        stdout=stdout.encode("utf-8"),
        stderr=stderr.encode("utf-8"),
    )


class TestItem1And2IntegrationAndMessages(QtTestCase):
    def test_nav_removes_admin_diag_and_tools_has_four_sections_and_all_features(self) -> None:
        from app.admin_checks import ADMIN_ITEMS
        from app.main_window import NAV_ITEMS
        from app.workflows import INDIVIDUAL_TOOLS, TOOL_SECTIONS

        nav_keys = [k for _lbl, k in NAV_ITEMS]
        self.assertNotIn("admin_diag", nav_keys)
        self.assertNotIn("user_info", nav_keys)
        self.assertEqual(nav_keys, ["home", "issues", "tools", "guide"])

        sec_titles = [s.title for s in TOOL_SECTIONS]
        self.assertEqual(
            sec_titles,
            ["진단 및 분석", "로그 및 환경 정보 수집", "VPN 복구", "고급 복구 도구"],
        )
        adv = TOOL_SECTIONS[3]
        self.assertTrue(adv.collapsed_by_default)
        adv_ids = {s.action_id for s in adv.steps}
        for must_be_advanced in (
            "netsh_reset",
            "run_sfc",
            "run_dism_restore",
            "install_root_certs",
            "reboot_now",
        ):
            self.assertIn(must_be_advanced, adv_ids)

        vpn_ids = {s.action_id for s in TOOL_SECTIONS[2].steps}
        self.assertIn("reinstall_edge_client", vpn_ids)
        self.assertIn("remove_edge_client", vpn_ids)

        # Verify all 43 pre-existing tools + 28 admin checklist items preserved
        self.assertEqual(len(INDIVIDUAL_TOOLS), 43)
        self.assertEqual(len(ADMIN_ITEMS), 28)

    def test_every_action_categorized_and_completion_messages_accurate(self) -> None:
        from app import actions
        from app.main_window import format_action_completion_message

        for aid in actions.ACTIONS:
            self.assertIn(aid, actions.ACTION_CATEGORIES, f"Missing category for {aid}")

        self.assertIn("진단 완료", format_action_completion_message("diagnose", "ok"))
        self.assertNotIn("복구 명령", format_action_completion_message("diagnose", "ok"))
        self.assertIn("분석 완료", format_action_completion_message("analyze", "ok"))
        self.assertIn("자료 수집 완료", format_action_completion_message("collect", "ok"))
        self.assertIn("모니터링 완료", format_action_completion_message("monitor", "ok"))
        self.assertIn("비교 완료", format_action_completion_message("compare", "ok"))
        self.assertIn("도구 실행 완료", format_action_completion_message("external_tool", "ok"))
        self.assertIn("복구 명령 완료", format_action_completion_message("recovery", "ok"))
        self.assertIn("확인 불가", format_action_completion_message("diagnose", "unknown"))
        self.assertIn("부분 완료", format_action_completion_message("collect", "partial"))

    def test_tools_page_console_toolbar_and_admin_guard(self) -> None:
        from PyQt6.QtWidgets import QApplication
        from app.pages.tools_page import ToolsPage
        from app.workflows import Step

        app = QApplication.instance() or QApplication([])
        page = ToolsPage()
        self.assertEqual(page.btn_open_folder.text(), "결과 폴더")
        self.assertEqual(page.btn_open_latest.text(), "최근 결과")
        self.assertEqual(page.btn_save_console.text(), "로그 저장")
        self.assertEqual(page.btn_stop.text(), "중지")
        self.assertFalse(page.btn_stop.isEnabled())
        self.assertEqual(page.tabs.count(), 4)
        self.assertEqual(len(page._batch_boxes), 28)

        # High-risk action MUST be blocked when OS admin elevation is False
        emitted: list = []
        page.run_steps.connect(emitted.append)
        with (
            patch("app.pages.tools_page.is_process_elevated", return_value=False),
            patch("app.pages.tools_page.QMessageBox.warning") as mock_warn,
        ):
            page._run(Step("netsh_reset", "네트워크 초기화", destructive=True, requires_confirm=True))
            self.assertEqual(emitted, [])
            mock_warn.assert_called_once()


class TestItem3EnvironmentCollectionAndLogs(unittest.TestCase):
    def test_dev_test_debug_log_separated_from_user_desktop(self) -> None:
        from app.reinstall_debug import debug_log_path

        p = debug_log_path()
        self.assertIn("F5_VPN_Troubleshoot_DevTests", str(p))
        self.assertNotIn("Desktop", str(p))

    def test_systeminfo_summary_korean_and_english(self) -> None:
        from app.actions import _extract_systeminfo_summary

        ko_raw = (
            "호스트 이름:               PC-01\n"
            "OS 이름:                   Microsoft Windows 11 Pro\n"
            "OS 버전:                   10.0.22631 N/A 빌드 22631\n"
            "시스템 종류:               x64-based PC\n"
            "도메인:                    corp.local\n"
            "시스템 부팅 시간:          2026-04-10, 오전 9:00:00\n"
        )
        ko_sum = _extract_systeminfo_summary(ko_raw)
        self.assertIn("OS 이름", ko_sum)
        self.assertIn("시스템 종류", ko_sum)
        self.assertIn("도메인", ko_sum)

        en_raw = (
            "Host Name:                 PC-02\n"
            "OS Name:                   Microsoft Windows 11 Enterprise\n"
            "System Type:               x64-based PC\n"
            "Domain:                    corp.local\n"
            "System Boot Time:          4/10/2026, 9:00:00 AM\n"
        )
        en_sum = _extract_systeminfo_summary(en_raw)
        self.assertIn("OS Name", en_sum)
        self.assertIn("System Boot Time", en_sum)

    def test_collect_client_info_partial_and_failed_not_false_ok(self) -> None:
        from app import actions

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)

            # 1 of 4 fails -> partial (ok=False)
            def fake_run_partial(cmd, timeout=60):
                if cmd[0] == "systeminfo":
                    return _cp(stderr="access denied", returncode=1)
                return _cp(stdout=f"valid output for {cmd[0]}", returncode=0)

            with (
                patch("app.actions.troubleshoot_dir", return_value=td_path),
                patch("app.winproc.run_silent", side_effect=fake_run_partial),
            ):
                res = actions.collect_client_info(lambda _m: None)
                self.assertFalse(res.ok)
                self.assertEqual(res.status_code, "partial")

            # All 4 fail -> failed (ok=False)
            with (
                patch("app.actions.troubleshoot_dir", return_value=td_path),
                patch("app.winproc.run_silent", return_value=_cp(stderr="boom", returncode=1)),
            ):
                res = actions.collect_client_info(lambda _m: None)
                self.assertFalse(res.ok)
                self.assertEqual(res.status_code, "failed")

    def test_collect_reliability_distinguishes_empty_vs_failure(self) -> None:
        from app import actions

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)

            def fake_el_and_qe(cmd, timeout=60):
                if cmd[:2] == ["wevtutil", "el"]:
                    return _cp(stdout="Application\nSystem\n", returncode=0)
                return _cp(stderr="The specified channel could not be found. (15007)", returncode=15007)

            with (
                patch("app.actions.troubleshoot_dir", return_value=td_path),
                patch("app.winproc.run_silent", side_effect=fake_el_and_qe),
            ):
                res = actions.collect_reliability(lambda _m: None)
                # Channel absence is environmental fact — not a hard pack failure
                self.assertTrue(res.ok)
                self.assertIn("채널 미지원", res.message)

            def fake_ok_empty(cmd, timeout=60):
                if cmd[:2] == ["wevtutil", "el"]:
                    return _cp(
                        stdout="Application\nMicrosoft-Windows-ReliabilityAnalysis/Operational\n",
                        returncode=0,
                    )
                return _cp(stdout="", returncode=0)

            with (
                patch("app.actions.troubleshoot_dir", return_value=td_path),
                patch("app.winproc.run_silent", side_effect=fake_ok_empty),
            ):
                res = actions.collect_reliability(lambda _m: None)
                self.assertTrue(res.ok)
                self.assertIn("안정성 기록 없음", res.message)

    def test_analyze_environment_aggregates_partial_and_failed(self) -> None:
        from app import actions

        with (
            patch("app.actions.ensure_work_folder", return_value=actions.ActionResult(True)),
            patch("app.actions.collect_client_info", return_value=actions.ActionResult(True, status_code="ok")),
            patch("app.actions.collect_event_logs", return_value=actions.ActionResult(False, status_code="partial")),
            patch("app.actions.collect_reliability", return_value=actions.ActionResult(True, status_code="ok")),
            patch("app.actions.check_client_health", return_value=actions.ActionResult(True, status_code="ok")),
        ):
            r = actions.analyze_environment(lambda _m: None)
            self.assertFalse(r.ok)
            self.assertEqual(r.status_code, "partial")


class TestItem4VpnMonitor(unittest.TestCase):
    def test_f5_process_running_case_insensitive_fix(self) -> None:
        from app import vpn_monitor

        with (
            patch("app.vpn_monitor._f5_process_running_native", return_value=None),
            patch("app.vpn_tunnel_detect._f5_process_running_native", return_value=None),
            patch("app.vpn_monitor.run_silent", return_value=_cp('"f5fpclientW.exe","1234","Console","1","20,000 K"')),
        ):
            self.assertTrue(vpn_monitor._f5_process_running())

        with (
            patch("app.vpn_tunnel_detect._f5_process_running_native", return_value=None),
            patch("app.vpn_monitor.run_silent", return_value=_cp('"notepad.exe","999","Console","1","5,000 K"')),
        ):
            self.assertFalse(vpn_monitor._f5_process_running())

        with (
            patch("app.vpn_tunnel_detect._f5_process_running_native", return_value=None),
            patch("app.vpn_monitor.run_silent", return_value=_cp(stderr="err", returncode=1)),
        ):
            self.assertIsNone(vpn_monitor._f5_process_running())

    def test_classify_tunnel_state_never_equates_installed_only_to_connected(self) -> None:
        from app.vpn_monitor import _classify_tunnel_state

        # Adapter installed & connected, valid tunnel IP -> connected
        self.assertEqual(_classify_tunnel_state(True, True, "10.200.1.5", True, None), "connected")
        # Adapter installed in registry, link disconnected -> disconnected (NOT connected!)
        self.assertEqual(_classify_tunnel_state(True, False, "", True, None), "disconnected")
        # Adapter connected but no IP and no internal probe -> unknown (cannot verify tunnel)
        self.assertEqual(_classify_tunnel_state(True, True, "", True, None), "unknown")
        # Probe failed -> unknown
        self.assertEqual(_classify_tunnel_state(None, None, "", None, None), "unknown")

    def test_run_monitor_tracks_disconnect_reconnect_and_cancel(self) -> None:
        from app import vpn_monitor

        from app.vpn_tunnel_detect import TunnelProbeResult

        states = [
            TunnelProbeResult(state="connected", adapter_installed=True, tunnel_connected=True, adapter_ip="10.10.0.5", method="fixture"),
            TunnelProbeResult(state="disconnected", adapter_installed=True, tunnel_connected=False, adapter_ip="", method="fixture"),
            TunnelProbeResult(state="connected", adapter_installed=True, tunnel_connected=True, adapter_ip="10.10.0.5", method="fixture"),
        ]
        idx = {"n": 0}

        def fake_probe(**_kwargs):
            val = states[min(idx["n"], len(states) - 1)]
            idx["n"] += 1
            return val

        with tempfile.TemporaryDirectory() as td:
            vpn_monitor.set_monitor_options(seconds=30, interval=5)
            # Cancel after 3rd sample
            with (
                patch("app.vpn_monitor.troubleshoot_dir", return_value=Path(td)),
                patch("app.vpn_monitor.resolve_vpn_fqdn", return_value=("vpn.example.com", "user")),
                patch("app.vpn_monitor.probe_f5_tunnel", side_effect=fake_probe),
                patch("app.vpn_monitor._f5_process_running", return_value=True),
                patch("app.vpn_monitor._tcp_ms", return_value=25.0),
                patch("app.vpn_monitor.time.sleep", return_value=None),
            ):
                res = vpn_monitor.run_monitor(cancel_check=lambda: idx["n"] >= 3)
                self.assertEqual(res.initial_state, "started_connected")
                self.assertEqual(res.disconnects, 1)
                self.assertEqual(res.reconnects, 1)
                self.assertTrue(res.cancelled)


class TestItem5DestinationTest(unittest.TestCase):
    def test_ip_literal_skips_dns_and_invalid_input_rejected(self) -> None:
        from app import dest_test

        r_bad = dest_test.test_destination("http://bad host", 443)
        self.assertFalse(r_bad.input_valid)
        self.assertFalse(r_bad.dns_ok)

        r_bad_port = dest_test.test_destination("10.10.10.10", 99999)
        self.assertFalse(r_bad_port.input_valid)

        fake_sock = MagicMock()
        fake_sock.__enter__.return_value = fake_sock
        with (
            patch("app.dest_test.socket.getaddrinfo", side_effect=AssertionError("DNS must not run for IP")),
            patch("app.dest_test.socket.create_connection", return_value=fake_sock),
        ):
            r_ip = dest_test.test_destination("10.10.10.10", 443, do_https=False)
            self.assertEqual(r_ip.dns_status, "na")
            self.assertIn("해당 없음", r_ip.dns_detail)
            self.assertTrue(r_ip.tcp_ok)

    def test_multi_ip_tcp_custom_https_port_and_http_401_vs_tls_fail(self) -> None:
        from app import dest_test

        addr_infos = [
            (2, 1, 6, "", ("10.0.0.1", 8443)),
            (2, 1, 6, "", ("10.0.0.2", 8443)),
        ]
        fake_sock = MagicMock()
        fake_sock.__enter__.return_value = fake_sock

        def fake_conn(addr, timeout=8):
            if addr[0] == "10.0.0.1":
                raise OSError("refused")
            return fake_sock

        captured_urls: list[str] = []

        def fake_http_get(url, *, use_tls, log=None):
            captured_urls.append(url)
            if use_tls:
                return True, f"HTTP 401 응답 수신 ({url})", 401, "response"
            return False, "unexpected", None, "other"

        with (
            patch("app.dest_test.socket.getaddrinfo", return_value=addr_infos),
            patch("app.dest_test.socket.create_connection", side_effect=fake_conn),
            patch("app.dest_test._check_tls_certificate", return_value=(True, "검증 성공 (TLSv1.3)")),
            patch("app.dest_test._http_get", side_effect=fake_http_get),
        ):
            res = dest_test.test_destination("vpn.company.co.kr", 8443, do_https=True)
            self.assertTrue(res.tcp_ok)
            self.assertEqual(len(res.tcp_per_ip), 2)
            self.assertIn("부분 성공", res.tcp_detail)
            self.assertEqual(captured_urls, ["https://vpn.company.co.kr:8443/"])
            self.assertTrue(res.tls_ok)
            self.assertTrue(res.https_ok)
            self.assertEqual(res.http_status, 401)

        # When HTTPS fails, run_pending_destination MUST return ok=False
        with tempfile.TemporaryDirectory() as td:
            dest_test.set_pending_destination("vpn.company.co.kr", 8443, do_https=True)
            with (
                patch("app.dest_test.troubleshoot_dir", return_value=Path(td)),
                patch("app.dest_test.socket.getaddrinfo", return_value=addr_infos),
                patch("app.dest_test.socket.create_connection", return_value=fake_sock),
                patch("app.dest_test._check_tls_certificate", return_value=(False, "인증서 검증 실패")),
                patch(
                    "app.dest_test._http_get",
                    return_value=(False, "TLS 예외 (cert verify failed)", None, "tls"),
                ),
            ):
                ok, _msg = dest_test.run_pending_destination(lambda _m: None)
                self.assertFalse(ok)


class TestItem6F5LogAnalysis(unittest.TestCase):
    def test_normal_tunnel_server_ready_not_flagged_and_self_files_excluded(self) -> None:
        from app.f5_log_parse import analyze_logs_detailed, write_log_analysis

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Real normal PC log line
            (root / "F5_Report_normal.txt").write_text(
                "2026-04-10 10:00:00 INFO TUNNEL_SERVER_READY_CHECK - TunnelServer is ready\n"
                "2026-04-10 10:00:01 INFO Session established successfully\n",
                encoding="utf-8",
            )
            # Self-generated files that contain error words MUST be excluded
            (root / "f5_log_analysis.txt").write_text(
                "Failed to initialize local Tunnel Server\nError 1603\n",
                encoding="utf-8",
            )
            (root / "PC01_ClientInfo.txt").write_text(
                "Error 720\n",
                encoding="utf-8",
            )
            report = analyze_logs_detailed(search_roots=[root], issue_time=datetime(2026, 4, 10, 10, 5))
            self.assertEqual(report.error_hits, [])
            self.assertEqual(report.scanned_files, ["F5_Report_normal.txt"])
            excluded_joined = " | ".join(report.excluded_files)
            self.assertIn("f5_log_analysis.txt", excluded_joined)
            self.assertIn("PC01_ClientInfo.txt", excluded_joined)

            with patch("app.f5_log_parse.troubleshoot_dir", return_value=root):
                out_path = write_log_analysis(report)
                content = out_path.read_text(encoding="utf-8-sig")
                self.assertIn("단정할 수 없습니다", content)

    def test_real_failure_detected_and_historical_downgraded_to_info(self) -> None:
        from app.f5_log_parse import analyze_logs_detailed

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "F5_Report_fail.log").write_text(
                "2026-03-01 08:00:00 ERROR Error 720 old incident\n"
                "2026-04-10 10:01:00 ERROR TUNNEL_SERVER_READY_CHECK - failed: timeout waiting for server\n"
                "2026-04-10 10:01:05 ERROR Failed to initialize local Tunnel Server\n",
                encoding="utf-8",
            )
            report = analyze_logs_detailed(search_roots=[root], issue_time=datetime(2026, 4, 10, 10, 5))
            err_ids = {h.pattern_id for h in report.error_hits}
            self.assertIn("tunnel_ready_fail", err_ids)
            self.assertIn("tunnel_init", err_ids)
            # Historical Error 720 (over 1 month before issue) should be info/historical, NOT active error
            ras_hits = [h for h in report.hits if h.pattern_id == "ras_720"]
            self.assertEqual(len(ras_hits), 1)
            self.assertEqual(ras_hits[0].relevance, "historical")
            self.assertEqual(ras_hits[0].severity, "info")


class TestItem7UserInfoAndEventFilter(QtTestCase):
    def test_user_info_strict_validation_and_unknown_time(self) -> None:
        from app.user_info import ISSUE_TIME_UNKNOWN, UserCaseInfo, validate_vpn_domain

        self.assertTrue(validate_vpn_domain("vpn.company.co.kr")[0])
        self.assertTrue(validate_vpn_domain("vpn.company.com:8443")[0])
        self.assertTrue(validate_vpn_domain("203.0.113.10")[0])
        self.assertFalse(validate_vpn_domain("notadomain")[0])
        self.assertFalse(validate_vpn_domain("https://vpn.company.com")[0])
        self.assertFalse(validate_vpn_domain("bad host.com")[0])

        # Non-empty garbage must NOT pass is_complete()
        bad = UserCaseInfo(user_id="u1", issue_time="yesterday", vpn_domain="invalid")
        self.assertFalse(bad.is_complete())

        # Valid date + domain passes
        good = UserCaseInfo(user_id="u1", issue_time="2026-04-10 14:30", vpn_domain="vpn.company.co.kr")
        self.assertTrue(good.is_complete())

        # "발생 시각 모름" passes
        unk = UserCaseInfo(
            user_id="u1",
            issue_time=ISSUE_TIME_UNKNOWN,
            vpn_domain="203.0.113.10",
            issue_time_unknown=True,
        )
        self.assertTrue(unk.is_complete())
        self.assertTrue(unk.is_issue_time_unknown())

    def test_user_info_page_datetime_picker_and_unknown_toggle(self) -> None:
        from PyQt6.QtWidgets import QApplication, QDateTimeEdit
        from app.pages.user_info_page import UserInfoPage

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            with patch("app.user_info.appdata_root", return_value=Path(td)):
                import app.user_info as ui_mod

                ui_mod._cached = None
                page = UserInfoPage()
                self.assertIsInstance(page.issue_time_edit, QDateTimeEdit)
                self.assertTrue(page.issue_time_edit.isEnabled())
                page.unknown_time_chk.setChecked(True)
                self.assertFalse(page.issue_time_edit.isEnabled())
                page.unknown_time_chk.setChecked(False)
                self.assertTrue(page.issue_time_edit.isEnabled())
                ui_mod._cached = None

    def test_event_filter_utc_xpath_both_bounds_and_error_classification(self) -> None:
        from app.event_filter import build_utc_time_xpath, collect_filtered_events_detailed
        from app.user_info import ISSUE_TIME_UNKNOWN, UserCaseInfo

        # KST (UTC+9) 2026-04-10 10:00 ± 30m => UTC 00:30 ~ 01:30
        kst = timezone(datetime.now().astimezone().utcoffset() or timezone.utc.utcoffset(None))
        center = datetime(2026, 4, 10, 10, 0, tzinfo=timezone(datetime(2026, 4, 10, 9, 0) - datetime(2026, 4, 10, 0, 0)))
        xpath, start_iso, end_iso = build_utc_time_xpath(center, 30)
        self.assertEqual(start_iso, "2026-04-10T00:30:00.000Z")
        self.assertEqual(end_iso, "2026-04-10T01:30:00.999Z")
        self.assertIn(f"@SystemTime>='{start_iso}'", xpath)
        self.assertIn(f"@SystemTime<='{end_iso}'", xpath)

        def fake_wevt(cmd, timeout=35):
            ch = cmd[2]
            if ch == "Application":
                return _cp(stdout="Event[0]: Sample event", returncode=0)
            if ch == "System":
                return _cp(stdout="", returncode=0)  # legitimately no events
            if "CAPI2" in ch:
                return _cp(stderr="The specified channel could not be found. (15007)", returncode=15007)
            if "Schannel" in ch:
                return _cp(stderr="Access is denied.", returncode=5)
            return _cp(stderr="generic fail", returncode=1)

        with tempfile.TemporaryDirectory() as td:
            info = UserCaseInfo(user_id="u1", issue_time=ISSUE_TIME_UNKNOWN, vpn_domain="vpn.co.kr", issue_time_unknown=True)
            with (
                patch("app.event_filter.troubleshoot_dir", return_value=Path(td)),
                patch("app.event_filter.get_user_info", return_value=info),
                patch("app.event_filter.run_silent", side_effect=fake_wevt),
            ):
                rep = collect_filtered_events_detailed()
                by_label = {c.label: c.status for c in rep.channels}
                self.assertEqual(rep.mode, "fallback_recent")
                self.assertIn("대체 수집", rep.actual_range)
                self.assertEqual(by_label["Application"], "ok")
                self.assertEqual(by_label["System"], "no_events")
                self.assertEqual(by_label["CAPI2"], "unsupported_channel")
                self.assertEqual(by_label["Schannel"], "access_denied")
                self.assertEqual(by_label["DNS-Client"], "failed")
                self.assertEqual(rep.overall_status, "partial")


class TestItem8NetSnapshotComparison(unittest.TestCase):
    def test_adapter_classification_route_diff_split_tunneling_and_session_guard(self) -> None:
        from app.net_snapshot import (
            NetworkSnapshot,
            compare_snapshots,
            diff_routes,
            parse_ipconfig_all,
            parse_ipv4_routes,
        )

        ipcfg = (
            "Windows IP 구성\n\n"
            "이더넷 어댑터 이더넷:\n"
            "   설명. . . . . . . . . . . . . . : Intel(R) Ethernet Controller\n"
            "   IPv4 주소 . . . . . . . . . . . : 192.168.0.10(기본 설정)\n"
            "   기본 게이트웨이 . . . . . . . . : 192.168.0.1\n"
            "   DNS 서버. . . . . . . . . . . . : 168.126.63.1\n\n"
            "알 수 없는 어댑터 F5 Networks VPN:\n"
            "   설명. . . . . . . . . . . . . . : F5 Networks VPN Adapter\n"
            "   IPv4 주소 . . . . . . . . . . . : 10.200.5.12(기본 설정)\n"
            "   DNS 서버. . . . . . . . . . . . : 10.10.1.53\n"
        )
        adapters, errs = parse_ipconfig_all(ipcfg)
        self.assertEqual(errs, [])
        self.assertEqual(len(adapters), 2)
        self.assertEqual(adapters[0].kind, "physical")
        self.assertEqual(adapters[1].kind, "vpn")
        self.assertTrue(adapters[1].connected)
        self.assertEqual(adapters[1].ipv4_addrs, ["10.200.5.12"])

        rt_before, _ = parse_ipv4_routes(
            "  0.0.0.0          0.0.0.0      192.168.0.1     192.168.0.10     25\n"
        )
        rt_after, _ = parse_ipv4_routes(
            "  0.0.0.0          0.0.0.0      192.168.0.1     192.168.0.10     25\n"
            " 10.10.0.0     255.255.0.0      10.200.5.1      10.200.5.12      10\n"
        )
        added, removed, changed = diff_routes(
            [vars(r) for r in rt_before], [vars(r) for r in rt_after]
        )
        self.assertEqual(len(added), 1)
        self.assertIn("10.10.0.0/255.255.0.0", added[0])
        self.assertEqual(removed, [])
        self.assertEqual(changed, [])

        before = NetworkSnapshot(
            label="VPN 연결 전",
            captured_at="2026-04-10 10:00:00",
            session_id="sess-A",
            captured_epoch=1000.0,
            adapter_details=[vars(adapters[0])],
            dns_servers=["168.126.63.1"],
            routes=[vars(r) for r in rt_before],
            pac_url="없음",
            public_test_ok=True,
        )
        after = NetworkSnapshot(
            label="VPN 연결 후",
            captured_at="2026-04-10 10:05:00",
            session_id="sess-B",  # mismatched session!
            captured_epoch=1300.0,
            adapter_details=[vars(adapters[0]), vars(adapters[1])],
            dns_servers=["168.126.63.1", "10.10.1.53"],
            routes=[vars(r) for r in rt_after],
            pac_url="http://pac.corp.local/proxy.pac",
            public_test_ok=False,
        )
        summary, rows = compare_snapshots(before, after)
        self.assertIn("Split Tunneling", summary)
        self.assertIn("서로 다른 실행 세션", summary)
        self.assertIn("확정하지 마세요", summary)
        row_names = [n for n, _a, _b in rows]
        self.assertIn("PAC (AutoConfigURL)", row_names)
        self.assertIn("추가된 경로", row_names)


if __name__ == "__main__":
    unittest.main()
